"""PSI 2.8.0-local. Only load the packaged, hash-matched library for this host."""
import ctypes
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
from threading import Lock

VERSION = '2.8.0'
_ROOT = Path(__file__).resolve().parent / 'native'
_MODE = os.getenv('JXC_NATIVE', 'auto').strip().lower()
_guard = Lock()
_state = {'version': VERSION, 'language': 'Go', 'parallelism': 0, 'library': False, 'sqlite': False, 'reason': 'uninitialized'}


def _failure(reason, error=None):
    _state.update(sqlite=False, reason=reason)
    if _MODE == 'required':
        raise RuntimeError(f'PSI 本机加速模块不可用 ({reason})') from error


@lru_cache(maxsize=1)
def library():
    if _MODE in ('0', 'off', 'false'):
        return _failure('disabled')
    if platform.machine().lower() not in ('x86_64', 'amd64') or ctypes.sizeof(ctypes.c_void_p) != 8:
        return _failure('unsupported')
    name = {'win32': 'psi_core_windows_x86_64.dll', 'linux': 'psi_core_linux_x86_64.so'}.get(sys.platform)
    if not name:
        return _failure('unsupported')
    if sys.platform == 'win32':
        if sys.getwindowsversion().major < 10:
            return _failure('unsupported')
        try:
            ctypes.WinDLL('bcryptprimitives.dll', winmode=0x800).ProcessPrng
        except (OSError, AttributeError):
            return _failure('unsupported')
    path = _ROOT / name
    try:
        if _ROOT.is_symlink() or path.is_symlink():
            return _failure('unexpected-path')
        manifest = json.loads((_ROOT / 'manifest.json').read_bytes())
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest[name]:
            return _failure('hash-mismatch')
        lib = ctypes.CDLL(str(path))
        for symbol in ('sqlite3_extension_init', 'psi_sheet_rows', 'psi_sheet_free', 'psi_go_parallelism', 'psi_bill_totals'):
            lib[symbol]
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as e:
        return _failure('library-unavailable', e)
    _state.update(library=True, reason='ready', parallelism=lib.psi_go_parallelism())
    return lib


def install(conn):
    lib = library()
    if lib is None:
        return False
    try:
        conn.enable_load_extension(True)
        try:
            conn.load_extension(lib._name)
        finally:
            # Never hand out a connection which permits loading arbitrary SQL extensions.
            try:
                conn.enable_load_extension(False)
            except Exception:
                conn.close()
                raise RuntimeError('无法关闭 SQLite 扩展加载')
        row = conn.execute('SELECT psi_native_version(), jxc_mul(0.1, 0.2), jxc_sum(0.0000000001)').fetchone()
        if tuple(row) != (VERSION, 0.02, 1e-10):
            return _failure('version-or-self-test')
    except (sqlite3.Error, AttributeError, OSError) as e:
        return _failure('sqlite-unavailable', e)
    with _guard:
        _state.update(sqlite=True, reason='ready')
    return True


def status():
    library()
    with _guard:
        return dict(_state)
