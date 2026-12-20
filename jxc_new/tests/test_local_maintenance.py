"""Regression checks for the standalone launcher. No use of the real installation."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from unittest.mock import Mock

import pytest


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    monkeypatch.setenv("JXC_DB_DSN", "")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("JXC_LOCAL_MAINTENANCE", "1")
    monkeypatch.setenv("CLEAN_INTERVAL_SEC", "3600")
    import local_maintenance
    import dbcompat
    monkeypatch.setattr(dbcompat, "_PG", False)
    monkeypatch.setattr(dbcompat, "SQLITE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setattr(local_maintenance.tasks, "BACKUP_DIR", str(tmp_path / "backups"))
    with closing(sqlite3.connect(dbcompat.SQLITE_PATH)) as conn:
        conn.executescript("""
            CREATE TABLE auth_tokens (expires_at TEXT);
            INSERT INTO auth_tokens VALUES ('2000-01-01'), ('2999-01-01');
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO settings VALUES ('backup_hour','9');
        """)
    yield local_maintenance
    getattr(dbcompat, "close_sqlite_pool", lambda: None)()


def test_maintenance_window_cleanup_and_restart(local):
    import dbcompat
    today = datetime.now().replace(hour=8)
    runner = local.Maintenance(3600)
    runner.next_clean = 0
    runner.tick(today)
    assert not local._has_snapshot(today.date())
    with closing(sqlite3.connect(dbcompat.SQLITE_PATH)) as conn:
        assert conn.execute("SELECT expires_at FROM auth_tokens").fetchall() == [("2999-01-01",)]
    # PC was off at the configured hour. Catch up on the first tick of the afternoon.
    runner.tick(today.replace(hour=13))
    local.Maintenance(3600).tick(today.replace(hour=15))
    paths = list(Path(local.tasks.BACKUP_DIR).glob("*.db"))
    assert len(paths) == 1
    with closing(sqlite3.connect(paths[0])) as conn:
        assert not conn.execute("SELECT * FROM auth_tokens").fetchall()
        assert conn.execute("PRAGMA quick_check").fetchone() == ("ok",)


def test_maintenance_retries_failed_backup(local, monkeypatch):
    current = datetime.now().replace(hour=10)
    real = local.tasks.create_full_backup
    attempts = []
    def fail_once(prefix):
        attempts.append(prefix)
        if len(attempts) == 1:
            raise OSError("temporary disk failure")
        return real(prefix)
    monkeypatch.setattr(local.tasks, "create_full_backup", fail_once)
    runner = local.Maintenance(3600)
    runner.tick(current)
    assert runner.backed_up is None
    runner.tick(current)
    runner.tick(current)
    assert attempts == ["auto", "auto"]


def test_maintenance_stops_and_external_db_is_skipped(local, monkeypatch):
    import threading
    with local.running():
        thread = next(t for t in threading.enumerate() if t.name == "jxc-local-maintenance")
    assert not thread.is_alive()
    monkeypatch.setattr(local, "Thread", Mock(side_effect=AssertionError("unexpected thread")))
    monkeypatch.setenv("JXC_LOCAL_MAINTENANCE", "0")
    with local.running():
        pass
    monkeypatch.setenv("JXC_LOCAL_MAINTENANCE", "1")
    monkeypatch.setenv("JXC_DB_DSN", "dbname=external")
    with local.running():
        pass


def test_local_dependencies(local, monkeypatch):
    import start_local
    lean = start_local.requirements()
    assert not any(name.startswith(("redis", "psycopg2", "rq", "apscheduler", "uvicorn[")) for name in lean)
    assert not start_local.dependencies_ready(["fastapi>=5000"])
    monkeypatch.setenv("REDIS_URL", "redis://localhost")
    assert any(name.startswith("redis") for name in start_local.requirements())


def test_maintenance_busy_deferral_is_bounded(local, monkeypatch):
    now = datetime.now().replace(hour=12)
    clock = [500]
    monkeypatch.setattr(local, "time", Mock(monotonic=lambda: clock[0]))
    runner = local.Maintenance(3600, idle_seconds=30)
    for offset in (0, 60, 120, 179, 180):
        clock[0] = 500 + offset
        local.touch()
        runner.tick(now)
        assert local._has_snapshot(now.date()) == (offset == 180)


def test_lan_must_be_explicit(local, monkeypatch, tmp_path):
    import start_local
    for ip in ("10.2.1.4", "172.31.3.1", "192.168.15.23"):
        monkeypatch.setenv("JXC_LAN_IP", ip)
        assert start_local.listen_address() == "127.0.0.1"
        assert start_local.listen_address(True) == ip
    for ip in ("0.0.0.0", "::", "172.32.0.1", "8.8.8.8", "bad"):
        monkeypatch.setenv("JXC_LAN_IP", ip)
        with pytest.raises(SystemExit):
            start_local.listen_address(True)
    monkeypatch.delenv("JXC_TLS_KEY", raising=False)
    monkeypatch.delenv("JXC_TLS_CERT", raising=False)
    assert not start_local.tls_options()
    cert = tmp_path / "cert"
    key = tmp_path / "private"
    cert.touch()
    key.touch()
    monkeypatch.setenv("JXC_TLS_CERT", str(cert))
    with pytest.raises(SystemExit):
        start_local.tls_options()
    monkeypatch.setenv("JXC_TLS_KEY", str(key))
    assert start_local.tls_options() == {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
