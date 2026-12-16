# -*- coding: utf-8 -*-
"""易特进销存克隆 — 服务端 (FastAPI + SQLite + Excel导出)
局域网多用户: uvicorn 监听 0.0.0.0:8899, 任何电脑浏览器访问 http://服务器IP:8899
"""
import sqlite3, os, time, threading, json, string, random
import hashlib
import secrets
import math
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, date, timedelta
from decimal import Decimal
from io import BytesIO
from urllib.parse import quote
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends, Response, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import openpyxl
import dbcompat
import redisx as RX
import migrations
import trade_ledger
import mobile_access
import production_access as access
import production_plan as plans
import credential_store as credentials
import transfer_cost
import inventory_reports
import profit_reports

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, 'jxc_new.db')
STATIC = os.path.join(BASE, 'static')
os.makedirs(STATIC, exist_ok=True)

class _NullLock:
    def __enter__(self): return self
    def __exit__(self, *a): return False

DB_LOCK = threading.RLock() if os.environ.get('JXC_DB_LOCK', '1') != '0' else _NullLock()

def db():
    return dbcompat.get_db()

# ==================== 持久化令牌(支持多worker/重启保持) ====================
TOKEN_TTL_HOURS = 24 * 7

def _ensure_auth_tokens():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY, username TEXT, realname TEXT, is_admin INTEGER DEFAULT 0, perms TEXT, created_at TEXT, expires_at TEXT)')
        try:
            cc.execute('DELETE FROM auth_tokens WHERE expires_at < ?', (datetime.now().strftime('%Y-%m-%d %H:%M:%S'),))
        except Exception:
            pass
        cc.commit(); cc.close()

def _token_put(token, username, realname, is_admin, perms, *, verified=None, replacement=None):
    now = datetime.now()
    exp = now + timedelta(hours=TOKEN_TTL_HOURS)
    with DB_LOCK, closing(db()) as conn:
        # Do the expensive verification outside the lock, then rule out a concurrent password reset.
        if verified is not None:
            current = _locked_row(conn, 'SELECT password FROM users WHERE id=? AND username=? AND stop=0',
                                  (verified['id'], username))
            if not current or current['password'] != verified['password']:
                raise HTTPException(400, '账号已变更，请重新登录')
            if replacement:
                conn.execute('UPDATE users SET password=? WHERE id=?', (replacement, verified['id']))
        conn.execute('INSERT INTO auth_tokens(token,username,realname,is_admin,perms,created_at,expires_at) VALUES(?,?,?,?,?,?,?)',
                     (credentials.token_key(token), username, realname, 1 if is_admin else 0,
                      json.dumps(perms or {}, ensure_ascii=False), now.strftime('%Y-%m-%d %H:%M:%S'), exp.strftime('%Y-%m-%d %H:%M:%S')))
        conn.commit()
def _token_get(token):
    if not token:
        return None
    with closing(db()) as conn:
        row = conn.execute(
            'SELECT u.username,u.realname,u.is_admin,u.perms FROM auth_tokens t JOIN users u ON u.username=t.username '
            'WHERE t.token=? AND t.expires_at>=? AND u.stop=0',
            (credentials.token_key(token), datetime.now().strftime('%Y-%m-%d %H:%M:%S'))).fetchone()
    if not row:
        return None
    user = dict(row)
    try:
        user['perms'] = json.loads(user.get('perms') or '{}')
        if not isinstance(user['perms'], dict):
            return None
    except ValueError:
        return None
    return user
def _token_del(token):
    with DB_LOCK, closing(db()) as conn:
        conn.execute('DELETE FROM auth_tokens WHERE token=?', (credentials.token_key(token),))
        conn.commit()
def init_db():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE, password TEXT,
            realname TEXT, is_admin INTEGER DEFAULT 0, stop INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS categories(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS warehouses(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, address TEXT DEFAULT '', stop INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS products(
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT, pym TEXT DEFAULT '',
            sort TEXT DEFAULT '', spec TEXT DEFAULT '', unit TEXT DEFAULT '',
            price_in REAL DEFAULT 0, price_sale REAL DEFAULT 0, price_min REAL DEFAULT 0,
            supplier TEXT DEFAULT '', stop INTEGER DEFAULT 0, memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS stock(
            pid INTEGER, wid INTEGER, qty REAL DEFAULT 0, price REAL DEFAULT 0,
            PRIMARY KEY(pid, wid));
        CREATE TABLE IF NOT EXISTS customers(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, allname TEXT DEFAULT '',
            person TEXT DEFAULT '', phone TEXT DEFAULT '', mobile TEXT DEFAULT '',
            address TEXT DEFAULT '', money REAL DEFAULT 0, stop INTEGER DEFAULT 0, memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS suppliers(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, allname TEXT DEFAULT '',
            person TEXT DEFAULT '', phone TEXT DEFAULT '', mobile TEXT DEFAULT '',
            address TEXT DEFAULT '', money REAL DEFAULT 0, stop INTEGER DEFAULT 0, memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS sale_orders(
            num TEXT PRIMARY KEY, mdate TEXT, customer TEXT, wid INTEGER,
            keyman TEXT, total REAL DEFAULT 0, paid REAL DEFAULT 0,
            paytype TEXT DEFAULT '现金', memo TEXT DEFAULT '', operator TEXT,
            makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS sale_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL, discont REAL DEFAULT 100,
            total REAL, memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS purchase_orders(
            num TEXT PRIMARY KEY, mdate TEXT, supplier TEXT, wid INTEGER,
            keyman TEXT, total REAL DEFAULT 0, paid REAL DEFAULT 0,
            paytype TEXT DEFAULT '现金', memo TEXT DEFAULT '', operator TEXT,
            makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS purchase_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL,
            total REAL, memo TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS stock_moves(
            id INTEGER PRIMARY KEY AUTOINCREMENT, mdate TEXT DEFAULT (datetime('now','localtime')),
            billnum TEXT, btype TEXT, pid INTEGER, wid INTEGER, qty REAL, price REAL,
            direction INTEGER, operator TEXT);
        ''')
        # 默认数据
        try:
            credentials.upgrade_accounts(c)
        except Exception:
            c.rollback()
            c.close()
            raise
        if not c.execute('SELECT 1 FROM warehouses').fetchone():
            c.execute("INSERT INTO warehouses(name) VALUES('总仓库')")
        if not c.execute('SELECT 1 FROM categories').fetchone():
            for nm in ['办公用品', '电子设备', '耗材', '食品']:
                c.execute('INSERT INTO categories(name) VALUES(?)', (nm,))
        c.commit(); c.close()

init_db()

app = FastAPI(title='进销存克隆 v2.3')

@app.get('/api/engine')
def engine_info(token: str = ''):
    return dbcompat.engine_info()

@app.post('/api/logout')
def api_logout(token: str = ''):
    _token_del(token or _ctx_token.get())
    return {'ok': 1}
app.mount('/static', StaticFiles(directory=STATIC), name='static')
_ensure_auth_tokens()

import contextvars
_ctx_token = contextvars.ContextVar('ctx_token', default='')
_ctx_web_user = contextvars.ContextVar('ctx_web_user', default=None)
_ctx_account = contextvars.ContextVar('ctx_account', default=None)

@app.middleware('http')
async def _ratelimit_mw(request, call_next):
    path = request.url.path
    if path.startswith('/api/') and path not in ('/api/login', '/api/health', '/api/metrics'):
        ip = request.client.host if request.client else 'x'
        if not RX.rate_hit('jxc:rl:qps:' + ip, int(os.environ.get('JXC_QPS_LIMIT', '600')), 60):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': '请求过于频繁, 请稍后再试'}, status_code=429)
    return await call_next(request)

import time as _time_mod, uuid as _uuid
@app.middleware('http')
async def _access_log_mw(request, call_next):
    t0 = _time_mod.time()
    rid = _uuid.uuid4().hex[:12]
    try:
        resp = await call_next(request)
    except Exception as e:
        STATS['requests'] += 1; STATS['errors'] += 1
        raise
    ms = (_time_mod.time() - t0) * 1000
    STATS['requests'] += 1; STATS['total_ms'] += ms
    # 写操作清空结果缓存(保证报表/看板即时性)
    if request.method in ('POST', 'PUT', 'DELETE') and request.url.path.startswith('/api/'):
        RX.cache_clear()
    if resp.status_code >= 400: STATS['errors'] += 1
    if ms > 1000: STATS['slow'] += 1
    if request.url.path.startswith('/api/'):
        import json as _j, sys as _sys
        _sys.stderr.write(_j.dumps({'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'rid': rid,
            'method': request.method, 'path': request.url.path, 'status': resp.status_code, 'ms': round(ms, 1)}, ensure_ascii=False) + '\n')
    resp.headers['X-Request-Id'] = rid
    return resp

PERM_ROUTES = [
    ('/api/products', 'products'), ('/api/categories', 'products'), ('/api/warehouses', 'products'),
    ('/api/customers', 'customers'), ('/api/suppliers', 'suppliers'),
    ('/api/sale', 'sale'), ('/api/purchase', 'purchase'), ('/api/receipt', 'purchase'),
    ('/api/stock', 'stock'), ('/api/check', 'stock'), ('/api/transfer', 'stock'),
    ('/api/production', 'stock'), ('/api/matplan', 'stock'),
    ('/api/report', 'reports'), ('/api/export', 'export'),
    ('/api/templates', 'templates'), ('/api/company', 'products'), ('/api/bank', 'bank'), ('/api/misc', 'stock'),
    ('/api/users', 'admin'), ('/api/migrate', 'admin'),
]

@app.middleware('http')
async def _token_mw(request, call_next):
    authz = request.headers.get('authorization', '')
    tok2 = authz[7:] if authz.startswith('Bearer ') else ''
    if not tok2:
        tok2 = request.query_params.get('token', '')
    _ctx_token.set(tok2)
    _ctx_web_user.set(None)
    _ctx_account.set(None)
    path = request.url.path
    if path.startswith('/api/') and path not in ('/api/login', '/api/health', '/api/metrics', '/api/engine', '/api/version'):
        tok = _ctx_token.get()
        u = _token_get(tok)
        if not u:
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': '未登录或登录超时'}, status_code=401)
        from fastapi.responses import JSONResponse
        try:
            account = _web_account(u['username'])
        except HTTPException as exc:
            return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
        _ctx_account.set(account)
        is_admin = account['is_admin']
        perms = account['perms']
        if tok.startswith('mw.'):
            try:
                payload = {}
                if request.method == 'POST' and (path in mobile_access.TYPED_POSTS or path.startswith('/api/approve/')):
                    payload = await request.json()
                    if not isinstance(payload, dict):
                        raise ValueError
                if not mobile_access.allowed(account['rights'], request.method, path, request.query_params,
                                             payload, account['production']):
                    return JSONResponse({'detail': '当前账号没有此操作权限'}, status_code=403)
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
            except ValueError:
                return JSONResponse({'detail': '请求数据有误'}, status_code=400)
            _ctx_web_user.set(account)
            return await _web_response(request, call_next)
        if not is_admin:
            if (path.startswith(('/api/users', '/api/backup', '/api/custauth')) or
                    (path.startswith('/api/departments') and request.method != 'GET')):
                return JSONResponse({'detail': '仅管理员可管理授权、部门和系统备份'}, status_code=403)
            for prefix, module in PERM_ROUTES:
                if path.startswith(prefix):
                    if perms.get(module) is False:
                        from fastapi.responses import JSONResponse
                        return JSONResponse({'detail': '没有该模块权限: ' + module}, status_code=403)
                    break
    return await _web_response(request, call_next)

async def _web_response(request, call_next):
    response = await call_next(request)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    return response

def auth(token: str):
    if _ctx_account.get():
        return _ctx_account.get()
    u = _token_get(token or _ctx_token.get())
    if not u:
        raise HTTPException(401, '未登录或登录超时')
    return _web_account(u['username'])

_NUMBER_TABLES = {
    'XS': 'sale_orders', 'CT': 'sale_orders', 'CG': 'purchase_orders', 'XT': 'purchase_orders',
    'PD': 'purchase_orders', 'MR': 'mrp_runs', 'BJ': 'quote_orders', 'JH': 'material_plans',
    'KP': 'invoices', 'GP': 'invoices', 'SR': 'income_expense', 'ZC': 'income_expense',
    'XSD': 'sale_porders', 'CGD': 'purchase_porders',
    **dict.fromkeys(('DB', 'QTR', 'QTC', 'BY', 'BS', 'WL', 'WT', 'WR', 'TL'), 'misc_stock'),
    **dict.fromkeys(('SK', 'FK', 'CK', 'QK', 'ZZ', 'YF', 'YS'), 'bank_bills'),
}


def _reserve_number(c, prefix):
    table = _NUMBER_TABLES.get(prefix)
    if not table:
        raise HTTPException(400, '未知单据前缀')
    series = prefix + datetime.now().strftime('%Y%m%d')
    c.execute('INSERT INTO production_sequences(series,last_seq) VALUES(?,1) '
              'ON CONFLICT(series) DO UPDATE SET last_seq=production_sequences.last_seq+1', (series,))
    seq = c.execute('SELECT last_seq FROM production_sequences WHERE series=?', (series,)).fetchone()[0]
    if seq == 1:
        # 首次取号兼容已存在的历史单据、库存及凭证记录。
        sql = ('SELECT num FROM ' + table + ' WHERE num LIKE ? UNION ALL SELECT billnum FROM stock_moves WHERE billnum LIKE ? '
               'UNION ALL SELECT srcnum FROM vouchers WHERE srcnum LIKE ? UNION ALL SELECT billnum FROM approval_logs WHERE billnum LIKE ?')
        for row in c.execute(sql, (series + '%',) * 4):
            suffix = row[0][len(series):]
            if suffix.isascii() and suffix.isdigit():
                seq = max(seq, int(suffix) + 1)
    while c.execute('SELECT 1 FROM ' + table + ' WHERE num=?', (f'{series}{seq:03d}',)).fetchone():
        seq += 1
    c.execute('UPDATE production_sequences SET last_seq=? WHERE series=?', (seq, series))
    return f'{series}{seq:03d}'


def new_num(prefix):
    with DB_LOCK, closing(db()) as c:
        num = _reserve_number(c, prefix)
        c.commit()
        return num

def _production_num_used(c, num):
    return c.execute(
        'SELECT 1 FROM productions WHERE num=? '
        'UNION ALL SELECT 1 FROM stock_moves WHERE billnum=? '
        'UNION ALL SELECT 1 FROM production_audit_logs WHERE num=? '
        'UNION ALL SELECT 1 FROM material_requisitions WHERE production_num=? LIMIT 1',
        (num,) * 4).fetchone() is not None

def _next_production_num(c, prefix):
    """取号与写单在同一事务内完成，保留旧版本已经使用的单号。"""
    series = prefix + datetime.now().strftime('%Y%m%d')
    # 先写入并锁定当日序号行，直到调用方提交或回滚。多进程无需依赖 Redis。
    c.execute('INSERT INTO production_sequences(series,last_seq) VALUES(?,1) '
              'ON CONFLICT(series) DO UPDATE SET last_seq=production_sequences.last_seq+1', (series,))
    seq = c.execute('SELECT last_seq FROM production_sequences WHERE series=?', (series,)).fetchone()[0]
    if seq == 1:
        # 升级当天可能有旧单、未过账申请及删除后保留的审核日志。
        rows = c.execute(
            'SELECT num FROM productions WHERE num LIKE ? '
            'UNION ALL SELECT num FROM material_requisitions WHERE num LIKE ? '
            'UNION ALL SELECT production_num FROM material_requisitions WHERE production_num LIKE ? '
            'UNION ALL SELECT num FROM production_audit_logs WHERE num LIKE ? '
            'UNION ALL SELECT billnum FROM stock_moves WHERE billnum LIKE ?', (series + '%',) * 5)
        for row in rows:
            suffix = row[0][len(series):]
            if suffix.isascii() and suffix.isdigit():
                seq = max(seq, int(suffix) + 1)
    num = f'{series}{seq:03d}'
    while _production_num_used(c, num) or c.execute('SELECT 1 FROM material_requisitions WHERE num=?', (num,)).fetchone():
        seq += 1
        num = f'{series}{seq:03d}'
    c.execute('UPDATE production_sequences SET last_seq=? WHERE series=?', (seq, series))
    return num

def stock_add(cur, pid, wid, qty, price, direction):
    """direction: +1 入库, -1 出库"""
    row = cur.execute('SELECT qty,price FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
    if row:
        cur.execute('UPDATE stock SET qty=qty+?, price=? WHERE pid=? AND wid=?',
                    (qty * direction, price, pid, wid))
    else:
        cur.execute('INSERT INTO stock(pid,wid,qty,price) VALUES(?,?,?,?)',
                    (pid, wid, qty * direction, price))

# ---------- 登录 ----------
class LoginReq(BaseModel):
    username: str
    password: str

def _new_hash(password):
    if not credentials.valid_new(password):
        raise HTTPException(400, '密码要求 12 至 256 个字符，首尾空白不计入最小长度')
    return credentials.hash_password(password)


def _account_admin(token):
    if not auth(token).get('is_admin'):
        raise HTTPException(403, '仅管理员可管理操作员')


def _protect_last_admin(c, old):
    if old['is_admin'] and not old['stop']:
        if not c.execute('SELECT 1 FROM users WHERE is_admin=1 AND stop=0 AND id<>?', (old['id'],)).fetchone():
            raise HTTPException(400, '至少保留一个在用管理员')


def _account_for_update(c, uid):
    if c._is_pg:
        c.execute('SELECT pg_advisory_xact_lock(72872,3)')
    row = _locked_row(c, 'SELECT id,username,is_admin,stop FROM users WHERE id=?', (uid,))
    if not row:
        raise HTTPException(404, '操作员不存在')
    return row


@app.post('/api/login')
def login(req: LoginReq, request: Request = None):
    ip = (request.client.host if request and request.client else 'x')
    rl_key = 'jxc:rl:login:%s:%s' % (ip, req.username)
    if not RX.rate_hit(rl_key, int(os.environ.get('JXC_LOGIN_LIMIT', '5')), 900):
        raise HTTPException(429, '登录失败次数过多, 请15分钟后再试')
    with closing(db()) as conn:
        row = conn.execute('SELECT * FROM users WHERE username=? AND stop=0', (req.username,)).fetchone()
    valid, replacement = credentials.verify(req.username, row['password'] if row else None, req.password)
    if not valid:
        raise HTTPException(400, '用户名或密码错误')
    token = ('mw.' if request and request.headers.get('X-JXC-Client') == 'mobile-web' else '') + secrets.token_urlsafe(32)
    try:
        perms = json.loads(row['perms'] or '{}')
        if not isinstance(perms, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(403, '权限配置有误，请联系管理员')
    _token_put(token, row['username'], row['realname'], row['is_admin'], perms, verified=row, replacement=replacement)
    _slog(row['username'], '登录', 'IP登录')
    RX.rate_reset(rl_key)
    return {'token': token, 'username': row['username'], 'realname': row['realname'], 'is_admin': row['is_admin'], 'perms': perms}

# ---------- 通用 CRUD 基类 ----------
def make_crud(table, order='id'):
    def list_items(token: str = ''):
        auth(token)
        c = db()
        rows = [dict(r) for r in c.execute(f'SELECT * FROM {table} ORDER BY {order}')]
        c.close()
        return rows
    return list_items



def _dyn_insert(c, table, d):
    have = set(r[1] for r in c.execute('PRAGMA table_info(' + table + ')'))
    cols = [k for k in d.keys() if k in have]
    c.execute('INSERT INTO ' + table + '(' + ','.join(cols) + ') VALUES(' + ','.join(['?'] * len(cols)) + ')',
              [d[k] for k in cols])

def _dyn_update(c, table, d, pid):
    have = set(r[1] for r in c.execute('PRAGMA table_info(' + table + ')'))
    cols = [k for k in d.keys() if k in have]
    sets = ','.join(k2 + '=?' for k2 in cols)
    c.execute('UPDATE ' + table + ' SET ' + sets + ' WHERE id=?', [d[k] for k in cols] + [pid])

def _check_unique(cur, table, col, val, exclude_id=None):
    if exclude_id:
        r = cur.execute(f'SELECT 1 FROM {table} WHERE {col}=? AND id<>?', (val, exclude_id)).fetchone()
    else:
        r = cur.execute(f'SELECT 1 FROM {table} WHERE {col}=?', (val,)).fetchone()
    return r is not None

# ---------- 商品 ----------
class ProductReq(BaseModel):
    code: str; name: str; pym: str = ''; barcode: str = ''; cas: str = ''; sort: str = ''; spec: str = ''
    color: str = ''; brand: str = ''; unit: str = ''; position: str = ''
    price_in: float = 0; price_maxin: float = 0; price_sale: float = 0
    price_sale2: float = 0; price_sale3: float = 0; price_sale4: float = 0
    price_min: float = 0; price_member: float = 0
    lowqty: float = 0; maxqty: float = 0; safeqty: float = 0
    supplier: str = ''; stop: int = 0; sortcode: str = ''; discont_yn: int = 0
    init_wid: int = 0; init_qty: float = 0; init_price: float = 0
    memo: str = ''; memo2: str = ''; memo3: str = ''; memo4: str = ''; memo5: str = ''; memo6: str = ''

@app.get('/api/products')
def products_list(kw: str = '', token: str = ''):
    c = db()
    sql = "SELECT * FROM products WHERE 1=1"
    args = []
    if kw:
        p = '%' + kw + '%'
        sql += " AND (LOWER(code) LIKE LOWER(?) OR LOWER(name) LIKE LOWER(?) OR LOWER(pym) LIKE LOWER(?) OR LOWER(barcode) LIKE LOWER(?) OR LOWER(spec) LIKE LOWER(?))"
        args = [p, p, p, p, p]
    sql += (" ORDER BY CASE WHEN sortcode IS NULL OR sortcode='' THEN 1 ELSE 0 END, "
            "CAST(COALESCE(NULLIF(sortcode,''),'0') AS INTEGER), id")
    rows = [dict(r) for r in c.execute(sql, args)]
    c.close()
    return rows

@app.post('/api/products')
def products_add(req: ProductReq, token: str = ''):
    auth(token)
    for _v, _label in [(req.code, '产品编号'), (req.name, '产品名称'), (req.pym, '拼音码'), (req.unit, '计量单位'), (req.sort, '产品类别')]:
        if not str(_v or '').strip(): raise HTTPException(400, _label + '必填')
    with DB_LOCK:
        c = db()
        if _check_unique(c, 'products', 'code', req.code):
            c.close(); raise HTTPException(400, f'商品编码 {req.code} 已存在')
        d = req.dict()
        init_wid, init_qty, init_price = d.pop('init_wid', 0), d.pop('init_qty', 0), d.pop('init_price', 0)
        _dyn_insert(c, 'products', d)
        pid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
        if init_wid and init_qty:
            stock_add(c.cursor(), pid, init_wid, init_qty, init_price or 0, +1)
            c.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                      ('QC' + str(pid), '期初库存', pid, init_wid, init_qty, init_price or 0, +1, '系统'))
        c.commit(); c.close()
    return {'id': pid}

@app.put('/api/products/{pid}')
def products_upd(pid: int, req: ProductReq, token: str = ''):
    auth(token)
    for _v, _label in [(req.code, '产品编号'), (req.name, '产品名称'), (req.pym, '拼音码'), (req.unit, '计量单位'), (req.sort, '产品类别')]:
        if not str(_v or '').strip(): raise HTTPException(400, _label + '必填')
    with DB_LOCK:
        c = db()
        if _check_unique(c, 'products', 'code', req.code, pid):
            c.close(); raise HTTPException(400, f'商品编码 {req.code} 已存在')
        d2 = req.dict()
        for k2 in ('init_wid', 'init_qty', 'init_price'):
            d2.pop(k2, None)
        _dyn_update(c, 'products', d2, pid)
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/products/{pid}')
def products_del(pid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM sale_items WHERE pid=? UNION SELECT 1 FROM purchase_items WHERE pid=?', (pid, pid)).fetchone():
            c.close(); raise HTTPException(400, '该商品已有单据引用, 建议改为停用')
        c.execute('DELETE FROM products WHERE id=?', (pid,))
        c.execute('DELETE FROM stock WHERE pid=?', (pid,))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 仓库 ----------
class WHReq(BaseModel):
    name: str; address: str = ''; stop: int = 0
    code: str = ''; phone: str = ''; person: str = ''

@app.get('/api/warehouses')
def wh_list(token: str = ''):
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM warehouses ORDER BY code, id')]
    c.close()
    return rows

@app.post('/api/warehouses')
def wh_add(req: WHReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if _check_unique(c, 'warehouses', 'name', req.name):
            c.close(); raise HTTPException(400, '仓库名已存在')
        c.execute('INSERT INTO warehouses(name,address,stop,code,phone,person) VALUES(?,?,?,?,?,?)',
                  (req.name, req.address, req.stop, req.code, req.phone, req.person))
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/warehouses/{wid}')
def wh_upd(wid: int, req: WHReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('UPDATE warehouses SET name=?,address=?,stop=?,code=?,phone=?,person=? WHERE id=?',
                  (req.name, req.address, req.stop, req.code, req.phone, req.person, wid))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 客户/供应商 ----------
class PartnerReq(BaseModel):
    name: str; allname: str = ''; pym: str = ''; sort: str = ''; area: str = ''
    person: str = ''; phone: str = ''; fax: str = ''; mobile: str = ''; email: str = ''
    web: str = ''; address: str = ''; money: float = 0; rank: str = ''; pricerank: str = ''
    bankname: str = ''; banknum: str = ''; taxnum: str = ''; paytype: str = ''
    credit: float = 0; payday: str = ''; stmtmonth: str = ''; stop: int = 0
    memo: str = ''; memo2: str = ''; memo3: str = ''; memo4: str = ''; memo5: str = ''; memo6: str = ''

def partner_routes(table, prefix):
    @app.get(f'/api/{prefix}')
    def _list(token: str = ''):
        rows = make_crud(table)(token)
        if table == 'customers':
            u = auth(token)
            if not u.get('is_admin'):
                rows = _auth_filter_customers(u['username'], rows)
        return rows
    @app.post(f'/api/{prefix}')
    def _add(req: PartnerReq, token: str = ''):
        auth(token)
        with DB_LOCK:
            c = db()
            if _check_unique(c, table, 'name', req.name):
                c.close(); raise HTTPException(400, '名称已存在')
            _dyn_insert(c, table, req.dict())
            c.commit(); c.close()
        return {'ok': 1}
    @app.put(f'/api/{prefix}/{{pid}}')
    def _upd(pid: int, req: PartnerReq, token: str = ''):
        auth(token)
        with DB_LOCK:
            c = db()
            if _check_unique(c, table, 'name', req.name, pid):
                c.close(); raise HTTPException(400, '名称已存在')
            _dyn_update(c, table, req.dict(), pid)
            c.commit(); c.close()
        return {'ok': 1}
    @app.delete(f'/api/{prefix}/{{pid}}')
    def _del(pid: int, token: str = ''):
        auth(token)
        with DB_LOCK:
            c = db()
            c.execute(f'DELETE FROM {table} WHERE id=?', (pid,))
            c.commit(); c.close()
        return {'ok': 1}

partner_routes('customers', 'customers')
partner_routes('suppliers', 'suppliers')

# ---------- 库存查询 ----------
@app.get('/api/stock_history')
def stock_history(date: str = '', wid: int = 0, token: str = ''):
    auth(token)
    d = (date or datetime.now().strftime('%Y-%m-%d'))[:10]
    today = datetime.now().strftime('%Y-%m-%d')
    c = db()
    if d >= today:
        sql = """SELECT p.code,p.name,p.unit,p.spec,w.name AS warehouse,COALESCE(s.qty,0) AS qty
                 FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id WHERE 1=1"""
        args = []
        if wid: sql += ' AND s.wid=?'; args.append(wid)
        rows = [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]
    else:
        sql = """SELECT p.code,p.name,p.unit,p.spec,w.name AS warehouse,
                        COALESCE(SUM(sm.qty*sm.direction),0) AS qty
                 FROM stock_moves sm JOIN products p ON sm.pid=p.id JOIN warehouses w ON sm.wid=w.id
                 WHERE substr(COALESCE(sm.mdate,''),1,10) <= ?"""
        args = [d]
        if wid: sql += ' AND sm.wid=?'; args.append(wid)
        rows = [dict(r) for r in c.execute(sql + ' GROUP BY p.id,w.id ORDER BY p.code', args)]
    c.close()
    return rows

@app.get('/api/stock')
def stock_list(token: str = '', kw: str = '', wid: int = 0):
    auth(token)
    c = db()
    sql = '''SELECT s.pid, s.wid, p.code, p.name, p.spec, p.unit, w.name AS warehouse,
             s.qty, s.price, s.qty*s.price AS total, p.price_in, p.price_sale
             FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id WHERE 1=1'''
    args = []
    if kw:
        sql += ' AND (p.name LIKE ? OR p.code LIKE ? OR p.pym LIKE ?)'
        args += [f'%{kw}%'] * 3
    if wid:
        sql += ' AND s.wid=?'
        args.append(wid)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]
    c.close()
    return rows

# ---------- 销售出库 ----------
class SaleItem(BaseModel):
    pid: int; qty: float; price: float; discont: float = 100; memo: str = ''; batchno: str = ''
class SaleReq(BaseModel):
    mdate: str; customer: str; wid: int; keyman: str = ''; paytype: str = '现金'
    paid: float = 0; memo: str = ''; items: list[SaleItem]
    custom_num: str = ''; pay_date: str = ''; invoice_type: str = '未开票'
    deal_type: str = '现结'; contact: str = ''; mobile: str = ''
    pay_account: str = ''; freight: float = 0; misc_fee: float = 0; discount: float = 0

@app.get('/api/sale')
def sale_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        "SELECT * FROM sale_orders WHERE num NOT LIKE 'CT%' ORDER BY makedate DESC, num DESC")]
    c.close()
    return rows

@app.get('/api/sale/{num}')
def sale_detail(num: str, token: str = ''):
    auth(token)
    c = db()
    head = c.execute("SELECT * FROM sale_orders WHERE num=? AND num NOT LIKE 'CT%'", (num,)).fetchone()
    if not head: c.close(); raise HTTPException(404, '单据不存在')
    items = [dict(r) for r in c.execute(
        'SELECT si.*, p.unit FROM sale_items si LEFT JOIN products p ON si.pid=p.id WHERE si.num=? ORDER BY si.id', (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

def _add_bill(req, user, prefix, insert):
    if not req.items:
        raise HTTPException(400, '明细为空')
    num = new_num(prefix)
    with DB_LOCK, closing(db()) as c:
        total = insert(c, req, user, num)
        c.commit()
    return {'num': num, 'total': total}


@app.post('/api/sale')
def sale_add(req: SaleReq, token: str = ''):
    return _add_bill(req, auth(token), 'XS', _insert_sale)


def _insert_sale(c, req, user, num):
    _open_periods(c, req.mdate)
    _check_outgoing(c, req.wid, req.items)
    total = 0
    for it in req.items:
        p = c.execute('SELECT price_sale FROM products WHERE id=?', (it.pid,)).fetchone()
        if not p: raise HTTPException(400, f'商品 {it.pid} 不存在')
        if not it.price:
            t = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC LIMIT 1', (it.pid, it.qty)).fetchone()
            it.price = (t['price'] if t else (p['price_sale'] or 0))
        itotal = round(it.qty * it.price * it.discont / 100, 2)
        total += itotal
    # 信用额度校验
    cust = c.execute('SELECT money, credit_limit FROM customers WHERE name=?', (req.customer,)).fetchone()
    if cust:
        mode = _setting_get(c, 'credit_mode', 'warn')
        limit = cust['credit_limit'] or 0
        payable_now = round(total + (req.freight or 0) + (req.misc_fee or 0) - (req.discount or 0), 2)
        debt_after = round((cust['money'] or 0) + payable_now - (req.paid or 0), 2)
        if mode != 'off' and limit > 0 and debt_after > limit:
            msg = '客户[%s]信用超额: 额度 %.2f, 现应收 %.2f, 本单后应收 %.2f' % (req.customer, limit, cust['money'] or 0, debt_after)
            if mode == 'block':
                raise HTTPException(400, msg)
    cur = c.cursor()
    cur.execute('INSERT INTO sale_orders(num,mdate,customer,wid,keyman,total,paid,paytype,memo,operator,custom_num,pay_date,invoice_type,deal_type,contact,mobile,pay_account,freight,misc_fee,discount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (num, req.mdate, req.customer, req.wid, req.keyman, round(total,2), req.paid, req.paytype, req.memo, user['username'],
                 req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount))
    for it in req.items:
        itotal = round(it.qty * it.price * it.discont / 100, 2)
        _sale_line(c, num, req, it, itotal)
        stock_add(cur, it.pid, req.wid, it.qty, it.price, -1)
        cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                    (num, '销售出库', it.pid, req.wid, it.qty, it.price, -1, user['username']))
    # 回填商品编码名称
    cur.execute('''UPDATE sale_items SET
        pcode=(SELECT code FROM products WHERE id=sale_items.pid),
        pname=(SELECT name FROM products WHERE id=sale_items.pid)
        WHERE num=?''', (num,))
    cur.execute('UPDATE customers SET money=money+? WHERE name=?', (_payable(total, req.freight, req.misc_fee, req.discount) - req.paid, req.customer))
    return round(total, 2)

# ---------- 采购入库 ----------
class PurchaseItem(BaseModel):
    pid: int; qty: float; price: float; memo: str = ''; batchno: str = ''
class PurchaseReq(BaseModel):
    mdate: str; supplier: str; wid: int; keyman: str = ''; paytype: str = '现金'
    paid: float = 0; memo: str = ''; items: list[PurchaseItem]
    custom_num: str = ''; pay_date: str = ''; invoice_type: str = '未开票'
    deal_type: str = '现结'; contact: str = ''; mobile: str = ''
    pay_account: str = ''; freight: float = 0; misc_fee: float = 0; discount: float = 0

@app.get('/api/purchase')
def purchase_list(token: str = '', numfilter: str = '', kw: str = ''):
    auth(token)
    c = db()
    sql = "SELECT * FROM purchase_orders WHERE num NOT LIKE 'XT%' AND num NOT LIKE 'PD%'"
    args = []
    if numfilter == 'CT':
        sql = "SELECT * FROM trade_purchases WHERE num LIKE 'CT%'"
    elif numfilter == 'XT':
        sql = "SELECT * FROM purchase_orders WHERE num LIKE 'XT%'"
    if kw:
        sql += ' AND (num LIKE ? OR supplier LIKE ? OR memo LIKE ?)'
        args += ['%' + kw + '%'] * 3
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY makedate DESC, num DESC', args)]
    c.close()
    for row in rows:
        if numfilter == 'CT':
            row['total'] = -row['total']
        elif numfilter == 'XT':
            row['supplier'] = (row['supplier'] or '').removeprefix('销售退货:')
    return rows

@app.get('/api/purchase/{num}')
def purchase_detail(num: str, token: str = ''):
    auth(token)
    c = db()
    is_ct = num.startswith('CT')
    head = c.execute('SELECT * FROM ' + ('trade_purchases' if is_ct else 'purchase_orders') + ' WHERE num=?', (num,)).fetchone()
    if not head: c.close(); raise HTTPException(404, '单据不存在')
    head = dict(head)
    if is_ct:
        head['total'] = -head['total']
    elif num.startswith('XT'):
        head['supplier'] = (head['supplier'] or '').removeprefix('销售退货:')
    table = 'sale_items' if is_ct else 'purchase_items'
    items = [dict(r) for r in c.execute(
        'SELECT pi.*, p.unit FROM ' + table + ' pi LEFT JOIN products p ON pi.pid=p.id WHERE pi.num=? ORDER BY pi.id', (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

@app.post('/api/purchase')
def purchase_add(req: PurchaseReq, token: str = ''):
    return _add_bill(req, auth(token), 'CG', _insert_purchase)


def _insert_purchase(c, req, user, num):
    _open_periods(c, req.mdate)
    total = 0
    for it in req.items:
        total += round(it.qty * it.price, 2)
    cur = c.cursor()
    cur.execute('INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator,custom_num,pay_date,invoice_type,deal_type,contact,mobile,pay_account,freight,misc_fee,discount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (num, req.mdate, req.supplier, req.wid, req.keyman, round(total,2), req.paid, req.paytype, req.memo, user['username'],
                 req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount))
    for it in req.items:
        itotal = round(it.qty * it.price, 2)
        _purchase_line(c, num, req, it, itotal)
        cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                    (num, '采购入库', it.pid, req.wid, it.qty, it.price, +1, user['username']))
    cur.execute('''UPDATE purchase_items SET
        pcode=(SELECT code FROM products WHERE id=purchase_items.pid),
        pname=(SELECT name FROM products WHERE id=purchase_items.pid)
        WHERE num=?''', (num,))
    # 采购同步更新商品进价
    for it in req.items:
        cur.execute('UPDATE products SET price_in=? WHERE id=?', (it.price, it.pid))
    cur.execute('UPDATE suppliers SET money=money+? WHERE name=?', (_payable(total, req.freight, req.misc_fee, req.discount) - req.paid, req.supplier))
    return round(total, 2)

# ---------- 单据删除(反审) ----------
@app.delete('/api/sale/{num}')
def sale_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _editable_bill(c, '销售单', num)
        if _ctx_web_user.get():
            _check_pending_delete(head)
        _restore_order(c, 'sale', num)
        items = c.execute('SELECT pid,qty,price,batchno FROM sale_items WHERE num=?', (num,)).fetchall()
        _restore_sale(c, num, head['wid'], items)
        cur = c.cursor()
        for it in items:
            stock_add(cur, it['pid'], head['wid'], it['qty'], it['price'], +1)  # 回冲
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('UPDATE customers SET money=money-? WHERE name=?', (_payable(head['total'], head['freight'], head['misc_fee'], head['discount']) - head['paid'], head['customer']))
        cur.execute('DELETE FROM sale_items WHERE num=?', (num,))
        cur.execute('DELETE FROM sale_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/purchase/{num}')
def purchase_del(num: str, token: str = ''):
    if num.startswith('CT'):
        return purchase_return_del(num, token)
    if num.startswith('XT'):
        return sale_return_del(num, token)
    auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _editable_bill(c, '采购单', num)
        if _ctx_web_user.get():
            _check_pending_delete(head)
        _restore_order(c, 'purchase', num)
        items = c.execute('SELECT pid,qty,price FROM purchase_items WHERE num=?', (num,)).fetchall()
        cur = c.cursor()
        _reverse_purchase(c, num, head['wid'], items)
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('UPDATE suppliers SET money=money-? WHERE name=?', (_payable(head['total'], head['freight'], head['misc_fee'], head['discount']) - head['paid'], head['supplier']))
        cur.execute('DELETE FROM purchase_items WHERE num=?', (num,))
        cur.execute('DELETE FROM purchase_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- Excel 导出 ----------
def excel_response(rows, filename):
    if not rows:
        raise HTTPException(400, '无数据')
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = '数据'
    cols = list(rows[0].keys())
    ws.append(cols)
    for r in rows:
        ws.append([r[c] for c in cols])
    buf = BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename)})

@app.get('/api/export/{table}')
def export(table: str, token: str = '', kw: str = '', wid: int = 0, d1: str = '', d2: str = '', customer: str = '', partner: str = ''):
    auth(token)
    if table == 'products':
        rows = products_list(token)
        fn = '商品资料.xlsx'
    elif table == 'stock':
        rows = stock_list(token, kw, wid)
        fn = '库存查询.xlsx'
    elif table == 'customers':
        rows = make_crud('customers')(token); fn = '客户资料.xlsx'
    elif table == 'suppliers':
        rows = make_crud('suppliers')(token); fn = '供应商资料.xlsx'
    elif table == 'sale':
        rows = sale_list(token); fn = '销售出库.xlsx'
    elif table == 'purchase':
        rows = purchase_list(token); fn = '采购入库.xlsx'
    elif table == 'moves':
        c = db()
        condition, args = access.movement_condition(auth(token))
        rows = [dict(r) for r in c.execute(
            'SELECT sm.mdate,sm.billnum,sm.btype,p.code,p.name,w.name AS warehouse,sm.qty,sm.price,sm.direction,sm.operator '
            'FROM stock_moves sm JOIN products p ON sm.pid=p.id JOIN warehouses w ON sm.wid=w.id '
            'WHERE ' + condition + ' ORDER BY sm.id DESC', args)]
        c.close(); fn = '库存流水.xlsx'
    elif table == 'sales_summary':
        rows = report_sales(token, d1, d2); fn = '销售日报表.xlsx'
    elif table == 'product_rank':
        rows = report_rank(token, d1, d2); fn = '商品销售排行.xlsx'
    elif table == 'profit':
        rows = report_profit(token, d1, d2); fn = '销售利润表.xlsx'
    elif table == 'customer_account':
        rows = report_customer(token, customer)['rows']; fn = '客户对账单.xlsx'
    elif table in ('customer_flow', 'supplier_flow', 'customer_summary', 'supplier_summary'):
        kind, report = table.split('_')
        label = '客户' if kind == 'customer' else '供应商'
        if report == 'flow':
            rows = finance_bills(kind, partner, token, d1, d2)
            cols = {'num': '单据编号', 'mdate': '日期', 'partner': label, 'btype': '类型', 'total': '应收付金额',
                    'paid': '实收付金额', 'discount': '优惠', 'owe': '欠款变动', 'memo': '备注'}
            fn = label + '往来账务.xlsx'
        else:
            rows = finance_summary2(kind, token, d1, d2)
            cols = {'partner': label, 'prev_owed': '期初欠款', 'payable': '应收付金额', 'paid': '实收付金额',
                    'discount': '优惠', 'owed': '期末欠款', 'invoiced': '已开票金额', 'uninvoiced': '未开票金额'}
            fn = label + '往来汇总.xlsx'
        rows = [{v: r[k] for k, v in cols.items()} for r in rows if not partner or r['partner'] == partner]
    elif table == 'inventory_summary':
        rows = report_inventory(token); fn = '进销存汇总.xlsx'
    elif table == 'categories':
        rows = cat_list(token); fn = '商品分类.xlsx'
    elif table in ('misc_in', 'misc_out', 'baoyi', 'baosun'):
        info = MISC_TYPES.get(table); rows = misc_list(table, token)
        fn = info[0] + '.xlsx'
    elif table == 'bank_bills':
        rows = bank_bills('', token); fn = '银行流水账.xlsx'
    elif table == 'bank_accounts':
        rows = bank_accounts(token); fn = '银行账户.xlsx'
    elif table in BILL_REPORTS or table in MISC_REPORTS or table in ('diaobo', 'pandian', 'sale_out', 'inout_summary', 'shoufacun', 'jingying', 'matplan'):
        d = report2(table, token, d1, d2)
        rows = d['rows']
        new_rows = []
        for r in rows:
            nr = {}
            for k2, col in zip(r.keys(), d['cols']):
                nr[col] = r[k2]
            new_rows.append(nr)
        rows = new_rows
        fn = d['title'] + '.xlsx'
    else:
        raise HTTPException(400, '未知导出类型')
    return excel_response(rows, fn)


# ==================== 第二阶段: 操作员/盘点/调拨/退货/收付款/迁移 ====================

class UserReq(BaseModel):
    username: str; password: str = ''; realname: str = ''
    is_admin: int = 0; stop: int = 0

@app.get('/api/users')
def users_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT id,username,realname,is_admin,stop,perms FROM users ORDER BY id')]
    c.close()
    return rows

@app.post('/api/users')
def users_add(req: UserReq, token: str = ''):
    _account_admin(token)
    if not req.username.strip():
        raise HTTPException(400, '用户名必填')
    password = _new_hash(req.password)
    with DB_LOCK, closing(db()) as c:
        result = c.execute('INSERT INTO users(username,password,realname,is_admin,stop) VALUES(?,?,?,?,?) ON CONFLICT(username) DO NOTHING',
                           (req.username.strip(), password, req.realname, int(bool(req.is_admin)), int(bool(req.stop))))
        if result.rowcount == 0:
            raise HTTPException(400, '用户名已存在')
        c.commit()
    return {'ok': 1}
@app.put('/api/users/{uid}')
def users_upd(uid: int, req: UserReq, token: str = ''):
    _account_admin(token)
    name = req.username.strip()
    if not name:
        raise HTTPException(400, '用户名必填')
    password = _new_hash(req.password) if req.password else None
    with DB_LOCK, closing(db()) as c:
        old = _account_for_update(c, uid)
        if not req.is_admin or req.stop:
            _protect_last_admin(c, old)
        if name != old['username'] and c.execute('SELECT 1 FROM users WHERE username=?', (name,)).fetchone():
            raise HTTPException(400, '用户名已存在')
        c.execute('UPDATE users SET username=?,password=COALESCE(?,password),realname=?,is_admin=?,stop=? WHERE id=?',
                  (name, password, req.realname, int(bool(req.is_admin)), int(bool(req.stop)), uid))
        if password or name != old['username'] or req.stop or bool(req.is_admin) != bool(old['is_admin']):
            c.execute('DELETE FROM auth_tokens WHERE username IN (?,?)', (old['username'], name))
        c.commit()
    return {'ok': 1}
@app.delete('/api/users/{uid}')
def users_del(uid: int, token: str = ''):
    _account_admin(token)
    with DB_LOCK, closing(db()) as c:
        old = _account_for_update(c, uid)
        _protect_last_admin(c, old)
        c.execute('DELETE FROM auth_tokens WHERE username=?', (old['username'],))
        c.execute('DELETE FROM users WHERE id=?', (uid,))
        c.commit()
    return {'ok': 1}


# ---------- 盘点单 ----------
class CheckItem(BaseModel):
    pid: int; qty: float
class CheckReq(BaseModel):
    mdate: str; wid: int; memo: str = ''; items: list[CheckItem]

@app.post('/api/check')
def check_add(req: CheckReq, token: str = ''):
    user = auth(token)
    if not req.items: raise HTTPException(400, '明细为空')
    if len({i.pid for i in req.items}) != len(req.items) or any(
            not math.isfinite(i.qty) or i.qty < 0 for i in req.items):
        raise HTTPException(400, '盘点物料不能重复，实盘数量不能为负数')
    num = new_num('PD')
    with DB_LOCK:
        c = db()
        try:
            _open_periods(c, req.mdate)
            cur = c.cursor()
            cur.execute("INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (num, req.mdate, '库存盘点', req.wid, user['realname'], 0, 0, '-', req.memo, user['username']))
            for it in sorted(req.items, key=lambda i: i.pid):
                if not c.execute('SELECT 1 FROM products WHERE id=?', (it.pid,)).fetchone():
                    raise HTTPException(400, '盘点商品不存在')
                cur.execute('INSERT INTO stock(pid,wid,qty,price) VALUES(?,?,0,0) ON CONFLICT(pid,wid) DO NOTHING',
                            (it.pid, req.wid))
                row = _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (it.pid, req.wid))
                old = row['qty'] if row else 0
                diff = it.qty - old
                if diff == 0: continue
                cur.execute("INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo) SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?",
                    (num, it.pid, abs(diff), 0, abs(diff), '账面%s -> 实盘%s' % (old, it.qty), it.pid))
                cur.execute('UPDATE stock SET qty=? WHERE pid=? AND wid=?', (it.qty, it.pid, req.wid))
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '库存盘点', it.pid, req.wid, abs(diff), 0, 1 if diff > 0 else -1, user['username']))
            cur.execute("INSERT INTO misc_stock(num,mdate,btype,wid,reason,keyman,total,operator,audit) VALUES(?,?,?,?,?,?,?,?,?)",
                        (num, req.mdate, '盘点', req.wid, req.memo or '', user['realname'], 0, user['username'], '待审核'))
            c.execute("INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) SELECT num,pid,pcode,pname,qty,price,total,memo FROM purchase_items WHERE num=?", (num,))
            cur.execute("UPDATE purchase_items SET pcode=(SELECT code FROM products WHERE id=purchase_items.pid), pname=(SELECT name FROM products WHERE id=purchase_items.pid) WHERE num=?", (num,))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

# ---------- 调拨单 ----------
class TransferItem(BaseModel):
    pid: int; qty: float
    memo: str = ''
class TransferReq(BaseModel):
    mdate: str; wid_from: int; wid_to: int; memo: str = ''; items: list[TransferItem]

@app.post('/api/transfer')
def transfer_add(req: TransferReq, token: str = ''):
    user = auth(token)
    if req.wid_from == req.wid_to: raise HTTPException(400, '调出/调入仓库相同')
    if not req.items: raise HTTPException(400, '明细为空')
    num = new_num('DB')
    with DB_LOCK:
        c = db()
        try:
            _check_outgoing(c, req.wid_from, req.items)
            cur = c.cursor()
            for it in req.items:
                row = cur.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (it.pid, req.wid_from)).fetchone()
                if not row or row['qty'] < it.qty:
                    raise HTTPException(400, '调出仓库库存不足 (商品ID %s)' % it.pid)
                cur.execute('UPDATE stock SET qty=qty-? WHERE pid=? AND wid=?', (it.qty, it.pid, req.wid_from))
                pr = cur.execute('SELECT price FROM stock WHERE pid=? AND wid=?', (it.pid, req.wid_from)).fetchone()
                price = pr['price'] if pr and pr['price'] else 0
                cur.execute('INSERT INTO stock(pid,wid,qty,price) VALUES(?,?,?,?) ON CONFLICT(pid,wid) DO UPDATE SET qty=stock.qty+?',
                    (it.pid, req.wid_to, it.qty, price, it.qty))
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '库存调拨', it.pid, req.wid_from, it.qty, price, -1, user['username']))
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '库存调拨', it.pid, req.wid_to, it.qty, price, +1, user['username']))
                cur.execute('INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?',
                            (num, it.pid, it.qty, price, round(it.qty * price, 2), it.memo, it.pid))
            tot_tr = sum(round((it.qty or 0) * ((c.execute('SELECT price FROM stock WHERE pid=? AND wid=?', (it.pid, req.wid_from)).fetchone() or {'price': 0})['price'] or 0), 2) for it in req.items)
            cur.execute('INSERT INTO misc_stock(num,mdate,btype,wid,wid_from,wid_to,reason,keyman,total,operator,audit) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (num, req.mdate, '调拨', req.wid_from, req.wid_from, req.wid_to, '', getattr(req, 'keyman', '') or '', round(tot_tr, 2), user['username'], '待审核'))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

# ---------- 退货 ----------
class ReturnItem(BaseModel):
    pid: int; qty: float; price: float; memo: str = ''
class ReturnReq(BaseModel):
    mdate: str; partner: str; wid: int; memo: str = ''; items: list[ReturnItem]

@app.post('/api/sale_return')
def sale_return(req: ReturnReq, token: str = ''):
    user = auth(token)
    _validate_return(req)
    num = new_num('XT')
    with DB_LOCK:
        c = db()
        try:
            _open_periods(c, req.mdate)
            cur = c.cursor()
            total = 0
            for it in req.items:
                total += round(it.qty * it.price, 2)
            cur.execute("INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (num, req.mdate, '销售退货:' + req.partner, req.wid, user['realname'], round(total,2), 0, '-', req.memo, user['username']))
            for it in req.items:
                cur.execute("INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo) SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?",
                    (num, it.pid, it.qty, it.price, round(it.qty*it.price,2), it.memo, it.pid))
                if cur.rowcount != 1:
                    raise HTTPException(400, '退货商品不存在')
                stock_add(cur, it.pid, req.wid, it.qty, it.price, +1)
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '销售退货', it.pid, req.wid, it.qty, it.price, +1, user['username']))
            cur.execute("UPDATE purchase_items SET pcode=(SELECT code FROM products WHERE id=purchase_items.pid), pname=(SELECT name FROM products WHERE id=purchase_items.pid) WHERE num=?", (num,))
            cur.execute('UPDATE customers SET money=money-? WHERE name=?', (round(total, 2), req.partner))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

@app.post('/api/purchase_return')
def purchase_return(req: ReturnReq, token: str = ''):
    user = auth(token)
    _validate_return(req)
    num = new_num('CT')
    with DB_LOCK:
        c = db()
        try:
            _open_periods(c, req.mdate)
            cur = c.cursor()
            _check_outgoing(c, req.wid, req.items)
            total = 0
            for it in req.items:
                total += round(it.qty * it.price, 2)
            cur.execute("INSERT INTO sale_orders(num,mdate,customer,wid,keyman,total,paid,paytype,memo,operator) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (num, req.mdate, '采购退货:' + req.partner, req.wid, user['realname'], round(total,2), 0, '-', req.memo, user['username']))
            for it in req.items:
                cur.execute("INSERT INTO sale_items(num,pid,pcode,pname,qty,price,discont,total,memo) SELECT ?,?,p.code,p.name,?,?,100,?,? FROM products p WHERE p.id=?",
                    (num, it.pid, it.qty, it.price, round(it.qty*it.price,2), it.memo, it.pid))
                if cur.rowcount != 1:
                    raise HTTPException(400, '退货商品不存在')
                stock_add(cur, it.pid, req.wid, it.qty, it.price, -1)
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '采购退货', it.pid, req.wid, it.qty, it.price, -1, user['username']))
            cur.execute("UPDATE sale_items SET pcode=(SELECT code FROM products WHERE id=sale_items.pid), pname=(SELECT name FROM products WHERE id=sale_items.pid) WHERE num=?", (num,))
            cur.execute('UPDATE suppliers SET money=money-? WHERE name=?', (round(total, 2), req.partner))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

def _validate_return(req):
    if not req.items or any(not math.isfinite(it.qty) or it.qty <= 0 or not math.isfinite(it.price) or it.price < 0 for it in req.items):
        raise HTTPException(400, '请检查退货数量和价格')


def _check_outgoing(c, wid, items):
    if not items:
        raise HTTPException(400, '明细为空')
    amounts = defaultdict(list)
    for it in items:
        pid, qty = (int(it['pid']), float(it.get('qty') or 0)) if isinstance(it, dict) else (it.pid, it.qty)
        if not math.isfinite(qty) or qty <= 0:
            raise HTTPException(400, '出库数量必须大于零')
        amounts[pid].append(qty)
    for pid, quantities in sorted(amounts.items()):
        row = _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (pid, wid))
        if not row or not math.isfinite(row['qty']) or row['qty'] < math.fsum(quantities):
            raise HTTPException(400, '库存不足 (商品ID %s)' % pid)


@app.delete('/api/purchase_return/{num}')
def purchase_return_del(num: str, token: str = ''):
    auth(token)
    if not num.startswith('CT'):
        raise HTTPException(400, '不是采购退货单')
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM sale_orders WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '退货单不存在')
        _open_periods(c, head['mdate'])
        for it in c.execute('SELECT pid,qty,price FROM sale_items WHERE num=?', (num,)):
            stock_add(c.cursor(), it['pid'], head['wid'], it['qty'], it['price'], 1)
        c.execute('UPDATE suppliers SET money=money+? WHERE name=?', (head['total'], head['customer'].removeprefix('采购退货:')))
        c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        c.execute('DELETE FROM sale_items WHERE num=?', (num,))
        c.execute('DELETE FROM sale_orders WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}


# ---------- 收付款 ----------
class PayReq(BaseModel):
    mdate: str; partner: str; amount: float; way: str = '现金'; memo: str = ''

@app.post('/api/payment')
def payment_add(req: PayReq, token: str = ''):
    return _partner_payment(req, auth(token), '收款单')

@app.post('/api/receipt')
def receipt_add(req: PayReq, token: str = ''):
    return _partner_payment(req, auth(token), '付款单')


def _partner_payment(req, user, btype):
    if not math.isfinite(req.amount) or req.amount <= 0:
        raise HTTPException(400, '金额必须大于零')
    table = 'customers' if btype == '收款单' else 'suppliers'
    with DB_LOCK, closing(db()) as c:
        num = new_num(BANK_PREFIX[btype])
        _open_periods(c, req.mdate)
        if not c.execute('UPDATE ' + table + ' SET money=money-? WHERE name=?', (req.amount, req.partner)).rowcount:
            raise HTTPException(400, '往来单位不存在')
        c.execute("INSERT INTO bank_bills(num,mdate,btype,account,partner,amount,way,memo,operator) VALUES(?,?,?,'',?,?,?,?,?)",
                  (num, req.mdate, btype, req.partner, req.amount, req.way, req.memo, user['username']))
        c.commit()
    return {'ok': 1, 'num': num}

# ---------- 易特 jxc 迁移 ----------
class MigReq(BaseModel):
    server: str = '127.0.0.1,8888'; database: str = 'jxc'
    user: str = 'sa'; password: str = ''
    what: list[str] = ['products', 'customers', 'suppliers']

@app.post('/api/migrate')
def migrate(req: MigReq, token: str = ''):
    auth(token)
    import pymssql
    try:
        src = pymssql.connect(server=req.server.split(',')[0],
                              port=int(req.server.split(',')[1]) if ',' in req.server else 1433,
                              user=req.user, password=req.password, database=req.database, charset='utf8')
    except Exception as e:
        raise HTTPException(400, '连接易特数据库失败: %s' % e)
    cur = src.cursor()
    dst = db()
    stats = {}
    def upsert(table, key, cols, vals):
        r = dst.execute('SELECT 1 FROM %s WHERE %s=?' % (table, key), (vals[0],)).fetchone()
        if not r:
            dst.execute('INSERT INTO %s(%s) VALUES(%s)' % (table, ','.join(cols), ','.join(['?'] * len(cols))), vals)
            return 1
        return 0
    try:
        if 'products' in req.what:
            cur.execute("SELECT p_code, ISNULL(p_name,''), ISNULL(p_pym,''), ISNULL(p_sort,''), ISNULL(p_int2,''), ISNULL(p_inprice,0), ISNULL(p_saleprice1,0), ISNULL(p_lowprice,0), ISNULL(p_supplier,'') FROM Product WHERE ISNULL(p_stop,'')<>'1'")
            n = 0
            for row in cur.fetchall():
                code = row[0] or ('SP%03d' % (n + 1))
                vals = [code, row[1], row[2], row[3], row[4], float(row[5] or 0), float(row[6] or 0), float(row[7] or 0), row[8], 0, '']
                n += upsert('products', 'code', ['code','name','pym','sort','spec','price_in','price_sale','price_min','supplier','stop','memo'], vals)
            stats['商品'] = n
        if 'customers' in req.what:
            cur.execute("SELECT ISNULL(c_name,''),ISNULL(c_allname,''),ISNULL(c_person,''),ISNULL(c_phone,''),ISNULL(c_mobile,''),ISNULL(c_add,''),ISNULL(c_money,0) FROM Customer WHERE ISNULL(c_stop,'')<>'1'")
            n = 0
            for row in cur.fetchall():
                if not row[0]: continue
                vals = [row[0], row[1], row[2], row[3], row[4], row[5], float(row[6] or 0), 0, '']
                n += upsert('customers', 'name', ['name','allname','person','phone','mobile','address','money','stop','memo'], vals)
            stats['客户'] = n
        if 'suppliers' in req.what:
            cur.execute("SELECT ISNULL(s_name,''),ISNULL(s_allname,''),ISNULL(s_person,''),ISNULL(s_phone,''),ISNULL(s_mobile,''),ISNULL(s_add,''),ISNULL(s_money,0) FROM Supplier WHERE ISNULL(s_stop,'')<>'1'")
            n = 0
            for row in cur.fetchall():
                if not row[0]: continue
                vals = [row[0], row[1], row[2], row[3], row[4], row[5], float(row[6] or 0), 0, '']
                n += upsert('suppliers', 'name', ['name','allname','person','phone','mobile','address','money','stop','memo'], vals)
            stats['供应商'] = n
        dst.commit()
    finally:
        src.close(); dst.close()
    return {'stats': stats, 'msg': '迁移完成(已存在的不重复导入)'}



# ==================== 打印模板 ====================
import json as _json

def _ensure_print_templates():
    with DB_LOCK:
        c = db()
        c.execute('''CREATE TABLE IF NOT EXISTS print_templates(
            id INTEGER PRIMARY KEY AUTOINCREMENT, btype TEXT, name TEXT,
            layout TEXT, is_default INTEGER DEFAULT 0)''')
        if not c.execute("SELECT 1 FROM print_templates WHERE btype='sale'").fetchone():
            c.execute("INSERT INTO print_templates(btype,name,layout,is_default) VALUES('sale','标准销售出库单',?,1)",
                      (_json.dumps(_default_sale_tpl(), ensure_ascii=False),))
        if not c.execute("SELECT 1 FROM print_templates WHERE btype='purchase'").fetchone():
            c.execute("INSERT INTO print_templates(btype,name,layout,is_default) VALUES('purchase','标准采购入库单',?,1)",
                      (_json.dumps(_default_purchase_tpl(), ensure_ascii=False),))
        if not c.execute("SELECT 1 FROM print_templates WHERE btype='sale_ship'").fetchone():
            c.execute("INSERT INTO print_templates(btype,name,layout,is_default) VALUES('sale_ship','销售发货单(无价格)',?,1)",
                      (_json.dumps(_default_sale_ship_tpl(), ensure_ascii=False),))
        c.commit(); c.close()

def _default_sale_tpl():
    return {'page': {'w': 760, 'h': 1040},
        'fields': [
            {'type': 'text', 'text': '销售出库单', 'x': 300, 'y': 20, 'size': 22, 'bold': 1, 'w': 160},
            {'type': 'text', 'text': '单号:{num}    日期:{mdate}', 'x': 40, 'y': 72, 'size': 12, 'w': 400},
            {'type': 'text', 'text': '客户:{customer}    经手人:{keyman}    付款方式:{paytype}', 'x': 40, 'y': 96, 'size': 12, 'w': 560},
            {'type': 'table', 'x': 40, 'y': 130, 'w': 680,
             'columns': [
                {'key': 'pcode', 'title': '编码', 'w': 90},
                {'key': 'pname', 'title': '商品名称', 'w': 200},
                {'key': 'unit', 'title': '单位', 'w': 50},
                {'key': 'qty', 'title': '数量', 'w': 70},
                {'key': 'price', 'title': '单价', 'w': 80},
                {'key': 'discont', 'title': '折扣%', 'w': 60},
                {'key': 'total', 'title': '金额', 'w': 90}]},
            {'type': 'text', 'text': '合计金额: {total}    已收金额: {paid}', 'x': 40, 'y': 480, 'size': 14, 'bold': 1, 'w': 400},
            {'type': 'text', 'text': '备注: {memo}', 'x': 40, 'y': 510, 'size': 12, 'w': 500},
            {'type': 'text', 'text': '操作员:{operator}        客户签名:______________', 'x': 40, 'y': 560, 'size': 12, 'w': 500}]}

def _default_sale_ship_tpl():
    return {'page': {'w': 760, 'h': 1040},
        'fields': [
            {'type': 'text', 'text': '销 售 发 货 单', 'x': 280, 'y': 20, 'size': 22, 'bold': 1, 'w': 220},
            {'type': 'text', 'text': '单号:{num}    日期:{mdate}', 'x': 40, 'y': 72, 'size': 12, 'w': 400},
            {'type': 'text', 'text': '客户:{customer}    联系人:{contact}    手机:{mobile}', 'x': 40, 'y': 96, 'size': 12, 'w': 600},
            {'type': 'table', 'x': 40, 'y': 130, 'w': 680,
             'columns': [
                {'key': 'pcode', 'title': '编码', 'w': 100},
                {'key': 'pname', 'title': '商品名称', 'w': 250},
                {'key': 'unit', 'title': '单位', 'w': 60},
                {'key': 'spec', 'title': '规格', 'w': 100},
                {'key': 'qty', 'title': '数量', 'w': 100},
                {'key': 'memo', 'title': '备注', 'w': 90}]},
            {'type': 'text', 'text': '备注: {memo}', 'x': 40, 'y': 480, 'size': 12, 'w': 500},
            {'type': 'text', 'text': '发货人:{operator}        客户签收:______________', 'x': 40, 'y': 530, 'size': 12, 'w': 560}]}

def _default_purchase_tpl():
    return {'page': {'w': 760, 'h': 1040},
        'fields': [
            {'type': 'text', 'text': '采购入库单', 'x': 300, 'y': 20, 'size': 22, 'bold': 1, 'w': 160},
            {'type': 'text', 'text': '单号:{num}    日期:{mdate}', 'x': 40, 'y': 72, 'size': 12, 'w': 400},
            {'type': 'text', 'text': '供应商:{supplier}    经手人:{keyman}    付款方式:{paytype}', 'x': 40, 'y': 96, 'size': 12, 'w': 560},
            {'type': 'table', 'x': 40, 'y': 130, 'w': 680,
             'columns': [
                {'key': 'pcode', 'title': '编码', 'w': 90},
                {'key': 'pname', 'title': '商品名称', 'w': 220},
                {'key': 'unit', 'title': '单位', 'w': 50},
                {'key': 'qty', 'title': '数量', 'w': 80},
                {'key': 'price', 'title': '进价', 'w': 90},
                {'key': 'total', 'title': '金额', 'w': 110}]},
            {'type': 'text', 'text': '合计金额: {total}    已付金额: {paid}', 'x': 40, 'y': 480, 'size': 14, 'bold': 1, 'w': 400},
            {'type': 'text', 'text': '备注: {memo}', 'x': 40, 'y': 510, 'size': 12, 'w': 500},
            {'type': 'text', 'text': '操作员:{operator}        供应商签名:______________', 'x': 40, 'y': 560, 'size': 12, 'w': 500}]}

_ensure_print_templates()

class TplReq(BaseModel):
    btype: str; name: str; layout: str; is_default: int = 0

@app.get('/api/templates')
def tpl_list(btype: str = '', token: str = ''):
    auth(token)
    c = db()
    if btype:
        rows = [dict(r) for r in c.execute('SELECT * FROM print_templates WHERE btype=? ORDER BY id', (btype,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT * FROM print_templates ORDER BY id')]
    c.close()
    return rows

@app.get('/api/templates/default/{btype}')
def tpl_default(btype: str, token: str = ''):
    auth(token)
    c = db()
    row = c.execute('SELECT * FROM print_templates WHERE btype=? ORDER BY is_default DESC, id LIMIT 1', (btype,)).fetchone()
    c.close()
    if not row: raise HTTPException(404, '该单据类型无模板')
    d = dict(row)
    d['layout'] = _json.loads(d['layout'])
    return d

@app.post('/api/templates')
def tpl_add(req: TplReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if req.is_default:
            c.execute('UPDATE print_templates SET is_default=0 WHERE btype=?', (req.btype,))
        c.execute('INSERT INTO print_templates(btype,name,layout,is_default) VALUES(?,?,?,?)',
                  (req.btype, req.name, req.layout, req.is_default))
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/templates/{tid}')
def tpl_upd(tid: int, req: TplReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if req.is_default:
            c.execute('UPDATE print_templates SET is_default=0 WHERE btype=?', (req.btype,))
        c.execute('UPDATE print_templates SET btype=?,name=?,layout=?,is_default=? WHERE id=?',
                  (req.btype, req.name, req.layout, req.is_default, tid))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/templates/{tid}')
def tpl_del(tid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM print_templates WHERE id=?', (tid,))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 第三阶段: 报表中心/分类/公司信息/权限 ====================

def _ensure_phase3():
    with DB_LOCK:
        c = db()
        c.execute('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)')
        if 'perms' not in {r[1] for r in c.execute('PRAGMA table_info(users)')}:
            c.execute("ALTER TABLE users ADD COLUMN perms TEXT DEFAULT '{}'")
        c.commit(); c.close()

_ensure_phase3()

class CompanyReq(BaseModel):
    name: str = ''; address: str = ''; phone: str = ''
    bank: str = ''; banknum: str = ''; taxnum: str = ''; footer: str = ''
    province: str = ''; city: str = ''; town: str = ''; person: str = ''

@app.get('/api/company')
def company_get(token: str = ''):
    auth(token)
    c = db()
    rows = {r['key']: r['value'] for r in c.execute('SELECT key,value FROM settings')}
    c.close()
    return rows

@app.post('/api/company')
def company_set(req: CompanyReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        for k, v in [('company_name', req.name), ('company_addr', req.address),
                     ('company_phone', req.phone), ('company_bank', req.bank),
                     ('company_banknum', req.banknum), ('company_taxnum', req.taxnum),
                     ('company_footer', req.footer), ('company_province', req.province),
                     ('company_city', req.city), ('company_town', req.town),
                     ('company_person', req.person)]:
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, v, v))
        c.commit(); c.close()
    return {'ok': 1}

class CatReq(BaseModel):
    name: str

@app.get('/api/categories')
def cat_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM categories ORDER BY id')]
    c.close()
    return rows

@app.post('/api/categories')
def cat_add(req: CatReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM categories WHERE name=?', (req.name,)).fetchone():
            c.close(); raise HTTPException(400, '分类已存在')
        c.execute('INSERT INTO categories(name) VALUES(?)', (req.name,))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/categories/{cid}')
def cat_del(cid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM categories WHERE id=?', (cid,))
        c.commit(); c.close()
    return {'ok': 1}

class PermsReq(BaseModel):
    perms: dict

@app.put('/api/users/{uid}/perms')
def users_perms(uid: int, req: PermsReq, token: str = ''):
    u = auth(token)
    if not u.get('is_admin'): raise HTTPException(400, '仅管理员可设置权限')
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT is_admin,perms FROM users WHERE id=?', (uid,))
        if not row or row[0]:
            raise HTTPException(400, '请选择普通操作员')
        if 'production' not in req.perms:
            old = json.loads(row[1] or '{}')
            if 'production' in old:
                req.perms['production'] = old['production']
        access.validate(c, req.perms.get('production', {}))
        c.execute('UPDATE users SET perms=? WHERE id=?', (json.dumps(req.perms, ensure_ascii=False), uid))
        c.commit()
    return {'ok': 1}

@app.get('/api/report/sales_summary')
def report_sales(token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    c = db()
    sql = """SELECT mdate, COUNT(*) AS bills, SUM(total) AS amount, SUM(paid) AS paid,
             SUM(total+COALESCE(freight,0)+COALESCE(misc_fee,0)-COALESCE(discount,0)-paid) AS owe
             FROM trade_sales WHERE 1=1"""
    args = []
    if d1: sql += ' AND mdate>=?'; args.append(d1)
    if d2: sql += ' AND mdate<=?'; args.append(d2)
    rows = [dict(r) for r in c.execute(sql + ' GROUP BY mdate ORDER BY mdate DESC', args)]
    c.close()
    return rows

@app.get('/api/report/product_rank')
def report_rank(token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    c = db()
    sql = "SELECT si.pcode, si.pname, SUM(si.qty) AS qty, SUM(si.total) AS amount FROM trade_sale_items si JOIN trade_sales so ON si.num=so.num WHERE 1=1"
    args = []
    if d1: sql += ' AND so.mdate>=?'; args.append(d1)
    if d2: sql += ' AND so.mdate<=?'; args.append(d2)
    rows = [dict(r) for r in c.execute(sql + ' GROUP BY si.pcode, si.pname ORDER BY amount DESC', args)]
    c.close()
    return rows

@app.get('/api/report/profit')
def report_profit(token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    c = db()
    sql = "SELECT so.mdate, si.pname, si.qty, si.price, si.total, COALESCE(p.price_in,0) AS price_in, si.qty*COALESCE(p.price_in,0) AS cost, si.total - si.qty*COALESCE(p.price_in,0) AS profit FROM trade_sale_items si JOIN trade_sales so ON si.num=so.num LEFT JOIN products p ON si.pid=p.id WHERE 1=1"
    args = []
    if d1: sql += ' AND so.mdate>=?'; args.append(d1)
    if d2: sql += ' AND so.mdate<=?'; args.append(d2)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY so.mdate DESC', args)]
    c.close()
    return rows

@app.get('/api/report/customer_account')
def report_customer(token: str = '', customer: str = ''):
    auth(token)
    with closing(db()) as c:
        rows, opening = trade_ledger.window(c, 'customer', customer)
        for r in rows:
            r['customer'] = r['partner']
        s = trade_ledger.totals(rows, sum(opening.values()))
        return {'rows': rows, 'total': s['payable'], 'paid': s['paid'], 'owe': s['total_owed']}

@app.get('/api/report/inventory_summary')
def report_inventory(token: str = ''):
    auth(token)
    c = db()
    sql = """SELECT p.code,p.name,p.sort,p.unit,COALESCE(SUM(s.qty),0) AS qty,
             COALESCE(SUM(s.qty*s.price),0) AS amount,
             COALESCE((SELECT SUM(i.qty) FROM trade_sale_items i JOIN trade_sales o ON i.num=o.num WHERE i.pid=p.id),0) AS sold,
             COALESCE((SELECT SUM(i.qty) FROM purchase_items i JOIN trade_purchases o ON i.num=o.num WHERE i.pid=p.id),0)
             - COALESCE((SELECT SUM(i.qty) FROM sale_items i JOIN trade_purchases o ON i.num=o.num
                         WHERE i.pid=p.id AND o.num LIKE 'CT%'),0) AS bought
             FROM products p LEFT JOIN stock s ON s.pid=p.id WHERE p.stop=0 GROUP BY p.id ORDER BY p.code"""
    rows = [dict(r) for r in c.execute(sql)]
    c.close()
    return rows



# ==================== 第四阶段: 订单流/生产/MRP/改密码 ====================

def _ensure_phase4():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS sale_porders(
            num TEXT PRIMARY KEY, mdate TEXT, customer TEXT, wid INTEGER,
            keyman TEXT, total REAL DEFAULT 0, memo TEXT DEFAULT '', operator TEXT,
            status TEXT DEFAULT '待出库', makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS sale_porder_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL, total REAL, sort INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS purchase_porders(
            num TEXT PRIMARY KEY, mdate TEXT, supplier TEXT, wid INTEGER,
            keyman TEXT, total REAL DEFAULT 0, memo TEXT DEFAULT '', operator TEXT,
            status TEXT DEFAULT '待入库', makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS purchase_porder_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL, total REAL, sort INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS boms(
            id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, mid INTEGER,
            qty REAL DEFAULT 1, UNIQUE(pid, mid));
        CREATE TABLE IF NOT EXISTS productions(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, mdate TEXT,
            ptype TEXT, pid INTEGER, wid INTEGER, qty REAL, memo TEXT DEFAULT '',
            operator TEXT, makedate TEXT DEFAULT (datetime('now','localtime')));
        ''')
        c.commit(); c.close()

_ensure_phase4()

# ---------- 修改自己的密码 ----------
class PwdReq(BaseModel):
    old: str; new: str

@app.post('/api/changepassword')
def changepassword(req: PwdReq, token: str = ''):
    username = auth(token)['username']
    with closing(db()) as conn:
        row = conn.execute('SELECT id,password FROM users WHERE username=? AND stop=0', (username,)).fetchone()
    if not row or not credentials.verify(username, row['password'], req.old)[0]:
        raise HTTPException(400, '原密码错误')
    if req.old == req.new:
        raise HTTPException(400, '新密码不能与原密码相同')
    new_hash = _new_hash(req.new)
    with DB_LOCK, closing(db()) as conn:
        current = _locked_row(conn, 'SELECT password FROM users WHERE id=? AND username=? AND stop=0', (row['id'], username))
        if not current or current['password'] != row['password']:
            raise HTTPException(409, '账号已变更，请重新登录')
        conn.execute('UPDATE users SET password=? WHERE id=?', (new_hash, row['id']))
        conn.execute('DELETE FROM auth_tokens WHERE username=?', (username,))
        conn.commit()
    return {'ok': 1}


# ---------- 订单通用 ----------
class POrderItem(BaseModel):
    pid: int; qty: float; price: float
class POrderReq(BaseModel):
    mdate: str; partner: str; wid: int; keyman: str = ''; memo: str = ''; items: list[POrderItem]

def _porder_add(table, itable, prefix, partner_col, req, user, status):
    if not req.items or any(not math.isfinite(i.qty) or i.qty <= 0 or
                            not math.isfinite(i.price) or i.price < 0 for i in req.items):
        raise HTTPException(400, '请检查订单数量和价格')
    num = new_num(prefix)
    with DB_LOCK:
        c = db()
        try:
            total = 0
            for it in req.items:
                total += round(it.qty * it.price, 2)
            cur = c.cursor()
            cur.execute("INSERT INTO %s(num,mdate,%s,wid,keyman,total,memo,operator,status) VALUES(?,?,?,?,?,?,?,?,?)" % (table, partner_col),
                        (num, req.mdate, req.partner, req.wid, req.keyman, round(total, 2), req.memo, user['username'], status))
            for it in req.items:
                cur.execute("INSERT INTO %s(num,pid,pcode,pname,qty,price,total) SELECT ?,?,p.code,p.name,?,?,? FROM products p WHERE p.id=?" % itable,
                            (num, it.pid, it.qty, it.price, round(it.qty * it.price, 2), it.pid))
                if cur.rowcount != 1:
                    raise HTTPException(400, '订单商品不存在')
            cur.execute("UPDATE %s SET pcode=(SELECT code FROM products WHERE id=%s.pid), pname=(SELECT name FROM products WHERE id=%s.pid) WHERE num=?" % (itable, itable, itable), (num,))
            c.commit()
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total, 2)}

def _porder_list(table, partner_col, token):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute("SELECT * FROM %s ORDER BY makedate DESC" % table)]
    c.close()
    return rows

def _porder_detail(table, itable, num, token):
    auth(token)
    c = db()
    head = c.execute("SELECT * FROM %s WHERE num=?" % table, (num,)).fetchone()
    if not head:
        c.close(); raise HTTPException(404, '不存在')
    items = [dict(r) for r in c.execute("SELECT * FROM %s WHERE num=?" % itable, (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

def _porder_del(table, itable, num, token):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT status FROM ' + table + ' WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '订单不存在')
        if head['status'] not in ('待入库', '待出库') or c.execute(
                'SELECT 1 FROM order_links WHERE order_num=?', (num,)).fetchone():
            raise HTTPException(409, '订单已转单，请先处理关联单据')
        c.execute("DELETE FROM %s WHERE num=?" % itable, (num,))
        c.execute("DELETE FROM %s WHERE num=?" % table, (num,))
        c.commit()
    return {'ok': 1}

# 采购订单
@app.get('/api/porder/purchase')
def porder_purchase_list(token: str = ''):
    return _porder_list('purchase_porders', 'supplier', token)
@app.get('/api/porder/purchase/{num}')
def porder_purchase_detail(num: str, token: str = ''):
    return _porder_detail('purchase_porders', 'purchase_porder_items', num, token)
@app.post('/api/porder/purchase')
def porder_purchase_add(req: POrderReq, token: str = ''):
    return _porder_add('purchase_porders', 'purchase_porder_items', 'CGD', 'supplier', req, auth(token), '待入库')
@app.delete('/api/porder/purchase/{num}')
def porder_purchase_del(num: str, token: str = ''):
    return _porder_del('purchase_porders', 'purchase_porder_items', num, token)

# 销售订单
@app.get('/api/porder/sale')
def porder_sale_list(token: str = ''):
    return _porder_list('sale_porders', 'customer', token)
@app.get('/api/porder/sale/{num}')
def porder_sale_detail(num: str, token: str = ''):
    return _porder_detail('sale_porders', 'sale_porder_items', num, token)
@app.post('/api/porder/sale')
def porder_sale_add(req: POrderReq, token: str = ''):
    return _porder_add('sale_porders', 'sale_porder_items', 'XSD', 'customer', req, auth(token), '待出库')
@app.delete('/api/porder/sale/{num}')
def porder_sale_del(num: str, token: str = ''):
    return _porder_del('sale_porders', 'sale_porder_items', num, token)

# 订单转单: 采购订单→采购入库
class ToBillReq(BaseModel):
    num: str; mdate: str


_ORDER_STATES = {'purchase': ('待入库', '已入库'), 'sale': ('待出库', '已出库')}


def _restore_order(c, kind, num):
    link = c.execute('SELECT order_num FROM order_links WHERE bill_num=? AND kind=?', (num, kind)).fetchone()
    if not link:
        return
    waiting, done = _ORDER_STATES[kind]
    changed = c.execute(f'UPDATE {kind}_porders SET status=? WHERE num=? AND status=?',
                        (waiting, link['order_num'], done))
    if changed.rowcount != 1:
        raise HTTPException(409, '来源订单状态异常，请核对后再删除')
    c.execute('DELETE FROM order_links WHERE bill_num=?', (num,))


def _convert_order(kind, req, user):
    waiting, done = _ORDER_STATES[kind]
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, f'SELECT * FROM {kind}_porders WHERE num=?', (req.num,))
        if not head:
            raise HTTPException(404, '订单不存在')
        if head['status'] != waiting or c.execute(
                'SELECT 1 FROM order_links WHERE order_num=?', (req.num,)).fetchone():
            raise HTTPException(409, '该订单已转单')
        items = [dict(i) for i in c.execute(
            f'SELECT pid,qty,price FROM {kind}_porder_items WHERE num=? ORDER BY id', (req.num,))]
        if not items or not math.isclose(sum(round(i['qty'] * i['price'], 2) for i in items),
                                          head['total'], abs_tol=0.001):
            raise HTTPException(409, '订单明细不完整，请核对原单')
        data = dict(mdate=req.mdate, wid=head['wid'], keyman=head['keyman'] or '',
                    memo=f'由订单 {req.num} 转入 | 订单{req.num}', items=items)
        if kind == 'purchase':
            num = _reserve_number(c, 'CG')
            total = _insert_purchase(c, PurchaseReq(supplier=head['supplier'], **data), user, num)
        else:
            num = _reserve_number(c, 'XS')
            total = _insert_sale(c, SaleReq(customer=head['customer'], **data), user, num)
        c.execute('INSERT INTO order_links(order_num, bill_num, kind) VALUES(?,?,?)', (req.num, num, kind))
        c.execute(f'UPDATE {kind}_porders SET status=? WHERE num=?', (done, req.num))
        c.commit()
    return {'billnum': num, 'total': total}


@app.post('/api/porder/purchase/tobill')
def porder_purchase_tobill(req: ToBillReq, token: str = ''):
    return _convert_order('purchase', req, auth(token))

# 订单转单: 销售订单→销售出库
@app.post('/api/porder/sale/tobill')
def porder_sale_tobill(req: ToBillReq, token: str = ''):
    return _convert_order('sale', req, auth(token))

# ---------- BOM ----------
class BomReq(BaseModel):
    pid: int; mid: int; qty: float = 1

@app.get('/api/bom/{pid}')
def bom_list(pid: int, token: str = ''):
    auth(token)
    c = db()
    minwid = c.execute('SELECT MIN(id) FROM warehouses').fetchone()[0] or 0
    rows = [dict(r) for r in c.execute(
        "SELECT b.id, b.mid, p.code AS mcode, p.name AS mname, p.unit, b.qty, COALESCE(s.qty,0) AS stock_qty "
        "FROM boms b JOIN products p ON b.mid=p.id LEFT JOIN stock s ON s.pid=b.mid AND s.wid=? WHERE b.pid=?", (minwid, pid))]
    c.close()
    return rows

@app.post('/api/bom')
def bom_add(req: BomReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if req.pid == req.mid:
            c.close(); raise HTTPException(400, '成品与材料相同')
        if c.execute('SELECT 1 FROM boms WHERE pid=? AND mid=?', (req.pid, req.mid)).fetchone():
            c.execute('UPDATE boms SET qty=? WHERE pid=? AND mid=?', (req.qty, req.pid, req.mid))
        else:
            c.execute('INSERT INTO boms(pid,mid,qty) VALUES(?,?,?)', (req.pid, req.mid, req.qty))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/bom/{bid}')
def bom_del(bid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM boms WHERE id=?', (bid,))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 生产入库/领料 ----------
class ProdReq(BaseModel):
    mdate: str; wid: int; pid: int; qty: float; memo: str = ''
    plan_num: str = ''
    dept: str = ''
    receiver: str = ''
    request_id: str = ''
    duplicate_confirmation: str = ''

@app.post('/api/production/in')
def production_in(req: ProdReq, token: str = ''):
    return production_in_batch(dict(mdate=req.mdate, wid=req.wid, dept=req.dept, memo=req.memo,
                                    plan_num=req.plan_num, items=[dict(pid=req.pid, qty=req.qty)]), token)

@app.post('/api/production/out')
def production_out(req: ProdReq, token: str = ''):
    return _submit_issue(auth(token), dict(req, items=[dict(pid=req.pid, qty=req.qty)]), 'single')

@app.get('/api/current_user')
def current_user(token: str = ''):
    user = auth(token)
    return {k: user[k] for k in ('username', 'realname', 'is_admin', 'perms')}


@app.get('/api/production_permissions')
def production_permissions(token: str = ''):
    return auth(token)['production']


@app.get('/api/production_pending')
def production_pending(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return access.pending_counts(c, user)


@app.get('/api/productions')
def productions_list(token: str = '', d1: str = '', d2: str = '', ptype: str = '', pending: bool = False,
                     mine: bool = False, num: str = '', awaiting: bool = False):
    user = auth(token)
    key = access.KEYS.get(ptype)
    if ptype and (not key or not user['production'][key]['read']):
        raise HTTPException(403, '没有该生产单据的查询权限')
    scope, args = access.condition(user, key, pending, mine)
    conds = [scope]
    if awaiting:
        conds.append("pr.audit='待审核'")
    if num.strip():
        conds.append('pr.num=?')
        args.append(num.strip().upper())
    elif not (pending or mine or awaiting):
        if d1: conds.append('substr(pr.mdate,1,10)>=?'); args.append(d1)
        if d2: conds.append('substr(pr.mdate,1,10)<=?'); args.append(d2)
    # The two worklists must include all lines of every document in their counts.
    limit = '' if pending or mine or awaiting or num.strip() else ' LIMIT 5000'
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT pr.*, p.code AS pcode, p.name AS pname, w.name AS warehouse, '
        'EXISTS(SELECT 1 FROM material_requisitions mr WHERE mr.production_num=pr.num) AS mobile_posted '
        'FROM productions pr LEFT JOIN products p ON pr.pid=p.id LEFT JOIN warehouses w ON pr.wid=w.id'
        + ' WHERE ' + ' AND '.join(conds) +
        ' ORDER BY pr.makedate DESC, pr.num DESC, pr.id' + limit, args)]
    dept_map = {int(r['id']): r['name'] for r in c.execute('SELECT id,name FROM departments')}
    for r in rows:
        r['actions'] = access.actions(user, r)
        r.pop('receipt_moves_hash', None)
        dv = r.get('dept')
        if dv is not None and str(dv).strip().isdigit() and int(dv) in dept_map:
            r['dept'] = dept_map[int(dv)]
    c.close()
    return rows

# ---------- MRP 运算 ----------
def _mrp_rows(c, pid, qty):
    # MRP: 成品需求 -> 按BOM展开材料需求 -> 对比库存 -> 缺料表
    demands = []
    if pid and qty:
        demands.append({'pid': pid, 'qty': qty, 'src': '手动计划'})
    else:
        rows = c.execute("SELECT i.pid, SUM(i.qty) AS qty, i.num AS src FROM sale_porder_items i JOIN sale_porders o ON i.num=o.num WHERE o.status='待出库' GROUP BY i.pid, i.num")
        for r in rows:
            demands.append({'pid': r['pid'], 'qty': r['qty'], 'src': '销售订单 ' + r['src']})
    result = {}
    for d in demands:
        bom = c.execute('SELECT mid, qty FROM boms WHERE pid=?', (d['pid'],)).fetchall()
        if not bom:
            result.setdefault(d['pid'], {'need': 0, 'src': []})
            result[d['pid']]['need'] += d['qty']
            result[d['pid']]['src'].append(d['src'] + '(无BOM,按成品计)')
        else:
            for b in bom:
                result.setdefault(b['mid'], {'need': 0, 'src': []})
                result[b['mid']]['need'] += b['qty'] * d['qty']
                result[b['mid']]['src'].append(d['src'])
    out = []
    for mid, v in result.items():
        p = c.execute('SELECT code, name, unit FROM products WHERE id=?', (mid,)).fetchone()
        stock_row = c.execute('SELECT COALESCE(SUM(qty),0) AS q FROM stock WHERE pid=?', (mid,)).fetchone()
        stock = stock_row['q']
        out.append({'pid': mid, 'code': p['code'] if p else '', 'name': p['name'] if p else '',
                    'unit': p['unit'] if p else '', 'need': v['need'], 'stock': stock,
                    'short': max(0, v['need'] - stock), 'src': '; '.join(v['src'])[:120]})
    out.sort(key=lambda x: -x['short'])
    return out

@app.get('/api/mrp')
def mrp_run(token: str = '', pid: int = 0, qty: float = 0):
    auth(token)
    c = db()
    out = _mrp_rows(c, pid, qty)
    c.close()
    return out

# ---------- MRP运算查询(历史) ----------
def _ensure_mrp_runs():
    with DB_LOCK:
        c = db()
        c.execute('''CREATE TABLE IF NOT EXISTS mrp_runs(
            num TEXT PRIMARY KEY, mdate TEXT, pid INTEGER DEFAULT 0, plan_qty REAL DEFAULT 0,
            note TEXT DEFAULT '', result TEXT DEFAULT '[]', operator TEXT,
            makedate TEXT DEFAULT (datetime('now','localtime')))''')
        c.commit(); c.close()

_ensure_mrp_runs()

class MrpSaveReq(BaseModel):
    pid: int = 0; qty: float = 0; note: str = ''

@app.post('/api/mrp/run')
def mrp_save(req: MrpSaveReq, token: str = ''):
    user = auth(token)
    num = new_num('MR')
    with DB_LOCK:
        c = db()
        out = _mrp_rows(c, req.pid, req.qty)
        cur = c.cursor()
        cur.execute('INSERT INTO mrp_runs(num,mdate,pid,plan_qty,note,result,operator) VALUES(?,?,?,?,?,?,?)',
                    (num, datetime.now().strftime('%Y-%m-%d'), req.pid, req.qty, req.note,
                     json.dumps(out, ensure_ascii=False), user['username']))
        c.commit(); c.close()
    _slog(user['username'], 'MRP运算', '保存 ' + num)
    return {'num': num, 'rows': out}

@app.get('/api/mrp/runs')
def mrp_runs_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT num,mdate,pid,plan_qty,note,operator,makedate FROM mrp_runs ORDER BY makedate DESC')]
    c.close()
    return rows

@app.get('/api/mrp/runs/{num}')
def mrp_runs_detail(num: str, token: str = ''):
    auth(token)
    c = db()
    row = c.execute('SELECT * FROM mrp_runs WHERE num=?', (num,)).fetchone()
    c.close()
    if not row: raise HTTPException(404, '不存在')
    d = dict(row)
    d['result'] = json.loads(row['result'] or '[]')
    return d

@app.delete('/api/mrp/runs/{num}')
def mrp_runs_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM mrp_runs WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 系统自检 ====================
@app.get('/api/selftest')
def selftest(token: str = ''):
    u = auth(token)
    checks = []
    checks.append({'item': '服务端运行', 'ok': True, 'msg': 'FastAPI 正常'})
    c = db()
    try:
        n = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        checks.append({'item': '数据库', 'ok': True, 'msg': 'SQLite 正常, 操作员 %d 人' % n})
    except Exception as e:
        checks.append({'item': '数据库', 'ok': False, 'msg': str(e)})
    row = c.execute('SELECT is_admin, perms FROM users WHERE username=?', (u['username'],)).fetchone()
    if row:
        is_admin = row['is_admin']
        perms = row['perms'] or '{}'
        checks.append({'item': '当前账号', 'ok': True,
                       'msg': u['username'] + ' (' + ('管理员' if is_admin else '普通操作员') + ')'})
        checks.append({'item': '权限数据', 'ok': True, 'msg': '存储值: ' + perms[:80]})
        if is_admin:
            checks.append({'item': '权限说明', 'ok': True, 'msg': '管理员不受权限限制, 权限勾选仅对普通操作员生效'})
        else:
            checks.append({'item': '权限说明', 'ok': True,
                           'msg': '普通操作员: 菜单按权限隐藏, API按权限拦截(403)'})
    else:
        checks.append({'item': '当前账号', 'ok': False, 'msg': '账号不存在'})
    c.close()
    return {'checks': checks, 'version': 'v2.3', 'you_are_admin': bool(u.get('is_admin'))}


# ==================== 批次1: 其它出入库/报损溢/银行账户体系 ====================

def _ensure_batch1():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS misc_stock(
            num TEXT PRIMARY KEY, mdate TEXT, btype TEXT, wid INTEGER,
            reason TEXT DEFAULT '', keyman TEXT, total REAL DEFAULT 0,
            operator TEXT, makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS misc_stock_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL, total REAL, sort INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS bank_accounts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE,
            balance REAL DEFAULT 0, stop INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS bank_bills(
            num TEXT PRIMARY KEY, mdate TEXT, btype TEXT,
            account TEXT DEFAULT '', account_to TEXT DEFAULT '',
            partner TEXT DEFAULT '', amount REAL DEFAULT 0,
            way TEXT DEFAULT '现金', memo TEXT DEFAULT '', operator TEXT,
            makedate TEXT DEFAULT (datetime('now','localtime')));
        ''')
        try:
            c.execute('SELECT memo FROM misc_stock_items LIMIT 1')
        except Exception:
            c.execute('ALTER TABLE misc_stock_items ADD COLUMN memo TEXT DEFAULT \'\'')
        if not c.execute('SELECT 1 FROM bank_accounts').fetchone():
            c.execute("INSERT INTO bank_accounts(name,balance) VALUES('现金账户',0)")
            c.execute("INSERT INTO bank_accounts(name,balance) VALUES('银行账户',0)")
        c.commit(); c.close()

_ensure_batch1()

MISC_TYPES = {'misc_in': ('其它入库', +1), 'misc_out': ('其它出库', -1),
              'baoyi': ('报溢', +1), 'baosun': ('报损', -1), 'scrt': ('生产退料', +1)}

class MiscItem(BaseModel):
    pid: int; qty: float; price: float = 0; memo: str = ''
class MiscReq(BaseModel):
    mdate: str; wid: int; reason: str = ''; keyman: str = ''; partner: str = ''; items: list[MiscItem]
    plan_num: Optional[str] = None

@app.get('/api/misc/{btype}')
def misc_list(btype: str, token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    c = db()
    conds, args = ['m.btype=?'], [info[0]]
    if d1: conds.append('substr(m.mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(m.mdate,1,10)<=?'); args.append(d2)
    rows = [dict(r) for r in c.execute(
        'SELECT m.*, w.name AS warehouse FROM misc_stock m LEFT JOIN warehouses w ON m.wid=w.id '
        'WHERE ' + ' AND '.join(conds) + ' ORDER BY m.makedate DESC LIMIT 5000', args)]
    c.close()
    return rows

@app.get('/api/misc/misc_in/items')
def misc_in_items(token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    c = db()
    conds, args = ["m.btype='其它入库'"], []
    if d1: conds.append('substr(m.mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(m.mdate,1,10)<=?'); args.append(d2)
    rows = [dict(r) for r in c.execute(
        'SELECT m.num, m.mdate, m.btype, m.wid, w.name AS warehouse, '
        'COALESCE(m.audit,\'已审核\') AS audit, m.reason, m.operator, '
        'i.pcode, i.pname, i.qty, i.price, i.total '
        'FROM misc_stock m JOIN misc_stock_items i ON m.num=i.num '
        'LEFT JOIN warehouses w ON m.wid=w.id WHERE ' + ' AND '.join(conds) +
        ' ORDER BY m.makedate DESC, i.sort', args)]
    c.close()
    return rows

@app.get('/api/misc/{btype}/{num}')
def misc_detail(btype: str, num: str, token: str = ''):
    auth(token)
    c = db()
    head = c.execute('SELECT * FROM misc_stock WHERE num=?', (num,)).fetchone()
    if not head:
        c.close(); raise HTTPException(404, '不存在')
    items = [dict(r) for r in c.execute('SELECT * FROM misc_stock_items WHERE num=?', (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

@app.post('/api/misc/{btype}')
def misc_add(btype: str, req: MiscReq, token: str = ''):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    bname, direction = info
    if not req.items: raise HTTPException(400, '明细为空')
    num = new_num({'misc_in': 'QTR', 'misc_out': 'QTC', 'baoyi': 'BY', 'baosun': 'BS', 'wailiao': 'WL', 'watui': 'WT', 'wairu': 'WR', 'scrt': 'TL'}[btype])
    pending = btype in ('misc_in', 'misc_out')
    audit = '待审核' if pending else '已审核'
    applied = 0 if pending else 1
    with DB_LOCK:
        c = db()
        try:
            plan = None
            if btype == 'scrt':
                plan = plans.lock(c, req.plan_num)
                plans.validate(c, plan, bname, req.wid, [dict(pid=i.pid, qty=i.qty) for i in req.items])
            cur = c.cursor()
            for it in req.items:
                if direction < 0:
                    row = cur.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (it.pid, req.wid)).fetchone()
                    if not row or row['qty'] < it.qty:
                        raise HTTPException(400, '库存不足 (商品ID %s)' % it.pid)
            total = 0
            for it in req.items:
                total += round(it.qty * it.price, 2)
            cur.execute('INSERT INTO misc_stock(num,mdate,btype,wid,reason,keyman,total,operator,partner,audit,stock_applied) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (num, req.mdate, bname, req.wid, req.reason, req.keyman, round(total, 2), user['username'], req.reason, audit, applied))
            for it in req.items:
                cur.execute('INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?',
                            (num, it.pid, it.qty, it.price, round(it.qty * it.price, 2), it.memo, it.pid))
                if not pending:
                    stock_add(cur, it.pid, req.wid, it.qty, it.price, direction)
                    cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                                (num, bname, it.pid, req.wid, it.qty, it.price, direction, user['username']))
            cur.execute('UPDATE misc_stock_items SET pcode=(SELECT code FROM products WHERE id=misc_stock_items.pid), pname=(SELECT name FROM products WHERE id=misc_stock_items.pid) WHERE num=?', (num,))
            if plan:
                c.execute('UPDATE misc_stock SET plan_num=? WHERE num=?', (plan['num'], num))
                plans.refresh(c, plan)
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total, 2), 'audit': audit}

@app.put('/api/misc/{btype}/{num}')
def misc_upd(btype: str, num: str, req: MiscReq, token: str = ''):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    bname, direction = info
    if not req.items: raise HTTPException(400, '明细为空')
    with DB_LOCK:
        c = db(); cur = c.cursor()
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            c.close(); raise HTTPException(404, '单据不存在')
        old_audit = head['audit'] or '已审核'
        old_applied = int(head['stock_applied'] or 0) == 1
        if btype in ('misc_in', 'misc_out') and old_audit == '已审核':
            c.close(); raise HTTPException(400, '已审核单据请先反审后再修改')
        old_wid = int(head['wid'])
        old_items = [dict(r) for r in c.execute('SELECT pid,qty,price FROM misc_stock_items WHERE num=?', (num,))]
        try:
            if btype == 'scrt':
                plan_num = head['plan_num'] if req.plan_num is None else req.plan_num.strip()
                if head['plan_num'] and plan_num != head['plan_num']:
                    raise HTTPException(409, '已关联的退料单不能改换计划，请先撤销原退料')
                plan = plans.lock(c, plan_num)
                plans.validate(c, plan, bname, req.wid, [dict(pid=i.pid, qty=i.qty) for i in req.items])
                if old_applied:
                    _check_outgoing(c, old_wid, old_items)
            # 只有已实际影响库存的旧单才回冲
            if old_applied:
                for it in old_items:
                    stock_add(cur, int(it['pid']), old_wid, float(it['qty']), float(it.get('price') or 0), -direction)
            if direction < 0 and not (btype == 'misc_in'):
                for it in req.items:
                    row = c.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (int(it.pid), int(req.wid))).fetchone()
                    have = float(row['qty']) if row else 0
                    if have < float(it.qty):
                        pm = c.execute('SELECT name FROM products WHERE id=?', (int(it.pid),)).fetchone()
                        raise HTTPException(400, '库存不足: ' + (pm['name'] if pm else str(it.pid)) + ' (现有 ' + str(have) + ', 需 ' + str(it.qty) + ')')
            total = 0
            for it in req.items:
                total += float(it.qty) * float(it.price or 0)
            new_pending = btype in ('misc_in', 'misc_out')
            new_audit = '待审核' if new_pending else (old_audit or '已审核')
            new_applied = 0 if new_pending else 1
            cur.execute('UPDATE misc_stock SET mdate=?,wid=?,reason=?,keyman=?,total=?,partner=?,audit=?,stock_applied=? WHERE num=?',
                        (req.mdate, int(req.wid), req.reason, req.keyman, round(total, 2), req.reason, new_audit, new_applied, num))
            cur.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
            cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            for it in req.items:
                cur.execute('INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?',
                            (num, int(it.pid), float(it.qty), float(it.price or 0), round(float(it.qty)*float(it.price or 0), 2), it.memo, int(it.pid)))
                if not new_pending:
                    stock_add(cur, int(it.pid), int(req.wid), float(it.qty), float(it.price or 0), direction)
                    cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                                (num, bname, int(it.pid), int(req.wid), float(it.qty), float(it.price or 0), direction, user['username']))
            if btype == 'scrt' and plan:
                c.execute('UPDATE misc_stock SET plan_num=? WHERE num=?', (plan['num'], num))
                plans.refresh(c, plan)
            c.commit(); c.close()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
    return {'ok': 1, 'num': num, 'total': round(total, 2), 'audit': new_audit}

@app.post('/api/misc/{btype}/{num}/audit')
def misc_audit(btype: str, num: str, req: dict, token: str = ''):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    if btype not in ('misc_in', 'misc_out'):
        raise HTTPException(400, '仅其它入库/其它出库使用审核库存')
    bname, direction = info
    status = (req or {}).get('status') or '已审核'
    with DB_LOCK:
        c = db(); cur = c.cursor()
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            c.close(); raise HTTPException(404, '单据不存在')
        items = [dict(r) for r in c.execute('SELECT pid,qty,price FROM misc_stock_items WHERE num=?', (num,))]
        old_audit = head['audit'] or '待审核'
        applied = int(head['stock_applied'] or 0) == 1
        try:
            if old_audit == '已审核' and status != '已审核':
                # 反审：按原方向反向回冲
                if applied:
                    if direction > 0:
                        for it in items:
                            srow = c.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (int(it['pid']), int(head['wid']))).fetchone()
                            have = float(srow['qty']) if srow else 0
                            if have < float(it['qty']):
                                pm = c.execute('SELECT name FROM products WHERE id=?', (int(it['pid']),)).fetchone()
                                raise HTTPException(400, '库存不足，无法反审: ' + (pm['name'] if pm else str(it['pid'])) + ' (现有 ' + str(have) + ', 需 ' + str(it['qty']) + ')')
                    for it in items:
                        stock_add(cur, int(it['pid']), int(head['wid']), float(it['qty']), float(it.get('price') or 0), -direction)
                cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
                cur.execute('UPDATE misc_stock SET stock_applied=0 WHERE num=?', (num,))
            elif old_audit != '已审核' and status == '已审核':
                # 审核：出库先校验可用库存
                if direction < 0:
                    for it in items:
                        srow = c.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (int(it['pid']), int(head['wid']))).fetchone()
                        have = float(srow['qty']) if srow else 0
                        if have < float(it['qty']):
                            pm = c.execute('SELECT name FROM products WHERE id=?', (int(it['pid']),)).fetchone()
                            raise HTTPException(400, '库存不足，无法审核: ' + (pm['name'] if pm else str(it['pid'])) + ' (现有 ' + str(have) + ', 需 ' + str(it['qty']) + ')')
                for it in items:
                    stock_add(cur, int(it['pid']), int(head['wid']), float(it['qty']), float(it.get('price') or 0), direction)
                    cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                                (num, bname, int(it['pid']), int(head['wid']), float(it['qty']), float(it.get('price') or 0), direction, user['username']))
                cur.execute('UPDATE misc_stock SET stock_applied=1 WHERE num=?', (num,))
            cur.execute('UPDATE misc_stock SET audit=?, auditor=? WHERE num=?', (status, user['realname'], num))
            c.commit(); c.close()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
    return {'ok': 1}

@app.delete('/api/misc/{btype}/{num}')
def misc_del(btype: str, num: str, token: str = ''):
    auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    direction = info[1]
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT wid, audit, plan_num, COALESCE(stock_applied,1) AS stock_applied FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            c.close(); raise HTTPException(404, '不存在')
        if _ctx_web_user.get():
            _check_pending_delete(head)
            _check_unposted(c, num, head['stock_applied'])
        if btype in ('misc_in', 'misc_out') and (head['audit'] or '已审核') == '已审核':
            c.close(); raise HTTPException(400, '已审核单据请先反审后再删除')
        items = c.execute('SELECT pid,qty,price FROM misc_stock_items WHERE num=?', (num,)).fetchall()
        plan = plans.lock(c, head['plan_num'])
        cur = c.cursor()
        if int(head['stock_applied'] or 0) == 1:
            if btype == 'scrt':
                _check_outgoing(c, head['wid'], [dict(it) for it in items])
            for it in items:
                stock_add(cur, it['pid'], head['wid'], it['qty'], it['price'], -direction)
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
        cur.execute('DELETE FROM misc_stock WHERE num=?', (num,))
        plans.refresh(c, plan)
        c.commit(); c.close()
    return {'ok': 1}

class BankAcctReq(BaseModel):
    name: str; balance: float = 0; stop: int = 0
    person: str = ''; bankname: str = ''; accountno: str = ''; isdefault: int = 0

@app.get('/api/bank/accounts')
def bank_accounts(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM bank_accounts ORDER BY id')]
    c.close()
    return rows

@app.post('/api/bank/accounts')
def bank_accounts_add(req: BankAcctReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM bank_accounts WHERE name=?', (req.name,)).fetchone():
            c.close(); raise HTTPException(400, '账户名已存在')
        _dyn_insert(c, 'bank_accounts', req.dict())
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/bank/accounts/{bid}')
def bank_accounts_upd(bid: int, req: BankAcctReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        _dyn_update(c, 'bank_accounts', req.dict(), bid)
        c.commit(); c.close()
    return {'ok': 1}

class BankBillReq(BaseModel):
    mdate: str; btype: str; account: str; account_to: str = ''
    partner: str = ''; amount: float; way: str = '现金'; memo: str = ''

BANK_PREFIX = {'收款单': 'SK', '付款单': 'FK', '银行存款': 'CK', '银行取款': 'QK', '银行转账': 'ZZ'}

@app.post('/api/bank/bill')
def bank_bill_add(req: BankBillReq, token: str = ''):
    user = auth(token)
    if req.btype not in BANK_PREFIX: raise HTTPException(400, '未知单据类型')
    if req.amount <= 0: raise HTTPException(400, '金额必须大于0')
    num = new_num(BANK_PREFIX[req.btype])
    with DB_LOCK:
        c = db()
        try:
            _open_periods(c, req.mdate)
            def bal(name, delta):
                r = c.execute('SELECT id,balance FROM bank_accounts WHERE name=?', (name,)).fetchone()
                if not r: raise HTTPException(400, '账户 %s 不存在' % name)
                if r['balance'] + delta < 0: raise HTTPException(400, '账户 %s 余额不足' % name)
                c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r['id']))
            cur = c.cursor()
            if req.btype == '收款单':
                bal(req.account, +req.amount)
                r2 = c.execute('SELECT id,money FROM customers WHERE name=?', (req.partner,)).fetchone()
                if r2: c.execute('UPDATE customers SET money=money-? WHERE id=?', (req.amount, r2['id']))
            elif req.btype == '付款单':
                bal(req.account, -req.amount)
                r2 = c.execute('SELECT id,money FROM suppliers WHERE name=?', (req.partner,)).fetchone()
                if r2: c.execute('UPDATE suppliers SET money=money-? WHERE id=?', (req.amount, r2['id']))
            elif req.btype == '银行存款':
                bal(req.account, +req.amount)
            elif req.btype == '银行取款':
                bal(req.account, -req.amount)
            elif req.btype == '银行转账':
                bal(req.account, -req.amount)
                bal(req.account_to, +req.amount)
            cur.execute('INSERT INTO bank_bills(num,mdate,btype,account,account_to,partner,amount,way,memo,operator) VALUES(?,?,?,?,?,?,?,?,?,?)',
                        (num, req.mdate, req.btype, req.account, req.account_to, req.partner, req.amount, req.way, req.memo, user['username']))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

@app.get('/api/bank/bills')
def bank_bills(btype: str = '', token: str = ''):
    auth(token)
    c = db()
    if btype:
        rows = [dict(r) for r in c.execute('SELECT * FROM bank_bills WHERE btype=? ORDER BY makedate DESC', (btype,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT * FROM bank_bills ORDER BY makedate DESC')]
    c.close()
    return rows

@app.delete('/api/bank/bill/{num}')
def bank_bill_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT * FROM bank_bills WHERE num=?', (num,))
        if not row:
            c.close(); raise HTTPException(404, '不存在')
        _open_periods(c, row['mdate'])
        if row['btype'] not in BANK_PREFIX:
            raise HTTPException(409, '请从原业务单据删除此流水')
        def bal(name, delta):
            r2 = c.execute('SELECT id FROM bank_accounts WHERE name=?', (name,)).fetchone()
            if r2: c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r2['id']))
        if row['btype'] == '收款单':
            bal(row['account'], -row['amount'])
            r2 = c.execute('SELECT id FROM customers WHERE name=?', (row['partner'],)).fetchone()
            if r2: c.execute('UPDATE customers SET money=money+? WHERE id=?', (row['amount'], r2['id']))
        elif row['btype'] == '付款单':
            bal(row['account'], +row['amount'])
            r2 = c.execute('SELECT id FROM suppliers WHERE name=?', (row['partner'],)).fetchone()
            if r2: c.execute('UPDATE suppliers SET money=money+? WHERE id=?', (row['amount'], r2['id']))
        elif row['btype'] == '银行存款':
            bal(row['account'], -row['amount'])
        elif row['btype'] == '银行取款':
            bal(row['account'], +row['amount'])
        elif row['btype'] == '银行转账':
            bal(row['account'], +row['amount'])
            bal(row['account_to'], -row['amount'])
        c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

    # export 分支在补丁B中追加

# ==================== 批次2: 报价单/客户协议价/材料领用计划/委外加工 ====================

def _ensure_batch2():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS quote_orders(
            num TEXT PRIMARY KEY, mdate TEXT, customer TEXT, wid INTEGER,
            keyman TEXT, total REAL DEFAULT 0, memo TEXT DEFAULT '', operator TEXT,
            status TEXT DEFAULT '待下单', makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS quote_order_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, price REAL, total REAL, sort INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS customer_prices(
            id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT, pid INTEGER,
            price REAL, UNIQUE(customer, pid));
        CREATE TABLE IF NOT EXISTS material_plans(
            num TEXT PRIMARY KEY, mdate TEXT, wid INTEGER, pid INTEGER,
            plan_qty REAL, status TEXT DEFAULT '待领料', memo TEXT DEFAULT '',
            operator TEXT, makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS material_plan_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, num TEXT, pid INTEGER,
            pcode TEXT, pname TEXT, qty REAL, stock_qty REAL, sort INTEGER DEFAULT 0);
        ''')
        try:
            c.execute('SELECT partner FROM misc_stock LIMIT 1')
        except Exception:
            c.execute("ALTER TABLE misc_stock ADD COLUMN partner TEXT DEFAULT ''")
        c.commit(); c.close()

_ensure_batch2()

# ---------- 销售报价单 ----------
class QuoteItem(BaseModel):
    pid: int; qty: float; price: float
class QuoteReq(BaseModel):
    mdate: str; customer: str; wid: int; keyman: str = ''; memo: str = ''; items: list[QuoteItem]

@app.get('/api/quote')
def quote_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM quote_orders ORDER BY makedate DESC')]
    c.close()
    return rows

@app.get('/api/quote/{num}')
def quote_detail(num: str, token: str = ''):
    auth(token)
    c = db()
    head = c.execute('SELECT * FROM quote_orders WHERE num=?', (num,)).fetchone()
    if not head:
        c.close(); raise HTTPException(404, '不存在')
    items = [dict(r) for r in c.execute('SELECT * FROM quote_order_items WHERE num=?', (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

@app.post('/api/quote')
def quote_add(req: QuoteReq, token: str = ''):
    user = auth(token)
    num = new_num('BJ')
    with DB_LOCK:
        c = db()
        try:
            cur = c.cursor()
            total = sum(round(it.qty * it.price, 2) for it in req.items)
            cur.execute('INSERT INTO quote_orders(num,mdate,customer,wid,keyman,total,memo,operator) VALUES(?,?,?,?,?,?,?,?)',
                        (num, req.mdate, req.customer, req.wid, req.keyman, round(total, 2), req.memo, user['username']))
            for it in req.items:
                cur.execute('INSERT INTO quote_order_items(num,pid,pcode,pname,qty,price,total) SELECT ?,?,p.code,p.name,?,?,? FROM products p WHERE p.id=?',
                            (num, it.pid, it.qty, it.price, round(it.qty * it.price, 2), it.pid))
            cur.execute('UPDATE quote_order_items SET pcode=(SELECT code FROM products WHERE id=quote_order_items.pid), pname=(SELECT name FROM products WHERE id=quote_order_items.pid) WHERE num=?', (num,))
            c.commit()
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total, 2)}

@app.delete('/api/quote/{num}')
def quote_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM quote_order_items WHERE num=?', (num,))
        c.execute('DELETE FROM quote_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

class ToSaleReq(BaseModel):
    num: str; mdate: str

@app.post('/api/quote/tosale')
def quote_tosale(req: ToSaleReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM quote_orders WHERE num=?', (req.num,))
        if not head:
            raise HTTPException(404, '报价单不存在')
        if head['status'] != '待下单':
            raise HTTPException(409, '该报价单已下单')
        items = [dict(r) for r in c.execute('SELECT pid,qty,price FROM quote_order_items WHERE num=? ORDER BY id', (req.num,))]
        if not items or not math.isclose(sum(round(i['qty']*i['price'], 2) for i in items),
                                          head['total'], abs_tol=0.001):
            raise HTTPException(409, '报价明细不完整，请核对原单')
        sale = SaleReq(mdate=req.mdate, customer=head['customer'], wid=head['wid'],
                       keyman=head['keyman'] or '', memo='由报价单 ' + req.num + ' 转入', items=items)
        num = _reserve_number(c, 'XS')
        total = _insert_sale(c, sale, user, num)
        c.execute("UPDATE quote_orders SET status='已下单' WHERE num=?", (req.num,))
        c.commit()
    return {'billnum': num, 'total': total}

# ---------- 客户协议价 ----------
class CustPriceReq(BaseModel):
    customer: str; pid: int; price: float

@app.get('/api/custprice')
def custprice_list(customer: str = '', token: str = ''):
    auth(token)
    c = db()
    if customer:
        rows = [dict(r) for r in c.execute('SELECT cp.id, cp.customer, cp.pid, p.code, p.name, cp.price FROM customer_prices cp JOIN products p ON cp.pid=p.id WHERE cp.customer=? ORDER BY p.code', (customer,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT cp.id, cp.customer, cp.pid, p.code, p.name, cp.price FROM customer_prices cp JOIN products p ON cp.pid=p.id ORDER BY cp.customer, p.code')]
    c.close()
    return rows

@app.post('/api/custprice')
def custprice_set(req: CustPriceReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM customer_prices WHERE customer=? AND pid=?', (req.customer, req.pid)).fetchone():
            c.execute('UPDATE customer_prices SET price=? WHERE customer=? AND pid=?', (req.price, req.customer, req.pid))
        else:
            c.execute('INSERT INTO customer_prices(customer,pid,price) VALUES(?,?,?)', (req.customer, req.pid, req.price))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/custprice/{cid}')
def custprice_del(cid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM customer_prices WHERE id=?', (cid,))
        c.commit(); c.close()
    return {'ok': 1}

# 报价/订单自动使用客户协议价
@app.get('/api/custprice/get')
def custprice_get(customer: str, pid: int, token: str = ''):
    auth(token)
    c = db()
    row = c.execute('SELECT price FROM customer_prices WHERE customer=? AND pid=?', (customer, pid)).fetchone()
    c.close()
    return {'price': row['price'] if row else None}

# ---------- 材料领用计划 ----------
class MatPlanReq(BaseModel):
    mdate: str; wid: int; pid: int; qty: float; memo: str = ''

@app.post('/api/matplan')
def matplan_add(req: MatPlanReq, token: str = ''):
    user = auth(token)
    if not math.isfinite(req.qty) or req.qty <= 0:
        raise HTTPException(400, '生产数量必须大于零')
    with DB_LOCK:
        c = db()
        try:
            num = _reserve_number(c, 'JH')
            bom = c.execute('SELECT mid, qty FROM boms WHERE pid=?', (req.pid,)).fetchall()
            if not bom:
                raise HTTPException(400, '该成品没有BOM, 请先在产品BOM管理里设置')
            if not c.execute('SELECT 1 FROM warehouses WHERE id=? AND COALESCE(stop,0)=0', (req.wid,)).fetchone():
                raise HTTPException(400, '领料仓库不存在或已停用')
            cur = c.cursor()
            cur.execute('INSERT INTO material_plans(num,mdate,wid,pid,plan_qty,memo,operator) VALUES(?,?,?,?,?,?,?)',
                        (num, req.mdate, req.wid, req.pid, req.qty, req.memo, user['username']))
            for b in bom:
                need = b['qty'] * req.qty
                if not math.isfinite(need) or need <= 0:
                    raise HTTPException(400, '请核对 BOM 用量')
                srow = cur.execute('SELECT COALESCE(SUM(qty),0) AS q FROM stock WHERE pid=? AND wid=?', (b['mid'],req.wid)).fetchone()
                cur.execute('INSERT INTO material_plan_items(num,pid,qty,stock_qty) VALUES(?,?,?,?)',
                            (num, b['mid'], need, srow['q']))
            cur.execute('UPDATE material_plan_items SET pcode=(SELECT code FROM products WHERE id=material_plan_items.pid), pname=(SELECT name FROM products WHERE id=material_plan_items.pid) WHERE num=?', (num,))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'materials': len(bom)}

@app.get('/api/matplan')
def matplan_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT m.*,p.name AS pname,w.name AS warehouse FROM material_plans m '
                                      'LEFT JOIN products p ON p.id=m.pid LEFT JOIN warehouses w ON w.id=m.wid '
                                      'ORDER BY m.makedate DESC,m.num DESC')]
    c.close()
    return rows

@app.get('/api/matplan/{num}')
def matplan_detail(num: str, token: str = ''):
    user = auth(token)
    c = db()
    head = c.execute('SELECT * FROM material_plans WHERE num=?', (num,)).fetchone()
    if not head:
        c.close(); raise HTTPException(404, '不存在')
    data = plans.summary(c, head)
    scope, args = access.condition(user)
    permitted = {r[0] for r in c.execute('SELECT pr.num FROM productions pr WHERE pr.plan_num=? AND ' + scope,
                                        [num, *args])}
    data['documents'] = [d for d in data['documents'] if d['kind'] not in access.KEYS or d['num'] in permitted]
    c.close()
    return {'head': dict(head), **data}

@app.delete('/api/matplan/{num}')
def matplan_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        plan = plans.lock(c, num)
        if plan['status'] != '待领料' or plans.linked(c, num):
            raise HTTPException(409, '已有业务单据的计划不能删除')
        c.execute('DELETE FROM material_plan_items WHERE num=?', (num,))
        c.execute('DELETE FROM material_plans WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}

class ToLingReq(BaseModel):
    num: str; mdate: str
    dept: str = ''
    receiver: str = ''
    request_id: str = ''
    duplicate_confirmation: str = ''

@app.post('/api/matplan/toling')
def matplan_toling(req: ToLingReq, token: str = ''):
    return _submit_issue(auth(token), dict(req), 'plan')


class LinkIssue(BaseModel):
    issue_num: str


@app.post('/api/matplan/{num}/link')
def link_issue(num: str, req: LinkIssue, token: str = ''):
    user = auth(token)
    issue = req.issue_num.strip()
    with DB_LOCK, closing(db()) as c:
        admin = _locked_row(c, 'SELECT is_admin FROM users WHERE username=? AND stop=0', (user['username'],))
        if not admin or not admin['is_admin']:
            raise HTTPException(403, '请由管理员核对并关联已有领料单')
        rows = _locked_production(c, issue)
        plan = plans.lock(c, num)
        if not plan or any(r['ptype'] != '生产领料' or r['audit'] != '已审核' or not r['stock_applied']
                           or r['plan_num'] or r['wid'] != plan['wid'] for r in rows):
            raise HTTPException(409, '请选择同仓库、已审核且未关联的生产领料单')
        expected = Counter(('生产领料', r['pid'], r['wid'], r['qty'], -1) for r in rows)
        if Counter(_receipt_moves(c, issue)) != expected:
            raise HTTPException(409, '该领料单与库存流水不一致，不能关联')
        plans.validate(c, plan, '生产领料', plan['wid'], rows)
        c.execute('UPDATE productions SET plan_num=? WHERE num=?', (num, issue))
        c.execute('INSERT INTO production_audit_logs(num,action,from_status,to_status,username,realname,memo,created_at) '
                  'VALUES(?,?,?,?,?,?,?,?)', (issue, '关联计划', '已审核', '已审核', user['username'],
                  user.get('realname') or user['username'], num, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        plans.refresh(c, plan)
        c.commit()
    return {'ok': 1}

# ---------- 委外加工(复用misc_stock体系) ----------
MISC_TYPES['wailiao'] = ('委外加工领料', -1)
MISC_TYPES['watui'] = ('委外加工退料', +1)
MISC_TYPES['wairu'] = ('委外加工入库', +1)
MISC_PREFIX = {'wailiao': 'WL', 'watui': 'WT', 'wairu': 'WR'}



# ==================== 批次3: 财务管理补全 ====================

def _ensure_batch3():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS invoices(
            num TEXT PRIMARY KEY, mdate TEXT, itype TEXT,
            partner TEXT, amount REAL DEFAULT 0, billnum TEXT DEFAULT '',
            invoicenum TEXT DEFAULT '', memo TEXT DEFAULT '', operator TEXT,
            makedate TEXT DEFAULT (datetime('now','localtime')));
        CREATE TABLE IF NOT EXISTS income_expense(
            num TEXT PRIMARY KEY, mdate TEXT, ietype TEXT,
            category TEXT DEFAULT '', account TEXT DEFAULT '',
            amount REAL DEFAULT 0, way TEXT DEFAULT '现金', memo TEXT DEFAULT '',
            operator TEXT, makedate TEXT DEFAULT (datetime('now','localtime')));
        ''')
        c.commit(); c.close()

_ensure_batch3()

# ---------- 往来账务(单据流水+滚动余额) ----------
@app.get('/api/finance/flow')
def finance_flow(kind: str, partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    with closing(db()) as c:
        return trade_ledger.flow(c, kind, partner, d1, d2)

@app.get('/api/finance/summary')
def finance_summary(kind: str, token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    with closing(db()) as c:
        return [dict(partner=x['partner'], total_bills=x['payable'], paid=x['paid'], balance=x['owed'])
                for x in trade_ledger.summary(c, kind, d1, d2, include_empty=True)]

# ---------- 发票管理 ----------
class InvoiceReq(BaseModel):
    mdate: str; itype: str; partner: str; amount: float
    billnum: str = ''; invoicenum: str = ''; memo: str = ''

INVOICE_PREFIX = {'客户发票': 'KP', '供应商发票': 'GP'}

@app.get('/api/invoices')
def invoice_list(itype: str = '', partner: str = '', token: str = ''):
    auth(token)
    c = db()
    sql = 'SELECT * FROM invoices WHERE 1=1'
    args = []
    if itype:
        sql += ' AND itype=?'; args.append(itype)
    if partner:
        sql += ' AND partner=?'; args.append(partner)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY makedate DESC', args)]
    c.close()
    return rows

@app.post('/api/invoices')
def invoice_add(req: InvoiceReq, token: str = ''):
    user = auth(token)
    if req.itype not in INVOICE_PREFIX: raise HTTPException(400, '未知发票类型')
    num = new_num(INVOICE_PREFIX[req.itype])
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        c.execute('INSERT INTO invoices(num,mdate,itype,partner,amount,billnum,invoicenum,memo,operator) VALUES(?,?,?,?,?,?,?,?,?)',
                  (num, req.mdate, req.itype, req.partner, req.amount, req.billnum, req.invoicenum, req.memo, user['username']))
        c.commit(); c.close()
    return {'num': num}

@app.delete('/api/invoices/{num}')
def invoice_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM invoices WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

# new_num 表映射: 发票/收支

# ---------- 收入/支出管理 ----------
class IEItem(BaseModel):
    mdate: str; ietype: str; category: str = ''; account: str = '';
    amount: float; way: str = '现金'; memo: str = ''

IE_PREFIX = {'收入': 'SR', '支出': 'ZC'}
IE_TABLES = {'收入': None, '支出': None}

@app.get('/api/income_expense')
def ie_list(ietype: str = '', token: str = ''):
    auth(token)
    c = db()
    if ietype:
        rows = [dict(r) for r in c.execute('SELECT * FROM income_expense WHERE ietype=? ORDER BY makedate DESC', (ietype,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT * FROM income_expense ORDER BY makedate DESC')]
    c.close()
    return rows

@app.post('/api/income_expense')
def ie_add(req: IEItem, token: str = ''):
    user = auth(token)
    if req.ietype not in IE_PREFIX: raise HTTPException(400, '未知类型')
    num = new_num(IE_PREFIX[req.ietype])
    with DB_LOCK:
        c = db()
        try:
            _open_periods(c, req.mdate)
            cur = c.cursor()
            cur.execute('INSERT INTO income_expense(num,mdate,ietype,category,account,amount,way,memo,operator,keyman,audit) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                        (num, req.mdate, req.ietype, req.category, req.account, req.amount, req.way, req.memo, user['username'], getattr(req, 'keyman', '') or '', '待审核'))
            if req.account:
                r2 = c.execute('SELECT id,balance FROM bank_accounts WHERE name=?', (req.account,)).fetchone()
                if r2:
                    delta = req.amount if req.ietype == '收入' else -req.amount
                    c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r2['id']))
                    cur.execute('INSERT INTO bank_bills(num,mdate,btype,account,partner,amount,way,memo,operator) VALUES(?,?,?,?,?,?,?,?,?)',
                                (num, req.mdate, '银行' + req.ietype, req.account, req.category, req.amount, req.way, req.ietype + ':' + req.memo, user['username']))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num}

@app.delete('/api/income_expense/{num}')
def ie_del(num: str, token: str = ''):
    auth(token)
    return _delete_income_expense(num)


def _delete_income_expense(num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT * FROM income_expense WHERE num=?', (num,))
        if not row:
            raise HTTPException(404, '不存在')
        if mobile_key:
            _check_pending_delete(row, 'ietype', _WEB_FUNDS[mobile_key])
        _open_periods(c, row['mdate'])
        if row['account']:
            r2 = c.execute('SELECT id,balance FROM bank_accounts WHERE name=?', (row['account'],)).fetchone()
            if r2:
                delta = -row['amount'] if row['ietype'] == '收入' else row['amount']
                c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r2['id']))
        c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        c.execute('DELETE FROM income_expense WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

# ==================== 批次4: 统计报表补全 ====================

# 通用单据报表: 返回(rows, cols)
BILL_REPORTS = {
    'purchase_order': ('采购订单报表',
        'SELECT o.num AS "单号", COALESCE(o.custom_num,"") AS "自定义单号", o.supplier AS "供应商", o.mdate AS "单据日期", COALESCE(w.name,"") AS "仓库", o.keyman AS "经手人", COALESCE(o.auditor,"") AS "审核人", o.operator AS "制单人", COALESCE(o.memo,"") AS "备注", o.total AS "金额", COALESCE(o.status,"") AS "状态" FROM purchase_porders o LEFT JOIN warehouses w ON o.wid=w.id ORDER BY o.makedate DESC',
        ['单号','自定义单号','供应商','单据日期','仓库','经手人','审核人','制单人','备注','金额','状态']),
    'purchase_in': ('采购入库报表',
        'SELECT o.num AS "单号", COALESCE(o.custom_num,"") AS "自定义单号", o.supplier AS "供应商", o.mdate AS "单据日期", COALESCE(w.name,"") AS "仓库", o.keyman AS "经手人", COALESCE(o.auditor,"") AS "审核人", o.operator AS "制单人", COALESCE(o.memo,"") AS "备注", o.total AS "金额", o.paid AS "已付", COALESCE(o.discount,0) AS "优惠", COALESCE(o.audit,"待审核") AS "审核" FROM purchase_orders o LEFT JOIN warehouses w ON o.wid=w.id WHERE o.num NOT LIKE "PD%" AND o.num NOT LIKE "XT%" AND o.num NOT LIKE "CGD%" AND o.supplier NOT IN ("库存盘点") ORDER BY o.makedate DESC',
        ['单号','自定义单号','供应商','单据日期','仓库','经手人','审核人','制单人','备注','金额','已付','优惠','审核']),
    'sale_quote': ('销售报价报表',
        'SELECT o.num AS "单号", COALESCE(o.custom_num,"") AS "自定义单号", o.customer AS "客户", o.mdate AS "单据日期", COALESCE(w.name,"") AS "仓库", o.keyman AS "经手人", o.operator AS "制单人", COALESCE(o.memo,"") AS "备注", o.total AS "金额", COALESCE(o.status,"") AS "状态" FROM quote_orders o LEFT JOIN warehouses w ON o.wid=w.id ORDER BY o.makedate DESC',
        ['单号','自定义单号','客户','单据日期','仓库','经手人','制单人','备注','金额','状态']),
    'sale_order': ('销售订单报表',
        'SELECT o.num AS "单号", COALESCE(o.custom_num,"") AS "自定义单号", o.customer AS "客户", o.mdate AS "单据日期", COALESCE(w.name,"") AS "仓库", o.keyman AS "经手人", COALESCE(o.auditor,"") AS "审核人", o.operator AS "制单人", COALESCE(o.memo,"") AS "备注", o.total AS "金额", COALESCE(o.status,"") AS "状态" FROM sale_porders o LEFT JOIN warehouses w ON o.wid=w.id ORDER BY o.makedate DESC',
        ['单号','自定义单号','客户','单据日期','仓库','经手人','审核人','制单人','备注','金额','状态']),
    'sale_out': ('销售出库报表',
        'SELECT o.num AS "单号", COALESCE(o.custom_num,"") AS "自定义单号", o.customer AS "客户", o.mdate AS "单据日期", COALESCE(w.name,"") AS "仓库", o.keyman AS "经手人", COALESCE(o.auditor,"") AS "审核人", o.operator AS "制单人", COALESCE(o.memo,"") AS "备注", o.total AS "金额", o.paid AS "已收", COALESCE(o.discount,0) AS "优惠", COALESCE(o.audit,"待审核") AS "审核" FROM sale_orders o LEFT JOIN warehouses w ON o.wid=w.id WHERE o.num NOT LIKE "CT%" ORDER BY o.makedate DESC',
        ['单号','自定义单号','客户','单据日期','仓库','经手人','审核人','制单人','备注','金额','已收','优惠','审核']),
    'production_in': ('生产入库报表',
        'SELECT num AS "单号", mdate AS "日期", pid AS "商品ID", wid AS "仓库", qty AS "数量", COALESCE(audit,\'待审核\') AS "审核", operator AS "操作员" FROM productions pr',
        ['单号','日期','商品ID','仓库','数量','审核','操作员']),
    'production_out': ('生产领料报表',
        'SELECT num AS "单号", mdate AS "日期", COALESCE(dept,\'\') AS "部门", pid AS "商品ID", wid AS "仓库", qty AS "数量", COALESCE(audit,\'待审核\') AS "审核", operator AS "操作员" FROM productions pr',
        ['单号','日期','部门','商品ID','仓库','数量','审核','操作员']),
}

MISC_REPORTS = {'misc_in': '其它入库报表', 'misc_out': '其它出库报表', 'baoyi': '报溢报表', 'baosun': '报损报表',
                'wailiao': '委外加工领料报表', 'watui': '委外加工退料报表', 'wairu': '委外加工入库报表'}

def _production_report_key(user, rtype):
    prod_key = {'production_out': 'prod_out', 'production_in': 'prod_in'}.get(rtype)
    if prod_key and (not user['production'][prod_key]['read'] or
                     (not user['is_admin'] and (user['perms'].get('reports') is False or
                                                user['perms'].get('menu:r2_' + rtype) is False))):
        raise HTTPException(403, '没有该生产报表的查看权限')
    return prod_key


@app.get('/api/report2/{rtype}')
def report2(rtype: str, token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    if d1 and d2 and d1 > d2:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    with closing(db()) as c:
        return _report_rows(c, rtype, d1, d2)


def _report_rows(c, rtype, d1, d2):
    def dated(sql, field='mdate', args=()):
        # 仅使用下方固定的单据 SQL 与日期字段，筛选值单独绑定。
        head, sep, order = sql.rpartition(' ORDER BY ')
        if not sep:
            raise ValueError('报表缺少排序规则')
        params = list(args)
        for op, day in (('>=', d1), ('<=', d2)):
            if day:
                head += (' AND ' if ' WHERE ' in head else ' WHERE ') + f'substr({field},1,10){op}?'
                params.append(day)
        return [dict(r) for r in c.execute(head + sep + order, params)]

    rows, cols, title = [], [], rtype
    if rtype in BILL_REPORTS:
        title, sql, cols = BILL_REPORTS[rtype]
        rows = dated(sql, 'mdate' if rtype.startswith('production_') else 'o.mdate')
    elif rtype in MISC_REPORTS:
        info = MISC_TYPES.get(rtype)
        title = MISC_REPORTS[rtype]
        bname = info[0]
        rows = [dict(r) for r in c.execute('SELECT num AS \"单号\", mdate AS \"日期\", w.name AS \"仓库\", reason AS \"事由\", total AS \"金额\", operator AS \"操作员\" FROM misc_stock ms LEFT JOIN warehouses w ON ms.wid=w.id WHERE btype=? ORDER BY makedate DESC', (bname,))]
        cols = ['单号', '日期', '仓库', '事由', '金额', '操作员']
    elif rtype == 'diaobo':
        title = '调拨报表'
        rows = [dict(r) for r in c.execute("SELECT billnum AS num, mdate, pid, wid, qty, operator FROM stock_moves WHERE btype='库存调拨' ORDER BY mdate DESC")]
        cols = ['单号', '日期', '商品ID', '调入仓库', '数量', '操作员']
    elif rtype == 'pandian':
        title = '盘点报表'
        rows = [dict(r) for r in c.execute("SELECT num, mdate, supplier AS partner, total, operator FROM purchase_orders WHERE num LIKE 'PD%' ORDER BY makedate DESC")]
        cols = ['单号', '日期', '仓库/说明', '金额', '操作员']
    elif rtype == 'sale_out':
        title = '销售出库分析'
        rows = report_sales(token, d1, d2)
        cols = ['日期', '单据数', '销售额', '已收', '欠款']
    elif rtype == 'inout_summary':
        title = '出入库汇总'
        if d1 or d2:
            _refresh_stock_daily(c, d1, d2)
            conds, args = [], []
            if d1: conds.append('d.mdate>=?'); args.append(d1)
            if d2: conds.append('d.mdate<=?'); args.append(d2)
            w = ' AND ' + ' AND '.join(conds) if conds else ''
            sql = ('SELECT p.code, p.name, p.unit, '
                   'COALESCE(SUM(CASE WHEN d.direction>0 THEN d.qty END),0) AS in_qty, '
                   'COALESCE(SUM(CASE WHEN d.direction<0 THEN d.qty END),0) AS out_qty '
                   'FROM stock_moves_daily d JOIN products p ON d.pid=p.id WHERE 1=1' + w +
                   ' GROUP BY d.pid, p.code, p.name, p.unit ORDER BY p.code')
            rows = [dict(r) for r in c.execute(sql, args)]
        else:
            rows = [dict(r) for r in c.execute(
                'SELECT p.code, p.name, p.unit, '
                'COALESCE(SUM(CASE WHEN sm.direction>0 THEN sm.qty END),0) AS in_qty, '
                'COALESCE(SUM(CASE WHEN sm.direction<0 THEN sm.qty END),0) AS out_qty '
                'FROM stock_moves sm JOIN products p ON sm.pid=p.id '
                'GROUP BY sm.pid, p.code, p.name, p.unit ORDER BY p.code')]
        cols = ['编码', '商品', '单位', '入库数量', '出库数量']
    elif rtype == 'shoufacun':
        title = '收发存报表'
        conds, args = [], []
        if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
        if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
        w = (' AND ' + ' AND '.join(conds)) if conds else ''
        begin_w = (' AND substr(mdate,1,10)<?') if d1 else ''
        rows = []
        prods = c.execute('SELECT id, code, name, unit FROM products WHERE stop=0 ORDER BY code').fetchall()
        for p in prods:
            begin = c.execute('SELECT COALESCE(SUM(qty*direction),0) FROM stock_moves WHERE pid=?' + begin_w, (p['id'],) + ((d1,) if d1 else ())).fetchone()[0]
            inq = c.execute('SELECT COALESCE(SUM(qty),0) FROM stock_moves WHERE pid=? AND direction>0' + w, (p['id'],) + tuple(args)).fetchone()[0]
            outq = c.execute('SELECT COALESCE(SUM(qty),0) FROM stock_moves WHERE pid=? AND direction<0' + w, (p['id'],) + tuple(args)).fetchone()[0]
            endq = c.execute('SELECT COALESCE(SUM(qty),0) FROM stock WHERE pid=?', (p['id'],)).fetchone()[0]
            rows.append({'code': p['code'], 'name': p['name'], 'unit': p['unit'],
                         'begin': begin, 'inq': inq, 'outq': outq, 'end': endq})
        cols = ['编码', '商品', '单位', '期初', '本期收入', '本期发出', '期末结存']
    elif rtype == 'jingying':
        title = '经营分析'
        conds, args = ['1=1'], []
        if d1: conds.append('mdate>=?'); args.append(d1)
        if d2: conds.append('mdate<=?'); args.append(d2)
        w = ' AND '.join(conds)
        sale = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE ' + w, args).fetchone()[0]
        purchase = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_purchases WHERE ' + w, args).fetchone()[0]
        income = c.execute("SELECT COALESCE(SUM(amount),0) FROM income_expense WHERE ietype='收入' AND " + w, args).fetchone()[0]
        expense = c.execute("SELECT COALESCE(SUM(amount),0) FROM income_expense WHERE ietype='支出' AND " + w, args).fetchone()[0]
        profit = c.execute('SELECT COALESCE(SUM(si.total-si.qty*COALESCE(p.price_in,0)),0) FROM trade_sale_items si JOIN products p ON si.pid=p.id JOIN trade_sales so ON si.num=so.num WHERE ' + w.replace('mdate', 'so.mdate'), args).fetchone()[0]
        rows = [{'item': '销售额', 'amount': sale}, {'item': '销售毛利', 'amount': round(profit, 2)},
                {'item': '采购额', 'amount': purchase}, {'item': '其它收入', 'amount': income},
                {'item': '费用支出', 'amount': expense},
                {'item': '净利(毛利+收入-费用)', 'amount': round(profit + income - expense, 2)}]
        cols = ['项目', '金额']
    elif rtype == 'matplan':
        title = '材料领用计划报表'
        rows = [dict(r) for r in c.execute('SELECT num, mdate, pid, plan_qty, status, memo, operator FROM material_plans ORDER BY makedate DESC')]
        cols = ['计划单号', '日期', '成品ID', '计划数量', '状态', '备注', '操作员']
    if rtype == 'production_out':
        dept_map = {int(r['id']): r['name'] for r in c.execute('SELECT id,name FROM departments')}
        for r in rows:
            dv = r.get('部门')
            if dv is not None and str(dv).strip().isdigit() and int(dv) in dept_map:
                r['部门'] = dept_map[int(dv)]
    c.close()
    return {'rows': rows, 'cols': cols, 'title': title}

@app.post('/api/reports/refresh_summaries')
def refresh_summaries(d1: str = '', d2: str = '', token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        try:
            _refresh_stock_daily(c, d1, d2)
            c.commit(); c.close()
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
    return {'ok': 1, 'd1': d1, 'd2': d2}

# ---------- 老板看板 ----------
@app.get('/api/dashboard')
def dashboard(token: str = ''):
    auth(token)
    c = db()
    today = datetime.now().strftime('%Y-%m-%d')
    month = today[:8] + '01'
    d = {}
    d['today_sale'] = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE mdate=?', (today,)).fetchone()[0]
    d['month_sale'] = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE mdate>=?', (month,)).fetchone()[0]
    d['today_bills'] = c.execute('SELECT COUNT(*) FROM trade_sales WHERE mdate=?', (today,)).fetchone()[0]
    d['month_profit'] = c.execute('SELECT COALESCE(SUM(si.total-si.qty*COALESCE(p.price_in,0)),0) FROM trade_sale_items si JOIN products p ON si.pid=p.id JOIN trade_sales so ON si.num=so.num WHERE so.mdate>=?', (month,)).fetchone()[0]
    d['receivable'] = c.execute('SELECT COALESCE(SUM(money),0) FROM customers').fetchone()[0]
    d['payable'] = c.execute('SELECT COALESCE(SUM(money),0) FROM suppliers').fetchone()[0]
    d['stock_value'] = c.execute('SELECT COALESCE(SUM(qty*price),0) FROM stock').fetchone()[0]
    d['cash_total'] = c.execute('SELECT COALESCE(SUM(balance),0) FROM bank_accounts').fetchone()[0]
    d['low_stock'] = [dict(r) for r in c.execute('SELECT p.code, p.name, COALESCE(SUM(s.qty),0) AS qty FROM products p LEFT JOIN stock s ON s.pid=p.id WHERE p.stop=0 GROUP BY p.id HAVING COALESCE(SUM(s.qty),0) <= 5 ORDER BY COALESCE(SUM(s.qty),0) LIMIT 10')]
    d['recent_bills'] = [dict(r) for r in c.execute('SELECT num, mdate, customer, total, operator FROM trade_sales ORDER BY makedate DESC LIMIT 8')]
    c.close()
    return d

# ==================== 批次5: 系统管理补全 ====================

def _ensure_batch5():
    with DB_LOCK:
        c = db()
        c.executescript('''
        CREATE TABLE IF NOT EXISTS departments(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS staff(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, dept_id INTEGER DEFAULT 0,
            position TEXT DEFAULT '', phone TEXT DEFAULT '', stop INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS system_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, mdate TEXT DEFAULT (datetime('now','localtime')),
            username TEXT, action TEXT, detail TEXT DEFAULT '');
        ''')
        if not c.execute('SELECT 1 FROM departments').fetchone():
            for nm in ['销售部', '采购部', '仓库部', '财务部', '管理层']:
                c.execute('INSERT INTO departments(name) VALUES(?)', (nm,))
        c.commit(); c.close()

_ensure_batch5()

def _slog(username, action, detail=''):
    try:
        with DB_LOCK:
            cc = db()
            cc.execute('INSERT INTO system_log(username,action,detail) VALUES(?,?,?)', (username, action, detail))
            cc.commit(); cc.close()
    except Exception: pass

# ---------- 部门人员 ----------
class DeptReq(BaseModel):
    name: str
class StaffReq(BaseModel):
    name: str; dept_id: int = 0; position: str = ''; phone: str = ''; stop: int = 0
    sex: str = ''; born: str = ''; qq: str = ''; email: str = ''; addr: str = ''
    idcard: str = ''; ticheng: float = 0; inservice: int = 1

@app.get('/api/departments')
def dept_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM departments ORDER BY id')]
    c.close()
    return rows

@app.post('/api/departments')
def dept_add(req: DeptReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM departments WHERE name=?', (req.name,)).fetchone():
            c.close(); raise HTTPException(400, '部门已存在')
        c.execute('INSERT INTO departments(name) VALUES(?)', (req.name,))
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/departments/{did}')
def dept_upd(did: int, req: DeptReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        dup = c.execute('SELECT 1 FROM departments WHERE name=? AND id<>?', (req.name, did)).fetchone()
        if dup:
            c.close(); raise HTTPException(400, '部门已存在')
        if c.execute('SELECT 1 FROM departments d JOIN productions p ON p.dept=d.name '
                     'WHERE d.id=? AND d.name<>? LIMIT 1', (did, req.name)).fetchone():
            c.close(); raise HTTPException(409, '历史生产单据引用该部门名称，不能直接改名')
        c.execute('UPDATE departments SET name=? WHERE id=?', (req.name, did))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/departments/{did}')
def dept_del(did: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM productions WHERE dept=? OR dept=(SELECT name FROM departments WHERE id=?) '
                     'LIMIT 1', (str(did), did)).fetchone():
            c.close(); raise HTTPException(409, '该部门已有生产单据，不能删除')
        c.execute('UPDATE staff SET dept_id=0 WHERE dept_id=?', (did,))
        c.execute('DELETE FROM departments WHERE id=?', (did,))
        c.commit(); c.close()
    return {'ok': 1}

@app.get('/api/staff')
def staff_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT s.*, d.name AS dept FROM staff s LEFT JOIN departments d ON s.dept_id=d.id ORDER BY s.id')]
    c.close()
    return rows

@app.post('/api/staff')
def staff_add(req: StaffReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        _dyn_insert(c, 'staff', req.dict())
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/staff/{sid}')
def staff_upd(sid: int, req: StaffReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        _dyn_update(c, 'staff', req.dict(), sid)
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/staff/{sid}')
def staff_del(sid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM staff WHERE id=?', (sid,))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 综合信息/个性化/快递 (settings 键值) ----------
class SysConfigReq(BaseModel):
    kv: dict

SYS_KEYS = ['sys_print_copies', 'sys_bill_rows', 'ui_theme', 'ui_default_wid',
            'express_list', 'sys_bill_prefix_sale', 'sys_bill_prefix_purchase',
            'sys_auto_pym', 'sys_warn_days']

@app.get('/api/sysconfig')
def sysconfig_get(token: str = ''):
    auth(token)
    c = db()
    rows = {r['key']: r['value'] for r in c.execute('SELECT key,value FROM settings')}
    c.close()
    return rows

@app.post('/api/sysconfig')
def sysconfig_set(req: SysConfigReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        for k, v in req.kv.items():
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, str(v), str(v)))
        c.commit(); c.close()
    _slog(user['username'], '系统设置', ','.join(req.kv.keys()))
    return {'ok': 1}

# ---------- 用户个人偏好 ----------
class UserPrefsReq(BaseModel):
    kv: dict

@app.get('/api/userprefs')
def userprefs_get(token: str = ''):
    user = auth(token)
    c = db()
    rows = {r['pkey']: r['pvalue'] for r in c.execute('SELECT pkey,pvalue FROM user_prefs WHERE username=?', (user['username'],))}
    c.close()
    return rows

@app.post('/api/userprefs')
def userprefs_set(req: UserPrefsReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        for k, v in req.kv.items():
            c.execute('INSERT INTO user_prefs(username,pkey,pvalue) VALUES(?,?,?) ON CONFLICT(username,pkey) DO UPDATE SET pvalue=?',
                      (user['username'], str(k), str(v), str(v)))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 系统日志 ----------
@app.get('/api/syslog')
def syslog_list(username: str = '', action: str = '', token: str = ''):
    auth(token)
    c = db()
    sql = 'SELECT * FROM system_log WHERE 1=1'
    args = []
    if username:
        sql += ' AND username=?'; args.append(username)
    if action:
        sql += ' AND action=?'; args.append(action)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY id DESC LIMIT 500', args)]
    c.close()
    return rows

# ---------- 数据备份（全库） ----------
import subprocess
import gzip
import tempfile
import tasks as _backup_tasks
BACKUP_DIR = (os.environ.get('BACKUP_DIR') or
              ('/app/backups' if os.path.isdir('/app/backups') else os.path.join(BASE, 'backups')))
os.makedirs(BACKUP_DIR, exist_ok=True)

class BackupConfigReq(BaseModel):
    hour: int = 2
    keep_days: int = 7
    max_files: int = 10

def _backup_admin(user):
    if not user.get('is_admin'):
        raise HTTPException(400, '仅管理员可操作备份')

def _backup_path(name: str):
    if '/' in name or '\\' in name or '..' in name:
        raise HTTPException(400, '非法文件名')
    p = os.path.join(BACKUP_DIR, name)
    if not os.path.isfile(p):
        raise HTTPException(404, '备份文件不存在')
    return p

@app.get('/api/backup/config')
def backup_config_get(token: str = ''):
    auth(token)
    return _backup_tasks.get_backup_config()

@app.post('/api/backup/config')
def backup_config_set(req: BackupConfigReq, token: str = ''):
    user = auth(token); _backup_admin(user)
    if req.hour < 0 or req.hour > 23: raise HTTPException(400, '备份小时必须在 0-23')
    if req.keep_days < 0 or req.max_files < 0: raise HTTPException(400, '保留天数/文件数不能为负数')
    with DB_LOCK:
        c = db()
        for k, v in [('backup_hour', req.hour), ('backup_keep_days', req.keep_days), ('backup_max_files', req.max_files)]:
            v = str(v)
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, v, v))
        c.commit(); c.close()
    _slog(user['username'], '修改备份配置', 'hour=%s keep_days=%s max_files=%s' % (req.hour, req.keep_days, req.max_files))
    return {'ok': 1}

@app.get('/api/backups')
def backup_list(token: str = ''):
    auth(token)
    files = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        p = os.path.join(BACKUP_DIR, f)
        if os.path.isfile(p):
            st = os.stat(p)
            files.append({'name': f, 'size': st.st_size, 'mtime': st.st_mtime,
                          'format': 'sql.gz' if f.endswith('.sql.gz') else ('sqlite' if f.endswith('.db') else 'legacy')})
    return files

@app.post('/api/backup')
def backup_create(token: str = ''):
    user = auth(token); _backup_admin(user)
    try:
        r = _backup_tasks.create_full_backup('manual')
    except Exception as e:
        raise HTTPException(500, '全库备份失败: ' + str(e))
    _slog(user['username'], '全库备份', r['file'])
    return r

@app.get('/api/backup/{name}/download')
def backup_download(name: str, token: str = ''):
    auth(token)
    p = _backup_path(name)
    media = 'application/gzip' if name.endswith('.gz') else 'application/octet-stream'
    return FileResponse(p, filename=name, media_type=media)

@app.post('/api/backup/restore')
async def backup_restore(file: UploadFile = File(...), confirm: str = Form(''), token: str = ''):
    user = auth(token); _backup_admin(user)
    if confirm != 'RESTORE':
        raise HTTPException(400, '请输入确认文本 RESTORE')
    data = await file.read()
    if len(data) > 1024 * 1024 * 1024:
        raise HTTPException(400, '备份文件过大')
    name = file.filename or 'upload.sql.gz'
    dsn = (os.environ.get('JXC_DB_DSN') or '').strip()
    if not dsn:
        raise HTTPException(400, '当前为 SQLite 环境，请直接替换 jxc_new.db 文件')
    try:
        raw = gzip.decompress(data) if name.endswith('.gz') else data
    except Exception as e:
        raise HTTPException(400, '备份文件解压失败: ' + str(e))
    try:
        p = subprocess.run(['psql', '--dbname=' + dsn, '--set', 'ON_ERROR_STOP=1', '--quiet'],
                           input=raw, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    except Exception as e:
        raise HTTPException(500, 'psql 执行失败: ' + str(e))
    if p.returncode != 0:
        raise HTTPException(400, '恢复失败: ' + p.stderr.decode('utf-8', 'replace')[-1200:])
    _slog(user['username'], '恢复全库备份', name)
    return {'ok': 1, 'file': name, 'bytes': len(raw)}

@app.delete('/api/backup/{name}')
def backup_del(name: str, token: str = ''):
    user = auth(token); _backup_admin(user)
    p = _backup_path(name)
    os.remove(p)
    _slog(user['username'], '删除备份', name)
    return {'ok': 1}

# ---------- 系统初始化 ----------
class InitReq(BaseModel):
    confirm: str
    clear_products: int = 0; clear_partners: int = 0; clear_bills: int = 1; clear_stock: int = 1

@app.post('/api/init_data')
def init_data(req: InitReq, token: str = ''):
    user = auth(token)
    if not user.get('is_admin'): raise HTTPException(400, '仅管理员可初始化')
    if req.confirm != 'RESET': raise HTTPException(400, '请输入确认文本 RESET')
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        cleared = []
        if req.clear_bills:
            for t in ['sale_items', 'sale_orders', 'sale_porder_items', 'sale_porders',
                      'purchase_items', 'purchase_orders', 'purchase_porder_items', 'purchase_porders',
                      'quote_order_items', 'quote_orders', 'material_plan_items', 'material_plans',
                      'misc_stock_items', 'misc_stock', 'bank_bills', 'invoices',
                      'income_expense', 'productions', 'customer_prices', 'order_links', 'cost_moves']:
                cur.execute('DELETE FROM ' + t)
            cleared.append('全部单据')
        if req.clear_stock:
            cur.execute('DELETE FROM stock_moves')
            cur.execute('DELETE FROM stock')
            cleared.append('库存')
        if req.clear_products:
            cur.execute('DELETE FROM boms')
            cur.execute('DELETE FROM products')
            cleared.append('商品资料')
        if req.clear_partners:
            cur.execute('DELETE FROM customers')
            cur.execute('DELETE FROM suppliers')
            cleared.append('客户/供应商')
        c.commit(); c.close()
    _slog(user['username'], '系统初始化', '清空: ' + ','.join(cleared))
    return {'cleared': cleared}

# ---------- 数据导入(CSV行) ----------
IMPORT_FIELDS = {
    'products': ['code', 'name', 'pym', 'sort', 'spec', 'unit', 'price_in', 'price_sale'],
    'customers': ['name', 'allname', 'person', 'phone', 'mobile', 'address'],
    'suppliers': ['name', 'allname', 'person', 'phone', 'mobile', 'address'],
    'staff': ['name', 'sex', 'position', 'phone', 'idcard'],
    'bom': ['pcode', 'mcode', 'qty']
}

class ImportReq(BaseModel):
    kind: str; rows: list[dict]

@app.post('/api/import')
def import_data(req: ImportReq, token: str = ''):
    user = auth(token)
    if req.kind not in IMPORT_FIELDS: raise HTTPException(400, '未知导入类型')
    fields = IMPORT_FIELDS[req.kind]
    numf = {'price_in', 'price_sale'}
    added, skipped = 0, 0
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        for row in req.rows:
            try:
                vals = []
                for f in fields:
                    v = row.get(f, '')
                    if f in numf and v != '':
                        v = float(v)
                    vals.append(v)
                if req.kind == 'products':
                    if not vals[0] or cur.execute('SELECT 1 FROM products WHERE code=?', (vals[0],)).fetchone():
                        skipped += 1; continue
                    cur.execute('INSERT INTO products(code,name,pym,sort,spec,unit,price_in,price_sale) VALUES(?,?,?,?,?,?,?,?)', vals)
                elif req.kind == 'staff':
                    if not vals[0]:
                        skipped += 1; continue
                    cur.execute('INSERT INTO staff(name,sex,position,phone,idcard) VALUES(?,?,?,?,?)', vals)
                elif req.kind == 'bom':
                    pc = cur.execute('SELECT id FROM products WHERE code=?', (vals[0],)).fetchone()
                    mc = cur.execute('SELECT id FROM products WHERE code=?', (vals[1],)).fetchone()
                    if not pc or not mc or pc['id'] == mc['id']:
                        skipped += 1; continue
                    if c.execute('SELECT 1 FROM boms WHERE pid=? AND mid=?', (pc['id'], mc['id'])).fetchone():
                        cur.execute('UPDATE boms SET qty=? WHERE pid=? AND mid=?', (float(vals[2] or 1), pc['id'], mc['id']))
                    else:
                        cur.execute('INSERT INTO boms(pid,mid,qty) VALUES(?,?,?)', (pc['id'], mc['id'], float(vals[2] or 1)))
                else:
                    if not vals[0] or cur.execute('SELECT 1 FROM ' + req.kind + ' WHERE name=?', (vals[0],)).fetchone():
                        skipped += 1; continue
                    cur.execute('INSERT INTO ' + req.kind + '(name,allname,person,phone,mobile,address) VALUES(?,?,?,?,?,?)', vals)
                added += 1
            except Exception:
                skipped += 1
        c.commit(); c.close()
    _slog(user['username'], '数据导入', req.kind + ' 新增' + str(added) + ' 跳过' + str(skipped))
    return {'added': added, 'skipped': skipped}

# ---------- 登录日志挂钩 ----------
import functools

    # export 分支在后续补丁追加


# ==================== 批次6: 字段级补齐 ====================

B6_ALTERS = {
    'products': ["barcode TEXT DEFAULT ''", "color TEXT DEFAULT ''", "brand TEXT DEFAULT ''",
                 "price_maxin REAL DEFAULT 0", "price_sale2 REAL DEFAULT 0", "price_sale3 REAL DEFAULT 0",
                 "price_sale4 REAL DEFAULT 0", "price_member REAL DEFAULT 0",
                 "lowqty REAL DEFAULT 0", "maxqty REAL DEFAULT 0", "safeqty REAL DEFAULT 0",
                 "position TEXT DEFAULT ''", "memo2 TEXT DEFAULT ''", "memo3 TEXT DEFAULT ''",
                 "memo4 TEXT DEFAULT ''", "memo5 TEXT DEFAULT ''", "memo6 TEXT DEFAULT ''"],
    'customers': ["pym TEXT DEFAULT ''", "sort TEXT DEFAULT ''", "area TEXT DEFAULT ''",
                  "fax TEXT DEFAULT ''", "email TEXT DEFAULT ''", "web TEXT DEFAULT ''",
                  "rank TEXT DEFAULT ''", "pricerank TEXT DEFAULT ''",
                  "bankname TEXT DEFAULT ''", "banknum TEXT DEFAULT ''", "taxnum TEXT DEFAULT ''",
                  "paytype TEXT DEFAULT ''", "credit REAL DEFAULT 0", "payday TEXT DEFAULT ''",
                  "stmtmonth TEXT DEFAULT ''", "memo2 TEXT DEFAULT ''", "memo3 TEXT DEFAULT ''",
                  "memo4 TEXT DEFAULT ''", "memo5 TEXT DEFAULT ''", "memo6 TEXT DEFAULT ''"],
    'suppliers': ["pym TEXT DEFAULT ''", "sort TEXT DEFAULT ''", "area TEXT DEFAULT ''",
                  "fax TEXT DEFAULT ''", "email TEXT DEFAULT ''", "web TEXT DEFAULT ''",
                  "bankname TEXT DEFAULT ''", "banknum TEXT DEFAULT ''", "taxnum TEXT DEFAULT ''",
                  "paytype TEXT DEFAULT ''", "payday TEXT DEFAULT ''", "memo2 TEXT DEFAULT ''",
                  "memo3 TEXT DEFAULT ''", "memo4 TEXT DEFAULT ''", "memo5 TEXT DEFAULT ''",
                  "memo6 TEXT DEFAULT ''"],
    'bank_accounts': ["person TEXT DEFAULT ''", "bankname TEXT DEFAULT ''",
                      "accountno TEXT DEFAULT ''", "isdefault INTEGER DEFAULT 0"],
    'staff': ["sex TEXT DEFAULT ''", "born TEXT DEFAULT ''", "qq TEXT DEFAULT ''",
              "email TEXT DEFAULT ''", "addr TEXT DEFAULT ''", "idcard TEXT DEFAULT ''",
              "ticheng REAL DEFAULT 0", "inservice INTEGER DEFAULT 1"],
}

def _ensure_batch6():
    with DB_LOCK:
        c = db()
        c.executescript("CREATE TABLE IF NOT EXISTS customer_sorts(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)")
        c.executescript("CREATE TABLE IF NOT EXISTS supplier_sorts(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE)")
        for t, cols in B6_ALTERS.items():
            have = set(r[1] for r in c.execute('PRAGMA table_info(' + t + ')'))
            for col in cols:
                nm = col.split()[0]
                if nm not in have:
                    c.execute('ALTER TABLE ' + t + ' ADD COLUMN ' + col)
        c.commit(); c.close()

_ensure_batch6()

class SortReq(BaseModel):
    name: str

CSORT_TABLE = {'customers': 'customer_sorts', 'suppliers': 'supplier_sorts'}

@app.get('/api/csort/{kind}')
def csort_list(kind: str, token: str = ''):
    auth(token)
    if kind not in ('customers', 'suppliers'): raise HTTPException(400, '未知类别')
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM ' + CSORT_TABLE[kind] + ' ORDER BY id')]
    c.close()
    return rows

@app.post('/api/csort/{kind}')
def csort_add(kind: str, req: SortReq, token: str = ''):
    auth(token)
    if kind not in ('customers', 'suppliers'): raise HTTPException(400, '未知类别')
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM ' + CSORT_TABLE[kind] + ' WHERE name=?', (req.name,)).fetchone():
            c.close(); raise HTTPException(400, '类别已存在')
        c.execute('INSERT INTO ' + CSORT_TABLE[kind] + '(name) VALUES(?)', (req.name,))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/csort/{kind}/{cid}')
def csort_del(kind: str, cid: int, token: str = ''):
    auth(token)
    if kind not in ('customers', 'suppliers'): raise HTTPException(400, '未知类别')
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM ' + CSORT_TABLE[kind] + ' WHERE id=?', (cid,))
        c.commit(); c.close()
    return {'ok': 1}




# ==================== 查询分析器(管理员) ====================
class SqlReq(BaseModel):
    sql: str

@app.post('/api/query')
def query_analyzer(req: SqlReq, token: str = ''):
    u = auth(token)
    if not u.get('is_admin'): raise HTTPException(400, '仅管理员可使用查询分析器')
    sql = req.sql.strip().rstrip(';')
    if not sql: raise HTTPException(400, '语句为空')
    head = sql.split()[0].upper()
    if head not in ('SELECT', 'WITH', 'PRAGMA'):
        raise HTTPException(400, '查询分析器仅允许 SELECT/WITH/PRAGMA 只读语句')
    c = db()
    try:
        cur = c.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(r) for r in cur.fetchmany(500)]
        cnt = len(rows)
    except Exception as e:
        c.close(); raise HTTPException(400, 'SQL错误: ' + str(e))
    c.close()
    _slog(u['username'], '查询分析器', sql[:100])
    return {'cols': cols, 'rows': rows, 'count': cnt}



# ==================== 产品图片 ====================
def _ensure_pimg():
    with DB_LOCK:
        c = db()
        c.execute("CREATE TABLE IF NOT EXISTS product_images(pid INTEGER PRIMARY KEY, img TEXT)")
        c.commit(); c.close()

_ensure_pimg()

@app.get('/api/product_img/{pid}')
def product_img_get(pid: int, token: str = ''):
    auth(token)
    c = db()
    row = c.execute('SELECT img FROM product_images WHERE pid=?', (pid,)).fetchone()
    c.close()
    return {'img': row['img'] if row else ''}

@app.post('/api/product_img/{pid}')
def product_img_set(pid: int, req: dict, token: str = ''):
    auth(token)
    img = (req or {}).get('img', '')
    if len(img) > 500000: raise HTTPException(400, '图片太大(限300KB)')
    with DB_LOCK:
        c = db()
        c.execute('INSERT INTO product_images(pid,img) VALUES(?,?) ON CONFLICT(pid) DO UPDATE SET img=?', (pid, img, img))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 批次9: BOM查询/客户资料授权/客户料号维护 ====================
def _ensure_batch9():
    with DB_LOCK:
        c = db()
        c.executescript("""
        CREATE TABLE IF NOT EXISTS customer_auth(
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, customer TEXT,
            UNIQUE(username, customer));
        CREATE TABLE IF NOT EXISTS customer_partno(
            id INTEGER PRIMARY KEY AUTOINCREMENT, customer TEXT, pid INTEGER,
            partno TEXT DEFAULT '', UNIQUE(customer, pid));
        """)
        c.commit(); c.close()

_ensure_batch9()

# ---------- 客户资料授权(接洽权) ----------
class CustAuthReq(BaseModel):
    username: str; customers: list[str] = []

@app.get('/api/custauth')
def custauth_list(username: str = '', token: str = ''):
    auth(token)
    c = db()
    if username:
        rows = [dict(r) for r in c.execute('SELECT * FROM customer_auth WHERE username=? ORDER BY customer', (username,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT * FROM customer_auth ORDER BY username, customer')]
    c.close()
    return rows

@app.post('/api/custauth')
def custauth_set(req: CustAuthReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        cur.execute('DELETE FROM customer_auth WHERE username=?', (req.username,))
        for nm in req.customers:
            cur.execute('INSERT OR IGNORE INTO customer_auth(username,customer) VALUES(?,?)', (req.username, nm))
        c.commit(); c.close()
    _slog(user['username'], '客户资料授权', req.username + ' ' + str(len(req.customers)) + '个客户')
    return {'ok': 1}

# 接洽权执行: 非管理员操作员若被配置了授权客户, 只能看到授权名单内的客户
def _auth_filter_customers(username, rows):
    try:
        c = db()
        n = c.execute('SELECT COUNT(*) FROM customer_auth WHERE username=?', (username,)).fetchone()[0]
        if n == 0:
            c.close(); return rows
        allowed = set(r[0] for r in c.execute('SELECT customer FROM customer_auth WHERE username=?', (username,)))
        c.close()
        return [r for r in rows if r['name'] in allowed]
    except Exception:
        return rows

# ---------- 客户料号维护 ----------
class PartNoReq(BaseModel):
    customer: str; pid: int; partno: str = ''

@app.get('/api/partno')
def partno_list(customer: str = '', token: str = ''):
    auth(token)
    c = db()
    sql = 'SELECT pn.id, pn.customer, pn.pid, p.code, p.name, pn.partno FROM customer_partno pn JOIN products p ON pn.pid=p.id WHERE 1=1'
    args = []
    if customer:
        sql += ' AND pn.customer=?'; args.append(customer)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]
    c.close()
    return rows

@app.post('/api/partno')
def partno_set(req: PartNoReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM customer_partno WHERE customer=? AND pid=?', (req.customer, req.pid)).fetchone():
            c.execute('UPDATE customer_partno SET partno=? WHERE customer=? AND pid=?', (req.partno, req.customer, req.pid))
        else:
            c.execute('INSERT INTO customer_partno(customer,pid,partno) VALUES(?,?,?)', (req.customer, req.pid, req.partno))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/partno/{pid2}')
def partno_del(pid2: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM customer_partno WHERE id=?', (pid2,))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 老板看板图表数据 ====================
@app.get('/api/dashboard2')
def dashboard2(token: str = ''):
    auth(token)
    _ck = 'dashboard2'
    _hit = RX.cache_get(_ck)
    if _hit is not None:
        return _hit
    c = db()
    today = datetime.now().strftime('%Y-%m-%d')
    month = today[:7]
    d = {}
    d['today_sale'] = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE substr(mdate,1,10)=?', (today,)).fetchone()[0]
    d['month_sale'] = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE substr(mdate,1,7)=?', (month,)).fetchone()[0]
    d['huikuan'] = c.execute("SELECT COALESCE(SUM(amount),0) FROM bank_bills WHERE btype='收款单'").fetchone()[0]
    d['purchase_total'] = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_purchases').fetchone()[0]
    d['gross'] = c.execute('SELECT COALESCE(SUM(si.total-si.qty*COALESCE(p.price_in,0)),0) FROM trade_sale_items si JOIN products p ON si.pid=p.id').fetchone()[0]
    d['receivable'] = c.execute('SELECT COALESCE(SUM(money),0) FROM customers').fetchone()[0]
    d['payable'] = c.execute('SELECT COALESCE(SUM(money),0) FROM suppliers').fetchone()[0]
    trend = []
    y, mth = int(month[:4]), int(month[5:7])
    for k in range(11, -1, -1):
        mm = mth - k
        yy = y
        while mm <= 0:
            mm += 12
            yy -= 1
        months = '%04d-%02d' % (yy, mm)
        sale = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_sales WHERE substr(mdate,1,7)=?', (months,)).fetchone()[0]
        pur = c.execute('SELECT COALESCE(SUM(total),0) FROM trade_purchases WHERE substr(mdate,1,7)=?', (months,)).fetchone()[0]
        exp = c.execute("SELECT COALESCE(SUM(amount),0) FROM income_expense WHERE ietype='支出' AND substr(mdate,1,7)=?", (months,)).fetchone()[0]
        trend.append({'month': months[5:] + '月', 'sale': sale, 'purchase': pur, 'expense': exp})
    d['trend'] = trend
    d['margin_rate'] = round(d['gross'] / d['month_sale'] * 100, 1) if d['month_sale'] else 0
    d['huikuan_rate'] = round(d['huikuan'] / d['month_sale'] * 100, 1) if d['month_sale'] else 0
    d['loop_order'] = c.execute("SELECT COALESCE(SUM(total),0) FROM sale_porders WHERE substr(mdate,1,7)=?", (month,)).fetchone()[0]
    d['loop_out'] = d['month_sale']
    d['loop_pay'] = c.execute("SELECT COALESCE(SUM(amount),0) FROM bank_bills WHERE btype='收款单' AND substr(mdate,1,7)=?", (month,)).fetchone()[0]
    d['cust_rank'] = [dict(r) for r in c.execute('SELECT customer AS name, SUM(total) AS amount FROM trade_sales GROUP BY customer ORDER BY amount DESC LIMIT 10')]
    d['supp_rank'] = [dict(r) for r in c.execute('SELECT supplier AS name, SUM(total) AS amount FROM trade_purchases GROUP BY supplier ORDER BY amount DESC LIMIT 10')]
    d['staff_rank'] = [dict(r) for r in c.execute("SELECT COALESCE(NULLIF(keyman,''),'未填') AS name, SUM(total) AS amount FROM trade_sales GROUP BY keyman ORDER BY amount DESC LIMIT 10")]
    d['hot_prod'] = [dict(r) for r in c.execute('SELECT pname AS name, SUM(qty) AS qty, SUM(total) AS amount FROM trade_sale_items GROUP BY pname ORDER BY amount DESC LIMIT 10')]
    d['stock_value'] = c.execute('SELECT COALESCE(SUM(qty*price),0) FROM stock').fetchone()[0]
    d['sku_count'] = c.execute('SELECT COUNT(DISTINCT pid) FROM stock WHERE qty>0').fetchone()[0]
    cost30 = c.execute('SELECT COALESCE(SUM(si.qty*COALESCE(p.price_in,0)),0) FROM trade_sale_items si JOIN products p ON si.pid=p.id JOIN trade_sales so ON si.num=so.num WHERE substr(so.mdate,1,7)=?', (month,)).fetchone()[0]
    d['turnover_days'] = round(d['stock_value'] / (cost30 / 30), 1) if cost30 > 0 else 0
    stale = c.execute("SELECT COALESCE(SUM(s.qty*s.price),0) FROM stock s JOIN products p ON s.pid=p.id WHERE s.qty>0 AND p.id NOT IN (SELECT DISTINCT si.pid FROM trade_sale_items si JOIN trade_sales so ON si.num=so.num WHERE substr(so.mdate,1,10)>=?)", (today,)).fetchone()[0]
    d['stale_value'] = stale
    d['out_sku'] = c.execute('''SELECT COUNT(*) FROM products p WHERE p.stop=0 AND p.lowqty>0 AND
        COALESCE((SELECT SUM(s.qty) FROM stock s WHERE s.pid=p.id),0) < p.lowqty''').fetchone()[0]
    d['low_stock'] = [dict(r) for r in c.execute('SELECT p.code, p.name, COALESCE(SUM(s.qty),0) AS qty FROM products p LEFT JOIN stock s ON s.pid=p.id WHERE p.stop=0 GROUP BY p.id HAVING COALESCE(SUM(s.qty),0) <= 5 ORDER BY COALESCE(SUM(s.qty),0) LIMIT 10')]
    rows = {r['key']: r['value'] for r in c.execute("SELECT key,value FROM settings WHERE key LIKE 'dash_goal%'")}
    d['goal_sale'] = float(rows.get('dash_goal_sale', 0) or 0)
    d['goal_profit'] = float(rows.get('dash_goal_profit', 0) or 0)
    d['goal_purchase'] = float(rows.get('dash_goal_purchase', 0) or 0)
    d['month_profit'] = c.execute('SELECT COALESCE(SUM(si.total-si.qty*COALESCE(p.price_in,0)),0) FROM trade_sale_items si JOIN products p ON si.pid=p.id JOIN trade_sales so ON si.num=so.num WHERE substr(so.mdate,1,7)=?', (month,)).fetchone()[0]
    c.close()
    RX.cache_set('dashboard2', d, int(os.environ.get('JXC_CACHE_TTL', '60')))
    return d




# ==================== 表格设置(按操作员) ====================
class TblCfgReq(BaseModel):
    page: str
    cfg: str = ''

@app.get('/api/tblcfg')
def tblcfg_get(page: str, token: str = ''):
    u = auth(token)
    c = db()
    row = c.execute('SELECT value FROM settings WHERE key=?', ('tblcfg_%s_%s' % (page, u['username']),)).fetchone()
    if not row:
        row = c.execute('SELECT value FROM settings WHERE key=?', ('tblcfg_%s_admin' % page,)).fetchone()
    c.close()
    if row:
        try:
            return {'cfg': json.loads(row['value'])}
        except Exception:
            pass
    return {'cfg': None}

@app.post('/api/tblcfg')
def tblcfg_set(req: TblCfgReq, token: str = ''):
    u = auth(token)
    key = 'tblcfg_%s_%s' % (req.page, u['username'])
    with DB_LOCK:
        c = db()
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?',
                  (key, req.cfg, req.cfg))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/tblcfg')
def tblcfg_del(page: str, token: str = ''):
    u = auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM settings WHERE key=?', ('tblcfg_%s_%s' % (page, u['username']),))
        c.commit(); c.close()
    return {'ok': 1}

@app.post('/api/tblcfg/copy')
def tblcfg_copy(req: TblCfgReq, token: str = ''):
    u = auth(token)
    if not u.get('is_admin'): raise HTTPException(400, '仅管理员可复制到所有操作员')
    admin_key = 'tblcfg_%s_admin' % req.page
    with DB_LOCK:
        c = db()
        row = c.execute('SELECT value FROM settings WHERE key=?', (admin_key,)).fetchone()
        if not row:
            c.close(); raise HTTPException(400, '管理员尚无自定义配置, 请先用管理员保存一次')
        for r in c.execute('SELECT username FROM users'):
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?',
                      ('tblcfg_%s_%s' % (req.page, r['username']), row['value'], row['value']))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 开单页易特化: 审核机制/费用字段 ====================
def _ensure_billcols():
    with DB_LOCK:
        c = db()
        for t in ['purchase_orders', 'sale_orders']:
            have = set(r[1] for r in c.execute('PRAGMA table_info(' + t + ')'))
            for col in ["custom_num TEXT DEFAULT ''", "pay_date TEXT DEFAULT ''",
                        "invoice_type TEXT DEFAULT '未开票'", "deal_type TEXT DEFAULT '现结'",
                        "contact TEXT DEFAULT ''", "mobile TEXT DEFAULT ''",
                        "pay_account TEXT DEFAULT ''", "freight REAL DEFAULT 0",
                        "misc_fee REAL DEFAULT 0", "discount REAL DEFAULT 0",
                        "audit TEXT DEFAULT '待审核'", "auditor TEXT DEFAULT ''"]:
                nm = col.split()[0]
                if nm not in have:
                    c.execute('ALTER TABLE ' + t + ' ADD COLUMN ' + col)
        c.commit(); c.close()

_ensure_billcols()

def _payable(total, freight, misc_fee, discount):
    return round(total + (freight or 0) + (misc_fee or 0) - (discount or 0), 2)



# ---------- 审核/反审 ----------
class AuditReq(BaseModel):
    status: str
    auditor: str = ''

_BILL_TABLES = {'销售单': 'sale_orders', '采购单': 'purchase_orders'}


def _locked_row(c, sql, args):
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    return c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), args).fetchone()


def _lock_bill(c, btype, num):
    if btype not in _BILL_TABLES or num.startswith(('CT', 'XT', 'PD')):
        raise HTTPException(400, '单据类型不匹配')
    head = _locked_row(c, 'SELECT * FROM ' + _BILL_TABLES[btype] + ' WHERE num=?', (num,))
    if not head:
        raise HTTPException(404, '单据不存在')
    return head


def _editable_bill(c, btype, num, *new_dates):
    head = _lock_bill(c, btype, num)
    _open_periods(c, head['mdate'], *new_dates)
    if (head['audit'] or '待审核') != '待审核':
        raise HTTPException(409, '请先反审或撤回审批，再修改或删除单据')
    c.execute('DELETE FROM bill_approvals WHERE billnum=? AND btype=?', (num, btype))
    return head


def _audit_bill(num, btype, req, user):
    if req.status not in ('待审核', '已审核'):
        raise HTTPException(400, '无效的审核状态')
    with DB_LOCK, closing(db()) as c:
        head = _lock_bill(c, btype, num)
        _open_periods(c, head['mdate'])
        old = head['audit'] or '待审核'
        if req.status == '已审核' and old != '待审核':
            return {'ok': 1, 'status': old}
        levels = _flow_levels(c, btype) if req.status == '已审核' else []
        c.execute('DELETE FROM bill_approvals WHERE billnum=? AND btype=?', (num, btype))
        status = '审批中' if levels else req.status
        for i, lv in enumerate(levels):
            c.execute('INSERT INTO bill_approvals(billnum,btype,level,status,approver) VALUES(?,?,?,?,?)',
                      (num, btype, lv['level'], '待审批' if i == 0 else '未开始', lv['approver']))
        auditor = (user['realname'] or user['username']) if status == '已审核' else ''
        c.execute('UPDATE ' + _BILL_TABLES[btype] + ' SET audit=?,auditor=? WHERE num=?', (status, auditor, num))
        action = '提交审批' if levels else ('反审' if status == '待审核' else '已审核')
        if old != status:
            _log_approval(c, num, btype, action, user['username'])
        c.commit()
    _slog(user['username'], btype + action, num)
    return {'ok': 1, 'status': status, 'levels': len(levels)}


@app.post('/api/purchase/{num}/audit')
def purchase_audit(num: str, req: AuditReq, token: str = ''):
    return _audit_bill(num, '采购单', req, auth(token))

@app.post('/api/sale/{num}/audit')
def sale_audit(num: str, req: AuditReq, token: str = ''):
    return _audit_bill(num, '销售单', req, auth(token))

# ---------- 单据修改(PUT): 回冲后按新内容重记 ----------
@app.put('/api/purchase/{num}')
def purchase_upd(num: str, req: PurchaseReq, token: str = ''):
    user = auth(token)
    if not req.items: raise HTTPException(400, '明细为空')
    with DB_LOCK, closing(db()) as c:
        old = _editable_bill(c, '采购单', num, req.mdate)
        old_items = c.execute('SELECT pid,qty,price FROM purchase_items WHERE num=?', (num,)).fetchall()
        cur = c.cursor()
        try:
            _reverse_purchase(c, num, old['wid'], old_items)
            cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            old_pay = _payable(old['total'], old['freight'], old['misc_fee'], old['discount'])
            cur.execute('UPDATE suppliers SET money=money-? WHERE name=?', (old_pay - old['paid'], old['supplier']))
            total = sum(round(it.qty * it.price, 2) for it in req.items)
            pay = _payable(total, req.freight, req.misc_fee, req.discount)
            cur.execute('UPDATE purchase_orders SET mdate=?,supplier=?,wid=?,keyman=?,total=?,paid=?,paytype=?,memo=?,custom_num=?,pay_date=?,invoice_type=?,deal_type=?,contact=?,mobile=?,pay_account=?,freight=?,misc_fee=?,discount=? WHERE num=?',
                        (req.mdate, req.supplier, req.wid, req.keyman, round(total, 2), req.paid, req.paytype, req.memo,
                         req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount, num))
            cur.execute('UPDATE suppliers SET money=money+? WHERE name=?', (pay - req.paid, req.supplier))
            cur.execute('DELETE FROM purchase_items WHERE num=?', (num,))
            for it in req.items:
                _purchase_line(c, num, req, it, round(it.qty * it.price, 2))
                c.execute('UPDATE products SET price_in=? WHERE id=?', (it.price, it.pid))
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '采购入库', it.pid, req.wid, it.qty, it.price, +1, user['username']))
            cur.execute("UPDATE purchase_items SET pcode=(SELECT code FROM products WHERE id=purchase_items.pid), pname=(SELECT name FROM products WHERE id=purchase_items.pid) WHERE num=?", (num,))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total, 2)}

@app.put('/api/sale/{num}')
def sale_upd(num: str, req: SaleReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        old = _editable_bill(c, '销售单', num, req.mdate)
        old_items = c.execute('SELECT pid,qty,price,discont,batchno FROM sale_items WHERE num=?', (num,)).fetchall()
        cur = c.cursor()
        try:
            _restore_sale(c, num, old['wid'], old_items)
            for it in old_items:
                stock_add(cur, it['pid'], old['wid'], it['qty'], it['price'], +1)
            cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            old_pay = _payable(old['total'], old['freight'], old['misc_fee'], old['discount'])
            cur.execute('UPDATE customers SET money=money-? WHERE name=?', (old_pay - old['paid'], old['customer']))
            _check_outgoing(c, req.wid, req.items)
            total = 0
            for it in req.items:
                total += round(it.qty * it.price * it.discont / 100, 2)
            pay = _payable(total, req.freight, req.misc_fee, req.discount)
            cur.execute('UPDATE sale_orders SET mdate=?,customer=?,wid=?,keyman=?,total=?,paid=?,paytype=?,memo=?,custom_num=?,pay_date=?,invoice_type=?,deal_type=?,contact=?,mobile=?,pay_account=?,freight=?,misc_fee=?,discount=? WHERE num=?',
                        (req.mdate, req.customer, req.wid, req.keyman, round(total, 2), req.paid, req.paytype, req.memo,
                         req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount, num))
            cur.execute('UPDATE customers SET money=money+? WHERE name=?', (pay - req.paid, req.customer))
            cur.execute('DELETE FROM sale_items WHERE num=?', (num,))
            for it in req.items:
                itotal = round(it.qty * it.price * it.discont / 100, 2)
                _sale_line(c, num, req, it, itotal)
                stock_add(cur, it.pid, req.wid, it.qty, it.price, -1)
                cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) VALUES(?,?,?,?,?,?,?,?)',
                            (num, '销售出库', it.pid, req.wid, it.qty, it.price, -1, user['username']))
            cur.execute("UPDATE sale_items SET pcode=(SELECT code FROM products WHERE id=sale_items.pid), pname=(SELECT name FROM products WHERE id=sale_items.pid) WHERE num=?", (num,))
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total, 2)}



# ==================== 字典管理(综合信息设置) ====================
def _ensure_dicts():
    with DB_LOCK:
        c = db()
        c.execute("CREATE TABLE IF NOT EXISTS dicts(dict_type TEXT, name TEXT, sortcode INTEGER DEFAULT 0, UNIQUE(dict_type, name))")
        try:
            c.execute("SELECT parent FROM categories LIMIT 1")
        except Exception:
            c.execute("ALTER TABLE categories ADD COLUMN parent TEXT DEFAULT 'TOP'")
            c.execute("ALTER TABLE categories ADD COLUMN sortcode INTEGER DEFAULT 0")
        c.commit(); c.close()

_ensure_dicts()

DICT_TYPES = ['unit', 'spec', 'color', 'brand', 'price_name', 'discount_level', 'income_name', 'expense_name']

@app.get('/api/dict/{dtype}')
def dict_list(dtype: str, token: str = ''):
    auth(token)
    if dtype not in DICT_TYPES: raise HTTPException(400, '未知字典类型')
    c = db()
    rows = [dict(r) for r in c.execute('SELECT name, sortcode FROM dicts WHERE dict_type=? ORDER BY sortcode, name', (dtype,))]
    for _i, _r in enumerate(rows): _r['id'] = _i + 1
    c.close()
    return rows

class DictReq(BaseModel):
    name: str

@app.post('/api/dict/{dtype}')
def dict_add(dtype: str, req: DictReq, token: str = ''):
    auth(token)
    if dtype not in DICT_TYPES: raise HTTPException(400, '未知字典类型')
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM dicts WHERE dict_type=? AND name=?', (dtype, req.name)).fetchone():
            c.close(); raise HTTPException(400, '已存在')
        mx = c.execute('SELECT COALESCE(MAX(sortcode),0)+1 FROM dicts WHERE dict_type=?', (dtype,)).fetchone()[0]
        c.execute('INSERT INTO dicts(dict_type,name,sortcode) VALUES(?,?,?)', (dtype, req.name, mx))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/dict/{dtype}/{name}')
def dict_del(dtype: str, name: str, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM dicts WHERE dict_type=? AND name=?', (dtype, name))
        c.commit(); c.close()
    return {'ok': 1}

# 类别: 上级/排序码
class CatUpdReq(BaseModel):
    name: str; parent: str = 'TOP'; sortcode: int = 0

@app.put('/api/categories/{cid}')
def cat_upd(cid: int, req: CatUpdReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('UPDATE categories SET name=?,parent=?,sortcode=? WHERE id=?', (req.name, req.parent, req.sortcode, cid))
        c.commit(); c.close()
    return {'ok': 1}

@app.post('/api/categories')
def cat_add2(req: CatUpdReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM categories WHERE name=?', (req.name,)).fetchone():
            c.close(); raise HTTPException(400, '类别名称不能重复')
        c.execute('INSERT INTO categories(name,parent,sortcode) VALUES(?,?,?)', (req.name, req.parent or 'TOP', req.sortcode))
        c.commit(); c.close()
    return {'ok': 1}


# ==================== BOM查询易特化 ====================
@app.get('/api/bom_query')
def bom_query(kw: str = '', token: str = ''):
    auth(token)
    c = db()
    sql = ('SELECT p.id, p.code, p.name, p.pym, p.barcode, p.unit, p.spec, p.color, p.brand,'
           'p.sort, p.supplier, p.lowqty, p.maxqty, p.price_in, p.price_maxin, p.price_min,'
           'p.price_sale, p.price_sale2, p.price_sale3, p.price_sale4, p.memo,'
           ' bom.mats, COALESCE(bom.bomcost, 0) AS bomcost '
           ' FROM products p '
           ' JOIN (SELECT pid, COUNT(*) AS mats, SUM(b.qty*COALESCE(mp.price_in,0)) AS bomcost '
           ' FROM boms b JOIN products mp ON b.mid = mp.id GROUP BY pid) bom ON bom.pid = p.id '
           ' WHERE 1=1')
    args = []
    if kw:
        sql += ' AND (p.code LIKE ? OR p.name LIKE ? OR p.pym LIKE ? OR p.barcode LIKE ?)'
        args += ['%' + kw + '%'] * 4
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]
    c.close()
    return rows

@app.get('/api/bom_cost/{pid}')
def bom_cost_detail(pid: int, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT b.mid, p.code, p.name, p.unit, p.spec, p.color, p.brand, b.qty,'
        ' COALESCE(p.price_in,0) AS costprice, b.qty*COALESCE(p.price_in,0) AS amount, '
        ' COALESCE((SELECT SUM(s.qty) FROM stock s WHERE s.pid=b.mid),0) AS stock '
        ' FROM boms b JOIN products p ON b.mid=p.id WHERE b.pid=? ORDER BY p.code', (pid,))]
    c.close()
    return rows

@app.get('/api/bom_reverse')
def bom_reverse(kw: str = '', token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        ' SELECT DISTINCT p.id, p.code, p.name, m.code AS mcode, m.name AS mname, b.qty '
        ' FROM boms b JOIN products p ON b.pid=p.id JOIN products m ON b.mid=m.id '
        ' WHERE m.code LIKE ? OR m.name LIKE ? ORDER BY p.code', ('%' + kw + '%', '%' + kw + '%'))]
    c.close()
    return rows



# ---------- 销售退货单删除(回冲库存+客户应收) ----------
@app.delete('/api/sale_return/{num}')
def sale_return_del(num: str, token: str = ''):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM purchase_orders WHERE num=?', (num,))
        if not head:
            c.close(); raise HTTPException(404, '不存在')
        if not head['num'].startswith('XT'):
            c.close(); raise HTTPException(400, '不是销售退货单')
        _open_periods(c, head['mdate'])
        items = c.execute('SELECT pid,qty,price FROM purchase_items WHERE num=?', (num,)).fetchall()
        _check_outgoing(c, head['wid'], [ReturnItem(**dict(r)) for r in items])
        cur = c.cursor()
        for it in items:
            stock_add(cur, it['pid'], head['wid'], it['qty'], it['price'], -1)
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cust = head['supplier'].removeprefix('销售退货:')
        cur.execute('UPDATE customers SET money=money+? WHERE name=?', (round(head['total'], 2), cust))
        cur.execute('DELETE FROM purchase_items WHERE num=?', (num,))
        cur.execute('DELETE FROM purchase_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 出入库明细专用查询 ====================
@app.get('/api/moves')
def moves_query(token: str = '', d1: str = '', d2: str = '', kw: str = '', pcode: str = '',
                billnum: str = '', pname: str = '', wid: int = 0, direction: int = 0, btype: str = ''):
    scope, args = access.movement_condition(auth(token))
    c = db()
    conds = [scope]
    if d1: conds.append("substr(sm.mdate,1,10)>=?"); args.append(d1)
    if d2: conds.append("substr(sm.mdate,1,10)<=?"); args.append(d2)
    if wid: conds.append('sm.wid=?'); args.append(wid)
    if direction: conds.append('sm.direction=?'); args.append(direction)
    if btype: conds.append('sm.btype=?'); args.append(btype)
    if pcode: conds.append('p.code=?'); args.append(pcode)
    if billnum: conds.append('sm.billnum LIKE ?'); args.append('%' + billnum + '%')
    if pname: conds.append('p.name LIKE ?'); args.append('%' + pname + '%')
    if kw:
        conds.append('(p.code LIKE ? OR p.name LIKE ? OR p.pym LIKE ? OR sm.billnum LIKE ? OR p.barcode LIKE ?)')
        args += ['%' + kw + '%'] * 5
    w = ' AND '.join(conds)
    rows = [dict(r) for r in c.execute(
        'SELECT sm.mdate, sm.billnum, sm.btype, '
        'COALESCE(po.custom_num, so.custom_num, "") AS custom_num, '
        'w.name AS warehouse, '
        'COALESCE(po.supplier, so.customer, ms.partner, ms.reason, "") AS partner, '
        'COALESCE(po.auditor, so.auditor, "") AS auditor, '
        'p.code, p.barcode, p.name, p.unit, p.spec, p.color, p.brand, '
        'sm.qty, sm.price, sm.qty*sm.price AS amount, '
        'COALESCE(po.memo, so.memo, ms.reason, "") AS memo1, p.memo AS memo2, '
        'sm.direction, sm.operator '
        'FROM stock_moves sm JOIN products p ON sm.pid=p.id JOIN warehouses w ON sm.wid=w.id '
        'LEFT JOIN purchase_orders po ON po.num=sm.billnum '
        'LEFT JOIN sale_orders so ON so.num=sm.billnum '
        'LEFT JOIN misc_stock ms ON ms.num=sm.billnum '
        'WHERE ' + w + ' ORDER BY sm.mdate DESC LIMIT 1000', args)]
    c.close()
    return rows



# ==================== 生产入库单易特化: 多行明细/部门/审核 ====================
def _ensure_prodbills():
    with DB_LOCK:
        c = db()
        have = set(r[1] for r in c.execute('PRAGMA table_info(productions)'))
        for col in ["dept TEXT DEFAULT ''", "audit TEXT DEFAULT '待审核'", "auditor TEXT DEFAULT ''", "price REAL DEFAULT 0", "stock_applied INTEGER DEFAULT 1", "keyman TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                c.execute('ALTER TABLE productions ADD COLUMN ' + col)
        c.commit(); c.close()

_ensure_prodbills()

def _locked_production(c, num):
    """先锁定再判断状态，审核、反审、修改与删除共用同一事务边界。"""
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    sql = 'SELECT * FROM productions WHERE num=? ORDER BY id'
    rows = [dict(r) for r in c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (num,))]
    if not rows:
        raise HTTPException(404, '生产单不存在')
    if c.execute('SELECT 1 FROM material_requisitions WHERE production_num=? LIMIT 1', (num,)).fetchone():
        raise HTTPException(409, '历史关联单据已过账，不能单独反审、修改或删除')
    for r in rows:
        if r['stock_applied'] is None:
            r['stock_applied'] = 1
    states = {(r['ptype'], r['audit'] or '待审核', r['stock_applied'], r['plan_num']) for r in rows}
    if len(states) != 1 or rows[0]['stock_applied'] not in (0, 1):
        raise HTTPException(409, '生产单明细状态不一致，请核对原单及库存流水')
    if rows[0]['ptype'] == '生产入库' and not rows[0]['stock_applied']:
        if rows[0]['audit'] == '已审核' or any(r['receipt_moves_hash'] for r in rows) or c.execute(
                'SELECT 1 FROM stock_moves WHERE billnum=? LIMIT 1', (num,)).fetchone():
            raise HTTPException(409, '生产入库单状态与库存流水不一致，请核对原单')
    return rows


def _receipt_moves(c, num):
    sql = 'SELECT btype,pid,wid,qty,direction FROM stock_moves WHERE billnum=? ORDER BY id'
    return [(r['btype'], r['pid'], r['wid'], r['qty'], r['direction'])
            for r in c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (num,))]


def _receipt_hash(moves):
    return hashlib.sha256(json.dumps(moves, allow_nan=False).encode()).hexdigest()


def _deduct_receipt_stock(c, pid, wid, qty, *, reversal=False):
    sql = 'SELECT qty FROM stock WHERE pid=? AND wid=?'
    row = c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (pid, wid)).fetchone()
    have = float(row['qty']) if row else 0
    # 允许浮点加减造成的舍入误差，例如 0.3 - 0.2 略小于 0.1。
    if not math.isfinite(have) or (have < qty and not math.isclose(have, qty, rel_tol=1e-14, abs_tol=0)):
        p = c.execute('SELECT name FROM products WHERE id=?', (pid,)).fetchone()
        msg = '库存不足，无法反审' if reversal else '库存不足'
        raise HTTPException(400, f"{msg}: {p['name'] if p else pid} (现有 {have}, 需 {qty})")
    c.execute('UPDATE stock SET qty=? WHERE pid=? AND wid=?', (max(0, have - qty), pid, wid))


def _post_receipt(c, rows, num, operator):
    """New receipts post finished goods only. Historical movements remain reversible."""
    insert = ('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) '
              'VALUES(?,?,?,?,?,?,?,?,?)')
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for row in rows:
        pid, wid, qty = int(row['pid']), int(row['wid']), float(row['qty'])
        price = float(row.get('price') or 0)
        if not math.isfinite(qty) or qty <= 0:
            raise HTTPException(400, '入库数量必须大于零')
        stock_add(c.cursor(), pid, wid, qty, price, 1)
        c.execute(insert, (num, '生产入库', pid, wid, qty, price, 1, operator, now))
    c.execute('UPDATE productions SET receipt_moves_hash=? WHERE num=?', (_receipt_hash(_receipt_moves(c, num)), num))


def _reverse_receipt(c, rows, num):
    """按原流水回冲。旧单没有校验值，仍必须逐行匹配成品和仓库。"""
    moves = _receipt_moves(c, num)
    error = HTTPException(409, '原生产入库流水缺失或与单据不符，请核对后再操作')
    finished = Counter((r['pid'], r['wid'], r['qty']) for r in rows)
    warehouses = {r['wid'] for r in rows}
    deltas = defaultdict(list)
    for kind, pid, wid, qty, direction in moves:
        if not pid or not wid or wid not in warehouses or not qty or not math.isfinite(qty) or qty < 0:
            raise error
        if direction == 1 and kind == '生产入库':
            finished[pid, wid, qty] -= 1
        elif direction != -1 or kind not in ('生产入库', '生产领料'):
            raise error
        deltas[pid, wid].append(-direction * qty)
    hashes = {r['receipt_moves_hash'] for r in rows}
    if any(finished.values()) or (hashes != {None} and hashes != {_receipt_hash(moves)}):
        raise error

    # 同一物料可能既是本单成品又是下行的材料，按仓库合计实际增减量。
    for (pid, wid), amounts in sorted(deltas.items()):
        delta = math.fsum(amounts)
        if delta < 0:
            _deduct_receipt_stock(c, pid, wid, -delta, reversal=True)
        elif delta > 0:
            if c.execute('UPDATE stock SET qty=qty+? WHERE pid=? AND wid=?', (delta, pid, wid)).rowcount != 1:
                raise HTTPException(409, '原材料库存记录缺失，请核对后再操作')
    c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
    c.execute('UPDATE productions SET receipt_moves_hash=NULL WHERE num=?', (num,))


class ProdItem(BaseModel):
    pid: int; qty: float; price: float = 0; memo: str = ''

@app.post('/api/production/in_batch')
def production_in_batch(req: dict, token: str = ''):
    user = auth(token)
    access.require_entry(user, 'prod_in', req.get('dept'))
    mdate = req.get('mdate'); wid = int(req.get('wid')); dept = str(req.get('dept') or '').strip()
    keyman = req.get('keyman', ''); memo = req.get('memo', '')
    items = req.get('items', [])
    if not items: raise HTTPException(400, '没有明细行')
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        total_amt = 0
        try:
            plan = plans.lock(c, req.get('plan_num'))
            plans.validate(c, plan, '生产入库', wid, items)
            num = _next_production_num(c, 'SCR')
            for it in items:
                pid = int(it['pid']); qty = float(it.get('qty', 1)); price = float(it.get('price', 0))
                pm = c.execute('SELECT name, price_in FROM products WHERE id=?', (pid,)).fetchone()
                if not pm: raise HTTPException(400, '产品不存在: ' + str(pid))
                if not price: price = pm['price_in'] or 0
                cur.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,audit,price,stock_applied,keyman,plan_num) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (num, mdate, '生产入库', pid, wid, qty, user['username'], memo or it.get('memo', ''), dept, '待审核', price, 0, keyman, plan['num'] if plan else ''))
                total_amt += qty * price
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': round(total_amt, 2), 'materials': 0, 'audit': '待审核'}

class ProdAuditReq(BaseModel):
    status: str
    auditor: str = ''

@app.post('/api/production/{num}/audit')
def production_audit(num: str, req: ProdAuditReq, token: str = ''):
    return _audit_production(auth(token), num, req)


def _audit_production(user, num, req, mobile_key=None):
    """生产入库/领料审核与反审：保存待审核不动库存，审核时执行库存，反审时回冲。"""
    if req.status not in ('已审核', '待审核'):
        raise HTTPException(400, '生产单审核状态无效')
    with DB_LOCK, closing(db()) as c:
        rows = _locked_production(c, num)
        access.require(user, rows, 'audit' if req.status == '已审核' else 'reverse', mobile_key)
        old_audit = rows[0].get('audit') or '待审核'
        if old_audit == req.status:
            return {'ok': 1}
        ptype = rows[0].get('ptype') or '生产领料'
        is_issue = ptype == '生产领料'
        is_in = ptype == '生产入库'
        pending = [r for r in rows if int(r.get('stock_applied') or 0) == 0]
        applied = [r for r in rows if int(r.get('stock_applied') or 0) == 1]
        plan = plans.lock(c, rows[0]['plan_num'])
        try:
            if old_audit == '已审核' and req.status != '已审核':
                # 反审：按单据类型回冲库存
                if applied:
                    if is_issue:
                        for r in applied:
                            stock_add(c.cursor(), int(r['pid']), int(r['wid']), float(r['qty']), float(r.get('price') or 0), +1)
                        c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
                    elif is_in:
                        _reverse_receipt(c, applied, num)
                c.execute('UPDATE productions SET stock_applied=0 WHERE num=?', (num,))
            elif old_audit != '已审核' and req.status == '已审核':
                # 审核：只处理尚未执行库存的明细
                if pending:
                    plans.validate(c, plan, ptype, pending[0]['wid'], pending)
                    if is_issue:
                        by_warehouse = defaultdict(list)
                        for r in pending:
                            by_warehouse[int(r['wid'])].append(r)
                        # 不同单据可能同时在两端审核，按固定顺序锁定库存再扣减。
                        for wid in sorted(by_warehouse):
                            _check_outgoing(c, wid, by_warehouse[wid])
                        c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
                        move_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                        for r in pending:
                            stock_add(c.cursor(), int(r['pid']), int(r['wid']), float(r['qty']), float(r.get('price') or 0), -1)
                            c.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                                      (num, '生产领料', int(r['pid']), int(r['wid']), float(r['qty']), float(r.get('price') or 0), -1, user['username'], move_date))
                    elif is_in:
                        _post_receipt(c, pending, num, user['username'])
                    c.execute('UPDATE productions SET stock_applied=1 WHERE num=?', (num,))
            act = '反审' if old_audit == '已审核' and req.status != '已审核' else '审核'
            c.execute('INSERT INTO production_audit_logs(num,action,from_status,to_status,username,realname,memo,created_at) VALUES(?,?,?,?,?,?,?,?)',
                      (num, act, old_audit, req.status, user['username'], user.get('realname') or user['username'], req.auditor or '', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            c.execute('UPDATE productions SET audit=?, auditor=? WHERE num=?',
                      (req.status, user.get('realname') or user['username'], num))
            plans.refresh(c, plan)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return {'ok': 1}



@app.get('/api/production/{num}')
def production_get(num: str, token: str = ''):
    user = auth(token)
    return _get_production(user, num)


def _get_production(user, num, mobile_key=None):
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT pr.*, p.code AS pcode, p.name AS pname, p.unit AS unit, p.spec AS spec, w.name AS wid_name, '
        'EXISTS(SELECT 1 FROM material_requisitions mr WHERE mr.production_num=pr.num) AS mobile_posted '
        'FROM productions pr LEFT JOIN products p ON pr.pid=p.id LEFT JOIN warehouses w ON pr.wid=w.id '
        'WHERE pr.num=? ORDER BY pr.id', (num,))]
    if not rows:
        c.close(); raise HTTPException(404, '生产单不存在')
    try:
        access.require(user, rows, 'read', mobile_key)
    except HTTPException:
        c.close()
        raise
    r0 = rows[0]
    dept = r0.get('dept')
    if dept and str(dept).isdigit():
        drow = c.execute('SELECT name FROM departments WHERE id=?', (int(dept),)).fetchone()
        if drow: dept = drow['name']
    logs = [dict(r) for r in c.execute(
        'SELECT action,from_status,to_status,username,realname,memo,created_at FROM production_audit_logs WHERE num=? ORDER BY id', (num,))]
    unposted = (all(r['audit'] == '待审核' and r['stock_applied'] == 0 and not r['mobile_posted']
                    and not r['receipt_moves_hash'] for r in rows)
                and not c.execute('SELECT 1 FROM stock_moves WHERE billnum=? LIMIT 1', (num,)).fetchone())
    c.close()
    head = {k: r0.get(k) for k in ['num', 'mdate', 'ptype', 'wid', 'wid_name', 'receiver', 'keyman', 'memo', 'audit', 'auditor', 'operator', 'makedate']}
    head['dept'] = dept or ''
    head['mobile_posted'] = bool(r0['mobile_posted'])
    head['actions'] = access.actions(user, r0)
    if _ctx_web_user.get():
        head['unposted'] = unposted
        head['revision'] = r0['id']
        if not unposted:
            head['actions'] = [a for a in head['actions'] if a not in ('edit', 'delete')]
    head['plan_num'] = r0['plan_num'] or ''
    items = [{'pid': r['pid'], 'pcode': r.get('pcode', ''), 'pname': r.get('pname', ''),
              'unit': r.get('unit', ''), 'spec': r.get('spec', ''), 'qty': r.get('qty', 0),
              'price': r.get('price', 0), 'memo': r.get('memo', '')} for r in rows]
    return {'head': head, 'items': items, 'logs': logs}

@app.put('/api/production/{num}')
def production_update(num: str, req: dict, token: str = ''):
    return _update_production(auth(token), num, req)


def _update_production(user, num, req, mobile_key=None):
    items = req.get('items', [])
    if not items: raise HTTPException(400, '没有明细行')
    wid = int(req.get('wid'))
    dept = str(req.get('dept') or '').strip()
    receiver = (req.get('receiver') or '').strip()
    if not dept: raise HTTPException(400, '生产部门必填')
    with DB_LOCK, closing(db()) as c:
        old = _locked_production(c, num)
        access.require(user, old, 'edit', mobile_key)
        if mobile_key:
            if old[0]['audit'] != '待审核':
                raise HTTPException(409, '只能修改待审核单据，请刷新后核对')
            _check_unposted(c, num, old[0]['stock_applied'])
            if req.get('revision') != old[0]['id']:
                raise HTTPException(409, '单据已被修改，请返回详情刷新后再编辑')
        access.require_entry(user, access.KEYS[old[0]['ptype']], dept, 'edit')
        if any((r.get('audit') or '待审核') == '已审核' for r in old):
            raise HTTPException(400, '已审核单据请先反审后再修改')
        ptype = old[0].get('ptype') or '生产领料'
        is_issue = ptype == '生产领料'
        if is_issue and not receiver: raise HTTPException(400, '领料人必填')
        old_applied = any(int(r.get('stock_applied') or 0) == 1 for r in old)
        plan_num = str(req.get('plan_num', old[0]['plan_num']) or '').strip()
        locked = {n: plans.lock(c, n) for n in sorted({old[0]['plan_num'] or '', plan_num}) if n}
        plans.validate(c, locked.get(plan_num), ptype, wid, items)
        cur = c.cursor()
        try:
            # 修改前回冲原单据已执行的库存（兼容旧版本保存即扣库存的单据）
            if old_applied:
                if is_issue:
                    for r in old:
                        stock_add(cur, int(r['pid']), int(r['wid']), float(r['qty']), float(r.get('price') or 0), +1)
                elif ptype == '生产入库':
                    _reverse_receipt(c, old, num)
            # 领料单编辑后仍为待审核，不立即扣库存；审核时统一扣减
            if is_issue:
                _check_outgoing(c, wid, items)
                for pid in {int(it['pid']) for it in items}:
                    if not c.execute('SELECT 1 FROM products WHERE id=?', (pid,)).fetchone():
                        raise HTTPException(400, '产品不存在: ' + str(pid))
                c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            c.execute('DELETE FROM productions WHERE num=?', (num,))
            for it in items:
                pid = int(it['pid']); qty = float(it.get('qty', 1)); price = float(it.get('price') or 0)
                cur.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,receiver,audit,price,stock_applied,keyman) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (num, req.get('mdate') or old[0].get('mdate'), ptype, pid, wid, qty,
                             old[0].get('operator') or user['username'], it.get('memo', req.get('memo', '')),
                             dept, receiver, old[0].get('audit') or '待审核', price, 0, req.get('keyman', '') or old[0].get('keyman', '')))
            c.execute('UPDATE productions SET plan_num=? WHERE num=?', (plan_num, num))
            for plan in locked.values():
                plans.refresh(c, plan)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return {'ok': 1, 'num': num}

@app.delete('/api/production/{num}')
def production_delete(num: str, token: str = ''):
    return _delete_production(auth(token), num)


def _delete_production(user, num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        rows = _locked_production(c, num)
        access.require(user, rows, 'delete', mobile_key)
        if mobile_key:
            for row in rows:
                _check_pending_delete(row, 'ptype', _WEB_PROD[mobile_key])
            _check_unposted(c, num, rows[0]['stock_applied'])
        if any((r.get('audit') or '待审核') == '已审核' for r in rows):
            raise HTTPException(400, '已审核单据请先反审后再删除')
        ptype = rows[0].get('ptype') or '生产领料'
        is_issue = ptype == '生产领料'
        plan = plans.lock(c, rows[0]['plan_num'])
        cur = c.cursor()
        try:
            if any(int(r.get('stock_applied') or 0) == 1 for r in rows):
                if is_issue:
                    for r in rows:
                        stock_add(cur, int(r['pid']), int(r['wid']), float(r['qty']), float(r.get('price') or 0), +1)
                elif ptype == '生产入库':
                    _reverse_receipt(c, rows, num)
            if is_issue:
                c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            c.execute('DELETE FROM productions WHERE num=?', (num,))
            plans.refresh(c, plan)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return {'ok': 1}

@app.delete('/api/warehouses/{wid}')
def wh_del(wid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        n = c.execute('SELECT COUNT(*) FROM warehouses').fetchone()[0]
        if n <= 1:
            c.close(); raise HTTPException(400, '至少保留一个仓库')
        stk = c.execute('SELECT COALESCE(SUM(ABS(qty)),0) FROM stock WHERE wid=?', (wid,)).fetchone()[0]
        if stk > 0:
            c.close(); raise HTTPException(400, '该仓库仍有库存 ' + str(stk) + ', 请先调拨或清空后再删除')
        mv = c.execute('SELECT COUNT(*) FROM stock_moves WHERE wid=?', (wid,)).fetchone()[0]
        cur = c.cursor()
        if mv:
            cur.execute('DELETE FROM stock WHERE wid=?', (wid,))
        cur.execute('DELETE FROM warehouses WHERE id=?', (wid,))
        c.commit(); c.close()
    return {'ok': 1}



ISSUE_WINDOW = 5


def _issue_amounts(items):
    amounts = defaultdict(Decimal)
    for item in items:
        amounts[int(item['pid'])] += Decimal(str(float(item['qty'])))
    return amounts


def _check_recent_issues(c, user, mdate, wid, dept, receiver, items, now, digest, confirmation):
    # 领料端传部门编号，旧单也可能保存部门名称。
    names = {str(r[0]): r[1] for r in c.execute('SELECT id,name FROM departments')}
    dept = names.get(dept, dept)
    since = (now - timedelta(minutes=ISSUE_WINDOW)).strftime('%Y-%m-%d %H:%M:%S')
    recent = defaultdict(list)
    for row in c.execute(
            "SELECT id,num,mdate,ptype,wid,dept,receiver,pid,qty,audit,makedate,operator FROM productions "
            "WHERE num IN (SELECT num FROM productions WHERE ptype='生产领料' AND mdate=? AND wid=? AND makedate>=?) "
            "ORDER BY id DESC", (mdate, wid, since)):
        recent[row['num']].append(row)
    amounts = _issue_amounts(items)
    for num, rows in recent.items():
        if any(r['ptype'] != '生产领料' or r['mdate'] != mdate or r['wid'] != wid or
               names.get(r['dept'], r['dept'] or '') != dept or (r['receiver'] or '').strip() != receiver or
               not r['pid'] or not r['qty'] for r in rows):
            continue
        if _issue_amounts(rows) != amounts:
            continue
        head = rows[0]
        # 只确认本次提交和当前匹配的最新单。另一端抢先开单后需重新核对。
        challenge = hashlib.sha256(f"{digest}:{head['id']}:{head['audit']}".encode()).hexdigest()
        if confirmation == challenge:
            return
        can_read = all(access.allowed(user, row) for row in rows)
        reference = f" {num}（{head['audit']}，{head['makedate']}）" if can_read else ''
        msg = (f"近 {ISSUE_WINDOW} 分钟已有相同领料单{reference}。"
               "领料日期、部门、领料人、仓库、物料和数量均相同。请核对是否确需再领一次。")
        raise HTTPException(409, msg, headers={'X-JXC-Duplicate': challenge})


def _submit_issue(user, req, source):
    access.require_entry(user, 'prod_out', req.get('dept'))
    request_id = req.get('request_id', '')
    if not isinstance(request_id, str) or len(request_id) > 128 or request_id.strip() != request_id or '\0' in request_id:
        raise HTTPException(400, '领料请求编号无效')
    username = user['username']
    body = {k: v for k, v in req.items() if k != 'duplicate_confirmation'}
    digest = hashlib.sha256(json.dumps([username, source, body], sort_keys=True).encode()).hexdigest()
    with DB_LOCK, closing(db()) as c:
        if request_id:
            # 与建单共用事务。并发重试等首笔提交后复用原结果，失败或取消不占用编号。
            inserted = c.execute('INSERT INTO issue_requests(username,request_id,payload_hash) VALUES(?,?,?) '
                                 'ON CONFLICT(username,request_id) DO NOTHING', (username, request_id, digest))
            if not inserted.rowcount:
                row = c.execute('SELECT payload_hash,result FROM issue_requests WHERE username=? AND request_id=?',
                                (username, request_id)).fetchone()
                if row['payload_hash'] != digest:
                    raise HTTPException(409, '领料请求编号已使用，提交内容不同，请先核对原单')
                result = json.loads(row['result'])
                current = c.execute('SELECT audit FROM productions WHERE num=? LIMIT 1', (result['num'],)).fetchone()
                if not current:
                    raise HTTPException(409, '原领料单已删除，请重新开单')
                return dict(result, audit=current[0], replayed=True)
        plan = plans.lock(c, req.get('num') if source == 'plan' else req.get('plan_num'))
        if source == 'plan':
            if not plan or plan['status'] != '待领料':
                raise HTTPException(409, '该计划已转领料，请核对现有领料单')
            req = dict(req, wid=plan['wid'], memo='由领料计划转入', keyman=user.get('realname') or username,
                       items=[dict(r) for r in c.execute('SELECT pid,qty FROM material_plan_items WHERE num=?', (plan['num'],))])
        result = _save_issue(c, user, req, plan, 'SCQ' if source == 'batch' else 'SCL', digest)
        if request_id:
            c.execute('UPDATE issue_requests SET result=? WHERE username=? AND request_id=?',
                      (json.dumps(result), username, request_id))
        c.commit()
        return result


def _save_issue(c, user, req, plan, prefix, digest):
    wid, mdate, items = req['wid'], req['mdate'], req['items']
    dept, receiver = req['dept'].strip(), req['receiver'].strip()
    memo, keyman = req.get('memo', ''), req.get('keyman', '')
    plans.validate(c, plan, '生产领料', wid, items)
    # 相同物料的并发保存先按顺序锁定库存，再核对刚提交的单据。
    _check_outgoing(c, wid, items)
    now = datetime.now()
    _check_recent_issues(c, user, mdate, wid, dept, receiver, items, now, digest, req.get('duplicate_confirmation'))
    num = _next_production_num(c, prefix)
    total = 0
    for it in items:
        pid, qty = int(it['pid']), float(it['qty'])
        price = c.execute('SELECT price_in FROM products WHERE id=?', (pid,)).fetchone()[0] or 0
        c.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,receiver,audit,price,stock_applied,keyman,plan_num,makedate) '
                  'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (num, mdate, '生产领料', pid, wid, qty, user['username'], memo or it.get('memo', ''),
                   dept, receiver, '待审核', price, 0, keyman, plan['num'] if plan else '', now.strftime('%Y-%m-%d %H:%M:%S')))
        total += qty * price
    plans.refresh(c, plan)
    return {'num': num, 'total': round(total, 2), 'audit': '待审核', 'materials': len(items)}


@app.post('/api/production/out_batch')
def production_out_batch(req: dict, token: str = ''):
    user = auth(token)
    try:
        wid = int(req.get('wid'))
        mdate = date.fromisoformat(req.get('mdate')).isoformat()
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(400, '请核对领料日期和仓库')
    dept = str(req.get('dept') or '').strip()
    receiver = str(req.get('receiver') or '').strip()
    items = req.get('items', [])
    if not dept: raise HTTPException(400, '领料部门必填')
    if not receiver: raise HTTPException(400, '领料人必填')
    if not items: raise HTTPException(400, '没有明细行')
    return _submit_issue(user, dict(req, wid=wid, mdate=mdate, dept=dept, receiver=receiver), 'batch')



# ==================== 产品库存易特化 ====================
def _ensure_stockcols():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(stock)'))
        for col in ["cost REAL DEFAULT 0", "pos TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                cc.execute('ALTER TABLE stock ADD COLUMN ' + col)
        cc.commit(); cc.close()

_ensure_stockcols()

@app.get('/api/stock2')
def stock2_list(wid: int = 0, kw: str = '', hide0: int = 0, token: str = ''):
    auth(token)
    c = db()
    sql = ('SELECT s.pid, s.wid, w.name AS warehouse, p.code, p.name, p.unit, p.spec, p.color, p.brand, '
           'p.sort, p.price_in, p.price_maxin, p.price_min, s.qty, '
           'COALESCE(NULLIF(s.cost,0), p.price_in, 0) AS cost, '
           's.qty * COALESCE(NULLIF(s.cost,0), p.price_in, 0) AS amount, '
           'p.lowqty, p.maxqty, s.pos, '
           '(SELECT MAX(substr(mdate,1,10)) FROM stock_moves WHERE pid=s.pid AND wid=s.wid AND btype=\'盘点\') AS last_check, '
           '(SELECT MAX(substr(mdate,1,10)) FROM stock_moves WHERE pid=s.pid AND direction=-1) AS last_sale '
           'FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id WHERE 1=1')
    args = []
    if wid: sql += ' AND s.wid=?'; args.append(wid)
    if kw:
        sql += ' AND (p.code LIKE ? OR p.name LIKE ? OR p.pym LIKE ? OR p.barcode LIKE ? OR p.spec LIKE ?)'
        args += ['%' + kw + '%'] * 5
    if hide0: sql += ' AND s.qty <> 0'
    sql += ' ORDER BY w.name, p.code'
    rows = [dict(r) for r in c.execute(sql, args)]
    c.close()
    return rows

class StockAdjReq(BaseModel):
    wid: int
    pid: int
    value: float
    mode: str = 'add'   # add=增减, set=设为

@app.post('/api/stock/adjust')
def stock_adjust(req: StockAdjReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        row = c.execute('SELECT qty FROM stock WHERE pid=? AND wid=?', (req.pid, req.wid)).fetchone()
        cur_qty = row['qty'] if row else 0
        newqty = req.value if req.mode == 'set' else cur_qty + req.value
        diff = newqty - cur_qty
        if diff == 0:
            c.close(); return {'ok': 1, 'qty': cur_qty}
        p = c.execute('SELECT price_in FROM products WHERE id=?', (req.pid,)).fetchone()
        price = p['price_in'] if p and p['price_in'] else 0
        cur = c.cursor()
        stock_add(cur, req.pid, req.wid, abs(diff), price, 1 if diff > 0 else -1)
        cur.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)",
                    ('ADJ' + datetime.now().strftime('%Y%m%d%H%M%S'), '调整', req.pid, req.wid, abs(diff), price, 1 if diff > 0 else -1, user['username'], datetime.now().strftime('%Y-%m-%d')))
        c.commit(); c.close()
    return {'ok': 1, 'qty': newqty}

class StockCostReq(BaseModel):
    wid: int
    pid: int
    cost: float

@app.post('/api/stock/adjcost')
def stock_adjcost(req: StockCostReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        r = c.execute('SELECT 1 FROM stock WHERE pid=? AND wid=?', (req.pid, req.wid)).fetchone()
        if r:
            c.execute('UPDATE stock SET cost=? WHERE pid=? AND wid=?', (req.cost, req.pid, req.wid))
        else:
            c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(?,?,0,?)', (req.pid, req.wid, req.cost))
        c.commit(); c.close()
    return {'ok': 1}

class StockPosReq(BaseModel):
    wid: int
    pid: int
    pos: str

@app.post('/api/stock/adjpos')
def stock_adjpos(req: StockPosReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        r = c.execute('SELECT 1 FROM stock WHERE pid=? AND wid=?', (req.pid, req.wid)).fetchone()
        if r:
            c.execute('UPDATE stock SET pos=? WHERE pid=? AND wid=?', (req.pos, req.pid, req.wid))
        else:
            c.execute('INSERT INTO stock(pid,wid,qty,pos) VALUES(?,?,0,?)', (req.pid, req.wid, req.pos))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== 库存单据主从查询(调拨/报损/报溢/盘点) ====================
def _ensure_misccols():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(misc_stock)'))
        for col in ["wid_from INTEGER DEFAULT 0", "wid_to INTEGER DEFAULT 0",
                    "audit TEXT DEFAULT '待审核'", "auditor TEXT DEFAULT ''", "custom_num TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                cc.execute('ALTER TABLE misc_stock ADD COLUMN ' + col)
        cc.commit(); cc.close()

_ensure_misccols()

@app.get('/api/miscq')
def miscq_list(bname: str, token: str = '', d1: str = '', d2: str = '', wfrom: int = 0, wto: int = 0,
               wid: int = 0, audit: str = '', kw: str = ''):
    auth(token)
    c = db()
    conds, args = ['ms.btype=?'], [bname]
    if d1: conds.append("substr(ms.mdate,1,10)>=?"); args.append(d1)
    if d2: conds.append("substr(ms.mdate,1,10)<=?"); args.append(d2)
    if wfrom: conds.append('ms.wid_from=?'); args.append(wfrom)
    if wto: conds.append('ms.wid_to=?'); args.append(wto)
    if wid: conds.append('ms.wid=?'); args.append(wid)
    if audit: conds.append("COALESCE(ms.audit,'待审核')=?"); args.append(audit)
    if kw: conds.append('(ms.num LIKE ? OR ms.reason LIKE ? OR ms.custom_num LIKE ?)'); args += ['%' + kw + '%'] * 3
    rows = [dict(r) for r in c.execute(
        'SELECT ms.num, ms.mdate, ms.btype, ms.reason, ms.keyman, ms.operator, ms.total, '
        'ms.wid, ms.wid_from, ms.wid_to, ms.custom_num, COALESCE(ms.audit,\'待审核\') AS audit, ms.auditor, '
        'w.name AS warehouse, wf.name AS wname_from, wt.name AS wname_to '
        'FROM misc_stock ms '
        'LEFT JOIN warehouses w ON ms.wid=w.id '
        'LEFT JOIN warehouses wf ON ms.wid_from=wf.id '
        'LEFT JOIN warehouses wt ON ms.wid_to=wt.id '
        'WHERE ' + ' AND '.join(conds) + ' ORDER BY ms.mdate DESC, ms.num DESC', args)]
    c.close()
    return rows

@app.get('/api/miscq/{num}')
def miscq_detail(num: str, token: str = ''):
    auth(token)
    c = db()
    head = c.execute('SELECT * FROM misc_stock WHERE num=?', (num,)).fetchone()
    if not head:
        c.close(); raise HTTPException(404, '不存在')
    items = [dict(r) for r in c.execute('SELECT * FROM misc_stock_items WHERE num=?', (num,))]
    c.close()
    return {'head': dict(head), 'items': items}

class MiscqAuditReq(BaseModel):
    status: str
    auditor: str = ''

@app.post('/api/miscq/{num}/audit')
def miscq_audit(num: str, req: MiscqAuditReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        updated = c.execute("UPDATE misc_stock SET audit=?, auditor=? WHERE num=? AND btype<>'生产退料'", (req.status, req.auditor or user['realname'], num))
        if not updated.rowcount:
            c.rollback(); c.close()
            raise HTTPException(409, '单据不存在或不支持此审核操作')
        c.commit(); c.close()
    return {'ok': 1}



def _reverse_check(c, head, moves):
    num, wid = head['num'], head['wid']
    _open_periods(c, head['mdate'])
    purchase = _locked_row(c, 'SELECT supplier,mdate,wid FROM purchase_orders WHERE num=?', (num,))
    if (not num.startswith('PD') or head['btype'] != '盘点' or not purchase or
            purchase['supplier'] != '库存盘点' or purchase['wid'] != wid or purchase['mdate'] != head['mdate']):
        raise HTTPException(409, '盘点单据关联异常，请核对原单')
    expected = sorted((m['pid'], m['qty']) for m in moves)
    for table in ('misc_stock_items', 'purchase_items'):
        items = [(i['pid'], i['qty']) for i in c.execute(
            'SELECT pid,qty FROM ' + table + ' WHERE num=? ORDER BY pid,qty', (num,))]
        if expected != items:
            raise HTTPException(409, '盘点明细与库存流水不符，请核对原单')
    changes = defaultdict(float)
    for m in moves:
        if (m['btype'] != '库存盘点' or m['wid'] != wid or m['direction'] not in (-1, 1)
                or not math.isfinite(m['qty']) or m['qty'] <= 0):
            raise HTTPException(409, '盘点库存流水异常')
        changes[m['pid']] -= m['direction'] * m['qty']
    for pid, qty in sorted(changes.items()):
        row = _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (pid, wid))
        if not row or row['qty'] + qty < 0:
            raise HTTPException(409, '盘点回冲库存不足，请先核对后续出库')
        c.execute('UPDATE stock SET qty=qty+? WHERE pid=? AND wid=?', (qty, pid, wid))
    c.execute('DELETE FROM purchase_items WHERE num=?', (num,))
    c.execute('DELETE FROM purchase_orders WHERE num=?', (num,))


@app.delete('/api/miscq/{num}')
def miscq_del(num: str, token: str = ''):
    auth(token)
    return _delete_miscq(num)


def _delete_miscq(num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '不存在')
        if mobile_key:
            _check_pending_delete(head, 'btype', _WEB_MISC[mobile_key])
        if head['btype'] == '生产退料':
            raise HTTPException(409, '请从生产退料查询撤销退料单')
        moves = c.execute('SELECT btype,pid,wid,qty,direction FROM stock_moves WHERE billnum=?', (num,)).fetchall()
        cur = c.cursor()
        if head['btype'] == '盘点' or num.startswith('PD'):
            _reverse_check(c, head, moves)
        elif head['btype'] == '调拨' or num.startswith('DB'):
            _open_periods(c, head['mdate'])
            transfer_cost.reverse(c, head, cost_method_get(c))
        else:
            for m in moves:
                stock_add(cur, m['pid'], m['wid'], m['qty'], 0, -m['direction'])
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
        cur.execute('DELETE FROM misc_stock WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}



# ==================== 财务往来账务(单据流水主从) ====================
@app.get('/api/finance/bills')
def finance_bills(kind: str = 'supplier', partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    with closing(db()) as c:
        return trade_ledger.window(c, kind, partner, d1, d2)[0][::-1]

@app.get('/api/finance/bill/{num}')
def finance_bill_detail(num: str, token: str = ''):
    auth(token)
    with closing(db()) as c:
        return dict(items=trade_ledger.details(c, num))



# ==================== 应付/应收 汇总(易特列: 应付/实付/优惠/欠款/已开票/未开票) ====================
@app.get('/api/finance/summary2')
def finance_summary2(kind: str = 'supplier', token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    with closing(db()) as c:
        return trade_ledger.summary(c, kind, d1, d2)



# ==================== 对账单 ====================
@app.get('/api/finance/statement')
def finance_statement(kind: str = 'supplier', partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    auth(token)
    with closing(db()) as c:
        return trade_ledger.statement(c, kind, partner, d1, d2)



# ==================== 收入/支出管理 + 银行流水账 ====================
def _ensure_iecols():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(income_expense)'))
        for col in ["audit TEXT DEFAULT '待审核'", "auditor TEXT DEFAULT ''", "keyman TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                cc.execute('ALTER TABLE income_expense ADD COLUMN ' + col)
        cc.commit(); cc.close()

_ensure_iecols()

@app.get('/api/income_expense_q')
def ie_list_q(ietype: str = '', token: str = '', d1: str = '', d2: str = '', category: str = '', audit: str = ''):
    auth(token)
    c = db()
    conds, args = [], []
    if ietype: conds.append('ietype=?'); args.append(ietype)
    if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
    if category: conds.append('category=?'); args.append(category)
    if audit: conds.append("COALESCE(audit,'待审核')=?"); args.append(audit)
    w = (' WHERE ' + ' AND '.join(conds)) if conds else ''
    rows = [dict(r) for r in c.execute('SELECT * FROM income_expense' + w + ' ORDER BY mdate DESC, num DESC', args)]
    c.close()
    return rows

class IEAuditReq(BaseModel):
    status: str
    auditor: str = ''

@app.post('/api/income_expense/{num}/audit')
def ie_audit(num: str, req: IEAuditReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        c.execute('UPDATE income_expense SET audit=?, auditor=? WHERE num=?', (req.status, req.auditor or user['realname'], num))
        c.commit(); c.close()
    return {'ok': 1}

@app.get('/api/bankflow')
def bankflow_list(token: str = '', account: str = '', d1: str = '', d2: str = ''):
    auth(token)
    c = db()
    rows = []
    cond_b, args_b = ['1=1'], []
    if account: cond_b.append('account=?'); args_b.append(account)
    if d1: cond_b.append('substr(mdate,1,10)>=?'); args_b.append(d1)
    if d2: cond_b.append('substr(mdate,1,10)<=?'); args_b.append(d2)
    for r in c.execute('SELECT num, mdate, account, btype, partner, way, amount, memo, operator FROM bank_bills WHERE ' + ' AND '.join(cond_b), args_b):
        d = dict(r)
        inflow = ('收款' in (d['btype'] or ''))
        rows.append({'mdate': d['mdate'], 'account': d['account'], 'btype': d['btype'], 'num': d['num'],
                     'partner': d['partner'] or '', 'memo': d['memo'] or '', 'way': d['way'] or '',
                     'inflow': d['amount'] if inflow else 0, 'outflow': 0 if inflow else d['amount'],
                     'operator': d['operator'] or ''})
    cond_i, args_i = ['1=1'], []
    if account: cond_i.append('account=?'); args_i.append(account)
    if d1: cond_i.append('substr(mdate,1,10)>=?'); args_i.append(d1)
    if d2: cond_i.append('substr(mdate,1,10)<=?'); args_i.append(d2)
    for r in c.execute('SELECT num, mdate, account, ietype, category, amount, memo, operator FROM income_expense WHERE ' + ' AND '.join(cond_i), args_i):
        d = dict(r)
        inflow = (d['ietype'] == '收入')
        rows.append({'mdate': d['mdate'], 'account': d['account'] or '', 'btype': '收入' if inflow else '支出', 'num': d['num'],
                     'partner': d['category'] or '', 'memo': d['memo'] or '', 'way': '',
                     'inflow': d['amount'] if inflow else 0, 'outflow': 0 if inflow else d['amount'],
                     'operator': d['operator'] or ''})
    c.close()
    rows.sort(key=lambda x: (x['mdate'] or '', x['num'] or ''))
    bal = 0
    for r in rows:
        bal += (r['inflow'] or 0) - (r['outflow'] or 0)
        r['balance'] = round(bal, 2)
    return rows



# ==================== 预付款/预收款单据 ====================
def _ensure_bankbillcols():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(bank_bills)'))
        for col in ["audit TEXT DEFAULT '待审核'", "auditor TEXT DEFAULT ''", "keyman TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                cc.execute('ALTER TABLE bank_bills ADD COLUMN ' + col)
        cc.commit(); cc.close()

_ensure_bankbillcols()

@app.get('/api/fundbill')
def fundbill_list(btype: str, token: str = '', partner: str = '', d1: str = '', d2: str = '', audit: str = ''):
    auth(token)
    c = db()
    conds, args = ['btype=?'], [btype]
    if partner: conds.append('partner=?'); args.append(partner)
    if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
    if audit: conds.append("COALESCE(audit,'待审核')=?"); args.append(audit)
    rows = [dict(r) for r in c.execute('SELECT * FROM bank_bills WHERE ' + ' AND '.join(conds) + ' ORDER BY mdate DESC, num DESC', args)]
    # 余额: 该伙伴累计预付-已冲(简化: 累计金额)
    c.close()
    return rows

class FundBillReq(BaseModel):
    btype: str
    partner: str
    mdate: str
    account: str = ''
    amount: float = 0
    way: str = ''
    keyman: str = ''
    memo: str = ''

@app.post('/api/fundbill')
def fundbill_add(req: FundBillReq, token: str = ''):
    user = auth(token)
    if req.btype not in ('预付款', '预收款'):
        raise HTTPException(400, '未知预收付类型')
    num = new_num('YF' if req.btype == '预付款' else 'YS')
    with DB_LOCK, closing(db()) as c:
        _open_periods(c, req.mdate)
        cur = c.cursor()
        cur.execute('INSERT INTO bank_bills(num,mdate,account,btype,partner,amount,way,memo,operator,keyman,audit) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (num, req.mdate, req.account, req.btype, req.partner, req.amount, req.way, req.memo, user['username'], req.keyman, '待审核'))
        if req.account:
            r2 = c.execute('SELECT id FROM bank_accounts WHERE name=?', (req.account,)).fetchone()
            if r2:
                delta = -req.amount if req.btype == '预付款' else req.amount
                c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r2['id']))
        c.commit(); c.close()
    return {'num': num}

@app.delete('/api/fundbill/{num}')
def fundbill_del(num: str, token: str = ''):
    auth(token)
    return _delete_fundbill(num)


def _delete_fundbill(num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT * FROM bank_bills WHERE num=?', (num,))
        if not row:
            c.close(); raise HTTPException(404, '不存在')
        if mobile_key:
            _check_pending_delete(row, 'btype', _WEB_FUNDS[mobile_key])
        _open_periods(c, row['mdate'])
        if row['btype'] not in ('预付款', '预收款'):
            raise HTTPException(409, '请从原业务单据删除此流水')
        if row['account']:
            r2 = c.execute('SELECT id FROM bank_accounts WHERE name=?', (row['account'],)).fetchone()
            if r2:
                delta = row['amount'] if row['btype'] == '预付款' else -row['amount']
                c.execute('UPDATE bank_accounts SET balance=balance+? WHERE id=?', (delta, r2['id']))
        c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

@app.post('/api/fundbill/{num}/audit')
def fundbill_audit(num: str, req: IEAuditReq, token: str = ''):
    user = auth(token)
    with DB_LOCK:
        c = db()
        c.execute('UPDATE bank_bills SET audit=?, auditor=? WHERE num=?', (req.status, req.auditor or user['realname'], num))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== B1: 信用额度 + 审核留痕 ====================
def _ensure_credit_tables():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(customers)'))
        if 'credit_limit' not in have:
            cc.execute('ALTER TABLE customers ADD COLUMN credit_limit REAL DEFAULT 0')
        cc.execute('CREATE TABLE IF NOT EXISTS approval_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, action TEXT, level INTEGER DEFAULT 1, username TEXT, remark TEXT, ts TEXT)')
        cc.commit(); cc.close()

_ensure_credit_tables()

def _setting_get(c, key, default=''):
    r = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return r['value'] if r else default

class CreditReq(BaseModel):
    credit_limit: float

@app.post('/api/customer_credit/{cid}')
def customer_credit_set(cid: int, req: CreditReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('UPDATE customers SET credit_limit=? WHERE id=?', (req.credit_limit, cid))
        c.commit(); c.close()
    return {'ok': 1}

class CreditModeReq(BaseModel):
    mode: str   # off | warn | block

@app.get('/api/credit_mode')
def credit_mode_get(token: str = ''):
    c = db()
    v = _setting_get(c, 'credit_mode', 'warn')
    c.close()
    return {'mode': v}

@app.post('/api/credit_mode')
def credit_mode_set(req: CreditModeReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute('SELECT 1 FROM settings WHERE key=?', ('credit_mode',)).fetchone():
            c.execute('UPDATE settings SET value=? WHERE key=?', (req.mode, 'credit_mode'))
        else:
            c.execute('INSERT INTO settings(key,value) VALUES(?,?)', ('credit_mode', req.mode))
        c.commit(); c.close()
    return {'ok': 1}

@app.get('/api/customers_credit')
def customers_credit(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT id, name, COALESCE(money,0) AS receivable, COALESCE(credit_limit,0) AS credit_limit '
        'FROM customers ORDER BY receivable DESC')]
    c.close()
    for r in rows:
        r['over'] = 1 if (r['credit_limit'] > 0 and r['receivable'] > r['credit_limit']) else 0
    return rows

@app.get('/api/approval/logs/{num}')
def approval_logs(num: str, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM approval_logs WHERE billnum=? ORDER BY id', (num,))]
    c.close()
    return rows

def _log_approval(c, num, btype, action, username, remark='', level=1):
    c.execute('INSERT INTO approval_logs(billnum,btype,action,level,username,remark,ts) VALUES(?,?,?,?,?,?,?)',
              (num, btype, action, level, username, remark, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))



# ==================== B3: 成本核算 (moving / fifo) ====================
def _ensure_cost_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS cost_layers(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, mdate TEXT, billnum TEXT, qty_remain REAL DEFAULT 0, unit_cost REAL DEFAULT 0)')
        have = set(r[1] for r in cc.execute('PRAGMA table_info(sale_items)'))
        if 'cost' not in have:
            cc.execute('ALTER TABLE sale_items ADD COLUMN cost REAL DEFAULT 0')
        cc.commit(); cc.close()

_ensure_cost_tables()

def cost_method_get(c):
    return _setting_get(c, 'cost_method', 'moving')

@app.get('/api/cost_method')
def api_cost_method_get(token: str = ''):
    c = db(); v = cost_method_get(c); c.close()
    return {'method': v}

class CostMethodReq(BaseModel):
    method: str  # moving | fifo

@app.post('/api/cost_method')
def api_cost_method_set(req: CostMethodReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        if c.execute("SELECT 1 FROM settings WHERE key='cost_method'").fetchone():
            c.execute("UPDATE settings SET value=? WHERE key='cost_method'", (req.method,))
        else:
            c.execute("INSERT INTO settings(key,value) VALUES('cost_method',?)", (req.method,))
        c.commit(); c.close()
    return {'ok': 1}

def _sale_line(c, num, req, it, total):
    cur = c.cursor()
    cost = cost_out(cur, c, it.pid, req.wid, it.qty, num, req.mdate)
    if it.batchno:
        batch_out_specific(cur, c, it.pid, req.wid, it.qty, num, it.batchno)
    else:
        batch_out(cur, c, it.pid, req.wid, it.qty, num)
    c.execute('INSERT INTO sale_items(num,pid,pcode,pname,qty,price,discont,total,memo,cost,batchno) '
              'VALUES(?,?,?,?,?,?,?,?,?,?,?)', (num, it.pid, '', '', it.qty, it.price, it.discont, total,
                                                 it.memo, round(cost, 6), it.batchno))


def _purchase_line(c, num, req, it, total):
    if not math.isfinite(it.qty) or it.qty <= 0 or not c.execute('SELECT 1 FROM products WHERE id=?', (it.pid,)).fetchone():
        raise HTTPException(400, '请检查采购商品和数量')
    cur = c.cursor()
    stock_add(cur, it.pid, req.wid, it.qty, it.price, 1)
    cost_in(cur, c, it.pid, req.wid, it.qty, it.price, num, req.mdate)
    bn = batch_in(cur, c, it.pid, req.wid, it.qty, it.price, num, req.mdate, it.batchno)
    c.execute('INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo,batchno) VALUES(?,?,?,?,?,?,?,?,?)',
              (num, it.pid, '', '', it.qty, it.price, total, it.memo, bn))


def _restore_sale(c, num, wid, items):
    for pid in sorted({r['pid'] for r in items}):
        _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (pid, wid))
    # 旧销售没有记录 FIFO 分摊来源，不能从当前层余额猜原来用了哪一层。
    for item in items:
        if item['batchno'] is None and c.execute(
                'SELECT 1 FROM cost_layers WHERE pid=? AND wid=? LIMIT 1', (item['pid'], wid)).fetchone():
            raise HTTPException(409, '历史销售单无成本层分摊记录，请先核对成本')
    for move in c.execute('SELECT * FROM batch_moves WHERE billnum=?', (num,)):
        updated = c.execute('UPDATE inv_batches SET qty_remain=qty_remain+? WHERE id=? AND pid=? AND wid=? '
                            'AND qty_remain+?<=qty_in+0.00000001',
                            (move['qty'], move['batch_id'], move['pid'], wid, move['qty']))
        if updated.rowcount != 1:
            raise HTTPException(409, '原批次记录不匹配，请先核对')
    for move in c.execute('SELECT * FROM cost_moves WHERE billnum=?', (num,)):
        updated = c.execute('UPDATE cost_layers SET qty_remain=qty_remain+? WHERE id=? AND pid=? AND wid=?',
                            (move['qty'], move['layer_id'], move['pid'], wid))
        if updated.rowcount != 1:
            raise HTTPException(409, '原成本层不存在，请先核对')
    c.execute('DELETE FROM batch_moves WHERE billnum=?', (num,))
    c.execute('DELETE FROM cost_moves WHERE billnum=?', (num,))


def _reverse_purchase(c, num, wid, items):
    grouped = defaultdict(list)
    for item in items:
        grouped[item['pid']].append(item)
    for pid, lines in sorted(grouped.items()):
        stock = _locked_row(c, 'SELECT qty,cost FROM stock WHERE pid=? AND wid=?', (pid, wid))
        qty = math.fsum(r['qty'] for r in lines)
        batches = c.execute('SELECT qty_in,qty_remain FROM inv_batches WHERE pid=? AND wid=? AND billnum=?',
                            (pid, wid, num)).fetchall()
        layers = c.execute('SELECT qty_remain FROM cost_layers WHERE pid=? AND wid=? AND billnum=?',
                           (pid, wid, num)).fetchall()
        if (not stock or stock['qty'] < qty or any(r['qty_in'] != r['qty_remain'] for r in batches)
                or not math.isclose(math.fsum(r['qty_in'] for r in batches), qty, rel_tol=1e-12)
                or (layers and not math.isclose(math.fsum(r['qty_remain'] for r in layers), qty, rel_tol=1e-12))):
            raise HTTPException(409, '采购批次已耗用或记录不完整，不能直接修改或删除')
        c.execute('DELETE FROM inv_batches WHERE billnum=? AND pid=? AND wid=?', (num, pid, wid))
        c.execute('DELETE FROM cost_layers WHERE billnum=? AND pid=? AND wid=?', (num, pid, wid))
        left = stock['qty'] - qty
        if layers:
            last = c.execute('SELECT unit_cost FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 ORDER BY id DESC LIMIT 1',
                             (pid, wid)).fetchone()
            cost = last[0] if last else 0
        else:
            value = stock['qty'] * (stock['cost'] or 0) - math.fsum(r['qty'] * r['price'] for r in lines)
            cost = round(value / left, 6) if left else 0
            if cost < -0.000001:
                raise HTTPException(409, '采购成本已被后续业务使用，请先核对成本')
        c.execute('UPDATE stock SET qty=?,cost=? WHERE pid=? AND wid=?', (left, max(cost, 0), pid, wid))


def cost_in(cur, c, pid, wid, qty, unit_cost, billnum='', mdate=''):
    """入库: moving=加权平均更新 stock.cost; fifo=压入批次层"""
    method = cost_method_get(c)
    row = c.execute('SELECT qty, COALESCE(cost,0) AS cost FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
    # 调用发生在 stock_add 之后, 故入库前数量 = 现数量 - 本次入库量
    old_qty = (row['qty'] - qty) if row else 0
    old_cost = row['cost'] if row else 0
    if method == 'moving':
        new_qty = old_qty + qty
        if new_qty > 0:
            avg = (max(old_qty, 0) * (old_cost or 0) + qty * (unit_cost or 0)) / new_qty if new_qty else unit_cost
        else:
            avg = unit_cost
        if row:
            c.execute('UPDATE stock SET cost=? WHERE pid=? AND wid=?', (round(avg, 6), pid, wid))
        else:
            c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(?,?,0,?)', (pid, wid, round(avg, 6)))
    else:
        c.execute('INSERT INTO cost_layers(pid,wid,mdate,billnum,qty_remain,unit_cost) VALUES(?,?,?,?,?,?)',
                  (pid, wid, mdate, billnum, qty, unit_cost or 0))
        if row:
            c.execute('UPDATE stock SET cost=? WHERE pid=? AND wid=?', (unit_cost or 0, pid, wid))
        else:
            c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(?,?,0,?)', (pid, wid, unit_cost or 0))

def cost_out(cur, c, pid, wid, qty, billnum='', mdate=''):
    """出库: 返回本次出库单位成本; fifo 按层消耗"""
    method = cost_method_get(c)
    if method == 'moving':
        row = c.execute('SELECT COALESCE(cost,0) AS cost FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
        return row['cost'] if row else 0
    # FIFO 消耗
    remain = qty
    total_cost = 0.0
    rows = c.execute('SELECT id, qty_remain, unit_cost FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 ORDER BY id', (pid, wid)).fetchall()
    for l in rows:
        if remain <= 0: break
        take = min(remain, l['qty_remain'])
        total_cost += take * (l['unit_cost'] or 0)
        c.execute('INSERT INTO cost_moves(billnum,layer_id,pid,wid,qty) VALUES(?,?,?,?,?)', (billnum, l['id'], pid, wid, take))
        c.execute('UPDATE cost_layers SET qty_remain=qty_remain-? WHERE id=?', (take, l['id']))
        remain -= take
    if remain > 0:
        # 层不足, 用 stock.cost 补
        row = c.execute('SELECT COALESCE(cost,0) AS cost FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
        total_cost += remain * (row['cost'] if row else 0)
    return round(total_cost / qty, 6) if qty else 0

@app.get('/api/cost/layers')
def cost_layers(pid: int = 0, wid: int = 0, token: str = ''):
    auth(token)
    c = db()
    sql = 'SELECT l.*, p.code, p.name, w.name AS warehouse FROM cost_layers l JOIN products p ON l.pid=p.id JOIN warehouses w ON l.wid=w.id WHERE 1=1'
    args = []
    if pid: sql += ' AND l.pid=?'; args.append(pid)
    if wid: sql += ' AND l.wid=?'; args.append(wid)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY l.id DESC LIMIT 500', args)]
    c.close()
    return rows

@app.get('/api/cost/valuation')
def cost_valuation(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT p.code, p.name, w.name AS warehouse, s.qty, COALESCE(s.cost,0) AS cost, s.qty*COALESCE(s.cost,0) AS amount '
        'FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id WHERE s.qty<>0 ORDER BY amount DESC')]
    m = cost_method_get(c)
    c.close()
    return {'method': m, 'rows': rows, 'total': round(sum(x['amount'] for x in rows), 2)}



# ==================== B2: 审批流引擎 ====================
def _ensure_approval_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS approval_flows(id INTEGER PRIMARY KEY AUTOINCREMENT, btype TEXT, level INTEGER, approver TEXT, UNIQUE(btype, level))')
        cc.execute('CREATE TABLE IF NOT EXISTS bill_approvals(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, level INTEGER, status TEXT, approver TEXT, ts TEXT)')
        cc.commit(); cc.close()

_ensure_approval_tables()

class FlowLevel(BaseModel):
    level: int
    approver: str = ''

class FlowReq(BaseModel):
    levels: list[FlowLevel]

@app.get('/api/approval_flow/{btype}')
def approval_flow_get(btype: str, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT level, approver FROM approval_flows WHERE btype=? ORDER BY level', (btype,))]
    c.close()
    return rows

@app.post('/api/approval_flow/{btype}')
def approval_flow_set(btype: str, req: FlowReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        if not _reviewer(c, user)['is_admin']:
            raise HTTPException(403, '仅管理员可以配置审批流程')
        if btype not in _BILL_TABLES or [lv.level for lv in req.levels] != list(range(1, len(req.levels)+1)):
            raise HTTPException(400, '请检查单据类型和连续审批级别')
        for lv in req.levels:
            lv.approver = lv.approver.strip()
            if lv.approver and not c.execute('SELECT 1 FROM users WHERE username=? AND stop=0', (lv.approver,)).fetchone():
                raise HTTPException(400, '审批人账号不存在或已停用')
        c.execute('DELETE FROM approval_flows WHERE btype=?', (btype,))
        for lv in req.levels:
            c.execute('INSERT INTO approval_flows(btype,level,approver) VALUES(?,?,?)', (btype, lv.level, lv.approver))
        c.commit()
    return {'ok': 1, 'levels': len(req.levels)}

def _reviewer(c, user):
    account = c.execute('SELECT username,realname,is_admin FROM users WHERE username=? AND stop=0', (user['username'],)).fetchone()
    if not account:
        raise HTTPException(403, '审批账号不存在或已停用')
    return account


def _can_review(account, row):
    assigned = (row['approver'] or '').strip()
    return assigned == account['username'] if assigned else bool(account['is_admin'])


@app.get('/api/approvals/pending')
def approvals_pending(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        account = _reviewer(c, user)
        # 兼容旧流程中同时标为待审批的多级记录。
        rows = c.execute("""SELECT a.* FROM bill_approvals a
            JOIN (SELECT num, '销售单' AS btype FROM sale_orders WHERE audit='审批中'
                  UNION ALL SELECT num, '采购单' FROM purchase_orders WHERE audit='审批中') h
              ON h.num=a.billnum AND h.btype=a.btype
            WHERE a.status='待审批' AND a.id=(
              SELECT b.id FROM bill_approvals b WHERE b.billnum=a.billnum AND b.btype=a.btype
              AND b.status<>'已审批' ORDER BY b.level,b.id LIMIT 1) ORDER BY a.id""")
        return [dict(r) for r in rows if _can_review(account, r)]

@app.get('/api/approvals/{num}')
def approvals_of_bill(num: str, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM bill_approvals WHERE billnum=? ORDER BY level', (num,))]
    c.close()
    return rows

def _flow_levels(c, btype):
    return [dict(r) for r in c.execute('SELECT level, approver FROM approval_flows WHERE btype=? ORDER BY level', (btype,))]

class ApprovalStep(BaseModel):
    id: int
    btype: str
    level: int


@app.post('/api/approve/{num}')
def approve_bill(num: str, req: ApprovalStep, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        head = _lock_bill(c, req.btype, num)
        _open_periods(c, head['mdate'])
        account = _reviewer(c, user)
        steps = c.execute("SELECT * FROM bill_approvals WHERE billnum=? AND btype=? AND status<>'已审批' ORDER BY level,id",
                          (num, req.btype)).fetchall()
        if (head['audit'] != '审批中' or not steps or steps[0]['status'] != '待审批'
                or (steps[0]['id'], steps[0]['level']) != (req.id, req.level)):
            raise HTTPException(409, '审批步骤已失效，请刷新待办')
        if not _can_review(account, steps[0]):
            raise HTTPException(403, '当前级别未指派给此账号')
        c.execute("UPDATE bill_approvals SET status='已审批', approver=?, ts=? WHERE id=?",
                  (account['username'], datetime.now().strftime('%Y-%m-%d %H:%M:%S'), req.id))
        _log_approval(c, num, req.btype, '审批通过 L' + str(req.level), account['username'], level=req.level)
        if len(steps) > 1:
            c.execute("UPDATE bill_approvals SET status='待审批' WHERE id=?", (steps[1]['id'],))
        else:
            c.execute("UPDATE " + _BILL_TABLES[req.btype] + " SET audit='已审核',auditor=? WHERE num=?",
                      (account['realname'] or account['username'], num))
        c.commit()
    return {'ok': 1, 'remain': len(steps)-1, 'audit': '已审核' if len(steps) == 1 else None}



# ==================== B6: 阶梯价格策略 ====================
def _ensure_price_tiers():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS price_tiers(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, min_qty REAL DEFAULT 1, price REAL DEFAULT 0)')
        cc.commit(); cc.close()

_ensure_price_tiers()

@app.get('/api/price_tiers')
def price_tier_list(pid: int = 0, token: str = ''):
    auth(token)
    c = db()
    if pid:
        rows = [dict(r) for r in c.execute('SELECT t.*, p.code, p.name FROM price_tiers t JOIN products p ON t.pid=p.id WHERE t.pid=? ORDER BY t.min_qty', (pid,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT t.*, p.code, p.name FROM price_tiers t JOIN products p ON t.pid=p.id ORDER BY p.code, t.min_qty')]
    c.close()
    return rows

class TierReq(BaseModel):
    pid: int
    min_qty: float
    price: float

@app.post('/api/price_tiers')
def price_tier_add(req: TierReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        c.execute('DELETE FROM price_tiers WHERE pid=? AND min_qty=?', (req.pid, req.min_qty))
        c.execute('INSERT INTO price_tiers(pid,min_qty,price) VALUES(?,?,?)', (req.pid, req.min_qty, req.price))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/price_tiers/{tid}')
def price_tier_del(tid: int, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db(); c.execute('DELETE FROM price_tiers WHERE id=?', (tid,)); c.commit(); c.close()
    return {'ok': 1}

@app.get('/api/price_lookup')
def price_lookup(pid: int, qty: float = 1, token: str = ''):
    auth(token)
    c = db()
    r = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC LIMIT 1', (pid, qty)).fetchone()
    p = c.execute('SELECT price_sale FROM products WHERE id=?', (pid,)).fetchone()
    c.close()
    return {'price': (r['price'] if r else (p['price_sale'] if p else 0)), 'source': 'tier' if r else 'default'}



# ==================== B4: 批次管理 ====================
def _ensure_batch_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS inv_batches(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, batchno TEXT, mdate TEXT, qty_in REAL DEFAULT 0, qty_remain REAL DEFAULT 0, price REAL DEFAULT 0, billnum TEXT)')
        cc.execute('CREATE TABLE IF NOT EXISTS batch_moves(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, batch_id INTEGER, pid INTEGER, qty REAL, ts TEXT)')
        cc.commit(); cc.close()

_ensure_batch_tables()

def batch_in(cur, c, pid, wid, qty, price, billnum, mdate, batchno=''):
    bn = batchno or (billnum + '-' + datetime.now().strftime('%H%M%S%f')[:10])
    c.execute('INSERT INTO inv_batches(pid,wid,batchno,mdate,qty_in,qty_remain,price,billnum) VALUES(?,?,?,?,?,?,?,?)',
              (pid, wid, bn, mdate, qty, qty, price, billnum))
    return bn

def batch_out(cur, c, pid, wid, qty, billnum):
    remain = qty
    rows = c.execute('SELECT id, qty_remain FROM inv_batches WHERE pid=? AND wid=? AND qty_remain>0 ORDER BY id', (pid, wid)).fetchall()
    used = []
    for r in rows:
        if remain <= 0: break
        take = min(remain, r['qty_remain'])
        c.execute('UPDATE inv_batches SET qty_remain=qty_remain-? WHERE id=?', (take, r['id']))
        c.execute('INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)',
                  (billnum, r['id'], pid, take, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        used.append({'batch_id': r['id'], 'qty': take})
        remain -= take
    return used

@app.get('/api/batches')
def batch_list(pid: int = 0, wid: int = 0, only_remain: int = 0, token: str = ''):
    auth(token)
    c = db()
    conds, args = ['1=1'], []
    if pid: conds.append('b.pid=?'); args.append(pid)
    if wid: conds.append('b.wid=?'); args.append(wid)
    if only_remain: conds.append('b.qty_remain>0')
    rows = [dict(r) for r in c.execute(
        'SELECT b.*, p.code, p.name, w.name AS warehouse FROM inv_batches b '
        'JOIN products p ON b.pid=p.id JOIN warehouses w ON b.wid=w.id WHERE ' + ' AND '.join(conds) +
        ' ORDER BY b.id DESC LIMIT 500', args)]
    c.close()
    return rows

@app.get('/api/batch_moves/{billnum}')
def batch_moves_of(billnum: str, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT * FROM batch_moves WHERE billnum=? ORDER BY id', (billnum,))]
    c.close()
    return rows



# ==================== B5: 多级 BOM ====================
def _ensure_bomcols():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(boms)'))
        for col in ["version TEXT DEFAULT 'V1'", "scrap REAL DEFAULT 0", "substitute TEXT DEFAULT ''"]:
            nm = col.split()[0]
            if nm not in have:
                cc.execute('ALTER TABLE boms ADD COLUMN ' + col)
        cc.commit(); cc.close()

_ensure_bomcols()

@app.get('/api/bom_tree/{pid}')
def bom_tree(pid: int, qty: float = 1, depth: int = 6, token: str = ''):
    """多级 BOM 展开 + 齐套(缺口)分析"""
    auth(token)
    c = db()
    root = c.execute('SELECT code, name FROM products WHERE id=?', (pid,)).fetchone()
    if not root:
        c.close(); raise HTTPException(404, '产品不存在')
    out = []
    def explode(parent_pid, need_qty, level, path):
        if level > depth: return
        rows = c.execute('SELECT b.mid, b.qty, COALESCE(b.scrap,0) AS scrap, COALESCE(b.substitute,"") AS substitute, '
                         'p.code, p.name, p.unit FROM boms b JOIN products p ON b.mid=p.id WHERE b.pid=? ORDER BY p.code', (parent_pid,)).fetchall()
        for r in rows:
            per = (r['qty'] or 0) * (1 + (r['scrap'] or 0) / 100.0)
            total = round(per * need_qty, 4)
            st = c.execute('SELECT COALESCE(SUM(qty),0) AS q FROM stock WHERE pid=?', (r['mid'],)).fetchone()['q']
            out.append({'level': level, 'code': r['code'], 'name': r['name'], 'unit': r['unit'],
                        'qty_per': round(per, 4), 'total_qty': total, 'stock': st,
                        'short': round(max(total - st, 0), 4), 'substitute': r['substitute'], 'path': path})
            explode(r['mid'], total, level + 1, path + '/' + r['code'])
    explode(pid, qty, 1, root['code'])
    # 汇总(按编码合并)
    agg = {}
    for r in out:
        k = r['code']
        if k in agg:
            agg[k]['total_qty'] = round(agg[k]['total_qty'] + r['total_qty'], 4)
            agg[k]['short'] = round(max(agg[k]['total_qty'] - agg[k]['stock'], 0), 4)
        else:
            agg[k] = dict(r)
    c.close()
    return {'root': root['code'] + ' ' + root['name'], 'qty': qty, 'details': out, 'summary': list(agg.values())}

@app.get('/api/bom_version/{pid}')
def bom_version_list(pid: int, token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT DISTINCT COALESCE(version,"V1") AS version FROM boms WHERE pid=? ORDER BY version', (pid,))]
    c.close()
    return rows

class BomItemUpd(BaseModel):
    pid: int
    mid: int
    qty: float = 1
    version: str = 'V1'
    scrap: float = 0
    substitute: str = ''

@app.post('/api/bom_item')
def bom_item_set(req: BomItemUpd, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        r = c.execute('SELECT 1 FROM boms WHERE pid=? AND mid=?', (req.pid, req.mid)).fetchone()
        if r:
            c.execute('UPDATE boms SET qty=?, version=?, scrap=?, substitute=? WHERE pid=? AND mid=?',
                      (req.qty, req.version, req.scrap, req.substitute, req.pid, req.mid))
        else:
            c.execute('INSERT INTO boms(pid,mid,qty,version,scrap,substitute) VALUES(?,?,?,?,?,?)',
                      (req.pid, req.mid, req.qty, req.version, req.scrap, req.substitute))
        c.commit(); c.close()
    return {'ok': 1}



# ==================== B7: 月结与自动凭证 ====================
def _ensure_gl_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY AUTOINCREMENT, period TEXT, vno TEXT, vdate TEXT, summary TEXT, debit_acct TEXT, credit_acct TEXT, amount REAL, source TEXT, srcnum TEXT, ts TEXT)')
        cc.execute('CREATE TABLE IF NOT EXISTS periods(period TEXT PRIMARY KEY, status TEXT, closed_at TEXT)')
        cc.commit(); cc.close()

_ensure_gl_tables()

@app.get('/api/periods')
def periods_list(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute('SELECT p.period, p.status, p.closed_at, '
        '(SELECT COUNT(*) FROM vouchers v WHERE v.period=p.period) AS vcount, '
        '(SELECT COALESCE(SUM(v.amount),0) FROM vouchers v WHERE v.period=p.period) AS vamount '
        'FROM periods p ORDER BY p.period DESC')]
    c.close()
    return rows

@app.get('/api/vouchers')
def vouchers_list(period: str = '', token: str = ''):
    auth(token)
    c = db()
    if period:
        rows = [dict(r) for r in c.execute('SELECT * FROM vouchers WHERE period=? ORDER BY id', (period,))]
    else:
        rows = [dict(r) for r in c.execute('SELECT * FROM vouchers ORDER BY id DESC LIMIT 500')]
    c.close()
    return rows

def _add_voucher(c, period, vno_seq, summary, debit, credit, amount, source, srcnum, vdate):
    if not amount: return vno_seq
    vno = 'PZ' + period.replace('-', '') + str(vno_seq).zfill(4)
    c.execute('INSERT INTO vouchers(period,vno,vdate,summary,debit_acct,credit_acct,amount,source,srcnum,ts) VALUES(?,?,?,?,?,?,?,?,?,?)',
              (period, vno, vdate, summary, debit, credit, round(amount, 2), source, srcnum, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
    return vno_seq + 1

def _period_lock(c, period, *, exclusive=False):
    try:
        if len(period) != 7 or date.fromisoformat(period + '-01').isoformat()[:7] != period:
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(400, '期间格式应为 YYYY-MM')
    # 尚无 periods 行的月份也需要互斥。记账之间共享，结账和反结账独占。
    if c._is_pg:
        fn = 'pg_advisory_xact_lock' if exclusive else 'pg_advisory_xact_lock_shared'
        c.execute('SELECT ' + fn + '(72871,?)', (int(period.replace('-', '')),))
    elif not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')


def _open_periods(c, *dates):
    periods = set()
    for value in dates:
        try:
            day = date.fromisoformat(value[:10])
            if day.isoformat() != value[:10]:
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(400, '单据日期无效')
        periods.add(value[:7])
    for period in sorted(periods):
        _period_lock(c, period)
        if c.execute("SELECT 1 FROM periods WHERE period=? AND status='已结账'", (period,)).fetchone():
            raise HTTPException(409, period + ' 已结账，请先反结账')


@app.post('/api/month_close/{period}')
def month_close(period: str, token: str = ''):
    """期末结账: 按期间生成凭证并锁定"""
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        _period_lock(c, period, exclusive=True)
        st = c.execute('SELECT status FROM periods WHERE period=?', (period,)).fetchone()
        if st and st['status'] == '已结账':
            c.close(); raise HTTPException(400, '该期间已结账')
        c.execute('DELETE FROM vouchers WHERE period=?', (period,))
        seq = 1
        d1, d2 = period + '-01', period + '-31'
        # 1) 销售: 应收/收入
        for r in c.execute("SELECT num, mdate, total FROM sale_orders WHERE num NOT LIKE 'CT%' AND substr(mdate,1,7)=?", (period,)):
            seq = _add_voucher(c, period, seq, '销售收入 ' + r['num'], '应收账款', '主营业务收入', r['total'], '销售', r['num'], r['mdate'])
        # 2) 销售成本结转
        for r in c.execute("SELECT so.num, so.mdate, COALESCE(SUM(si.qty*COALESCE(si.cost,0)),0) AS cost FROM sale_orders so JOIN sale_items si ON si.num=so.num WHERE so.num NOT LIKE 'CT%' AND substr(so.mdate,1,7)=? GROUP BY so.num,so.mdate", (period,)):
            if (r['cost'] or 0) > 0:
                seq = _add_voucher(c, period, seq, '结转销售成本 ' + r['num'], '主营业务成本', '库存商品', r['cost'], '成本', r['num'], r['mdate'])
        # 3) 采购: 库存/应付
        for r in c.execute('SELECT num, mdate, total FROM purchase_orders WHERE substr(mdate,1,7)=? AND num NOT LIKE "XT%" AND num NOT LIKE "PD%" AND num NOT LIKE "CGD%"', (period,)):
            seq = _add_voucher(c, period, seq, '采购入库 ' + r['num'], '库存商品', '应付账款', r['total'], '采购', r['num'], r['mdate'])
        for r in c.execute("SELECT num,mdate,total FROM sale_orders WHERE num LIKE 'CT%' AND substr(mdate,1,7)=?", (period,)):
            seq = _add_voucher(c, period, seq, '采购退货 ' + r['num'], '应付账款', '库存商品', r['total'], '采购退货', r['num'], r['mdate'])
        for r in c.execute("SELECT num,mdate,total FROM purchase_orders WHERE num LIKE 'XT%' AND substr(mdate,1,7)=?", (period,)):
            seq = _add_voucher(c, period, seq, '销售退货 ' + r['num'], '主营业务收入', '应收账款', r['total'], '销售退货', r['num'], r['mdate'])
        # 4) 收付款
        for r in c.execute("SELECT num, mdate, btype, amount FROM bank_bills WHERE btype IN ('收款单','付款单','预收款','预付款') AND substr(mdate,1,7)=?", (period,)):
            if r['btype'] in ('预收款', '预付款'):
                debit, credit = ('银行存款', '预收账款') if r['btype'] == '预收款' else ('预付账款', '银行存款')
                seq = _add_voucher(c, period, seq, r['btype'] + ' ' + r['num'], debit, credit, r['amount'], r['btype'], r['num'], r['mdate'])
                continue
            if '收款' in (r['btype'] or ''):
                seq = _add_voucher(c, period, seq, '收到货款 ' + r['num'], '银行存款', '应收账款', r['amount'], '收款', r['num'], r['mdate'])
            else:
                seq = _add_voucher(c, period, seq, '支付货款 ' + r['num'], '应付账款', '银行存款', r['amount'], '付款', r['num'], r['mdate'])
        # 5) 收入/支出
        for r in c.execute('SELECT num, mdate, ietype, amount FROM income_expense WHERE substr(mdate,1,7)=?', (period,)):
            if r['ietype'] == '收入':
                seq = _add_voucher(c, period, seq, '其他收入 ' + r['num'], '银行存款', '其他业务收入', r['amount'], '收入', r['num'], r['mdate'])
            else:
                seq = _add_voucher(c, period, seq, '费用支出 ' + r['num'], '管理费用', '银行存款', r['amount'], '支出', r['num'], r['mdate'])
        if c.execute('SELECT 1 FROM periods WHERE period=?', (period,)).fetchone():
            c.execute("UPDATE periods SET status='已结账', closed_at=? WHERE period=?", (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), period))
        else:
            c.execute("INSERT INTO periods(period,status,closed_at) VALUES(?,'已结账',?)", (period, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        n = c.execute('SELECT COUNT(*) AS n FROM vouchers WHERE period=?', (period,)).fetchone()['n']
        c.commit(); c.close()
    return {'ok': 1, 'period': period, 'vouchers': n}

@app.post('/api/period_reopen/{period}')
def period_reopen(period: str, token: str = ''):
    auth(token)
    with DB_LOCK, closing(db()) as c:
        _period_lock(c, period, exclusive=True)
        c.execute("UPDATE periods SET status='未结账' WHERE period=?", (period,))
        c.execute('DELETE FROM vouchers WHERE period=?', (period,))
        c.commit(); c.close()
    return {'ok': 1}

@app.get('/api/ledger/{period}')
def ledger(period: str, token: str = ''):
    """期间试算平衡表(按科目汇总借贷)"""
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        'SELECT acct, SUM(debit) AS debit, SUM(credit) AS credit FROM ('
        ' SELECT debit_acct AS acct, amount AS debit, 0 AS credit FROM vouchers WHERE period=?'
        ' UNION ALL'
        ' SELECT credit_acct AS acct, 0 AS debit, amount AS credit FROM vouchers WHERE period=?) x'
        ' GROUP BY acct ORDER BY acct', (period, period))]
    c.close()
    td = round(sum(r['debit'] for r in rows), 2)
    tc = round(sum(r['credit'] for r in rows), 2)
    return {'rows': rows, 'total_debit': td, 'total_credit': tc, 'balanced': abs(td - tc) < 0.01}



# ==================== 出库指定批次 + 序列号 ====================
def batch_out_specific(cur, c, pid, wid, qty, billnum, batchno):
    """优先从指定批次扣, 不足部分再按FIFO补"""
    remain = qty
    used = []
    row = c.execute('SELECT id, qty_remain FROM inv_batches WHERE pid=? AND wid=? AND batchno=?', (pid, wid, batchno)).fetchone()
    if row and row['qty_remain'] > 0:
        take = min(remain, row['qty_remain'])
        c.execute('UPDATE inv_batches SET qty_remain=qty_remain-? WHERE id=?', (take, row['id']))
        c.execute('INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)',
                  (billnum, row['id'], pid, take, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        used.append({'batch_id': row['id'], 'qty': take})
        remain -= take
    if remain > 0:
        used += batch_out(cur, c, pid, wid, remain, billnum)
    return used

def _ensure_serial_table():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS serials(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, sn TEXT, status TEXT DEFAULT \'在库\', billnum_in TEXT, mdate_in TEXT, billnum_out TEXT, mdate_out TEXT, UNIQUE(sn))')
        cc.commit(); cc.close()

_ensure_serial_table()

class SerialInReq(BaseModel):
    pid: int
    wid: int
    sns: list[str]
    billnum: str = ''

@app.post('/api/serials/in')
def serial_in(req: SerialInReq, token: str = ''):
    auth(token)
    ok, dup = 0, 0
    with DB_LOCK:
        c = db()
        for sn in req.sns:
            sn = (sn or '').strip()
            if not sn: continue
            if c.execute('SELECT 1 FROM serials WHERE sn=?', (sn,)).fetchone():
                dup += 1; continue
            c.execute('INSERT INTO serials(pid,wid,sn,status,billnum_in,mdate_in) VALUES(?,?,?,\'在库\',?,?)',
                      (req.pid, req.wid, sn, req.billnum, datetime.now().strftime('%Y-%m-%d')))
            ok += 1
        c.commit(); c.close()
    return {'ok': ok, 'dup': dup}

class SerialOutReq(BaseModel):
    sns: list[str]
    billnum: str = ''

@app.post('/api/serials/out')
def serial_out(req: SerialOutReq, token: str = ''):
    auth(token)
    done, miss, notin = 0, 0, 0
    with DB_LOCK:
        c = db()
        for sn in req.sns:
            r = c.execute('SELECT id, status FROM serials WHERE sn=?', (sn,)).fetchone()
            if not r: miss += 1; continue
            if r['status'] != '在库': notin += 1; continue
            c.execute("UPDATE serials SET status='已出', billnum_out=?, mdate_out=? WHERE id=?",
                      (req.billnum, datetime.now().strftime('%Y-%m-%d'), r['id']))
            done += 1
        c.commit(); c.close()
    return {'ok': done, 'miss': miss, 'not_in_stock': notin}

@app.get('/api/serials')
def serial_list(pid: int = 0, status: str = '', kw: str = '', token: str = ''):
    auth(token)
    c = db()
    conds, args = ['1=1'], []
    if pid: conds.append('s.pid=?'); args.append(pid)
    if status: conds.append('s.status=?'); args.append(status)
    if kw: conds.append('(s.sn LIKE ? OR p.code LIKE ? OR p.name LIKE ?)'); args += ['%' + kw + '%'] * 3
    rows = [dict(r) for r in c.execute(
        'SELECT s.*, p.code, p.name FROM serials s JOIN products p ON s.pid=p.id WHERE ' + ' AND '.join(conds) +
        ' ORDER BY s.id DESC LIMIT 500', args)]
    c.close()
    return rows

@app.get('/api/serials/summary')
def serial_summary(token: str = ''):
    auth(token)
    c = db()
    rows = [dict(r) for r in c.execute(
        "SELECT p.code, p.name, SUM(CASE WHEN s.status='在库' THEN 1 ELSE 0 END) AS in_stock, "
        "SUM(CASE WHEN s.status='已出' THEN 1 ELSE 0 END) AS out_stock, COUNT(*) AS total "
        "FROM serials s JOIN products p ON s.pid=p.id GROUP BY p.code, p.name ORDER BY p.code")]
    c.close()
    return rows



# ==================== 索引 / 健康检查 / 指标 / 结构化日志 ====================
INDEXES = [
    ('idx_sale_orders_mdate', 'sale_orders(mdate)'),
    ('idx_sale_orders_customer', 'sale_orders(customer)'),
    ('idx_sale_orders_audit', 'sale_orders(audit)'),
    ('idx_purchase_orders_mdate', 'purchase_orders(mdate)'),
    ('idx_purchase_orders_supplier', 'purchase_orders(supplier)'),
    ('idx_purchase_orders_audit', 'purchase_orders(audit)'),
    ('idx_stock_moves_bill', 'stock_moves(billnum)'),
    ('idx_stock_moves_pid_wid', 'stock_moves(pid, wid, mdate)'),
    ('idx_stock_moves_mdate_direction', 'stock_moves(mdate, direction)'),
    ('idx_stock_moves_day_direction', 'stock_moves((substr(mdate,1,10)), direction)'),
    ('idx_stock_moves_btype_mdate', 'stock_moves(btype, mdate)'),
    ('idx_stock_moves_btype_day', 'stock_moves(btype, (substr(mdate,1,10)))'),
    ('idx_productions_num', 'productions(num)'),
    ('idx_productions_mdate', 'productions(mdate)'),
    ('idx_productions_day', 'productions((substr(mdate,1,10)))'),
    ('idx_productions_ptype_audit', 'productions(ptype, audit)'),
    ('idx_misc_stock_mdate_btype', 'misc_stock(mdate, btype)'),
    ('idx_misc_items_num', 'misc_stock_items(num)'),
    ('idx_stock_moves_daily_mdate', 'stock_moves_daily(mdate)'),
    ('idx_stock_moves_daily_pid_date', 'stock_moves_daily(pid, mdate)'),
    ('idx_sale_items_num', 'sale_items(num)'),
    ('idx_sale_items_pid', 'sale_items(pid)'),
    ('idx_purchase_items_num', 'purchase_items(num)'),
    ('idx_purchase_items_pid', 'purchase_items(pid)'),
    ('idx_products_code', 'products(code)'),
    ('idx_products_pym', 'products(pym)'),
    ('idx_products_barcode', 'products(barcode)'),
    ('idx_customers_name', 'customers(name)'),
    ('idx_suppliers_name', 'suppliers(name)'),
    ('idx_inv_batches_pid', 'inv_batches(pid, wid, qty_remain)'),
    ('idx_serials_sn', 'serials(sn)'),
    ('idx_vouchers_period', 'vouchers(period)'),
    ('idx_auth_tokens_exp', 'auth_tokens(expires_at)'),
    ('idx_log_mdate', 'system_log(mdate)'),
]

def _ensure_summary_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('''CREATE TABLE IF NOT EXISTS stock_moves_daily(
            mdate TEXT NOT NULL, pid INTEGER NOT NULL, wid INTEGER NOT NULL,
            btype TEXT NOT NULL, direction INTEGER NOT NULL,
            qty REAL DEFAULT 0, amount REAL DEFAULT 0, cnt INTEGER DEFAULT 0,
            PRIMARY KEY(mdate,pid,wid,btype,direction))''')
        cc.commit(); cc.close()

def _refresh_stock_daily(c, d1='', d2=''):
    conds, args = [], []
    if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
    where = (' WHERE ' + ' AND '.join(conds)) if conds else ''
    c.execute('DELETE FROM stock_moves_daily' + where, args)
    c.execute('''INSERT INTO stock_moves_daily(mdate,pid,wid,btype,direction,qty,amount,cnt)
                 SELECT substr(mdate,1,10),pid,wid,btype,direction,SUM(qty),SUM(qty*price),COUNT(*)
                 FROM stock_moves''' + where + ''' GROUP BY substr(mdate,1,10),pid,wid,btype,direction''', args)
    c.commit()

def _ensure_indexes():
    ok = 0
    with DB_LOCK:
        cc = db()
        for name, cols in INDEXES:
            try:
                cc.execute('CREATE INDEX IF NOT EXISTS %s ON %s' % (name, cols))
                cc.commit(); ok += 1
            except Exception:
                try: cc.rollback()
                except Exception: pass
        cc.close()
    print('[init] 索引就绪:', ok)

_ensure_summary_tables()
_ensure_indexes()

def _read_version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'VERSION'), encoding='utf-8') as f:
            return f.read().strip() or 'dev'
    except Exception:
        return os.environ.get('JXC_VERSION', 'dev')

APP_VERSION = _read_version()
APP_START = datetime.now()

@app.get('/api/version')
def api_version():
    return {'name': 'jxc_new 进销存', 'version': APP_VERSION,
            'build': os.environ.get('JXC_BUILD', ''), 'started': APP_START.strftime('%Y-%m-%d %H:%M:%S'),
            'engine': dbcompat.engine_info().get('engine'), 'python': os.sys.version.split()[0]}
STATS = {'requests': 0, 'errors': 0, 'slow': 0, 'total_ms': 0.0}

@app.get('/api/health')
def health():
    c = db()
    try:
        c.execute('SELECT 1').fetchone()
        dbok = True
    except Exception:
        dbok = False
    c.close()
    return {'status': 'ok' if dbok else 'degraded', 'version': APP_VERSION, 'db': dbok,
            'engine': dbcompat.engine_info().get('engine'), 'redis': RX.info(),
            'uptime_s': int((datetime.now() - APP_START).total_seconds()),
            'requests': STATS['requests'], 'errors': STATS['errors'],
            'slow': STATS['slow'], 'avg_ms': round(STATS['total_ms'] / max(STATS['requests'], 1), 2)}

@app.get('/api/metrics')
def metrics():
    lines = [
        '# HELP jxc_requests_total HTTP 请求总数',
        '# TYPE jxc_requests_total counter',
        'jxc_requests_total %d' % STATS['requests'],
        '# HELP jxc_errors_total 错误请求数',
        '# TYPE jxc_errors_total counter',
        'jxc_errors_total %d' % STATS['errors'],
        '# HELP jxc_slow_requests_total 慢请求(>1s)数',
        '# TYPE jxc_slow_requests_total counter',
        'jxc_slow_requests_total %d' % STATS['slow'],
        '# HELP jxc_uptime_seconds 运行秒数',
        '# TYPE jxc_uptime_seconds gauge',
        'jxc_uptime_seconds %d' % int((datetime.now() - APP_START).total_seconds()),
    ]
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse('\n'.join(lines) + '\n')



# ==================== 异步任务 (RQ) ====================
def _rq_queue():
    url = os.environ.get('REDIS_URL', '').strip()
    if not url:
        return None
    try:
        import redis as _redis
        from rq import Queue
        return Queue('jxc', connection=_redis.Redis.from_url(url))
    except Exception:
        return None

class JobExportReq(BaseModel):
    kind: str
    d1: str = ''
    d2: str = ''
    ftype: str = 'supplier'

def _check_export(user, kind):
    modules = ['export']
    if kind.startswith('report2:'):
        modules.append('reports')
    if kind == 'customers_credit':
        modules.append('customers')
    if not user['is_admin'] and any(user['perms'].get(key) is False for key in modules):
        raise HTTPException(403, '没有该报表的导出权限')


def _export_meta(result):
    return {k: v for k, v in result.items() if k != 'file'} if isinstance(result, dict) else result


def _job_visible(user, job):
    return bool(user['is_admin'] or (job.meta or {}).get('owner') == user['username'])


def _job_lookup(user, job_id):
    q = _rq_queue()
    if q is not None:
        try:
            from rq.job import Job
            job = Job.fetch(job_id, connection=q.connection)
        except Exception:
            job = None
        if job and _job_visible(user, job):
            kind = (job.meta or {}).get('export_kind')
            if kind:
                _check_export(user, kind)
            return job
    raise HTTPException(404, '任务不存在或已过期')


def _local_export(user, job_id):
    # 同步导出无需 Redis。按用户分开保存并沿用相同的下载入口。
    import re
    if not re.fullmatch(r'sync-[0-9a-f]{32}', job_id):
        raise HTTPException(404, '任务不存在或已过期')
    _check_export(user, '')
    key = hashlib.sha256((user['username'] + '/' + job_id).encode()).hexdigest()
    return os.path.join(_backup_tasks.EXPORT_DIR, 'local-' + key + '.xlsx')


@app.post('/api/jobs/export')
def job_export(req: JobExportReq, token: str = ''):
    user = auth(token)
    _check_export(user, req.kind)
    if req.d1 and req.d2 and req.d1 > req.d2:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    if req.kind not in ('finance_summary','customers_credit'):
        reports = set(BILL_REPORTS) | set(MISC_REPORTS) | {'diaobo','pandian','inout_summary','shoufacun','jingying','matplan'}
        if not req.kind.startswith('report2:') or req.kind[8:] not in reports:
            raise HTTPException(400, '不支持该报表')
    q = _rq_queue()
    if q is None:
        jid = 'sync-' + secrets.token_hex(16)
        res = _backup_tasks.export_excel(req.kind, params)
        os.replace(res['file'], _local_export(user, jid))
        return {'mode': 'sync', 'job_id': jid, 'status': 'finished', 'result': _export_meta(res)}
    job = q.enqueue('tasks.export_excel', req.kind, params, meta={'owner': user['username'], 'export_kind': req.kind},
                    job_timeout=600, result_ttl=86400)
    return {'mode': 'async', 'job_id': job.id, 'status': job.get_status(refresh=True)}

class JobMonthReq(BaseModel):
    period: str

@app.post('/api/jobs/month_close')
def job_month_close(req: JobMonthReq, token: str = ''):
    auth(token)
    q = _rq_queue()
    if q is None:
        import tasks
        res = tasks.month_close_job(req.period)
        return {'mode': 'sync', 'status': 'finished', 'result': res}
    job = q.enqueue('tasks.month_close_job', req.period, job_timeout=900, result_ttl=86400)
    return {'mode': 'async', 'job_id': job.id, 'status': job.get_status(refresh=True)}

@app.get('/api/jobs/{job_id}')
def job_status(job_id: str, token: str = ''):
    user = auth(token)
    if job_id.startswith('sync-'):
        _local_ready(user, job_id)
        return {'job_id': job_id, 'status': 'finished', 'result': {}, 'error': None}
    job = _job_lookup(user, job_id)
    return {'job_id': job_id, 'status': job.get_status(refresh=True),
            'result': _export_meta(job.result) if job.is_finished else None,
            'error': '任务执行失败，请联系管理员核对日志' if job.is_failed else None}


@app.get('/api/jobs/{job_id}/download')
def job_download(job_id: str, token: str = ''):
    user = auth(token)
    if job_id.startswith('sync-'):
        fn = _local_ready(user, job_id)
    else:
        job = _job_lookup(user, job_id)
        res = job.result or {}
        fn = res.get('file') if isinstance(res, dict) else None
        if (not fn or os.path.basename(fn) != job.id + '.xlsx' or os.path.islink(fn)
                or os.path.realpath(os.path.dirname(fn)) != os.path.realpath(_backup_tasks.EXPORT_DIR)
                or not os.path.isfile(fn)):
            raise HTTPException(404, '文件不存在')
    return FileResponse(fn, filename=job_id + '.xlsx')


@app.get('/api/jobs')
def job_list(token: str = ''):
    user = auth(token)
    q = _rq_queue()
    if q is None:
        return []
    out = []
    for jid in (q.job_ids or [])[:50]:
        try:
            from rq.job import Job
            j = Job.fetch(jid, connection=q.connection)
            if _job_visible(user, j):
                out.append({'job_id': jid, 'status': j.get_status(refresh=True), 'desc': j.description, 'enqueued': str(j.enqueued_at)})
        except Exception:
            pass
    return out



# ==================== 报表/查询 打印模板 ====================
class ReportTplReq(BaseModel):
    btype: str
    layout: str = '{}'
    name: str = ''

@app.get('/api/report_tpl/{btype}')
def report_tpl_get(btype: str, token: str = ''):
    auth(token)
    c = db()
    row = c.execute('SELECT layout FROM print_templates WHERE btype=? ORDER BY id DESC LIMIT 1', (btype,)).fetchone()
    c.close()
    import json as _j
    try:
        return _j.loads(row['layout']) if row and row['layout'] else {}
    except Exception:
        return {}

@app.post('/api/report_tpl')
def report_tpl_save(req: ReportTplReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        exist = c.execute('SELECT id FROM print_templates WHERE btype=?', (req.btype,)).fetchone()
        if exist:
            c.execute('UPDATE print_templates SET layout=?, name=? WHERE id=?', (req.layout, req.name or req.btype, exist['id']))
        else:
            c.execute('INSERT INTO print_templates(btype,name,layout,is_default) VALUES(?,?,?,1)', (req.btype, req.name or req.btype, req.layout))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- 手机工作台 ----------
def _web_account(username):
    with closing(db()) as c:
        row = c.execute('SELECT username,realname,is_admin,perms FROM users WHERE username=? AND stop=0',
                        (username,)).fetchone()
        if not row:
            raise HTTPException(401, '账号已停用，请重新登录')
        user = dict(row)
        try:
            user['perms'] = json.loads(user['perms'] or '{}')
            if not isinstance(user['perms'], dict):
                raise ValueError
            user['rights'] = mobile_access.rights(user['is_admin'], user['perms'])
            access.configure(c, user)
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(403, '权限配置有误，请联系管理员')
    return user


def _web_scope(key=None, verb='read'):
    user = _ctx_web_user.get()
    if not user or (key and not user['rights'].get(key, {}).get(verb)):
        raise HTTPException(403, '请使用有权限的手机账号登录')
    return user


@app.get('/api/mobile/queue')
def web_open_documents(include_created: bool = False):
    """Shared work by document type, separate from personally assigned approval steps."""
    user = _web_scope()
    rights = user['rights']
    queue = []
    with closing(db()) as c:
        def count(key, table, state='待审核', subtype=None):
            access = rights.get(key, {})
            if not access.get('read') or not access.get('write'):
                return
            col = 'audit' if state == '待审核' else 'status'
            sql = f'SELECT COUNT(DISTINCT num) FROM {table} WHERE {col}=?'
            args = [state]
            if subtype:
                sql += ' AND ' + subtype[0] + '=?'
                args.append(subtype[1])
            if key == 'purchase':
                sql += " AND num NOT LIKE 'XT%' AND num NOT LIKE 'PD%'"
            if key == 'sale':
                sql += " AND num NOT LIKE 'CT%'"
            n = c.execute(sql, args).fetchone()[0]
            if n:
                queue.append(dict(key=key, status=state, count=n))
        for kind, state in (('purchase', '待入库'), ('sale', '待出库')):
            if rights.get(kind, {}).get('write'):
                count(kind + '_order', kind + '_porders', state)
                count(kind, kind + '_orders')
        if rights.get('sale', {}).get('write'):
            count('quote', 'quote_orders', '待下单')
        for key, counts in access.pending_counts(c, user, include_created).items():
            if counts.get('review'):
                queue.append(dict(key=key, status='待审核', count=counts['review']))
            if counts.get('mine'):
                queue.append(dict(key=key, status='待审核', count=counts['mine'], mine=True))
        for key in ('misc_in', 'misc_out', 'check', 'transfer'):
            count(key, 'misc_stock', subtype=('btype', _WEB_MISC[key]))
        for key, name in _WEB_FUNDS.items():
            if key in ('income', 'expense'):
                count(key, 'income_expense', subtype=('ietype', name))
            else:
                count(key, 'bank_bills', subtype=('btype', name))
    return queue


@app.get('/api/mobile/workspace')
def web_workspace():
    user = _web_scope()
    rights = user['rights']
    tasks = []
    if any(rights.get(k, {}).get('read') for k in ('purchase', 'sale')):
        for step in approvals_pending():
            key = 'purchase' if step['btype'] == '采购单' else 'sale'
            if rights.get(key, {}).get('read'):
                tasks.append(dict(step, key=key, num=step['billnum']))
    warehouses = {}
    if any(k in rights for k in mobile_access.LINES):
        with closing(db()) as c:
            warehouses = {r[0]: r[1] for r in c.execute('SELECT id,name FROM warehouses')}
    delete_impact = {k: text for k, text in mobile_access.DELETE_IMPACT.items()
                     if rights.get(k, {}).get('read') and
                     (user['production'][k]['delete'] != 'none' if k in access.TYPES else rights[k]['write'])}
    return dict(username=user['username'], realname=user['realname'], rights=rights, delete_impact=delete_impact,
                production=user['production'], production_views=True, is_admin=user['is_admin'],
                tasks=tasks, warehouses=warehouses, today=date.today().isoformat(), version=APP_VERSION)


def _web_form_user(key):
    user = _web_scope()
    if key in access.TYPES and user['production'][key]['edit'] in ('self', 'scope'):
        return user
    return _web_scope(key, 'write')


@app.get('/api/mobile/options/{key}')
def web_options(key: str):
    """Only the fields needed by the current form, never bank or partner balances."""
    user = _web_form_user(key)
    result = {}
    with closing(db()) as c:
        def choices(sql):
            return [dict(r) for r in c.execute(sql)]
        if key in mobile_access.LINES:
            result['warehouses'] = choices('SELECT id,name FROM warehouses WHERE COALESCE(stop,0)=0 ORDER BY id')
            if key in ('prod_in', 'prod_out', 'scrt'):
                result['plans'] = plans.choices(c)
            if key in ('prod_out', 'prod_in'):
                result['departments'] = choices('SELECT id,name FROM departments ORDER BY id')
                policy = user['production'][key]
                if policy['scope'] == 'department':
                    result['departments'] = [d for d in result['departments'] if str(d['id']) in policy['departments']]
            if key == 'prod_out':
                result['staff'] = choices('SELECT dept_id,name FROM staff WHERE COALESCE(stop,0)=0 AND dept_id>0 ORDER BY id')
                if policy['scope'] == 'department':
                    result['staff'] = [s for s in result['staff'] if str(s['dept_id']) in policy['departments']]
        if key in mobile_access.ACCOUNTS:
            result['accounts'] = choices('SELECT name FROM bank_accounts WHERE COALESCE(stop,0)=0 ORDER BY id')
        if key in mobile_access.CUSTOMER:
            rows = choices('SELECT name FROM customers WHERE COALESCE(stop,0)=0 ORDER BY id')
            result['partners'] = rows if user['is_admin'] else _auth_filter_customers(user['username'], rows)
        if key in mobile_access.SUPPLIER:
            result['partners'] = choices('SELECT name FROM suppliers WHERE COALESCE(stop,0)=0 ORDER BY id')
    return result


@app.get('/api/mobile/options/{key}/products')
def web_products(key: str, kw: str = '', wid: int = 0):
    user = _web_form_user(key)
    if key not in mobile_access.LINES:
        raise HTTPException(400, '该单据无商品明细')
    price = 'p.price_sale' if key in mobile_access.CUSTOMER else 'p.price_in'
    if key in ('transfer', 'check'):
        price = '0'
    fields = 'COALESCE(s.qty,0)' if user['rights'].get('stock', {}).get('read') else 'NULL'
    sql = f'''SELECT p.id,p.name,p.code,p.spec,p.unit,p.barcode,{price} AS price,{fields} AS available
              FROM products p LEFT JOIN stock s ON p.id=s.pid AND s.wid=?
              WHERE COALESCE(p.stop,0)=0'''
    args = [wid]
    if kw:
        sql += ' AND (' + ' OR '.join('LOWER(p.' + col + ') LIKE LOWER(?)'
                                      for col in ('name', 'code', 'pym', 'spec', 'barcode')) + ')'
        args += ['%' + kw + '%'] * 5
    with closing(db()) as c:
        return [dict(r) for r in c.execute(sql + ' ORDER BY CASE WHEN p.barcode=? OR p.code=? THEN 0 ELSE 1 END,p.id LIMIT 80',
                                           args + [kw, kw])]


_WEB_MISC = {'check': '盘点', 'transfer': '调拨', **{k: v[0] for k, v in MISC_TYPES.items()}}
_WEB_PROD = {'prod_in': '生产入库', 'prod_out': '生产领料'}
_WEB_FUNDS = {'c_prepaid': '预收款', 's_prepaid': '预付款', 'income': '收入', 'expense': '支出'}


def _web_document_type(key, num):
    if key in _WEB_PROD:
        table, col, name = 'productions', 'ptype', _WEB_PROD[key]
    elif key in _WEB_MISC:
        table, col, name = 'misc_stock', 'btype', _WEB_MISC[key]
    elif key in _WEB_FUNDS:
        table, col = ('income_expense', 'ietype') if key in ('income', 'expense') else ('bank_bills', 'btype')
        name = _WEB_FUNDS[key]
    else:
        raise HTTPException(404, '无此单据类型')
    with closing(db()) as c:
        rows = c.execute(f'SELECT DISTINCT {col} FROM {table} WHERE num=?', (num,)).fetchall()
    if len(rows) != 1 or rows[0][0] != name:
        raise HTTPException(404, '单据不存在或类型不匹配')


@app.get('/api/mobile/document/{key}/{num}')
def web_document(key: str, num: str):
    _web_scope(key)
    _web_document_type(key, num)
    if key in _WEB_PROD:
        return _get_production(_web_scope(key), num, key)
    if key in _WEB_MISC:
        return miscq_detail(num)
    raise HTTPException(404, '此单据无明细')


def _check_pending_delete(row, column=None, expected=None):
    # 必须在删除事务中锁住原单后复核，详情页显示的状态可能已经过期。
    if column and row[column] != expected:
        raise HTTPException(404, '单据不存在或类型不匹配')
    if row['audit'] != '待审核':
        raise HTTPException(409, '只能删除待审核单据，请刷新后核对')


def _check_unposted(c, num, applied):
    if applied != 0 or c.execute('SELECT 1 FROM stock_moves WHERE billnum=? LIMIT 1', (num,)).fetchone():
        raise HTTPException(409, '单据已涉及库存流水，请在电脑端核对')


@app.put('/api/mobile/document/{key}/{num}')
def web_document_update(key: str, num: str, req: dict):
    if key not in _WEB_PROD:
        raise HTTPException(403, '该单据不支持手机修改')
    return _update_production(_web_scope(key), num, req, key)


@app.delete('/api/mobile/document/{key}/{num}')
def web_document_delete(key: str, num: str):
    user = _web_scope(key)
    if key not in mobile_access.DELETE_IMPACT:
        raise HTTPException(403, '此类单据不支持手机删除')
    if key in _WEB_PROD:
        return _delete_production(user, num, key)
    _web_scope(key, 'write')
    if key in ('misc_in', 'misc_out'):
        return misc_del(key, num)
    if key in ('transfer', 'check'):
        return _delete_miscq(num, key)
    if key in ('income', 'expense'):
        return _delete_income_expense(num, key)
    if key in ('c_prepaid', 's_prepaid'):
        return _delete_fundbill(num, key)
    if num.startswith(('XT', 'CT', 'PD')):
        raise HTTPException(404, '单据类型不匹配')
    if key == 'sale':
        return sale_del(num)
    if key == 'purchase':
        return purchase_del(num)
    raise HTTPException(403, '不支持删除')


@app.post('/api/mobile/document/{key}/{num}/audit')
def web_document_audit(key: str, num: str, req: AuditReq):
    if key in _WEB_PROD:
        return _audit_production(_web_scope(key), num, ProdAuditReq(status=req.status), key)
    _web_scope(key, 'write')
    _web_document_type(key, num)
    if req.status != '已审核':
        raise HTTPException(400, '仅支持审核')
    if key in ('misc_in', 'misc_out'):
        return misc_audit(key, num, {'status': req.status})
    if key in ('transfer', 'check'):
        return miscq_audit(num, MiscqAuditReq(status=req.status))
    if key in ('income', 'expense'):
        return ie_audit(num, IEAuditReq(status=req.status))
    if key in ('c_prepaid', 's_prepaid'):
        return fundbill_audit(num, IEAuditReq(status=req.status))
    raise HTTPException(400, '该单据不支持审核')


# ---------- 静态客户端 ----------
@app.get('/m')
def mobile_index():
    return FileResponse(os.path.join(STATIC, 'mobile', 'index.html'))


@app.get('/')
def index():
    return FileResponse(os.path.join(STATIC, 'index.html'))

migrations.apply_all()

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=8899)
