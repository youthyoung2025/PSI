# Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md.
"""Tests use a standalone module and disposable databases, including when CI also exercises PG."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import os
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv('JXC_DB_DSN', '')
    monkeypatch.delenv('JXC_SQLITE_SYNC', raising=False)
    monkeypatch.setenv('JXC_SQLITE_REUSE', '1')
    source = Path(__file__).resolve().parents[1] / 'dbcompat.py'
    spec = importlib.util.spec_from_file_location('local_sqlite_test', source)
    db = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(db)
    db.SQLITE_PATH = str(tmp_path / 'local.db')
    with closing(db.get_db()) as c:
        c.executescript('CREATE TABLE item(id INTEGER PRIMARY KEY, qty REAL); INSERT INTO item VALUES(1, 0);')
    try:
        yield db
    finally:
        db.close_sqlite_pool()


def test_lease_ends_all_reads(local):
    c = local.get_db()
    it = iter(c.execute('SELECT 1 UNION ALL SELECT 2'))
    assert next(it)[0] == 1
    c.close()
    c.close()
    assert len(local._SQLITE_POOL.idle) == 1
    with closing(local.get_db()) as current:
        assert not local._SQLITE_POOL.idle
        with pytest.raises(sqlite3.ProgrammingError):
            next(it)
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute('SELECT 1')
        assert current.execute('SELECT qty FROM item').fetchone()[0] == 0


def test_rollback_and_session_isolation(local):
    with closing(local.get_db()) as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('UPDATE item SET qty=77')
    with closing(local.get_db()) as c:
        assert c.execute('SELECT qty FROM item').fetchone()[0] == 0
        c.execute('SELECT 1').execute('CREATE TEMP TABLE local_only(x)')
        c.execute('ATTACH DATABASE ? AS aux', (':memory:',))
        c.execute('PRAGMA foreign_keys=OFF')
    with closing(local.get_db()) as c:
        assert not c.execute('SELECT name FROM sqlite_temp_master').fetchall()
        assert 'aux' not in {r[1] for r in c.execute('PRAGMA database_list')}
        assert c.execute('PRAGMA foreign_keys').fetchone()[0] == 1
        assert c.execute('PRAGMA synchronous').fetchone()[0] == 1
        assert c.execute('PRAGMA busy_timeout').fetchone()[0] == 5000
        assert c.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        c.execute('INSERT INTO item(qty) VALUES (98765.123456789)')
        assert c.execute('SELECT last_insert_rowid()').fetchone()[0] == 2
        c.commit()
    with closing(local.get_db()) as c:
        assert c.execute('SELECT last_insert_rowid()').fetchone()[0] == 0
        assert c.execute('SELECT qty FROM item WHERE id=2').fetchone()[0] == 98765.123456789


def test_parallel_reads_writes_and_shutdown(local):
    together = Barrier(6)

    def work(_):
        with closing(local.get_db()) as c:
            assert c.execute('SELECT qty FROM item').fetchone()[0] == 0
            together.wait(timeout=10)
        for _ in range(8):
            with closing(local.get_db()) as c:
                c.execute('BEGIN IMMEDIATE')
                c.execute('UPDATE item SET qty=qty+1')
                c.commit()

    with ThreadPoolExecutor(max_workers=6) as executor:
        list(executor.map(work, range(6)))
    with closing(local.get_db()) as c:
        assert c.execute('SELECT qty FROM item').fetchone()[0] == 48
    assert 0 < len(local._SQLITE_POOL.idle) <= 2
    local.close_sqlite_pool()
    assert not Path(local.SQLITE_PATH + '-wal').exists()
    with closing(sqlite3.connect(local.SQLITE_PATH)) as raw:
        assert raw.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert raw.execute('SELECT qty FROM item').fetchone()[0] == 48


def test_offline_replacement_and_opt_out(local, tmp_path, monkeypatch):
    with closing(local.get_db()) as c:
        c.execute('SELECT qty FROM item')
    local.close_sqlite_pool()
    replacement = tmp_path / 'replacement.db'
    with closing(sqlite3.connect(replacement)) as raw:
        raw.execute('CREATE TABLE replacement(id INTEGER PRIMARY KEY)')
    os.replace(replacement, local.SQLITE_PATH)
    with closing(local.get_db()) as c:
        assert c.execute('SELECT COUNT(*) FROM replacement').fetchone()[0] == 0
    local.close_sqlite_pool()
    monkeypatch.delenv('JXC_SQLITE_REUSE')
    with closing(local.get_db()) as c:
        assert type(c) is local.Conn
    assert local._SQLITE_POOL is None


@pytest.mark.parametrize('reuse', ['0', '1'])
def test_full_sync_and_invalid_settings(local, monkeypatch, reuse):
    local.close_sqlite_pool()
    monkeypatch.setenv('JXC_SQLITE_REUSE', reuse)
    monkeypatch.setenv('JXC_SQLITE_SYNC', 'full')
    with closing(local.get_db()) as c:
        assert c.execute('PRAGMA synchronous').fetchone()[0] == 2
        assert c.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
    local.close_sqlite_pool()
    monkeypatch.setenv('JXC_SQLITE_SYNC', 'OFF')
    with pytest.raises(ValueError):
        local.get_db()
