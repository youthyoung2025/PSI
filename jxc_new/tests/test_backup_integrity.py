"""Backup controls. All databases and backup files live under pytest's temporary directory."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time

import pytest
from conftest import TEST_PASSWORD


@pytest.fixture
def backups(app, tmp_path, monkeypatch):
    client, server = app
    tasks = server._backup_tasks
    root = tmp_path / 'backups'
    root.mkdir()
    monkeypatch.setattr(tasks, 'BACKUP_DIR', str(root))
    monkeypatch.setattr(tasks, 'EXPORT_DIR', str(tmp_path / 'exports'))
    monkeypatch.setitem(sys.modules, 'server', server)
    monkeypatch.setattr(server, 'BACKUP_DIR', str(root))
    if server.dbcompat._PG:
        monkeypatch.setenv('JXC_DB_DSN', server.dbcompat.DSN)
    return client, server, tasks, root


def test_sqlite_snapshot_includes_wal_but_no_sessions(backups):
    client, server, tasks, root = backups
    if server.dbcompat._PG:
        pytest.skip('SQLite-only WAL snapshot')
    with closing(sqlite3.connect(server.dbcompat.SQLITE_PATH)) as writer:
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute("INSERT INTO products(code,name) VALUES ('WAL1','Committed')")
        writer.commit()
        assert Path(server.dbcompat.SQLITE_PATH + '-wal').stat().st_size > 0
        first = client.post('/api/backup').json()
        second = tasks.create_full_backup('manual')
        assert first['file'] != second['file']
        assert first['format'] == 'sqlite'
        with closing(sqlite3.connect(root / first['file'])) as saved:
            assert saved.execute("SELECT name FROM products WHERE code='WAL1'").fetchone() == ('Committed',)
            assert saved.execute("SELECT COUNT(*) FROM auth_tokens").fetchone() == (0,)
            assert not saved.execute("SELECT 1 FROM settings WHERE key=?", (tasks.JOB_EPOCH_KEY,)).fetchone()
        assert writer.execute("SELECT COUNT(*) FROM auth_tokens").fetchone()[0] > 0
        assert writer.execute("SELECT value FROM settings WHERE key=?", (tasks.JOB_EPOCH_KEY,)).fetchone()[0]
        assert len(client.get('/api/backups').json()) == 2


def test_backup_failed_dump_never_published(backups, monkeypatch):
    _, _, tasks, root = backups
    monkeypatch.setenv('JXC_DB_DSN', 'dbname=test')

    def fail(dsn, target):
        Path(target).write_bytes(b'partial')
        raise RuntimeError('simulated failure')

    monkeypatch.setattr(tasks, '_pg_snapshot', fail)
    with pytest.raises(RuntimeError):
        tasks.create_full_backup()
    assert not list(root.iterdir())


def test_retention_only_generated_files_and_keep_last(backups, monkeypatch):
    _, _, tasks, root = backups
    monkeypatch.setattr(tasks, 'get_backup_config', lambda **kw: {'keep_days': 1, 'max_files': 1})
    names = ['jxc_full_20240101_120000_auto.db', 'jxc_full_20240102_120000_manual.db',
             'jxc_full_20240101_120000_auto.sql.gz', 'manual.db', 'snap_20240101_120000.json.gz', '.jxc-abc.part']
    now = time.time()
    for i, name in enumerate(names):
        path = root / name
        path.write_bytes(b'keep')
        os.utime(path, (now - 200000 + i, now - 200000 + i))
    assert tasks.cleanup_backups() == [names[0]]
    assert sorted(p.name for p in root.iterdir()) == sorted(names[1:])


def test_restore_rejects_mismatched_file_and_corrupt_gzip(backups, monkeypatch):
    client, _, tasks, root = backups
    monkeypatch.setenv('JXC_DB_DSN', 'dbname=test')
    name = 'jxc_full_20240101_120000_manual.sql.gz'
    (root / name).write_bytes(b'truncated')
    monkeypatch.setattr(tasks.subprocess, 'run', lambda *a, **kw: pytest.fail('must validate before executing'))
    for data in (b'other', b'truncated'):
        r = client.post('/api/backup/restore', data={'confirm': 'RESTORE'}, files={'file': (name, data)})
        assert r.status_code == 400, r.text


def test_postgres_restore_atomic_and_revokes_sessions(backups, monkeypatch):
    client, server, tasks, root = backups
    if not server.dbcompat._PG:
        pytest.skip('requires disposable PostgreSQL fixture')
    if not all(shutil.which(exe) for exe in ('pg_dump', 'psql')):
        pytest.skip('requires PostgreSQL client tools')
    # Exercise both old DSN credentials and the new PGPASSWORD environment path.
    args, env = tasks._pg_args(server.dbcompat.DSN)
    if 'PGPASSWORD' in env:
        assert 'password=' not in args[-1]
        monkeypatch.setenv('PGPASSWORD', env['PGPASSWORD'])
        monkeypatch.setenv('JXC_DB_DSN', args[-1].split('=', 1)[1])
    archive = client.post('/api/backup')
    assert archive.status_code == 200, archive.text
    name = archive.json()['file']
    blob = (root / name).read_bytes()

    def restore():
        return client.post('/api/backup/restore', data={'confirm': 'RESTORE'}, files={'file': (name, blob)})

    def export():
        job = client.post('/api/jobs/export', json=dict(kind='report2:shoufacun'))
        job.raise_for_status()
        return '/api/jobs/' + job.json()['job_id']

    with closing(server.db()) as db:
        db.execute("UPDATE stock SET qty=27 WHERE pid=1")
        db.execute("CREATE VIEW post_backup_reference AS SELECT code FROM products")
        db.commit()
    link = export()
    # The view added after the dump prevents one of its mid-script DROP TABLE steps.
    assert restore().status_code == 500
    assert client.get(link + '/download').status_code == 200
    with closing(server.db()) as db:
        assert db.execute("SELECT qty FROM stock WHERE pid=1").fetchone()[0] == 27
        assert db.execute("SELECT COUNT(*) FROM auth_tokens").fetchone()[0] > 0
        db.execute('DROP VIEW post_backup_reference')
        db.commit()
    # Restoring the same archive twice must also retire links created between the restores.
    for _ in range(2):
        assert restore().status_code == 200
        with closing(server.db()) as db:
            assert db.execute("SELECT qty FROM stock WHERE pid=1").fetchone()[0] == 10
            assert db.execute("SELECT COUNT(*) FROM auth_tokens").fetchone()[0] == 0
        assert client.get(link).status_code == 401
        login = client.post('/api/login', json=dict(username='admin', password=TEST_PASSWORD))
        client.headers.update({'Authorization': 'Bearer ' + login.json()['token']})
        assert [client.get(link + suffix).status_code for suffix in ('', '/download')] == [404, 404]
        link = export()
        assert client.get(link + '/download').status_code == 200
