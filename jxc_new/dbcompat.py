# -*- coding: utf-8 -*-
# Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
"""
dbcompat.py — SQLite / PostgreSQL 双引擎兼容层
用法: server.py 中 db() 改为 dbcompat.get_db()
行为: 设置环境变量 JXC_DB_DSN 则用 PostgreSQL, 否则用 SQLite(原有行为不变)
"""
import os, re, sqlite3, threading
from functools import lru_cache

SQLITE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'jxc_new.db')
DSN = os.environ.get('JXC_DB_DSN', '').strip()

_PG = False
_POOL = None
if DSN:
    try:
        import psycopg2
        import psycopg2.extras
        from psycopg2 import pool as _pgpool
        _PG = True
        try:
            _POOL = _pgpool.ThreadedConnectionPool(2, int(os.environ.get('JXC_PG_POOL_MAX', '20')), DSN)
            print('[dbcompat] PostgreSQL 连接池 2..%s' % os.environ.get('JXC_PG_POOL_MAX', '20'))
        except Exception as _pe:
            print('[dbcompat] 连接池初始化失败, 用直连:', type(_pe).__name__)
            _POOL = None
    except ImportError as e:
        raise RuntimeError('配置了 PostgreSQL，但缺少 psycopg2，请安装项目依赖') from e

SLOW_MS = int(os.environ.get('JXC_SLOW_MS', '1000'))


class CompatRow(dict):
    """同时支持 row[0] / row['col'] / row[1] 的行对象"""
    __slots__ = ('_vals',)
    def __init__(self, keys, vals):
        super().__init__(zip(keys, vals))
        self._vals = vals
    def __getitem__(self, k):
        if isinstance(k, int):
            return self._vals[k]
        return dict.__getitem__(self, k)
    def keys(self):
        return dict.keys(self)


# ---------------- SQL 翻译 (SQLite → PostgreSQL) ----------------
_STRFTIME_MAP = [('%Y', 'YYYY'), ('%m', 'MM'), ('%d', 'DD'), ('%H', 'HH24'), ('%M', 'MI'), ('%S', 'SS'), ('%j', 'DDD')]

def _tr_strftime(sql):
    def repl(m):
        fmt = m.group(1); expr = m.group(2)
        for a, b in _STRFTIME_MAP:
            fmt = fmt.replace(a, b)
        return "to_char(%s, '%s')" % (expr, fmt)
    return re.sub(r"strftime\(\s*'([^']*)'\s*,\s*([^)]+)\)", repl, sql, flags=re.I)

def _tr_pragma(sql):
    m = re.search(r'PRAGMA\s+table_info\(\s*([\w\.]+)\s*\)', sql, re.I)
    if m:
        t = m.group(1).strip().strip('"\'')
        return ("SELECT ordinal_position AS cid, column_name AS name, data_type AS type "
                "FROM information_schema.columns WHERE table_name = '%s' ORDER BY ordinal_position" % t)
    m2 = re.search(r'PRAGMA\s+foreign_keys\s*=\s*\w+', sql, re.I)
    if m2:
        return 'SELECT 1'
    return sql

def _tr_ddl(sql):
    s = sql
    s = re.sub(r'INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY', s, flags=re.I)
    s = re.sub(r'\bAUTOINCREMENT\b', '', s, flags=re.I)
    s = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', s, flags=re.I)
    s = re.sub(r'DOUBLE\s+PRECISION\s+PRECISION', 'DOUBLE PRECISION', s, flags=re.I)
    # SQLite 无布尔/日期类型, 保持 TEXT/INTEGER 即可
    return s

# 缓存参数化 SQL 模板的转换结果，不缓存参数或业务查询结果。
@lru_cache(maxsize=1024)
def translate(sql):
    s = sql
    s = _tr_pragma(s)
    if re.match(r'\s*(?:CREATE|ALTER)\s+TABLE', s, re.I):
        s = _tr_ddl(s)
    s = _tr_strftime(s)
    s = re.sub(r"datetime\(\s*'now'\s*(?:,[^)]*)?\)", "to_char(now(), 'YYYY-MM-DD HH24:MI:SS')", s, flags=re.I)
    s = re.sub(r"date\(\s*'now'\s*(?:,[^)]*)?\)", "to_char(now(), 'YYYY-MM-DD')", s, flags=re.I)
    s = re.sub(r"time\(\s*'now'\s*(?:,[^)]*)?\)", "to_char(now(), 'HH24:MI:SS')", s, flags=re.I)
    s = re.sub(r"julianday\([^)]*\)", "0", s, flags=re.I)
    s = re.sub(r'\browid\b', 'id', s, flags=re.I)
    s = re.sub(r'last_insert_rowid\(\)', 'lastval()', s, flags=re.I)
    # 双引号字符串字面量 → 单引号; 但 AS "别名" 保持双引号(标识符)
    s = re.sub(r'AS\s+"([^"]*)"', lambda m: 'AS \x00' + m.group(1) + '\x00', s, flags=re.I)
    s = re.sub(r'"([^"]*)"', r"'\1'", s)
    s = s.replace('\x00', '"')
    # 占位符: 先转义 %, 再把 ? → %s
    s = s.replace('%', '%%').replace('?', '%s')
    return s


# ---------------- 连接包装 ----------------
class _Cur:
    def __init__(self, cur):
        self._cur = cur
    def execute(self, sql, params=()):
        tsql = translate(sql)
        import time as _tm
        _t0 = _tm.time()
        try:
            self._cur.execute(tsql, params or ())
            _cost = (_tm.time() - _t0) * 1000
            if _cost > SLOW_MS:
                import sys as _s2
                _s2.stderr.write('[SLOW-SQL] %.0fms %s\n' % (_cost, tsql[:300]))
        except Exception as e:
            import sys as _s
            _s.stderr.write('[SQL-ERR] %s %s\n' % (type(e).__name__, getattr(e, 'pgcode', '')))
            try:
                self._cur.connection.rollback()
            except Exception:
                pass
            raise
        return self
    def fetchone(self):
        r = self._cur.fetchone()
        if r is None: return None
        if isinstance(r, tuple):
            cols = [d[0] for d in self._cur.description]
            return CompatRow(cols, list(r))
        return r
    def fetchall(self):
        rows = self._cur.fetchall()
        if rows and isinstance(rows[0], tuple):
            cols = [d[0] for d in self._cur.description]
            return [CompatRow(cols, list(x)) for x in rows]
        return rows
    def __iter__(self):
        cols = [d[0] for d in self._cur.description] if self._cur.description else []
        for r in self._cur:
            yield CompatRow(cols, list(r)) if isinstance(r, tuple) else r
    @property
    def rowcount(self):
        return self._cur.rowcount

class Conn:
    """统一连接: execute/cursor/commit/rollback/close(归还池)"""
    def __init__(self, raw, is_pg, pooled=False):
        self._raw = raw; self._is_pg = is_pg; self._pooled = pooled; self._closed = False
    def execute(self, sql, params=()):
        cur = self._raw.cursor()
        return _Cur(cur).execute(sql, params) if self._is_pg else _SqliteCur(cur).execute(sql, params)
    def cursor(self):
        return _Cur(self._raw.cursor()) if self._is_pg else _SqliteCur(self._raw.cursor())
    def executescript(self, script):
        if not self._is_pg:
            self._raw.executescript(script); return
        for stmt in _split_sql(script):
            stmt = stmt.strip()
            if not stmt:
                continue
            cur = self._raw.cursor()
            try:
                cur.execute(translate(stmt))
            finally:
                cur.close()
        self._raw.commit()
    def executemany(self, sql, seq):
        cur = self._raw.cursor()
        if self._is_pg:
            from psycopg2.extras import execute_batch
            execute_batch(cur, translate(sql), seq)
        else:
            cur.executemany(sql, seq)
        return _Cur(cur) if self._is_pg else _SqliteCur(cur)
    def commit(self): self._raw.commit()
    def rollback(self): self._raw.rollback()
    def close(self):
        if self._closed: return
        self._closed = True
        try:
            if self._pooled and _POOL is not None:
                try:
                    self._raw.rollback()
                except Exception:
                    pass
                _POOL.putconn(self._raw)
                return
        except Exception:
            pass
        try: self._raw.close()
        except Exception: pass

class _SqliteCur:
    def __init__(self, cur): self._cur = cur
    def execute(self, sql, params=()): self._cur.execute(sql, params or ()); return self
    def fetchone(self): return self._cur.fetchone()
    def fetchall(self): return self._cur.fetchall()
    def __iter__(self): return iter(self._cur)
    @property
    def rowcount(self): return self._cur.rowcount


def get_db():
    if _PG:
        if _POOL is not None:
            raw = _POOL.getconn()
            raw.autocommit = False
            return Conn(raw, True, pooled=True)
        raw = psycopg2.connect(DSN)
        raw.autocommit = False
        return Conn(raw, True)
    conn = sqlite3.connect(SQLITE_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    # 并发健壮性: WAL + busy_timeout
    try:
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA foreign_keys=ON')
    except Exception:
        pass
    return Conn(conn, False)

def engine_info():
    # 连接信息可能含口令、主机地址和文件路径，不向客户端返回。
    return {'engine': 'postgresql' if _PG else 'sqlite'}


def _split_sql(script):
    out, buf, inq = [], '', None
    i = 0
    while i < len(script):
        ch = script[i]
        if inq:
            buf += ch
            if ch == inq:
                inq = None
        elif ch in ('\'', '"'):
            inq = ch; buf += ch
        elif ch == ';':
            if buf.strip(): out.append(buf)
            buf = ''
        else:
            buf += ch
        i += 1
    if buf.strip(): out.append(buf)
    return out
