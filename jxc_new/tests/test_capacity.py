"""PSI 2.7.3-local. Resource discovery, request accounting and freshness."""
from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import Mock

import pytest


@pytest.fixture
def cap(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capacity
    return capacity


def test_worker_sizing_and_explicit_values(cap):
    shared = {'JXC_DB_DSN': 'dbname=example', 'REDIS_URL': 'redis://local', 'JXC_DB_LOCK': '0', 'WORKERS': 'auto'}
    hw = cap.Hardware(4, 8192)
    assert cap.workers(shared, cap.Hardware(4, 4096)) == 1
    assert cap.workers(shared, cap.Hardware(2, 8192)) == 1
    assert cap.workers(shared, cap.Hardware(32, 0)) == 1
    assert cap.workers(shared, hw) == 2
    for key, disabled in [('REDIS_URL', ''), ('JXC_DB_DSN', ''), ('JXC_DB_LOCK', '1'), ('WORKERS', '1')]:
        assert cap.workers({**shared, key: disabled}, hw) == 1
    assert cap.workers({**shared, 'WORKERS': '3'}, hw) == 3
    with pytest.raises(ValueError):
        cap.workers({**shared, 'WORKERS': '0'}, hw)


def test_limits_and_quota(cap, tmp_path, monkeypatch):
    monkeypatch.setattr(cap.sys, 'platform', 'linux')
    monkeypatch.setattr(cap, '_cpu_count', lambda: 12)
    monkeypatch.setattr(cap, '_physical_bytes', lambda: 16 * 1024**3)
    assert cap.detect(tmp_path) == cap.Hardware(12, 16384)
    (tmp_path / 'cpu.max').write_text('250000 100000')
    (tmp_path / 'memory.max').write_text(str(4 * 1024**3))
    assert cap.detect(tmp_path) == cap.Hardware(2, 4096)
    (tmp_path / 'cpu.max').write_text('max 100000')
    (tmp_path / 'memory.max').write_text('max')
    assert cap.detect(tmp_path) == cap.Hardware(12, 16384)
    (tmp_path / 'cpu.max').unlink()
    (tmp_path / 'cpu').mkdir()
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'cpu/cpu.cfs_quota_us').write_text('50000')
    (tmp_path / 'cpu/cpu.cfs_period_us').write_text('100000')
    (tmp_path / 'memory/memory.limit_in_bytes').write_text(str(8 * 1024**3))
    assert cap.detect(tmp_path) == cap.Hardware(1, 8192)


def test_pool_and_login_limits(cap, monkeypatch):
    import admission
    assert cap.pool_limits({}) == (2, 20)
    assert cap.pool_limits({'JXC_PROCESS_ROLE': 'app'}) == (6, 20)
    assert cap.pool_limits({'JXC_PROCESS_ROLE': 'app', 'JXC_PG_POOL_MAX': '5'}) == (5, 5)
    with pytest.raises(ValueError):
        cap.pool_limits({'JXC_PG_POOL_MIN': '8', 'JXC_PG_POOL_MAX': '7'})
    for name in ('JXC_LOGIN_PARALLEL', 'JXC_ACTIVE_REQUESTS', 'JXC_PG_POOL_MAX', 'JXC_PG_POOL_MIN'):
        monkeypatch.delenv(name, raising=False)
    for cores, ram, limit in [(4, 4096, 2), (2, 8192, 2), (4, 8192, 4)]:
        monkeypatch.setattr(admission, 'detect', lambda: cap.Hardware(cores, ram))
        gate = admission.Admission(None)
        assert gate.login_limit == limit and gate.write_limit == 1
    monkeypatch.setenv('JXC_PG_POOL_MAX', '8')
    assert admission.Admission(None, postgres=True).limit == 3


def test_stats_and_atomic_login_audit(app):
    client, server = app
    with closing(server.db()) as c:
        assert c.execute("SELECT count(*) FROM system_log WHERE action='登录' AND username='admin'").fetchone()[0] == 1
    report = client.get('/api/health').json()['admission']
    assert report['active'] == report['waiting'] == 0
    assert report['started_total'] >= 1
    assert report['write_limit'] == (3 if server.dbcompat._PG else 1)
    assert 'jxc_admission_wait_seconds_total' in client.get('/api/metrics').text
    assert client.get('/api/products', headers={'Authorization': ''}).status_code == 401
    first = client.get('/static/amounts.js')
    second = client.get('/static/amounts.js', headers={'If-None-Match': first.headers['etag']})
    assert first.status_code == 200 and second.status_code == 304
    assert first.headers['x-request-id'] != second.headers['x-request-id']
    assert 'no-cache' in second.headers['cache-control']


def test_dashboard_revision_and_external_commit(app, monkeypatch):
    client, server = app
    if server.dbcompat._PG:
        pytest.skip('SQLite local data_version')
    monkeypatch.setenv('JXC_SQLITE_REUSE', '1')
    monkeypatch.delenv('JXC_DASHBOARD_REUSE', raising=False)
    snapshot = Mock(wraps=server._dashboard_snapshot)
    monkeypatch.setattr(server, '_dashboard_snapshot', snapshot)
    url = '/api/dashboard2'
    assert client.get(url).json()['goal_sale'] == 0
    assert client.get(url).json()['goal_sale'] == 0
    assert snapshot.call_count == 1
    assert client.get(url, headers={'Authorization': ''}).status_code == 401
    with closing(sqlite3.connect(server.dbcompat.SQLITE_PATH)) as conn:
        conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('dash_goal_sale','456.78')")
        conn.commit()
        assert client.get(url).json()['goal_sale'] == 456.78
        conn.execute("UPDATE settings SET value='2' WHERE key='dash_goal_sale'")
        conn.rollback()
        assert client.get(url).json()['goal_sale'] == 456.78
    assert snapshot.call_count == 2
    server.dbcompat.close_sqlite_pool()
    assert client.get(url).json()['goal_sale'] == 456.78
    assert snapshot.call_count == 3
    monkeypatch.setenv('JXC_DASHBOARD_REUSE', '0')
    assert client.get(url).json()['goal_sale'] == 456.78
    assert snapshot.call_count == 4
