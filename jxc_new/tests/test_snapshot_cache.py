"""本机结果复用只能发生在同一条 SQLite 观察连接的相同提交版本。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from threading import Event
from time import monotonic, sleep

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dbcompat
from snapshot_cache import SnapshotCache


def test_bypass_change_and_reopen():
    version = [None]
    cache = SnapshotCache(lambda: version[0])
    assert cache.get('k', lambda: b'a') == b'a'
    assert cache.get('k', lambda: b'b') == b'b'
    assert cache.snapshot()['entries'] == 0
    version[0] = ('first', 1)

    def build():
        version[0] = ('first', 2)
        return b'old'

    assert cache.get('k', build) == b'old'
    assert cache.snapshot()['entries'] == 0
    assert cache.get('k', lambda: b'new') == b'new'
    assert cache.get('k', lambda: b'bad') == b'new'
    version[0] = ('second', 2)
    assert cache.get('k', lambda: b'other') == b'other'
    with pytest.raises(TypeError):
        cache.get('bad', lambda: {'user': 1})
    assert cache.snapshot()['building'] == 0


@pytest.mark.parametrize('mode', ['success', 'exception', 'change'])
def test_concurrent_same_key_and_independent_reads(mode):
    version = [1]
    cache = SnapshotCache(lambda: version[0])
    entered, release = Event(), Event()
    calls = []

    def slow():
        calls.append(1)
        entered.set()
        assert release.wait(5)
        if mode == 'exception':
            raise ValueError('build')
        return b'first'

    with ThreadPoolExecutor(5) as pool:
        leader = pool.submit(cache.get, 'a', slow)
        assert entered.wait(5)
        followers = [pool.submit(cache.get, 'a', lambda: b'updated') for _ in range(3)]
        try:
            deadline = monotonic() + 5
            while cache.snapshot()['joined_total'] < 3:
                assert monotonic() < deadline
                sleep(0.001)
            assert pool.submit(cache.get, 'b', lambda: b'other').result(2) == b'other'
            if mode == 'change':
                version[0] = 2
        finally:
            release.set()
        if mode == 'exception':
            for future in [leader, *followers]:
                with pytest.raises(ValueError):
                    future.result(5)
            assert cache.get('a', lambda: b'retry') == b'retry'
        else:
            assert leader.result(5) == b'first'
            expected = b'updated' if mode == 'change' else b'first'
            assert all(f.result(5) == expected for f in followers)
    assert calls == [1]
    assert cache.snapshot()['building'] == 0


def test_waiting_reader_keeps_its_snapshot_without_repopulating_new_revision():
    version = [1]
    cache = SnapshotCache(lambda: version[0])
    entered, release = Event(), Event()

    def slow():
        entered.set()
        assert release.wait(5)
        return b'old'

    with ThreadPoolExecutor(2) as pool:
        leader = pool.submit(cache.get, 'sales', slow, required_revision=1)
        assert entered.wait(5)
        reader = pool.submit(cache.get, 'sales', lambda: b'old', required_revision=1)
        try:
            deadline = monotonic() + 5
            while not cache.snapshot()['joined_total']:
                assert monotonic() < deadline
                sleep(0.001)
            version[0] = 2
        finally:
            release.set()
        assert leader.result(5) == reader.result(5) == b'old'
    assert cache.snapshot()['entries'] == 0
    assert cache.get('sales', lambda: b'new', required_revision=2) == b'new'
    assert cache.get('sales', lambda: b'old', required_revision=1) == b'old'
    assert cache.get('sales', lambda: b'bad', required_revision=2) == b'new'


def test_lru_and_size_limits():
    cache = SnapshotCache(lambda: 1)
    for key in range(32):
        cache.get(key, lambda: b'x')
    assert cache.get(0, lambda: b'miss') == b'x'
    cache.get(32, lambda: b'x')
    assert cache.snapshot()['entries'] == 32
    assert cache.get(0, lambda: b'miss') == b'x'
    assert cache.get(1, lambda: b'miss') == b'miss'
    for key in range(100, 105):
        cache.get(key, lambda: bytes(1024 * 1024))
    assert cache.snapshot()['bytes'] == 4 * 1024 * 1024
    assert cache.snapshot()['entries'] == 4
    cache.get('huge', lambda: bytes(1024 * 1024 + 1))
    assert cache.snapshot()['entries'] == 4
    assert cache.get('huge', lambda: b'ok') == b'ok'


def test_real_external_commit_and_new_pool(tmp_path, monkeypatch):
    monkeypatch.setenv('JXC_SQLITE_REUSE', '1')
    monkeypatch.setattr(dbcompat, '_PG', False)
    monkeypatch.setattr(dbcompat, '_SQLITE_POOL', None)
    path = str(tmp_path / 'cache.db')
    monkeypatch.setattr(dbcompat, 'SQLITE_PATH', path)
    cache = SnapshotCache()
    try:
        with closing(dbcompat.get_db()) as c:
            c.execute('CREATE TABLE state(v INTEGER)')
            c.execute('INSERT INTO state VALUES (1)')
            c.commit()
        cache.get('key', lambda: b'1')
        with closing(sqlite3.connect(path)) as other:
            other.execute('UPDATE state SET v=2')
            other.commit()
        assert cache.get('key', lambda: b'2') == b'2'
        dbcompat.close_sqlite_pool()
        with closing(dbcompat.get_db()):
            assert cache.get('key', lambda: b'reopened') == b'reopened'
    finally:
        dbcompat.close_sqlite_pool()
