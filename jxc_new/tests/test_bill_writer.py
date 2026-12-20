"""真实 SQLite 文件校验合批、失败隔离、提交边界与排队顺序。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import ContextVar
from pathlib import Path
import sqlite3
import sys
from threading import Event, Lock, get_ident
from time import monotonic, sleep

from fastapi import HTTPException
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bill_writer import Writer


@pytest.fixture
def path(tmp_path):
    file = tmp_path / 'bills.db'
    with closing(sqlite3.connect(file)) as c:
        c.executescript('''
            CREATE TABLE balance(qty INTEGER);
            INSERT INTO balance VALUES(0);
            CREATE TABLE bills(name TEXT UNIQUE);
            CREATE TABLE linked(name TEXT REFERENCES bills(name) DEFERRABLE INITIALLY DEFERRED);
        ''')
    return file


def read(path):
    with closing(sqlite3.connect(path)) as c:
        return c.execute('SELECT qty FROM balance').fetchone()[0]


def add(c, name):
    c.execute('UPDATE balance SET qty=qty+1')
    c.execute('INSERT INTO bills VALUES(?)', (name,))
    return c.execute('SELECT qty FROM balance').fetchone()[0]


def wait_pending(writer, n):
    deadline = monotonic() + 5
    while writer.snapshot()['pending'] != n:
        assert monotonic() < deadline
        sleep(0.001)


def test_only_publish_after_commit_and_preserve_each_context(path):
    writer = Writer(batch_size=4, wait_ms=2000)
    actor = ContextVar('actor')
    reached, release = Event(), Event()
    connections, entries, workers = [], [], {}

    class Connection(sqlite3.Connection):
        def commit(self):
            reached.set()
            assert release.wait(5)
            super().commit()

    def db():
        connections.append(get_ident())
        return sqlite3.connect(path, factory=Connection)

    class Monitor:
        def __enter__(self):
            entries.append(get_ident())

        def __exit__(self, *args):
            pass

    lock = Monitor()

    def submit(i):
        actor.set(i)
        workers[i] = get_ident()

        def job(c):
            qty = add(c, ['A', 'A', 'B', 'C'][i])
            if i == 2:
                raise HTTPException(409, '库存已变动')
            return qty, actor.get(), get_ident()

        return writer.write(db, lock, job)

    with ThreadPoolExecutor(4) as pool:
        futures = []
        try:
            for i in range(4):
                futures.append(pool.submit(submit, i))
                wait_pending(writer, i + 1)
            assert reached.wait(5)
            assert read(path) == 0
            assert not any(f.done() for f in futures)
        finally:
            release.set()
        assert futures[0].result(5) == (1, 0, workers[0])
        with pytest.raises(sqlite3.IntegrityError):
            futures[1].result(5)
        with pytest.raises(HTTPException) as err:
            futures[2].result(5)
        assert err.value.status_code == 409
        assert futures[3].result(5) == (2, 3, workers[0])
    assert connections == entries == [workers[0]]
    assert read(path) == 2
    stats = writer.snapshot()
    assert stats['mixed_batches_total'] == 1
    assert (stats['committed_total'], stats['failed_total'], stats['commits_total']) == (2, 2, 1)


@pytest.mark.parametrize('where, error', [
    ('open', OSError), ('sql', sqlite3.OperationalError), ('commit', sqlite3.IntegrityError),
    ('interrupt', KeyboardInterrupt), ('rollback', OSError),
])
def test_batch_failure_wakes_every_caller_and_next_group(path, where, error):
    writer = Writer(batch_size=3, wait_ms=2000)
    lock = Lock()
    calls = []

    class Connection(sqlite3.Connection):
        def rollback(self):
            super().rollback()
            if where == 'rollback':
                raise OSError('rollback')

    def db():
        if where == 'open':
            raise OSError('open')
        c = sqlite3.connect(path, factory=Connection)
        c.execute('PRAGMA foreign_keys=ON')
        return c

    def job(c):
        calls.append(1)
        value = add(c, str(len(calls)))
        if value == 2:
            if where == 'sql':
                c.execute('INSERT INTO missing_table VALUES (1)')
            if where == 'commit':
                c.execute("INSERT INTO linked VALUES ('missing')")
            if where == 'interrupt':
                raise KeyboardInterrupt()
            if where == 'rollback':
                raise OSError('disk')
        return value

    with ThreadPoolExecutor(3) as pool:
        futures = [pool.submit(writer.write, db, lock, job) for _ in range(3)]
        for future in futures:
            with pytest.raises(error):
                future.result(5)
    assert read(path) == 0
    assert len(calls) == {'open': 0, 'commit': 3}.get(where, 2)
    stats = writer.snapshot()
    assert (stats['pending'], stats['failed_total'], stats['batch_failures_total']) == (0, 3, 1)
    with ThreadPoolExecutor(3) as pool:
        def connect():
            return sqlite3.connect(path)

        futures = [pool.submit(writer.write, connect, lock, lambda c, n=n: add(c, n)) for n in range(3)]
        assert sorted(f.result(5) for f in futures) == [1, 2, 3]
    assert read(path) == 3


def test_fifo_and_bounded_queue_never_replay(path):
    writer = Writer(batch_size=3, wait_ms=2000, max_pending=9)
    reached, release = Event(), Event()
    lock = Lock()

    def db():
        return sqlite3.connect(path)

    def job(c, i):
        if i == 0:
            reached.set()
            assert release.wait(5)
            with pytest.raises(RuntimeError):
                writer.write(db, lock, lambda c: add(c, 'recursive'))
        return add(c, i)

    with ThreadPoolExecutor(9) as pool:
        futures = []
        try:
            for i in range(9):
                futures.append(pool.submit(writer.write, db, lock, lambda c, i=i: job(c, i)))
                wait_pending(writer, i + 1)
            assert reached.wait(5)
            with pytest.raises(HTTPException) as err:
                writer.write(db, lock, lambda c: add(c, 10))
            assert err.value.status_code == 503
        finally:
            release.set()
        assert [f.result(5) for f in futures] == list(range(1, 10))
    stats = writer.snapshot()
    assert (stats['pending'], stats['peak_pending'], stats['rejected_total']) == (0, 9, 1)
    assert (stats['largest_batch'], stats['commits_total'], read(path)) == (3, 3, 9)


def test_close_error_after_success_cannot_turn_into_duplicate_submission(path):
    class Connection(sqlite3.Connection):
        def close(self):
            super().close()
            raise OSError('close')

    writer = Writer()
    assert writer.write(lambda: sqlite3.connect(path, factory=Connection), Lock(), lambda c: add(c, 'A')) == 1
    assert read(path) == 1
    assert writer.snapshot()['cleanup_errors_total'] == 1


def test_different_factories_cannot_share_a_connection(path):
    other = path.with_name('other.db')
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(other)) as dest:
        source.backup(dest)
    lock = Lock()
    writer = Writer(batch_size=2, wait_ms=10)
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(writer.write, lambda p=p: sqlite3.connect(p), lock, lambda c: add(c, 'A'))
                   for p in (path, other)]
        assert [f.result(5) for f in futures] == [1, 1]
    assert read(path) == read(other) == 1
    assert writer.snapshot()['commits_total'] == 2
