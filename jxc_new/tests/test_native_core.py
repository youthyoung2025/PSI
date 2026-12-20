"""SQLite native loading and decimal compatibility, independent of the active business database."""
from contextlib import closing
import importlib.util
from pathlib import Path
import json
import sqlite3
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]


def isolated(name):
    spec = importlib.util.spec_from_file_location('test_copy_' + name, ROOT / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def engine(monkeypatch, request):
    # Import private copies so the library cache, status, environment and PG pool are untouched.
    with monkeypatch.context() as m:
        m.setenv('JXC_NATIVE', getattr(request, 'param', 'auto'))
        core = isolated('native_core')
        m.setitem(sys.modules, 'native_core', core)
        m.setitem(sys.modules, 'amounts', isolated('amounts'))
        sql = isolated('decimal_sql')
    return core, sql


def check_boundaries(conn):
    assert conn.execute('SELECT jxc_add(0.1,0.2),jxc_sub(9007199254740993,9007199254740992),'
                        'jxc_mul(0.3,0.3333333339),jxc_div(-2,3)').fetchone() == (0.3, 1, 0.1000000001, -0.6666666666)
    assert conn.execute('SELECT jxc_add(NULL,1),jxc_sum(NULL)').fetchone() == (None, None)
    # Legacy fractions are accumulated before truncating. The subtotal cannot pass through a double.
    assert conn.execute('WITH t(x) AS (VALUES (9007199254740993),(6e-11),(NULL),(4e-11),(-9007199254740992)) '
                        'SELECT jxc_sum(x) FROM t').fetchone() == (1.0000000001,)
    assert conn.execute('SELECT jxc_add(0.00000000006,0.00000000004),jxc_div(1e30,1e30)').fetchone() == (1e-10, 1)
    with pytest.raises(sqlite3.OperationalError, match='user-defined'):
        conn.execute('SELECT jxc_div(1,0)').fetchone()
    with pytest.raises(sqlite3.OperationalError, match='user-defined'):
        conn.execute('SELECT jxc_sum(9007199254740993)').fetchone()


def check_loading_locked(conn):
    with pytest.raises(sqlite3.OperationalError, match='not authorized|no such function'):
        conn.execute("SELECT load_extension('psi_unavailable_test_extension')").fetchone()


def test_native_install_and_extension_lock(engine):
    core, sql = engine
    if core.library() is None and core.status()['reason'] in ('unsupported', 'library-unavailable'):
        pytest.skip('No compatible native library on this host')
    with closing(sqlite3.connect(':memory:')) as conn:
        if not hasattr(conn, 'enable_load_extension') or sqlite3.sqlite_version_info < (3, 24):
            pytest.skip('SQLite extension loading unavailable')
        try:
            conn.enable_load_extension(True)
            conn.enable_load_extension(False)
        except (sqlite3.Error, OSError):
            pytest.skip('Extension loading disabled in this SQLite build')
        sql.register(conn)
        assert core.status()['sqlite'], core.status()
        assert conn.execute('SELECT psi_native_version()').fetchone() == ('2.8.0',)
        check_loading_locked(conn)
        check_boundaries(conn)


@pytest.mark.parametrize('engine,reason', [('off', 'disabled'), ('auto', 'hash-mismatch')], indirect=['engine'])
def test_native_python_fallback(engine, tmp_path, reason):
    core, sql = engine
    if reason == 'hash-mismatch':
        core._ROOT = tmp_path
        names = ('psi_core_linux_x86_64.so', 'psi_core_windows_x86_64.dll')
        for name in names:
            (tmp_path / name).write_bytes(b'fixture')
        (tmp_path / 'manifest.json').write_text(json.dumps(dict.fromkeys(names, '0' * 64)), encoding='utf-8')
    with closing(sqlite3.connect(':memory:')) as conn:
        sql.register(conn)
        state = core.status()
        if state['reason'] == 'unsupported':
            pytest.skip('Hash check requires a supported platform')
        assert state['reason'] == reason and not state['library'] and not state['sqlite']
        with pytest.raises(sqlite3.OperationalError, match='no such function'):
            conn.execute('SELECT psi_native_version()')
        check_loading_locked(conn)
        check_boundaries(conn)


def test_sqlite_load_error_relocks_connection_and_keeps_python(engine):
    core, sql = engine

    class Unavailable(sqlite3.Connection):
        def load_extension(self, *args, **kwargs):
            raise sqlite3.OperationalError('simulated load failure')

    core.library = lambda: SimpleNamespace(_name='unused')
    with closing(sqlite3.connect(':memory:', factory=Unavailable)) as conn:
        sql.register(conn)
        assert core.status()['reason'] == 'sqlite-unavailable'
        check_loading_locked(conn)
        check_boundaries(conn)
