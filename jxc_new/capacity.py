"""PSI 2.8.0-local. Hardware budgets used once at startup; no live worker churn."""
from dataclasses import dataclass
import os
from pathlib import Path
import sys


def _text(path):
    try:
        return Path(path).read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return ''


def _positive(value):
    try:
        number = int(value)
        return number if number > 0 else 0
    except (TypeError, ValueError):
        return 0


def _physical_bytes():
    try:
        if os.name == 'nt':
            import ctypes
            # MEMORYSTATUSEX stores its byte length and load before seven 64-bit fields.
            class Status(ctypes.Structure):
                _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32),
                            ('total', ctypes.c_uint64), ('remaining', ctypes.c_uint64 * 6)]
            status = Status()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.total
            return 0
        return _positive(os.sysconf('SC_PHYS_PAGES')) * _positive(os.sysconf('SC_PAGE_SIZE'))
    except (ValueError, AttributeError, OSError):
        return 0


def _cpu_count():
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        if os.name == 'nt':
            import ctypes as ct
            kernel = ct.windll.kernel32
            active, system = ct.c_size_t(), ct.c_size_t()
            if kernel.GetProcessAffinityMask(ct.c_void_p(-1), ct.byref(active), ct.byref(system)) and active.value:
                return active.value.bit_count()
        return getattr(os, 'process_cpu_count', os.cpu_count)() or 1


@dataclass(frozen=True)
class Hardware:
    cpus: int
    memory_mib: int

    @property
    def expanded(self):
        return self.cpus >= 4 and self.memory_mib >= 6144


def detect(root='/sys/fs/cgroup'):
    cpus, memory = max(1, _cpu_count()), _physical_bytes()
    if sys.platform.startswith('linux'):
        root = Path(root)
        quota = _text(root / 'cpu.max').split()
        if len(quota) != 2:
            quota = [_text(root / 'cpu/cpu.cfs_quota_us'), _text(root / 'cpu/cpu.cfs_period_us')]
        amount, period = map(_positive, quota)
        if amount and period:
            cpus = max(1, min(cpus, amount // period))
        limit = _positive(_text(root / 'memory.max')) or _positive(_text(root / 'memory/memory.limit_in_bytes'))
        if limit:
            memory = min(memory, limit)
    return Hardware(cpus, memory // (1024 * 1024))


@dataclass(frozen=True)
class Plan:
    profile: str
    ordinary: int
    bills: int
    logins: int
    large: int
    readers: int
    cache_mib: int


def plan(env, hw):
    mode = env.get('JXC_PERFORMANCE_PROFILE', 'auto').strip().lower() or 'auto'
    if mode == 'auto':
        if hw.cpus >= 8 and hw.memory_mib >= 8192:
            mode = 'performance'
        else:
            mode = 'balanced' if hw.expanded else 'compact'
    if mode == 'compact':
        return Plan(mode, 4, 8, 2, 1, 2, 4)
    if mode == 'balanced':
        return Plan(mode, 6, 12, 4, 2, 4, 8)
    if mode == 'performance':
        # Keep headroom for the event loop, login, backups and the single durable writer.
        return Plan(mode, min(12, max(8, hw.cpus)), 16, 4, 3 if hw.cpus >= 12 else 2, 6, 16)
    raise ValueError('JXC_PERFORMANCE_PROFILE 须为 auto、compact、balanced 或 performance')


def workers(env, hw):
    setting = env.get('WORKERS', 'auto').strip().lower()
    if not env.get('JXC_DB_DSN', '').strip():
        return 1
    if setting != 'auto':
        if not _positive(setting):
            raise ValueError('WORKERS 必须为 auto 或正整数')
        return int(setting)
    # Only processes with a shared database, rate limiter and invalidation channel may scale out.
    shared = bool(env.get('REDIS_URL', '').strip()) and env.get('JXC_DB_LOCK', '1') == '0'
    profile = plan(env, hw).profile
    if not shared or profile == 'compact':
        return 1
    cap = 2 if profile == 'balanced' else 8
    budget = _positive(env.get('JXC_WEB_CONNECTIONS')) or 64
    explicit_max = _positive(env.get('JXC_PG_POOL_MAX'))
    explicit_min = _positive(env.get('JXC_PG_POOL_MIN'))
    per_worker = max(8, explicit_max, explicit_min)
    return max(1, min(cap, hw.cpus // 2, hw.memory_mib // 2048, budget // per_worker))


def pool_limits(env):
    upper = env.get('JXC_PG_POOL_MAX', 'auto').strip().lower()
    count = _positive(env.get('WORKERS')) or 1
    if upper == 'auto':
        budget = _positive(env.get('JXC_WEB_CONNECTIONS')) or 64
        maximum = min(20, budget // count) if env.get('JXC_PROCESS_ROLE') == 'app' else 20
    else:
        maximum = int(upper)
    if maximum < 2:
        raise ValueError('JXC_PG_POOL_MAX 至少为 2')
    # Worker、调度器和管理工具继续仅预开 2 条。
    default = 6 if env.get('JXC_PROCESS_ROLE') == 'app' else 2
    raw = env.get('JXC_PG_POOL_MIN', 'auto').strip().lower()
    minimum = min(default, maximum) if raw == 'auto' else int(raw)
    if not 1 <= minimum <= maximum:
        raise ValueError('JXC_PG_POOL_MIN 必须为 auto 或介于 1 与连接上限之间')
    return minimum, maximum


if __name__ == '__main__':
    print(workers(os.environ, detect()))
