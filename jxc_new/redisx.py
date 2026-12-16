# -*- coding: utf-8 -*-
"""redisx.py — Redis 可选适配层(无 Redis 时自动降级, 不影响业务)
功能: 结果缓存 / 限流 / 分布式锁
"""
import os, json, time
from contextlib import contextmanager

_r = None
_url = os.environ.get('REDIS_URL', '').strip()
if _url:
    try:
        import redis
        _r = redis.Redis.from_url(_url, socket_timeout=1.5, socket_connect_timeout=1.5, decode_responses=True)
        _r.ping()
        print('[redis] connected:', _url.split('@')[-1])
    except Exception as e:
        print('[redis] disabled (fallback):', str(e)[:120])
        _r = None

CACHE_PREFIX = 'jxc:cache:'


def available():
    return _r is not None


def info():
    if not _r:
        return {'enabled': False}
    try:
        return {'enabled': True, 'dbsize': _r.dbsize(), 'used_memory': _r.info('memory').get('used_memory_human')}
    except Exception:
        return {'enabled': True}


def cache_get(key):
    if not _r:
        return None
    try:
        v = _r.get(CACHE_PREFIX + key)
        return json.loads(v) if v else None
    except Exception:
        return None


def cache_set(key, value, ttl=60):
    if not _r:
        return
    try:
        _r.setex(CACHE_PREFIX + key, ttl, json.dumps(value, ensure_ascii=False, default=str))
    except Exception:
        pass


def cache_clear():
    if not _r:
        return
    try:
        for k in _r.scan_iter(match=CACHE_PREFIX + '*', count=300):
            _r.delete(k)
    except Exception:
        pass


def rate_hit(key, limit, window_sec):
    """True=放行; False=超限"""
    if not _r:
        return True
    try:
        p = _r.pipeline()
        p.incr(key)
        p.expire(key, window_sec, nx=True)
        n, _ = p.execute()
        return int(n) <= limit
    except Exception:
        return True


def rate_reset(key):
    if not _r:
        return
    try:
        _r.delete(key)
    except Exception:
        pass


@contextmanager
def lock(name, ttl_ms=4000, wait_sec=2.0):
    """分布式锁; 无 Redis 时直接放行(依赖DB/进程锁)"""
    if not _r:
        yield True
        return
    token = str(time.time_ns())
    got = False
    deadline = time.time() + wait_sec
    while time.time() < deadline:
        try:
            if _r.set('jxc:lock:' + name, token, nx=True, px=ttl_ms):
                got = True
                break
        except Exception:
            got = True  # Redis 故障时不让业务阻塞
            break
        time.sleep(0.02)
    try:
        yield got
    finally:
        if got:
            try:
                if _r.get('jxc:lock:' + name) == token:
                    _r.delete('jxc:lock:' + name)
            except Exception:
                pass
