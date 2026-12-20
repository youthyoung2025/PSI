"""Workload sizing never changes OS affinity. SQLite uses one transactional writer."""
from pathlib import Path

import pytest


@pytest.mark.parametrize('cpus,mem,profile,ordinary,bills,large,logins', [
    (2, 32768, 'compact', 4, 8, 1, 2), (4, 4096, 'compact', 4, 8, 1, 2),
    (4, 8192, 'balanced', 6, 12, 2, 4), (8, 8192, 'performance', 8, 16, 2, 4),
    (32, 32768, 'performance', 12, 16, 3, 4), (16, 0, 'compact', 4, 8, 1, 2),
])
def test_local_profiles(monkeypatch, cpus, mem, profile, ordinary, bills, large, logins):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capacity
    import posting
    import admission
    for name in ('JXC_ACTIVE_REQUESTS', 'JXC_LOGIN_PARALLEL', 'JXC_GROUP_COMMIT'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('JXC_LOCAL_MODE', '1')
    monkeypatch.setenv('JXC_PERFORMANCE_PROFILE', 'auto')
    for module in (posting, admission):
        monkeypatch.setattr(module, 'detect', lambda: capacity.Hardware(cpus, mem))
    assert posting.local_writer(True) is None
    writer = posting.local_writer(False)
    gate = admission.Admission(None, bill_slots=writer.size)
    assert writer.size == bills
    assert gate.capacity() == dict(cpus=cpus, memory_mib=mem, profile=profile, ordinary_limit=ordinary,
                                   large_limit=large, bill_limit=bills, login_limit=logins, workers=1)
    assert gate.limit == bills + ordinary
    assert gate.write_limit == 1
    assert gate._lane('/api/purchase', 'POST') is gate.bills
    assert gate._lane('/api/sale/1', 'PUT') is gate.write
    assert gate._lane('/api/backup', 'POST') is gate.maintenance
    monkeypatch.setenv('JXC_ACTIVE_REQUESTS', '3')
    assert admission.Admission(None, bill_slots=writer.size).limit == 3
    monkeypatch.setenv('JXC_GROUP_COMMIT', '0')
    assert not posting.local_writer(False)


def test_worker_budget(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import capacity
    env = dict(JXC_DB_DSN='test', JXC_DB_LOCK='0', REDIS_URL='shared', JXC_PROCESS_ROLE='app')
    for n in (4, 8, 16, 24, 64):
        hw = capacity.Hardware(n, 32768)
        count = capacity.workers(env, hw)
        assert count == min(8, n // 2)
        minimum, maximum = capacity.pool_limits(dict(env, WORKERS=str(count)))
        assert 1 <= minimum <= maximum and maximum * count <= 64
        assert capacity.workers(dict(env, REDIS_URL=''), hw) == 1
        assert capacity.workers(dict(env, JXC_DB_DSN=''), hw) == 1
    assert capacity.workers(dict(env, JXC_PG_POOL_MAX='20'), hw) == 3
    assert capacity.workers(dict(env, JXC_PERFORMANCE_PROFILE='compact'), hw) == 1
    with pytest.raises(ValueError):
        capacity.plan(dict(JXC_PERFORMANCE_PROFILE='typo'), hw)
