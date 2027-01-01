# -*- coding: utf-8 -*-
# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.3-local (2026-12-16). See CHANGELOG.md.
"""易特进销存克隆 — 服务端 (FastAPI + SQLite + Excel导出)
局域网多用户: uvicorn 监听 0.0.0.0:8899, 任何电脑浏览器访问 http://服务器IP:8899
"""
import sqlite3, os, time, threading, json
import credential_store as credentials
from starlette.concurrency import run_in_threadpool
import hashlib
import re
import secrets
import math
from collections import Counter, defaultdict
from copy import deepcopy
from contextlib import closing, contextmanager
from datetime import datetime, date, timedelta
from decimal import Decimal
from functools import wraps
from io import BytesIO
from pathlib import Path
from urllib.parse import quote
from typing import Annotated, Literal, Optional, get_args
from fastapi import FastAPI, HTTPException, Depends, Response, Request, UploadFile, File, Form, Query, Header
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from asset_cache import AssetCacheMiddleware
from pydantic import AfterValidator, BaseModel, Field
import dbcompat
import catalog_csv
import catalog_guard as catalog
import partner_guard as partners
import reset_guard
from admission import Admission
from capacity import detect, plan
import native_core
import fast_sheet
from posting import PostingService, invalidate_return, local_writer
from snapshot_cache import SnapshotCache
import redisx as RX
import tasks as _backup_tasks
import migrations
import funds
import invoicing
import order_flow
import trade_ledger
import transfer_cost
from quantities import qadd, qsum
import amounts as bill_amount
from precision_input import Number, validate_json, excel_cell
import inventory_reports
import profit_reports
import mobile_access
import period_read
import production_access as access
import production_plan as plans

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


def _begin_snapshot(c):
    # 一张看板或报表只读同一时点的数据，不阻塞其他事务提交。
    c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY' if c._is_pg else 'BEGIN')

# ==================== 持久化令牌(支持多worker/重启保持) ====================
TOKEN_TTL_HOURS = 24 * 7

def _ensure_auth_tokens():
    with DB_LOCK, closing(db()) as cc:
        cc.execute('CREATE TABLE IF NOT EXISTS auth_tokens(token TEXT PRIMARY KEY, username TEXT, realname TEXT, is_admin INTEGER DEFAULT 0, perms TEXT, created_at TEXT, expires_at TEXT)')
        cc.execute("DELETE FROM auth_tokens WHERE token NOT LIKE 'sha256:%' OR expires_at < ?", (datetime.now().strftime('%Y-%m-%d %H:%M:%S'),))
        cc.execute('CREATE INDEX IF NOT EXISTS idx_auth_tokens_account ON auth_tokens(username)')
        cc.commit()


def _token_put(token, username, realname, is_admin, perms, *, verified, replacement=None):
    now = datetime.now()
    exp = now + timedelta(hours=TOKEN_TTL_HOURS)
    with DB_LOCK, closing(db()) as conn:
        # Do the expensive verification outside the lock, then rule out a concurrent password reset.
        current = _locked_row(conn, 'SELECT password FROM users WHERE id=? AND username=? AND stop=0',
                              (verified['id'], username))
        if not current or current['password'] != verified['password']:
            raise HTTPException(400, '账号已变更，请重新登录')
        if replacement:
            conn.execute('UPDATE users SET password=? WHERE id=?', (replacement, verified['id']))
        conn.execute('INSERT INTO auth_tokens(token,username,realname,is_admin,perms,created_at,expires_at) VALUES(?,?,?,?,?,?,?)',
                     (credentials.token_key(token), username, realname, 1 if is_admin else 0,
                      json.dumps(perms or {}, ensure_ascii=False), now.strftime('%Y-%m-%d %H:%M:%S'), exp.strftime('%Y-%m-%d %H:%M:%S')))
        conn.execute('INSERT INTO system_log(username,action,detail) VALUES(?,?,?)', (username, '登录', 'IP登录'))
        conn.commit()


def _token_get(token, *, with_epoch=True):
    if not token:
        return None
    with closing(db()) as conn:
        # 需要在事务内复核账套的请求，在验证登录时一并读取标识。
        epoch = ',(SELECT value FROM settings WHERE key=?) AS job_epoch' if with_epoch else ''
        params = (_backup_tasks.JOB_EPOCH_KEY,) if with_epoch else ()
        row = conn.execute(
            'SELECT u.id,u.username,u.realname,u.is_admin,u.perms' + epoch +
            ' FROM auth_tokens t JOIN users u ON u.username=t.username '
            'WHERE t.token=? AND t.expires_at>=? AND u.stop=0',
            (*params, credentials.token_key(token), datetime.now().strftime('%Y-%m-%d %H:%M:%S'))).fetchone()
        return _configure_account(conn, row) if row else None


def _configure_account(conn, row):
    user = dict(row)
    try:
        user['perms'] = _permission_flags(json.loads(user.get('perms') or '{}'))
        user['rights'] = mobile_access.rights(user['is_admin'], user['perms'])
        access.configure(conn, user)
    except (ValueError, TypeError, AttributeError):
        return None
    return user


def _web_account(username):
    with closing(db()) as c:
        user = _load_account(c, username)
        user['job_epoch'] = _setting_get(c, _backup_tasks.JOB_EPOCH_KEY)
        if not user['job_epoch']:
            raise HTTPException(503, '账套标识缺失，请联系管理员')
        return user


def _load_account(c, username, *, lock=False):
    sql = 'SELECT id,username,realname,is_admin,perms FROM users WHERE username=? AND stop=0'
    row = _locked_row(c, sql, (username,)) if lock else c.execute(sql, (username,)).fetchone()
    if not row:
        raise HTTPException(401, '账号已停用，请重新登录')
    account = _configure_account(c, row)
    if not account:
        raise HTTPException(403, '权限配置有误，请联系管理员')
    return account


def _check_write_session(c, user):
    _check_session(c, user, lock=True)


def _check_session(c, user, *, lock):
    # 写操作已锁定账号；只读回执在同一快照内核对账号、账套和本次登录。
    _check_job_epoch(c, user.get('job_epoch'))
    token = _ctx_token.get()
    if token:
        sql = 'SELECT 1 FROM auth_tokens WHERE token=? AND username=? AND expires_at>=?'
        args = (credentials.token_key(token), user['username'], datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        if not c.execute(sql + (' FOR SHARE' if lock and c._is_pg else ''), args).fetchone():
            raise HTTPException(401, '登录已失效，请重新登录')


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


def _read_version():
    try:
        with open(os.path.join(BASE, 'VERSION'), encoding='utf-8') as f:
            return f.read().strip() or 'dev'
    except OSError:
        return os.environ.get('JXC_VERSION', 'dev')


APP_VERSION = _read_version()
app = FastAPI(title='JXC 进销存系统', version=APP_VERSION)

@app.exception_handler(bill_amount.AmountError)
async def _amount_error(request, exc):
    return JSONResponse({'detail': str(exc)}, status_code=422)


@app.get('/api/engine')
def engine_info(token: str = ''):
    return dbcompat.engine_info()

@app.post('/api/logout')
def api_logout(token: str = ''):
    _token_del(_ctx_token.get() or token)
    return {'ok': 1}
app.add_middleware(AssetCacheMiddleware, directory=STATIC, minimum_size=1400, compresslevel=4)
app.mount('/static', StaticFiles(directory=STATIC), name='static')

import contextvars
_ctx_token = contextvars.ContextVar('ctx_token', default='')
_ctx_user = contextvars.ContextVar('ctx_user', default=None)
_ctx_web_user = contextvars.ContextVar('ctx_web_user', default=None)

async def _ratelimit_mw(request, call_next):
    path = request.url.path
    if path.startswith('/api/') and path not in ('/api/login', '/api/health', '/api/metrics'):
        ip = request.client.host if request.client else 'x'
        if RX.available() and not await run_in_threadpool(RX.rate_hit, 'jxc:rl:qps:' + ip, int(os.environ.get('JXC_QPS_LIMIT', '600')), 60):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': '请求过于频繁, 请稍后再试'}, status_code=429)
    return await call_next(request)

import time as _time_mod, uuid as _uuid
async def _access_log_mw(request, call_next):
    t0 = _time_mod.time()
    if os.getenv('JXC_LOCAL_MODE') == '1' and request.url.path.startswith('/api/') and request.url.path != '/api/health':
        import local_maintenance
        local_maintenance.touch()
    rid = _uuid.uuid4().hex[:12]
    try:
        resp = await call_next(request)
    except Exception as e:
        STATS['requests'] += 1; STATS['errors'] += 1
        raise
    ms = (_time_mod.time() - t0) * 1000
    STATS['requests'] += 1; STATS['total_ms'] += ms
    # 写操作清空结果缓存(保证报表/看板即时性)
    if (RX.available() and request.method in ('POST', 'PUT', 'DELETE', 'PATCH') and resp.status_code < 400
            and request.url.path.startswith('/api/') and request.url.path not in ('/api/login', '/api/logout', '/api/userprefs')):
        await run_in_threadpool(RX.cache_clear)
    if resp.status_code >= 400: STATS['errors'] += 1
    if ms > 1000: STATS['slow'] += 1
    if (request.url.path.startswith('/api/') and
            (resp.status_code >= 400 or ms > 1000 or request.method not in ('GET', 'HEAD') or
             os.environ.get('JXC_LOG_READS', '0' if os.getenv('JXC_LOCAL_MODE') == '1' else '1') != '0')):
        import json as _j, sys as _sys
        _sys.stderr.write(_j.dumps({'ts': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'rid': rid,
            'method': request.method, 'path': request.url.path, 'status': resp.status_code, 'ms': round(ms, 1)}, ensure_ascii=False) + '\n')
    resp.headers['X-Request-Id'] = rid
    return resp

PERM_ROUTES = [
    ('/api/products', 'products'), ('/api/categories', 'products'), ('/api/warehouses', 'products'),
    ('/api/customers', 'customers'), ('/api/suppliers', 'suppliers'),
    ('/api/sale', 'sale'), ('/api/purchase', 'purchase'), ('/api/receipt', 'bank'),
    ('/api/payment', 'bank'), ('/api/finance/', 'bank'), ('/api/income_expense', 'bank'), ('/api/fundbill', 'bank'),
    ('/api/stock', 'stock'), ('/api/check', 'stock'), ('/api/transfer', 'stock'),
    ('/api/production', 'stock'), ('/api/matplan', 'stock'),
    ('/api/report', 'reports'), ('/api/export', 'export'),
    ('/api/templates', 'templates'), ('/api/company', 'products'), ('/api/bank', 'bank'), ('/api/misc', 'stock'),
    ('/api/users', 'admin'), ('/api/migrate', 'admin'),
]
_MODULE_FLAGS = {module for _, module in PERM_ROUTES}


def _permission_flags(perms, *, saving=False):
    """旧版 0/1 与布尔开关等价。保留未配置项和独立的生产权限结构。"""
    if not isinstance(perms, dict):
        raise ValueError('权限配置格式无效')
    for key, value in perms.items():
        if key not in _MODULE_FLAGS and not key.startswith('menu:'):
            continue
        if type(value) is bool:
            continue
        if type(value) is int and value in (0, 1):
            perms[key] = bool(value)
        elif saving:
            raise HTTPException(400, '模块和菜单权限必须为布尔值或整数 0、1')
        else:
            perms[key] = False
    return perms


@app.middleware('http')
async def _token_mw(request, call_next):
    authz = request.headers.get('authorization', '')
    tok2 = authz[7:] if authz.startswith('Bearer ') else ''
    if not tok2:
        tok2 = request.query_params.get('token', '')
    _ctx_token.set(tok2)
    _ctx_user.set(None)
    _ctx_web_user.set(None)
    path = request.url.path
    if path.startswith('/api/') and path not in ('/api/login', '/api/health', '/api/metrics', '/api/engine', '/api/version'):
        tok = _ctx_token.get()
        with_epoch = path.startswith(('/api/jobs', '/api/month_close/', '/api/period_reopen/', '/api/periods/', '/api/init_data',
                                      '/api/sale/', '/api/purchase/', '/api/approve/', '/api/order-receipt/', '/api/trade-receipt/',
                                      '/api/approvals/', '/api/approval/logs/', '/api/mobile/document/', '/api/mobile/options/',
                                      '/api/finance/', '/api/bank/', '/api/export/', '/api/report/', '/api/report2/',
                                      '/api/porder/', '/api/quote/'))
        if path.startswith(('/api/mrp', '/api/bom/', '/api/bom_tree/', '/api/bom_version/',
                            '/api/bom_cost/', '/api/batch_moves/',
                            '/api/production/', '/api/matplan/', '/api/misc/', '/api/miscq/')):
            with_epoch = True
        if path.startswith('/api/product_img/') or (path == '/api/warehouses' and 'review' in request.query_params):
            with_epoch = True
        if request.method in ('POST', 'PUT', 'DELETE') and path.split('/', 3)[2] in (
                'matplan', 'check', 'transfer', 'stock', 'mobile', 'sale', 'purchase', 'sale_return',
                'purchase_return', 'porder', 'quote', 'bank', 'payment', 'receipt', 'fundbill',
                'income_expense', 'invoices', 'approval_flow', 'users', 'custauth', 'changepassword',
                'company', 'sysconfig', 'userprefs', 'credit_mode', 'customer_credit', 'price_tiers',
                'bom', 'bom_item', 'import', 'products', 'product_img', 'warehouses',
                'customers', 'suppliers', 'custprice', 'partno'):
            with_epoch = True
        if path in ('/api/check/options', '/api/check/receipt', '/api/miscq',
                    '/api/production_permissions', '/api/productions', '/api/production_pending',
                    '/api/sale', '/api/purchase',
                    '/api/mobile/queue', '/api/mobile/workspace',
                    '/api/products', '/api/stock', '/api/stock2', '/api/stock_history', '/api/moves',
                    '/api/stock/adjust', '/api/transfer/receipt',
                    '/api/quote', '/api/customers', '/api/suppliers', '/api/custauth', '/api/custprice/get',
                    '/api/bankflow', '/api/invoices', '/api/invoices/receipt', '/api/fundbill',
                    '/api/income_expense', '/api/income_expense_q',
                    '/api/dashboard', '/api/dashboard2', '/api/customers_credit',
                    '/api/users', '/api/matplan', '/api/credit_mode', '/api/price_tiers',
                    '/api/cost_method', '/api/cost/valuation', '/api/cost/layers', '/api/batches',
                    '/api/serials', '/api/serials/summary', '/api/serials/in', '/api/serials/out',
                    '/api/custprice', '/api/partno', '/api/bom_query', '/api/bom_reverse') or (
                path == '/api/backup/config' and request.method == 'POST'):
            with_epoch = True
        u = await run_in_threadpool(_token_get, tok, with_epoch=with_epoch)
        if not u:
            return JSONResponse({'detail': '未登录或登录超时'}, status_code=401)
        if with_epoch and not u.get('job_epoch'):
            return JSONResponse({'detail': '账套标识缺失，请联系管理员'}, status_code=503)
        # The JOIN already loaded current permissions. Reuse only within this request.
        try:
            await validate_json(request)
        except bill_amount.AmountError as exc:
            return JSONResponse({'detail': str(exc)}, status_code=400)
        # The packaged clients pick a registered name; reject selections deleted while the form was open.
        client = request.headers.get('X-JXC-Client')
        u['registered_partners'] = client in ('desktop-web', 'mobile-web')
        u['confirm_sale_price'] = client in ('desktop-web', 'mobile-web')
        if request.method == 'GET' and path.startswith('/api/export/'):
            u['file_export'] = True
        _ctx_user.set(u)
        is_admin = u.get('is_admin')
        perms = u.get('perms') or {}
        if request.method == 'GET' and request.query_params.get('csv_export') == '1':
            try:
                _check_export(u, '')
                u['csv_export'] = True
                if path in ('/api/products', '/api/stock2'):
                    key = 'products' if path == '/api/products' else 'stock'
                    if not u['rights'].get(key, {}).get('read'):
                        raise HTTPException(403, '没有该资料的查询权限')
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
        if tok.startswith('mw.'):
            try:
                account = u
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
            if path.startswith(('/api/quote', '/api/porder/')) and not mobile_access.order_allowed(
                    u['rights'], request.method, path):
                return JSONResponse({'detail': '当前账号没有此单据操作权限'}, status_code=403)
            if (path.startswith(('/api/users', '/api/backup', '/api/custauth', '/api/migrate')) or
                    (path.startswith('/api/departments') and request.method != 'GET')):
                return JSONResponse({'detail': '仅管理员可管理授权、部门和系统备份'}, status_code=403)
            # Authorize the logical document before a shared snapshot can be served.
            trade = mobile_access.trade_query_key(path, request.query_params) if request.method in ('GET', 'DELETE') else None
            if trade is not None:
                if not u['rights'].get(trade, {}).get('read'):
                    return JSONResponse({'detail': '没有该单据的查询权限'}, status_code=403)
            else:
                for prefix, module in PERM_ROUTES:
                    if path.startswith(prefix):
                        if perms.get(module) is False:
                            return JSONResponse({'detail': '没有该模块权限: ' + module}, status_code=403)
                        break
    return await _web_response(request, call_next)

async def _web_response(request, call_next):
    # 只穿过一次 Starlette HTTP 边界。保留鉴权、请求日志、限流和路由的原顺序。
    async def limited(req):
        return await _ratelimit_mw(req, call_next)
    response = await _access_log_mw(request, limited)
    path = request.url.path
    if path.startswith('/static/') and response.status_code in (200, 304) and path.endswith(('.js', '.css')):
        if path.startswith('/static/dist/'):
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        else:
            response.headers['Cache-Control'] = 'public, max-age=86400' if request.query_params.get('v') else 'no-cache'
        return response
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['Pragma'] = 'no-cache'
    return response

def auth(token: str):
    # Prefer the account bound by middleware. In-process task calls supply their own token.
    u = _ctx_web_user.get() or _ctx_user.get() or _token_get(token or _ctx_token.get())
    if not u:
        raise HTTPException(401, '未登录或登录超时')
    return u


def _can_biz(user, module):
    return user['is_admin'] or (user['perms'].get(module) is not False and
                                user['perms'].get('menu:bizcenter') is not False)


def _require_biz(user, module):
    if not _can_biz(user, module):
        raise HTTPException(403, '没有该业务模块的操作权限')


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

def stock_add(c, pid, wid, qty, price, direction, *, tracked=False):
    """持有行锁到业务事务提交。price=None 保留原库存价，零价仍可写入。"""
    if not math.isfinite(qty) or qty < 0 or direction not in (-1, 1):
        raise HTTPException(400, '库存增减数量或方向无效')
    sql = 'SELECT qty,price,cost,cost_amount FROM stock WHERE pid=? AND wid=?'
    row = _locked_row(c, sql, (pid, wid))
    if row is None and direction > 0:
        created = c.execute('INSERT INTO stock(pid,wid,qty,price) VALUES(?,?,?,?) ON CONFLICT(pid,wid) DO NOTHING',
                            (pid, wid, qty, 0 if price is None else price))
        if created.rowcount:
            return dict(qty=0, price=0, cost=0, cost_amount=None)
        row = _locked_row(c, sql, (pid, wid))
    if not row or (direction < 0 and row['qty'] < qty):
        raise HTTPException(400, '库存不足 (商品ID %s)' % pid)
    # 购销行独立维护成本总额。未提供估值的旧业务按新数量和原单价重算。
    invalidate = '' if tracked else ',cost_amount=NULL'
    c.execute('UPDATE stock SET qty=?,price=COALESCE(?,price)' + invalidate + ' WHERE pid=? AND wid=?',
              (qadd(row['qty'], qty * direction), price, pid, wid))
    return dict(row)


# ---------- 登录 ----------
class LoginReq(BaseModel):
    username: str
    password: str

@app.post('/api/login')
def login(req: LoginReq, request: Request = None):
    ip = (request.client.host if request and request.client else 'x')
    rl_key = 'jxc:rl:login:%s:%s' % (ip, req.username)
    if not RX.rate_hit(rl_key, int(os.environ.get('JXC_LOGIN_LIMIT', '5')), 900):
        raise HTTPException(429, '登录失败次数过多, 请15分钟后再试')
    with closing(db()) as conn:
        row = conn.execute('SELECT * FROM users WHERE username=? AND stop=0', (req.username,)).fetchone()
        restricted_customers = bool(row and partners.restricted(conn, row))
    valid, replacement = credentials.verify(req.username, row['password'] if row else None, req.password)
    if not valid:
        raise HTTPException(400, '用户名或密码错误')
    token = ('mw.' if request and request.headers.get('X-JXC-Client') == 'mobile-web' else '') + secrets.token_urlsafe(32)
    try:
        perms = _permission_flags(json.loads(row['perms'] or '{}'))
    except ValueError:
        raise HTTPException(403, '权限配置有误，请联系管理员')
    _token_put(token, row['username'], row['realname'], row['is_admin'], perms, verified=row, replacement=replacement)
    RX.rate_reset(rl_key)
    return {'token': token, 'username': row['username'], 'realname': row['realname'], 'is_admin': row['is_admin'],
            'perms': perms, 'restricted_customers': restricted_customers}

def _dyn_insert(c, table, d, *, unique_code=False):
    have = set(r[1] for r in c.execute('PRAGMA table_info(' + table + ')'))
    cols = [k for k in d.keys() if k in have]
    sql = 'INSERT INTO ' + table + '(' + ','.join(cols) + ') VALUES(' + ','.join(['?'] * len(cols)) + ')'
    if unique_code:
        sql += ' ON CONFLICT(code) DO NOTHING'
    return c.execute(sql, [d[k] for k in cols])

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
StockId = Annotated[int, Field(strict=True, gt=0, le=2**63-1)]


class ProductReq(BaseModel):
    code: str; name: str; pym: str = ''; barcode: str = ''; cas: str = ''; sort: str = ''; spec: str = ''
    color: str = ''; brand: str = ''; unit: str = ''; position: str = ''
    price_in: Number = 0; price_maxin: Number = 0; price_sale: Number = 0
    price_sale2: Number = 0; price_sale3: Number = 0; price_sale4: Number = 0
    price_min: Number = 0; price_member: Number = 0
    lowqty: Number = 0; maxqty: Number = 0; safeqty: Number = 0
    supplier: str = ''; stop: int = 0; sortcode: str = ''; discont_yn: int = 0
    init_wid: int = Field(default=0, strict=True, ge=0, le=2**63-1)
    init_qty: Number = 0; init_price: Number = 0
    memo: str = ''; memo2: str = ''; memo3: str = ''; memo4: str = ''; memo5: str = ''; memo6: str = ''

_PRODUCT_ORDER = ("CASE WHEN sortcode IS NULL OR sortcode='' THEN 1 ELSE 0 END, "
                  "CAST(COALESCE(NULLIF(sortcode,''),'0') AS INTEGER), id")


_snapshots = SnapshotCache()
_snapshots.MAX_BYTES = plan(os.environ, detect()).cache_mib * 1024 * 1024


def _json_rows(value):
    return value if isinstance(value, Response) else JSONResponse(value)


def _rows_api(path):
    """Serialize HTTP results without changing the return type for direct Excel and task calls."""
    def register(fn):
        @wraps(fn)
        def http(*args, **kwargs):
            return _json_rows(fn(*args, **kwargs))

        app.get(path)(http)
        return fn
    return register


def _snapshot_rows(user, key, reader, load):
    # 先记录提交版本，再在同一只读事务复核权限和取数。传入空键时不共享结果。
    reuse = (key and user['is_admin'] and _ctx_user.get() and not _ctx_web_user.get()
             and not user.get('file_export') and not user.get('csv_export')
             and os.getenv('JXC_SNAPSHOT_REUSE', '1') == '1'
             and all(not isinstance(v, str) or len(v) <= 256 for v in key))
    with closing(db()) as c:
        revision = dbcompat.local_revision() if reuse else None
        current = reader(c, user)
        if revision is not None and current['is_admin']:
            body = _snapshots.get((date.today(), *key), lambda: _json_rows(load(c, current)).body,
                                  required_revision=revision)
            return Response(body, media_type='application/json')
        return load(c, current)


def _catalog_stamp(kind, user, row):
    fields = [kind, user['job_epoch'], user['id'], dict(row)]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _product_order(c):
    if not c._is_pg:
        return _PRODUCT_ORDER
    # 旧编码可能以字母开头，PostgreSQL 只转换前导数字。
    return ("CASE WHEN sortcode IS NULL OR sortcode='' THEN 1 ELSE 0 END, "
            "COALESCE(CAST(substring(left(trim(sortcode),32) FROM '^[+-]{0,1}[0-9]+') AS NUMERIC),0),id")


def _product_reader(c, user, *, review=False, image=False):
    current = _stock_reader(c, user)
    if review:
        _require_product_write(current)
    if not current['rights'].get('products', {}).get('read'):
        if (image or user.get('file_export') or user.get('csv_export') or _ctx_web_user.get()
                or current['perms'].get('products') is False):
            raise HTTPException(403, '没有产品资料查看权限')
    return current


@app.get('/api/products')
def products_list(kw: str = '', token: str = '', for_bill: bool = False, category: str = '',
                  page: int = 0, page_size: int = 50, order_by: str = '', descending: bool = False,
                  review: bool = False):
    """产品资料与开单使用同一搜索和分页规则，按当前岗位决定可见列。"""
    if page < 0 or (page and not 1 <= page_size <= 500) or order_by not in ('', 'name', 'code'):
        raise HTTPException(400, '无效的分页或排序参数')
    if review and for_bill:
        raise HTTPException(400, '开单选品不能用于修改产品资料')
    key = None
    if not review and (page or for_bill):
        key = ('products', kw, for_bill, category, page, page_size, order_by, descending)
    return _snapshot_rows(auth(token), key, lambda c, user: _product_reader(c, user, review=review),
                          lambda c, user: _product_rows(c, user, kw, for_bill, category, page, page_size,
                                                        order_by, descending, review))


def _product_rows(c, user, kw, for_bill, category, page, page_size, order_by, descending, review):
    # 旧版电脑开单未传 for_bill，还使用颜色和品牌；不因此返回整份档案和停用商品。
    picker = for_bill or not user['rights'].get('products', {}).get('read')
    columns = 'id,code,name,pym,barcode,spec,unit,price_in,price_sale' if picker else '*'
    if picker and not for_bill:
        columns += ',color,brand'
    base, args = ' FROM products WHERE 1=1', []
    if picker:
        base += ' AND COALESCE(stop,0)=0'
    if kw:
        base += " AND (LOWER(code) LIKE LOWER(?) OR LOWER(name) LIKE LOWER(?) OR LOWER(pym) LIKE LOWER(?) OR LOWER(barcode) LIKE LOWER(?) OR LOWER(spec) LIKE LOWER(?))"
        args += ['%' + kw + '%'] * 5
    if category:
        base += ' AND sort=?'
        args.append(category)
    order = (order_by + (' DESC' if descending else ' ASC') + ',id') if order_by else _product_order(c)
    sql = 'SELECT ' + columns + base + ' ORDER BY ' + order
    if page:
        count = c.execute('SELECT count(*)' + base, args).fetchone()[0]
        page = min(page, max(1, (count + page_size - 1) // page_size))
        sql += ' LIMIT ? OFFSET ?'
        args += [page_size, (page - 1) * page_size]
    rows = [dict(r) for r in c.execute(sql, args)]
    if review:
        for row in rows:
            row['expected'] = _catalog_stamp('products', user, row)
    if page:
        return JSONResponse({'rows': rows, 'total': count, 'page': page})
    return JSONResponse(rows) if for_bill else rows


def _require_product_write(user, *, opening=False, importing=False):
    if not user['rights'].get('products', {}).get('write'):
        raise HTTPException(403, '没有产品资料维护权限')
    if importing and not user['is_admin'] and user['perms'].get('menu:dataimport') is False:
        raise HTTPException(403, '没有数据导入权限')
    # 建档可独立于库存。只有电脑端有直接调整库存的入口。
    if opening and (_ctx_web_user.get() or not user['rights'].get('stock', {}).get('read')):
        raise HTTPException(403, '没有期初库存录入权限，可不填期初信息新建产品')


def _product_writer(c, user, *, opening=False, importing=False):
    current = _inventory_actor(c, user)
    _require_product_write(current, opening=opening, importing=importing)
    return current


@app.post('/api/products')
def products_add(req: ProductReq, token: str = ''):
    user = auth(token)
    _require_product_write(user, opening=bool(req.init_qty))
    for _v, _label in [(req.code, '产品编号'), (req.name, '产品名称'), (req.pym, '拼音码'), (req.unit, '计量单位'), (req.sort, '产品类别')]:
        if not str(_v or '').strip(): raise HTTPException(400, _label + '必填')
    if req.init_qty < 0 or req.init_price < 0 or (req.init_qty and not req.init_wid) or (req.init_price and not req.init_qty):
        raise HTTPException(400, '请检查期初仓库、数量和单价')
    with DB_LOCK, closing(db()) as c:
        day = date.today().isoformat()
        if req.init_qty:
            _open_periods(c, day)
        user = _product_writer(c, user, opening=bool(req.init_qty))
        if req.supplier:
            partners.entry(c, user, 'suppliers', req.supplier, required=True)
        d = req.model_dump()
        init_wid, init_qty, init_price = d.pop('init_wid', 0), d.pop('init_qty', 0), d.pop('init_price', 0)
        if init_qty:
            catalog.warehouses(c, init_wid)
        if not _dyn_insert(c, 'products', d, unique_code=True).rowcount:
            raise HTTPException(400, f'商品编码 {req.code} 已存在')
        pid = c.execute('SELECT last_insert_rowid()').fetchone()[0]
        if init_qty:
            bill = 'QC' + str(pid)
            stock_add(c, pid, init_wid, init_qty, init_price, +1, tracked=True)
            cost_in(c.cursor(), c, pid, init_wid, init_qty, init_price, bill, day)
            batch_in(c.cursor(), c, pid, init_wid, init_qty, init_price, bill, day, bill)
            c.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                      (bill, '期初库存', pid, init_wid, init_qty, init_price, +1, user['username'], day))
        c.commit()
    return {'id': pid}

def _review_product(c, user, pid, request):
    row = catalog.lock_product(c, pid)
    _check_web_review(request, _catalog_stamp('products', user, row), '产品资料')
    return row


@app.put('/api/products/{pid}')
def products_upd(pid: int, req: ProductReq, token: str = '', request: Request = None):
    user = auth(token)
    _require_product_write(user)
    if req.init_qty or req.init_price:
        raise HTTPException(400, '修改产品资料不能重设期初库存，请核对库存后单独调整')
    for _v, _label in [(req.code, '产品编号'), (req.name, '产品名称'), (req.pym, '拼音码'), (req.unit, '计量单位'), (req.sort, '产品类别')]:
        if not str(_v or '').strip(): raise HTTPException(400, _label + '必填')
    with DB_LOCK, closing(db()) as c:
        user = _product_writer(c, user)
        old = _review_product(c, user, pid, request)
        if _check_unique(c, 'products', 'code', req.code, pid):
            raise HTTPException(400, f'商品编码 {req.code} 已存在')
        # 不同版本的编辑器显示的字段不同，未提交不能等同于主动清零或启用。
        d2 = req.model_dump(exclude_unset=True, exclude={'init_wid', 'init_qty', 'init_price'})
        if req.supplier:
            if old['supplier'] == req.supplier:
                d2.pop('supplier')
            else:
                partners.entry(c, user, 'suppliers', req.supplier, required=True)
        if 'price_in' in d2 and d2['price_in'] != old['price_in']:
            from inventory_sync import manual_price
            manual_price(c, pid)
        _dyn_update(c, 'products', d2, pid)
        c.commit()
    return {'ok': 1}

@app.delete('/api/products/{pid}')
def products_del(pid: int, token: str = '', request: Request = None):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        user = _product_writer(c, user)
        row = _review_product(c, user, pid, request)
        catalog.delete_locked_product(c, row)
        c.commit()
    return {'ok': 1}


class ProductSortRef(BaseModel):
    id: StockId
    expected: str = Field(pattern=r'^[0-9a-f]{64}$')


@app.post('/api/products/swap')
def products_swap(req: tuple[ProductSortRef, ProductSortRef], token: str = ''):
    user = auth(token)
    if req[0].id == req[1].id:
        raise HTTPException(400, '请选择两件不同的商品')
    with DB_LOCK, closing(db()) as c:
        user = _product_writer(c, user)
        rows = []
        for ref in sorted(req, key=lambda item: item.id):
            row = catalog.lock_product(c, ref.id)
            if ref.expected != _catalog_stamp('products', user, row):
                raise HTTPException(409, '产品资料、操作员或账套已变化，未交换排序，请刷新后核对')
            rows.append(row)
        a, b = rows
        ids = (a['id'], b['id'])
        # 空码或不同写法的同一序号仍按 id 排序，不能误报移动成功。
        sql = 'SELECT id FROM products WHERE id IN (?,?) ORDER BY ' + _product_order(c)
        first = c.execute(sql, ids).fetchone()[0]
        c.execute('UPDATE products SET sortcode=CASE WHEN id=? THEN ? ELSE ? END WHERE id IN (?,?)',
                  (a['id'], b['sortcode'], a['sortcode'], *ids))
        if c.execute(sql, ids).fetchone()[0] == first:
            raise HTTPException(400, '两个排序码顺序相同，请先设置不同的排序码')
        c.commit()
    return {'ok': 1}


# ---------- 仓库 ----------
class WHReq(BaseModel):
    name: str; address: str = ''; stop: int = Field(default=0, ge=0, le=1)
    code: str = ''; phone: str = ''; person: str = ''


def _warehouse_access(user):
    perms = user['perms']
    return user['is_admin'] or (perms.get('products') is not False and perms.get('menu:warehouses') is not False)


def _warehouse_writer(c, user):
    current = _inventory_actor(c, user)
    if not _warehouse_access(current):
        raise HTTPException(403, '没有仓库设置权限')
    if c._is_pg:
        # 名称可能尚无记录，串行核对仓库资料写入，不锁开单查询。
        c.execute('SELECT pg_advisory_xact_lock(72873,3)')
    return current


def _warehouse_name(c, name, wid=None):
    name = name.strip()
    if not name or '\x00' in name:
        raise HTTPException(400, '请填写有效的仓库名称')
    if _check_unique(c, 'warehouses', 'name', name, wid):
        raise HTTPException(400, '仓库名已存在')
    return name


@app.get('/api/warehouses')
def wh_list(token: str = '', review: bool = False):
    user = auth(token)
    manage = _warehouse_access(user)
    if review and not manage:
        raise HTTPException(403, '没有仓库设置权限')
    fields = '*' if manage else 'id,code,name,stop'
    with closing(db()) as c:
        rows = [dict(r) for r in c.execute('SELECT ' + fields + ' FROM warehouses ORDER BY code, id')]
    if review:
        for row in rows:
            row['expected'] = _catalog_stamp('warehouses', user, row)
    return rows


@app.post('/api/warehouses')
def wh_add(req: WHReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        _warehouse_writer(c, user)
        name = _warehouse_name(c, req.name)
        c.execute('INSERT INTO warehouses(name,address,stop,code,phone,person) VALUES(?,?,?,?,?,?)',
                  (name, req.address, req.stop, req.code, req.phone, req.person))
        c.commit()
    return {'ok': 1}


_WarehouseId = Annotated[int, Field(gt=0, le=2**63-1)]


@app.put('/api/warehouses/{wid}')
def wh_upd(wid: _WarehouseId, req: WHReq, token: str = '', request: Request = None):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        user = _warehouse_writer(c, user)
        old = _locked_row(c, 'SELECT * FROM warehouses WHERE id=?', (wid,))
        if not old:
            raise HTTPException(404, '仓库不存在，请刷新仓库设置')
        _check_web_review(request, _catalog_stamp('warehouses', user, old), '仓库资料')
        data = req.model_dump(exclude_unset=True)
        data['name'] = _warehouse_name(c, req.name, wid)
        _dyn_update(c, 'warehouses', data, wid)
        c.commit()
    return {'ok': 1}


@app.delete('/api/warehouses/{wid}')
def wh_del(wid: _WarehouseId, token: str = '', request: Request = None):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        user = _warehouse_writer(c, user)
        row = catalog.lock_warehouse_deletion(c, wid)
        _check_web_review(request, _catalog_stamp('warehouses', user, row), '仓库资料')
        catalog.delete_locked_warehouse(c, row)
        c.commit()
    return {'ok': 1}

# ---------- 客户/供应商 ----------
class PartnerReq(BaseModel):
    name: str; allname: str = ''; pym: str = ''; sort: str = ''; area: str = ''
    person: str = ''; phone: str = ''; fax: str = ''; mobile: str = ''; email: str = ''
    web: str = ''; address: str = ''; money: Number = 0; rank: str = ''; pricerank: str = ''
    bankname: str = ''; banknum: str = ''; taxnum: str = ''; paytype: str = ''
    credit: Number = 0; payday: str = ''; stmtmonth: str = ''; stop: int = 0
    memo: str = ''; memo2: str = ''; memo3: str = ''; memo4: str = ''; memo5: str = ''; memo6: str = ''


class PartnerEdit(PartnerReq):
    name: str = ''


def _partner_writer(c, user, key):
    current = _inventory_actor(c, user)
    partners.check_menu(current, key)
    return current


def _partner_reader(c, user, key, *, picker=False):
    current = _read_actor(c, user)
    # 电脑端开单和查询可单独选取往来单位；手机开单另有按单据授权的选项接口。
    if not picker or _ctx_web_user.get():
        partners.check_menu(current, key)
    elif not current['is_admin'] and current['perms'].get(key) is False:
        raise HTTPException(403, '没有该模块权限: ' + key)
    return current


def _partner_rows(user, table, *, for_bill=False, for_query=False):
    fields = 'name,person,mobile' if for_bill else ('name,stop' if for_query else '*')
    with closing(db()) as c:
        current = _partner_reader(c, user, table, picker=for_bill or for_query)
        if table == 'customers':
            return _customer_choices(c, current, fields, active=for_bill)
        where = ' WHERE COALESCE(stop,0)=0' if for_bill else ''
        return [dict(r) for r in c.execute(f'SELECT {fields} FROM suppliers{where} ORDER BY id')]


def partner_routes(table, prefix):
    @app.get(f'/api/{prefix}')
    def _list(token: str = '', for_bill: bool = False, for_query: bool = False):
        rows = _partner_rows(auth(token), table, for_bill=for_bill, for_query=for_query)
        return JSONResponse(rows) if for_bill or for_query else rows
    @app.post(f'/api/{prefix}')
    def _add(req: PartnerReq, token: str = ''):
        user = auth(token)
        partners.check_menu(user, table)
        with DB_LOCK, closing(db()) as c:
            user = _partner_writer(c, user, table)
            partners.lock_names(c, table)
            req.name = req.name.strip()
            partners.check_new_name(c, user, table, req.name, creating=True)
            _dyn_insert(c, table, req.model_dump())
            c.commit()
        return {'ok': 1}
    @app.put(f'/api/{prefix}/{{pid}}')
    def _upd(pid: int, req: PartnerEdit, token: str = ''):
        user = auth(token)
        partners.check_menu(user, table)
        with DB_LOCK, closing(db()) as c:
            user = _partner_writer(c, user, table)
            partners.lock_names(c, table)
            old = partners.locked_profile(c, user, table, pid)
            data = req.model_dump(exclude_unset=True)
            if data.pop('money', old['money']) != old['money']:
                raise HTTPException(409, '往来余额不能通过资料修改，请刷新后核对单据')
            if 'name' in data and req.name != old['name']:
                data['name'] = req.name.strip()
                if data['name'] != old['name']:
                    partners.require_unused(c, table, old)
                    partners.check_new_name(c, user, table, data['name'])
            if data:
                _dyn_update(c, table, data, pid)
            c.commit()
        return {'ok': 1}
    @app.delete(f'/api/{prefix}/{{pid}}')
    def _del(pid: int, token: str = ''):
        user = auth(token)
        partners.check_menu(user, table)
        with DB_LOCK, closing(db()) as c:
            user = _partner_writer(c, user, table)
            partners.require_unused(c, table, partners.locked_profile(c, user, table, pid))
            c.execute(f'DELETE FROM {table} WHERE id=?', (pid,))
            c.commit()
        return {'ok': 1}

partner_routes('customers', 'customers')
partner_routes('suppliers', 'suppliers')

# ---------- 库存查询 ----------
@app.get('/api/stock_history')
def stock_history(date: str = '', wid: int = 0, token: str = ''):
    user = auth(token)
    _require_stock_document(user, 'stock')
    day = order_flow.validate_date(date or datetime.now().date().isoformat())
    if not 0 <= wid <= 2**63-1:
        raise HTTPException(400, '请核对仓库编号')
    with closing(db()) as c:
        _stock_reader(c, user, 'stock')
        return inventory_reports.history(c, day, wid)


def _inventory_reader(c, user):
    return _stock_reader(c, user, 'stock')


@_rows_api('/api/stock')
def stock_list(token: str = '', kw: str = '', wid: int = 0, for_bill: bool = False):
    return _snapshot_rows(auth(token), ('stock', kw, wid, for_bill), _inventory_reader,
                          lambda c, _: _stock_rows(c, kw, wid, for_bill))


def _stock_rows(c, kw, wid, for_bill):
    if for_bill:
        sql = ('SELECT s.pid,s.wid,s.qty FROM stock s JOIN products p ON s.pid=p.id '
               'JOIN warehouses w ON s.wid=w.id WHERE 1=1')
    else:
        method = cost_method_get(c)
        amount, join = transfer_cost.valuation_sql(method)
        sql = f'''SELECT s.pid, s.wid, p.code, p.name, p.spec, p.unit, w.name AS warehouse,
                 s.qty, {transfer_cost.unit_sql(method, amount)} AS price,
                 CASE WHEN s.qty=0 THEN 0 ELSE {amount} END AS total, p.price_in, p.price_sale
                 FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id {join} WHERE 1=1'''
    args = []
    if kw:
        sql += ' AND (p.name LIKE ? OR p.code LIKE ? OR p.pym LIKE ?)'
        args += [f'%{kw}%'] * 3
    if wid:
        sql += ' AND s.wid=?'
        args.append(wid)
    rows = [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]
    return JSONResponse(rows) if for_bill else rows

# ---------- 销售出库 ----------
_TRADE_REQUEST_ID = r'^[A-Za-z0-9._:-]{1,128}$'
StockDay = Annotated[str, AfterValidator(order_flow.validate_date)]

class TradeRequest(BaseModel):
    # 旧客户端可省略请求号。显式传入空号或无效值不能悄悄退回无保护的开单。
    request_id: str = Field(default_factory=str, pattern=_TRADE_REQUEST_ID)

def _trade_actor(c, user, *, lock=False):
    actor = _load_account(c, user['username'], lock=lock)
    if actor['id'] != user['id']:
        raise HTTPException(403, '制单账号已变更，请重新登录')
    if lock:
        _check_write_session(c, user)
    return actor

def _trade_maker(c, user, day):
    # 与队列月结、生产开单保持相同锁顺序。已结账月份仍可核对旧回执，只有新单才检查能否过账。
    _period_lock(c, day[:7])
    actor = _trade_actor(c, user, lock=True)
    actor['registered_partners'] = user.get('registered_partners', False)
    actor['confirm_sale_price'] = user.get('confirm_sale_price', False)
    return actor

@app.get('/api/trade-receipt/{kind}')
def trade_receipt(kind: Literal['sale', 'purchase', 'sale_return', 'purchase_return'],
                  request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        result = _posting.receipt(c, _receipt_actor(c, user), kind, request_id)
    return dict(result, request_id=request_id)

class SaleItem(BaseModel):
    pid: StockId; qty: Number; price: Number; discont: Number = 100; memo: str = ''; batchno: str = ''
class SaleReq(TradeRequest):
    mdate: StockDay; customer: str; wid: StockId; keyman: str = ''; paytype: str = '现金'
    paid: Number = 0; memo: str = ''; items: list[SaleItem]
    custom_num: str = ''; pay_date: str = ''; invoice_type: str = '未开票'
    deal_type: str = '现结'; contact: str = ''; mobile: str = ''
    pay_account: str = ''; freight: Number = 0; misc_fee: Number = 0; discount: Number = 0

@app.get('/api/sale')
def sale_list(token: str = '', for_bill: bool = False, pending: bool = False):
    return _trade_list(auth(token), 'sale', for_bill=for_bill, pending=pending)

@app.get('/api/sale/{num}')
def sale_detail(num: str, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _review_reader(c, user, 'sale')
        scope, args = partners.customer_filter(user, 'customer')
        head = c.execute(f"SELECT doc.*, {period_read.column()} FROM sale_orders doc "
                         f"WHERE num=? AND num NOT LIKE 'CT%' AND {scope}", (num, *args)).fetchone()
        if not head:
            raise HTTPException(404, '单据不存在')
        head = period_read.record(head)
        items = _bill_items(c, 'sale', num)
        approval = _bill_review(c, user, '销售单', head, items)
        # 扣减流水按商品和实际批号汇总，不把自动扣减错误关联到同品多行中的某一行。
        moves = [dict(r) for r in c.execute("""
            SELECT m.pid,p.code AS pcode,p.name AS pname,p.unit,b.batchno,jxc_sum(m.qty) AS qty
            FROM batch_moves m LEFT JOIN inv_batches b ON b.id=m.batch_id
            LEFT JOIN products p ON p.id=m.pid WHERE m.billnum=?
            GROUP BY m.pid,p.code,p.name,p.unit,b.batchno ORDER BY MIN(m.id)""", (num,))]
    return {'head': head, 'items': items, 'batch_moves': moves, **approval}


@app.post('/api/sale')
def sale_add(req: SaleReq, token: str = ''):
    return _posting.add(req, auth(token), 'XS', _insert_sale)


# ---------- 采购入库 ----------
class PurchaseItem(BaseModel):
    pid: StockId; qty: Number; price: Number; memo: str = ''; batchno: str = ''
class PurchaseReq(TradeRequest):
    mdate: StockDay; supplier: str; wid: StockId; keyman: str = ''; paytype: str = '现金'
    paid: Number = 0; memo: str = ''; items: list[PurchaseItem]
    custom_num: str = ''; pay_date: str = ''; invoice_type: str = '未开票'
    deal_type: str = '现结'; contact: str = ''; mobile: str = ''
    pay_account: str = ''; freight: Number = 0; misc_fee: Number = 0; discount: Number = 0

def _sale_return_scope(user):
    # Match trade_sales, including older records saved without the return prefix.
    return partners.customer_filter(user, "CASE WHEN supplier LIKE '销售退货:%' THEN substr(supplier,6) ELSE supplier END")


@app.get('/api/purchase')
def purchase_list(token: str = '', numfilter: str = '', kw: str = '', for_bill: bool = False, pending: bool = False):
    key = mobile_access.trade_query_key('/api/purchase', {'numfilter': numfilter})
    return _trade_list(auth(token), key, kw=kw, for_bill=for_bill, pending=pending)


def _trade_list(user, key, *, kw='', for_bill=False, pending=False, export=False):
    with closing(db()) as c:
        # 仅电脑管理员的销售单号可以共享。先记下提交版本，在同一快照复核身份后才允许命中。
        reuse = (key == 'sale' and for_bill and user['is_admin'] and not _ctx_web_user.get()
                 and os.getenv('JXC_SNAPSHOT_REUSE', '1') == '1')
        revision = dbcompat.local_revision() if reuse else None
        current = _review_reader(c, user, key)
        if export:
            _check_export(current, '')
        if pending and (key not in ('sale', 'purchase') or not current['rights'][key]['write']):
            return []
        if revision is not None and current['is_admin']:
            body = _snapshots.get(('/api/sale', date.today(), pending),
                                  lambda: JSONResponse(_trade_rows(c, current, key, kw, for_bill, pending)).body,
                                  required_revision=revision)
            return Response(body, media_type='application/json')
        rows = _trade_rows(c, current, key, kw, for_bill, pending)
    return JSONResponse(rows) if for_bill else rows


def _trade_rows(c, user, key, kw, for_bill, pending):
    fields = 'num' if for_bill else 'doc.*, ' + period_read.column()
    args = []
    if key == 'sale':
        scope, values = partners.customer_filter(user, 'customer')
        sql = f"SELECT {fields} FROM sale_orders doc WHERE num NOT LIKE 'CT%' AND {scope}"
        args.extend(values)
    elif key == 'purchase':
        sql = f"SELECT {fields} FROM purchase_orders doc WHERE num NOT LIKE 'XT%' AND num NOT LIKE 'PD%'"
    elif key == 'purchase_return':
        sql = f"SELECT {fields} FROM trade_purchases doc WHERE num LIKE 'CT%'"
    elif key == 'sale_return':
        scope, values = _sale_return_scope(user)
        sql = f"SELECT {fields} FROM purchase_orders doc WHERE num LIKE 'XT%' AND {scope}"
        args.extend(values)
    else:
        raise HTTPException(400, '未知购销单据类型')
    if kw:
        sql += ' AND (num LIKE ? OR supplier LIKE ? OR memo LIKE ?)'
        args += ['%' + kw + '%'] * 3
    if pending:
        sql += ' AND ' + period_read.pending()
    result = c.execute(sql + ' ORDER BY makedate DESC, num DESC', args)
    if for_bill:
        return [dict(r) for r in result]
    rows = [period_read.record(r) for r in result]
    if key == 'purchase_return':
        for row in rows:
            row['total'] = -row['total']
    elif key == 'sale_return':
        for row in rows:
            row['supplier'] = (row['supplier'] or '').removeprefix('销售退货:')
    return rows

@app.get('/api/purchase/{num}')
def purchase_detail(num: str, token: str = ''):
    user = auth(token)
    key = mobile_access.trade_query_key('/api/purchase/' + num, {})
    is_ct = key == 'purchase_return'
    table = 'trade_purchases' if is_ct else 'purchase_orders'
    with closing(db()) as c:
        user = _review_reader(c, user, key)
        scope, args = _sale_return_scope(user) if key == 'sale_return' else ('1=1', ())
        head = c.execute(f'SELECT doc.*, {period_read.column()} FROM {table} doc WHERE num=? AND {scope}',
                         (num, *args)).fetchone()
        if not head:
            raise HTTPException(404, '单据不存在')
        head = period_read.record(head)
        items = _bill_items(c, 'sale' if is_ct else 'purchase', num)
        approval = _bill_review(c, user, '采购单', head, items)
    if is_ct:
        head['total'] = -head['total']
    elif key == 'sale_return':
        head['supplier'] = (head['supplier'] or '').removeprefix('销售退货:')
    return {'head': head, 'items': items, **approval}

@app.post('/api/purchase')
def purchase_add(req: PurchaseReq, token: str = ''):
    return _posting.add(req, auth(token), 'CG', _insert_purchase)


# ---------- 单据删除(反审) ----------
_BILL_EXPECTED = Header('', alias='X-JXC-Expected')


@app.delete('/api/sale/{num}')
def sale_del(num: str, token: str = '', expected: str = _BILL_EXPECTED):
    user = auth(token)
    partners.check_document(user, 'sale', read=True)
    with DB_LOCK, closing(db()) as c:
        head, user, items = _editable_bill(c, user, '销售单', num, 'delete', expected)
        partners.lock_reversal(c, user, 'customers', head['customer'])
        invoicing.check_link(c, num, '客户发票', head['customer'], None)
        if _ctx_web_user.get():
            _check_pending_delete(head)
        _restore_order(c, 'sale', num)
        _restore_sale(c, num, head['wid'], items)
        cur = c.cursor()
        for it in items:
            stock_add(c, it['pid'], head['wid'], it['qty'], None, +1, tracked=True)
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('UPDATE customers SET money=jxc_sub(money,?) WHERE name=?', (bill_amount.money_sum(_payable(head['total'], head['freight'], head['misc_fee'], head['discount']), -head['paid']), head['customer']))
        funds.settle_trade(c, user, num, sale=True, old=head)
        cur.execute('DELETE FROM sale_items WHERE num=?', (num,))
        cur.execute('DELETE FROM sale_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

@app.delete('/api/purchase/{num}')
def purchase_del(num: str, token: str = '', expected: str = _BILL_EXPECTED):
    if num.startswith('CT'):
        return purchase_return_del(num, token)
    if num.startswith('XT'):
        return sale_return_del(num, token)
    user = auth(token)
    partners.check_document(user, 'purchase', read=True)
    with DB_LOCK, closing(db()) as c:
        head, user, items = _editable_bill(c, user, '采购单', num, 'delete', expected)
        partners.lock_reversal(c, user, 'suppliers', head['supplier'])
        invoicing.check_link(c, num, '供应商发票', head['supplier'], None)
        if _ctx_web_user.get():
            _check_pending_delete(head)
        _restore_order(c, 'purchase', num)
        cur = c.cursor()
        _reverse_purchase(c, num, head['wid'], items)
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('UPDATE suppliers SET money=jxc_sub(money,?) WHERE name=?', (bill_amount.money_sum(_payable(head['total'], head['freight'], head['misc_fee'], head['discount']), -head['paid']), head['supplier']))
        funds.settle_trade(c, user, num, sale=False, old=head)
        cur.execute('DELETE FROM purchase_items WHERE num=?', (num,))
        cur.execute('DELETE FROM purchase_orders WHERE num=?', (num,))
        c.commit(); c.close()
    return {'ok': 1}

# ---------- Excel 导出 ----------
_last_inventory_excel = None


def _excel_key(rows, headers, filename):
    # 只有两种库存汇总会到达这里。每次都先重新鉴权和查库。
    # 分块编码，保留列序、行序、数字精度与类型，不保留业务对象。
    digest = hashlib.sha256(json.dumps([headers, filename, len(rows)], ensure_ascii=False).encode())
    for i in range(0, len(rows), 128):
        digest.update(json.dumps(rows[i:i + 128], ensure_ascii=False, separators=(',', ':')).encode())
    return digest.digest()


def _excel_bytes(rows, headers):
    body = fast_sheet.xlsx(native_core.library(), rows, headers)
    if body is not None:
        return body
    import openpyxl
    wb = openpyxl.Workbook(write_only=True); ws = wb.create_sheet(title='数据')
    cols = list(rows[0].keys())
    ws.append([excel_cell(ws, v) for v in (headers if headers is not None else cols)])
    for r in rows:
        ws.append([excel_cell(ws, r[c]) for c in cols])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def excel_response(rows, filename, headers=None, *, inventory=False):
    if not rows:
        raise HTTPException(400, '无数据')
    global _last_inventory_excel
    key = None
    if inventory and 100 <= len(rows) <= 20000 and os.getenv('JXC_XLSX_REUSE', '1') == '1':
        key = _excel_key(rows, headers, filename)
    previous = _last_inventory_excel
    if key is not None and previous and previous[0] == key and time.monotonic() < previous[1]:
        body = previous[2]
    else:
        body = _excel_bytes(rows, headers)
        if key is not None and len(body) <= 1024 * 1024:
            # 仅复用一个成品，保留 30 秒的命中窗口。请求头和下载响应始终单独构建。
            _last_inventory_excel = (key, time.monotonic() + 30, body)
    return Response(body, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename)})

@app.get('/api/export/{table}')
def export(table: str, token: str = '', kw: str = '', wid: int = 0, d1: str = '', d2: str = '',
           customer: str = '', partner: str = '', account: str = '', btype: str = '',
           category: str = '', audit: str = '', wfrom: int = 0, wto: int = 0,
           pcode: str = '', billnum: str = '', pname: str = '', direction: int = 0):
    user = auth(token)
    _check_export(user, '')
    if table in ('products', 'customers', 'suppliers', 'sale', 'purchase', 'stock'):
        if not user['rights'].get(table, {}).get('read'):
            raise HTTPException(403, '没有该资料或单据的查询权限')
    if table == 'products':
        rows = products_list(kw=kw, token=token)
        fn = '商品资料.xlsx'
    elif table == 'stock':
        rows = stock_list(token, kw, wid)
        fn = '库存查询.xlsx'
    elif table in ('customers', 'suppliers'):
        rows = _partner_rows(user, table)
        fn = '客户资料.xlsx' if table == 'customers' else '供应商资料.xlsx'
    elif table in ('sale', 'purchase'):
        rows = _trade_list(user, table, export=True)
        for row in rows:
            row.pop('period_closed', None)
        fn = '销售出库.xlsx' if table == 'sale' else '采购入库.xlsx'
    elif table == 'moves':
        with closing(db()) as c:
            current = _stock_reader(c, user, 'moves')
            condition, args = _movement_filter(current, d1, d2, kw, pcode, billnum, pname, wid, direction, btype)
            rows = [dict(r) for r in c.execute(
                'SELECT sm.mdate,sm.billnum,sm.btype,p.code,p.name,w.name AS warehouse,sm.qty,sm.price,sm.direction,sm.operator '
                'FROM stock_moves sm JOIN products p ON sm.pid=p.id JOIN warehouses w ON sm.wid=w.id '
                'WHERE ' + condition + _MOVEMENT_ORDER, args)]
        fn = '库存流水.xlsx'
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
        if not user['is_admin'] and (user['perms'].get('products') is False or
                                     user['perms'].get('menu:categories') is False):
            raise HTTPException(403, '没有商品分类的查询权限')
        rows = cat_list(token); fn = '商品分类.xlsx'
    elif table == 'miscq':
        report = {'调拨': 'diaobo', '盘点': 'pandian', '报溢': 'baoyi', '报损': 'baosun'}.get(btype)
        if not report or (d1 and d2 and d1 > d2):
            raise HTTPException(400, '请核对库存查询类型和日期')
        _require_report2(user, report)
        with closing(db()) as c:
            current = _stock_reader(c, user)
            _check_export(current, 'report2:' + report)
            data = _miscq_rows(c, current, btype, d1, d2, wfrom, wto, wid, audit, kw)
        cols = {'num': '单据编号', 'mdate': '日期'}
        if report == 'diaobo':
            cols.update(custom_num='自定义单号', btype='类型', wname_from='调出仓库', wname_to='调入仓库', keyman='经手人')
        else:
            cols.update(warehouse='仓库', total='金额')
        cols.update(reason='事由', operator='制单人', auditor='审核人', audit='状态')
        rows = [{title: row[k] for k, title in cols.items()} for row in data]
        fn = '库存' + btype + '查询.xlsx'
    elif table == 'bank_bills':
        rows = bank_bills('', token); fn = '银行流水账.xlsx'
    elif table == 'bank_accounts':
        funds.require_menu(user, 'bank_accounts')
        rows = bank_accounts(token); fn = '银行账户.xlsx'
    elif table == 'bankflow':
        rows = bankflow_list(token, account, d1, d2)
        cols = {'mdate': '日期', 'account': '账户', 'btype': '类型', 'num': '单号', 'partner': '对方/摘要',
                'way': '借贷方式', 'inflow': '收入(借方)', 'outflow': '支出(贷方)', 'balance': '余额',
                'operator': '操作员', 'memo': '备注'}
        rows = [{title: r[k] for k, title in cols.items()} for r in rows]
        fn = '银行流水账.xlsx'
    elif table in ('income', 'expense', 'fundbill'):
        if table == 'fundbill':
            rows = fundbill_list(btype, token, partner, d1, d2, audit)
            label, party = btype, {'partner': '客户' if btype == '预收款' else '供应商'}
        else:
            label = '收入' if table == 'income' else '支出'
            party = {'category': label + '名称'}
            rows = ie_list_q(label, token, d1, d2, category, audit)
        cols = {'num': '单据编号', **party, 'mdate': '日期', 'amount': '金额', 'account': '账户',
                'operator': '制单人', 'keyman': '经手人', 'auditor': '审核人', 'memo': '备注', 'audit': '状态'}
        rows = [{title: r[k] for k, title in cols.items()} for r in rows]
        fn = label + '查询.xlsx'
    elif table in _REPORT_TYPES:
        d = report2(table, token, d1, d2)
        # 中文列名只写入首行，避免为每条记录复制一份完整字典。
        return excel_response(d['rows'], d['title'] + '.xlsx', headers=d['cols'],
                              inventory=table in ('shoufacun', 'inout_summary'))
    else:
        raise HTTPException(400, '未知导出类型')
    return excel_response(rows, fn)


# ==================== 第二阶段: 操作员/盘点/调拨/退货/收付款/迁移 ====================

class UserReq(BaseModel, extra='forbid'):
    username: str; password: str = ''; realname: str = ''
    is_admin: int = 0; stop: int = 0


def _new_hash(password):
    if not credentials.valid_new(password):
        raise HTTPException(400, f'密码要求 {credentials.LENGTH_HINT}，首尾空白不计入最小长度')
    return credentials.hash_password(password)


def _account_admin(token):
    user = auth(token)
    if not user.get('is_admin'):
        raise HTTPException(403, '仅管理员可管理操作员')
    return user


def _admin_reader(c, user):
    current = _read_actor(c, user)
    if not current['is_admin']:
        raise HTTPException(403, '管理员权限已变更，请重新登录')
    return current


def _lock_admin_change(c, user):
    # 先串行化授权，再锁发起人和目标账号，避免两位管理员互相变更时反向等锁。
    if c._is_pg:
        c.execute('SELECT pg_advisory_xact_lock(72872,3)')
    if not _settings_actor(c, user)['is_admin']:
        raise HTTPException(403, '管理员权限已变更，请重新登录')


_ACCOUNT_COLUMNS = 'id,username,realname,is_admin,stop,perms'


def _account_stamp(actor, row):
    # 使用权限原文，避免历史开关在显示时转为布尔值后掩盖并发变更。
    fields = ['account', actor['job_epoch'], actor['id'], dict(row)]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


@app.get('/api/users')
def users_list(token: str = ''):
    actor = _account_admin(token)
    with closing(db()) as c:
        actor = _admin_reader(c, actor)
        users = [dict(r) for r in c.execute(f'SELECT {_ACCOUNT_COLUMNS} FROM users ORDER BY id')]
        for user in users:
            user['expected'] = _account_stamp(actor, user)
            try:
                perms = _permission_flags(json.loads(user['perms'] or '{}'))
                access.validate(c, perms.get('production', {}))
            except (ValueError, HTTPException):
                # 不让损坏的权限在网页中被当作默认全选。
                user['perms_invalid'] = True
                continue
            user['perms'] = json.dumps(perms, ensure_ascii=False)
    return users


def _protect_linked_username(c, name, other=None):
    names = (name, other or name)
    if other and c.execute('SELECT 1 FROM user_prefs WHERE username=? LIMIT 1', (other,)).fetchone():
        raise HTTPException(409, '目标用户名存在历史偏好设置，请先核对原账号')
    if c.execute("SELECT 1 FROM approval_flows WHERE TRIM(approver) IN (?,?) "
                 "UNION ALL SELECT 1 FROM bill_approvals WHERE TRIM(approver) IN (?,?) "
                 "AND COALESCE(status,'')<>'已审批' LIMIT 1", names + names).fetchone():
        raise HTTPException(409, '用户名关联审批流程或在途审批，请先调整流程并处理在途单据，离岗可先停用')
    # 本人制单、修改及删除权按原用户名判断。历史单据没有账号 ID，不能重分配该名称。
    if c.execute('SELECT 1 FROM productions WHERE operator IN (?,?) LIMIT 1', names).fetchone():
        raise HTTPException(409, '用户名关联生产单据，不能删除、改名或复用；离岗请停用原账号，新人请使用其他用户名')
    if c.execute('SELECT 1 FROM mrp_runs WHERE operator IN (?,?) LIMIT 1', names).fetchone():
        raise HTTPException(409, '用户名关联物料需求运算记录，不能删除、改名或复用；离岗请停用原账号')
    if c.execute('SELECT 1 FROM material_plans WHERE operator IN (?,?) LIMIT 1', names).fetchone():
        raise HTTPException(409, '用户名关联材料领用计划，不能删除、改名或复用；离岗请停用原账号')
    if c.execute("SELECT 1 FROM sale_orders WHERE operator IN (?,?) AND num NOT LIKE 'CT%' "
                 "UNION ALL SELECT 1 FROM purchase_orders WHERE operator IN (?,?) AND num NOT LIKE 'XT%' "
                 "AND num NOT LIKE 'PD%' LIMIT 1", names + names).fetchone():
        raise HTTPException(409, '用户名关联购销制单及撤回权限，不能删除、改名或复用；离岗请停用原账号')


@app.post('/api/users')
def users_add(req: UserReq, token: str = ''):
    user = _account_admin(token)
    if not req.username.strip():
        raise HTTPException(400, '用户名必填')
    password = _new_hash(req.password)
    with DB_LOCK, closing(db()) as c:
        _lock_admin_change(c, user)
        if c.execute('SELECT 1 FROM customer_auth WHERE username=? LIMIT 1', (req.username.strip(),)).fetchone():
            raise HTTPException(409, '该用户名仍有关联的客户授权，请核对原账号')
        _protect_linked_username(c, req.username.strip())
        result = c.execute('INSERT INTO users(username,password,realname,is_admin,stop) VALUES(?,?,?,?,?) ON CONFLICT(username) DO NOTHING',
                           (req.username.strip(), password, req.realname, int(bool(req.is_admin)), int(bool(req.stop))))
        if result.rowcount == 0:
            raise HTTPException(400, '用户名已存在')
        if c.execute('SELECT 1 FROM user_prefs WHERE username=? LIMIT 1', (req.username.strip(),)).fetchone():
            raise HTTPException(409, '用户名存在历史偏好设置，请先核对原账号')
        c.commit()
    return {'ok': 1}


def _protect_last_admin(c, old):
    if old['is_admin'] and not old['stop']:
        if not c.execute('SELECT 1 FROM users WHERE is_admin=1 AND stop=0 AND id<>?', (old['id'],)).fetchone():
            raise HTTPException(400, '至少保留一个在用管理员')


def _account_for_update(c, user, uid, request):
    _lock_admin_change(c, user)
    row = _locked_row(c, f'SELECT {_ACCOUNT_COLUMNS} FROM users WHERE id=?', (uid,))
    if not row:
        raise HTTPException(404, '操作员不存在')
    if request is not None:
        expected = request.headers.getlist('X-JXC-Expected')
        packaged = request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
        if (expected or packaged) and expected != [_account_stamp(user, row)]:
            raise HTTPException(409, '操作员资料、授权或账套已变化，请刷新列表后重新核对',
                                headers={'X-JXC-Conflict': 'account-version'})
    return row


@app.put('/api/users/{uid}')
def users_upd(uid: int, req: UserReq, token: str = '', request: Request = None):
    user = _account_admin(token)
    name = req.username.strip()
    if not name:
        raise HTTPException(400, '用户名必填')
    password = _new_hash(req.password) if req.password else None
    with DB_LOCK, closing(db()) as c:
        old = _account_for_update(c, user, uid, request)
        if not req.is_admin or req.stop:
            _protect_last_admin(c, old)
        if name != old['username'] and c.execute('SELECT 1 FROM users WHERE username=?', (name,)).fetchone():
            raise HTTPException(400, '用户名已存在')
        if name != old['username'] and c.execute('SELECT 1 FROM customer_auth WHERE username IN (?,?) LIMIT 1',
                                                 (name, old['username'])).fetchone():
            raise HTTPException(409, '账号关联客户授权，不能更改用户名')
        if name != old['username']:
            _protect_linked_username(c, old['username'], name)
            c.execute('UPDATE user_prefs SET username=? WHERE username=?', (name, old['username']))
        c.execute('UPDATE users SET username=?,password=COALESCE(?,password),realname=?,is_admin=?,stop=? WHERE id=?',
                  (name, password, req.realname, int(bool(req.is_admin)), int(bool(req.stop)), uid))
        if password or name != old['username'] or req.stop or bool(req.is_admin) != bool(old['is_admin']):
            c.execute('DELETE FROM auth_tokens WHERE username IN (?,?)', (old['username'], name))
        c.commit()
    return {'ok': 1}


@app.delete('/api/users/{uid}')
def users_del(uid: int, token: str = '', request: Request = None):
    user = _account_admin(token)
    with DB_LOCK, closing(db()) as c:
        old = _account_for_update(c, user, uid, request)
        _protect_last_admin(c, old)
        if c.execute('SELECT 1 FROM customer_auth WHERE username=? LIMIT 1', (old['username'],)).fetchone():
            raise HTTPException(409, '账号关联客户授权，请改为停用')
        _protect_linked_username(c, old['username'])
        c.execute('DELETE FROM auth_tokens WHERE username=?', (old['username'],))
        c.execute('DELETE FROM user_prefs WHERE username=?', (old['username'],))
        c.execute('DELETE FROM users WHERE id=?', (uid,))
        c.commit()
    return {'ok': 1}


# ---------- 盘点单 ----------
class CheckItem(BaseModel):
    pid: StockId
    qty: Number
    count_version: str = ''


class CheckReq(TradeRequest):
    mdate: str; wid: StockId; memo: str = ''; items: list[CheckItem]


def _count_version(user, wid, pid, qty, last_move):
    # 同量出入库后余量可能没变。流水标识随业务变化，不能仅比较数量。
    fields = ['count', user['job_epoch'], user['id'], wid, pid, float(qty or 0), last_move,
              bool(user['rights'].get('stock', {}).get('read'))]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _count_choices(user, wid, kw=None):
    _require_stock_document(user, 'check', 'create')
    if not 0 < wid <= 2**63-1:
        raise HTTPException(400, '请选择有效的盘点仓库')
    with closing(db()) as c:
        user = _stock_reader(c, user, 'check', 'create')
        visible = user['rights'].get('stock', {}).get('read')
        rows = _count_rows(c, wid, kw, visible)
    for row in rows:
        row['count_version'] = _count_version(user, wid, row['id'], row['available'], row.pop('last_move'))
        if not visible:
            row['available'] = None
    return rows


def _count_rows(c, wid, kw, visible):
    mobile = kw is not None
    sql = '''SELECT p.id,p.code,p.name,p.spec,p.unit,p.barcode,0 AS price,
                    w.name AS warehouse,COALESCE(s.qty,0) AS available,
                    (SELECT max(m.id) FROM stock_moves m WHERE m.pid=p.id AND m.wid=w.id) AS last_move
             FROM products p CROSS JOIN warehouses w LEFT JOIN stock s ON s.pid=p.id AND s.wid=w.id
             WHERE w.id=? AND COALESCE(w.stop,0)=0'''
    args = [wid]
    if mobile or not visible:
        sql += ' AND COALESCE(p.stop,0)=0'
    else:
        sql += ' AND s.pid IS NOT NULL'
    if kw:
        sql += ' AND (' + ' OR '.join('LOWER(p.' + col + ') LIKE LOWER(?)'
                                       for col in ('name', 'code', 'pym', 'spec', 'barcode')) + ')'
        args += ['%' + kw + '%'] * 5
    if mobile:
        sql += ' ORDER BY CASE WHEN p.barcode=? OR p.code=? THEN 0 ELSE 1 END,p.id LIMIT 80'
        args += [kw, kw]
    else:
        sql += ' ORDER BY p.code,p.id'
    return [dict(row) for row in c.execute(sql, args)]


@app.get('/api/check/options')
def check_options(wid: int, token: str = ''):
    return _count_choices(auth(token), wid)


def _verify_count(c, user, req, book):
    # Inventory 已按商品顺序锁定库存。核对整张单后才允许写入任一差异。
    for it in req.items:
        last = c.execute('SELECT max(id) FROM stock_moves WHERE pid=? AND wid=?', (it.pid, req.wid)).fetchone()[0]
        current = _count_version(user, req.wid, it.pid, book.before[it.pid]['qty'], last)
        if current != it.count_version:
            raise HTTPException(409, '盘点期间库存或权限已变更，整单未保存，请重新载入商品并核对实盘数量',
                                headers={'X-JXC-Conflict': 'count-version'})


def _inventory(c, num, wid, day, user, pids):
    from inventory_sync import Inventory
    return Inventory(c, num, wid, day, user['username'], pids, cost_method_get(c),
                     stock_add, cost_in, cost_out, batch_in, batch_out)


def _count_creation(c, num, operator, request_id, revision=None):
    head = c.execute(
        'SELECT m.num,m.mdate,m.wid,m.reason,m.keyman,m.total,m.operator,m.stock_applied,m.audit,'
        'p.total AS purchase_total,p.paid,p.paytype,r.state FROM misc_stock m '
        'JOIN purchase_orders p ON p.num=m.num AND p.wid=m.wid AND p.mdate=m.mdate '
        'AND p.memo=m.reason AND p.operator=m.operator AND p.keyman=m.keyman '
        'JOIN inventory_reversals r ON r.billnum=m.num '
        "WHERE m.num=? AND m.operator=? AND m.btype='盘点' AND p.supplier='库存盘点'", (num, operator)).fetchone()
    if not head or head['stock_applied'] != 1 or head['audit'] not in ('待审核', '已审核'):
        raise HTTPException(409, '原盘点单已删除或变更，请先核对原单及库存流水')
    # 只绑定本单的原始记录，不绑定审核状态和后续会变化的库存、批次余额。
    fields = dict(head)
    audit = fields.pop('audit')
    evidence = [fields]
    for sql in (
        'SELECT id,pid,qty,price,total,memo FROM misc_stock_items WHERE num=? ORDER BY id',
        'SELECT id,pid,qty,price,total,memo,batchno,cost_amount FROM purchase_items WHERE num=? ORDER BY id',
        'SELECT id,btype,pid,wid,qty,price,direction,operator,mdate FROM stock_moves WHERE billnum=? ORDER BY id',
    ):
        evidence.append([dict(r) for r in c.execute(sql, (num,))])
    actual = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    if revision is not None and actual != revision:
        raise HTTPException(409, '盘点明细或库存流水已变更，请先核对原单')
    # 盲盘也只返回本人填写的实盘数，不回显账面数、差异、成本或盘点确认值。
    items = [dict(pid=pid, qty=qty) for pid, qty in json.loads(head['state'])['counted']]
    return dict(kind='check', request_id=request_id, num=num, audit=audit, mdate=head['mdate'],
                wid=head['wid'], memo=head['reason'], items=items), actual


def _count_receipt(c, user, request_id, digest=None):
    num, operator, revision = _saved_stock_request(c, user, 'check', request_id, digest, '盘点')
    result, _ = _count_creation(c, num, operator, request_id, revision)
    return dict(result, replayed=True)


@app.get('/api/check/receipt')
def check_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _count_receipt(c, user, request_id)


@app.post('/api/check')
def check_add(req: CheckReq, token: str = ''):
    user = auth(token)
    _require_stock_document(user, 'check', 'create')
    order_flow.validate_date(req.mdate)
    if not req.items:
        raise HTTPException(400, '明细为空')
    if len({i.pid for i in req.items}) != len(req.items) or any(
            not math.isfinite(i.qty) or i.qty < 0 for i in req.items):
        raise HTTPException(400, '盘点物料不能重复，实盘数量不能为负数')
    with DB_LOCK, closing(db()) as c:
        if req.request_id:
            payload = req.model_dump(exclude={'request_id'})
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            if not _claim_stock_request(c, user, 'check', req.request_id, digest):
                return _count_receipt(c, user, req.request_id, digest)
        _open_periods(c, req.mdate)
        user = _stock_actor(c, user, 'check', 'create')
        if any(not it.count_version for it in req.items):
            raise HTTPException(409, '缺少盘点确认信息，整单未保存，请升级客户端并重新载入商品',
                                headers={'X-JXC-Conflict': 'count-version'})
        num = _reserve_number(c, 'PD')
        book = _inventory(c, num, req.wid, req.mdate, user, (i.pid for i in req.items))
        _verify_count(c, user, req, book)
        c.execute("INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (num, req.mdate, '库存盘点', req.wid, user['realname'], 0, 0, '-', req.memo, user['username']))
        for it in req.items:
            old = book.before[it.pid]['qty']
            diff = qadd(bill_amount.check(it.qty), -old)
            if not diff:
                continue
            unit, amount, batch = book.move(it.pid, diff, '库存盘点')
            c.execute("INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo,batchno,cost_amount) "
                      "SELECT ?,id,code,name,?,0,?,?,?,? FROM products WHERE id=?",
                      (num, abs(diff), abs(diff), '账面%s -> 实盘%s' % (old, it.qty), batch, amount, it.pid))
        c.execute("INSERT INTO misc_stock(num,mdate,btype,wid,reason,keyman,total,operator,audit) VALUES(?,?,?,?,?,?,?,?,?)",
                  (num, req.mdate, '盘点', req.wid, req.memo or '', user['realname'], 0, user['username'], '待审核'))
        c.execute("INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) "
                  "SELECT num,pid,pcode,pname,qty,price,total,memo FROM purchase_items WHERE num=?", (num,))
        book.save(counted=[[it.pid, it.qty] for it in req.items] if req.request_id else None)
        result = {'num': num}
        if req.request_id:
            result, revision = _count_creation(c, num, user['username'], req.request_id)
            _store_stock_request(c, user, 'check', req.request_id, num, digest + ':' + revision)
        c.commit()
    return result

def _claim_stock_request(c, user, kind, request_id, digest):
    inserted = c.execute('INSERT INTO trade_requests(user_id,kind,request_id,payload_hash) VALUES(?,?,?,?) '
                         'ON CONFLICT(user_id,kind,request_id) DO NOTHING', (user['id'], kind, request_id, digest))
    if inserted.rowcount:
        return True
    # 等待首笔提交之后，释放写事务，改用同一只读快照核对权限、原单和回执。
    c.rollback()
    return False


def _store_stock_request(c, user, kind, request_id, num, proof):
    c.execute('UPDATE trade_requests SET payload_hash=?,billnum=? WHERE user_id=? AND kind=? AND request_id=?',
              (proof, num, user['id'], kind, request_id))


def _receipt_actor(c, user):
    _begin_snapshot(c)
    current = _trade_actor(c, user)
    _check_session(c, user, lock=False)
    return current


def _read_actor(c, user):
    current = _receipt_actor(c, user)
    if user.get('csv_export') or user.get('file_export'):
        _check_export(current, '')
    current['job_epoch'] = user['job_epoch']
    return current


def _saved_stock_request(c, user, kind, request_id, digest, label):
    current = _stock_reader(c, user, kind, 'change')
    num, revision = _saved_request(c, current, kind, request_id, digest, label, '原单及库存流水')
    return num, current['username'], revision


def _saved_request(c, current, kind, request_id, digest, label, hint):
    saved = c.execute('SELECT billnum,payload_hash FROM trade_requests WHERE user_id=? AND kind=? AND request_id=?',
                      (current['id'], kind, request_id)).fetchone()
    if not saved:
        raise HTTPException(404, f'未找到{label}回执，请核对{hint}')
    original, _, revision = saved['payload_hash'].partition(':')
    if digest is not None and digest != original:
        raise HTTPException(409, f'{label}请求编号已使用，提交内容不同，请先核对原单')
    return saved['billnum'], revision


# ---------- 调拨单 ----------
class TransferItem(BaseModel):
    pid: StockId; qty: Number
    memo: str = ''
class TransferReq(TradeRequest):
    mdate: StockDay; wid_from: StockId; wid_to: StockId; memo: str = ''; items: list[TransferItem]
    keyman: str = ''


def _transfer_receipt(c, user, request_id, digest=None):
    num, operator, revision = _saved_stock_request(c, user, 'transfer', request_id, digest, '调拨')
    result, actual = transfer_cost.receipt(c, num, operator, request_id)
    if revision != actual:
        raise HTTPException(409, '调拨单或库存流水已变更，请先核对原单')
    return dict(result, replayed=True)


@app.get('/api/transfer/receipt')
def transfer_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _transfer_receipt(c, user, request_id)


@app.post('/api/transfer')
def transfer_add(req: TransferReq, token: str = ''):
    user = auth(token)
    _require_stock_document(user, 'transfer', 'create')
    if req.wid_from == req.wid_to: raise HTTPException(400, '调出/调入仓库相同')
    if not req.items: raise HTTPException(400, '明细为空')
    with DB_LOCK, closing(db()) as c:
        if req.request_id:
            payload = req.model_dump(exclude={'request_id'})
            # 旧版未记录经手人。无姓名的请求仍可重放，但不能用重试为历史单据补名。
            if not req.keyman:
                payload.pop('keyman')
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            if not _claim_stock_request(c, user, 'transfer', req.request_id, digest):
                return _transfer_receipt(c, user, req.request_id, digest)
        _open_periods(c, req.mdate)
        user = _stock_actor(c, user, 'transfer', 'create')
        num = _reserve_number(c, 'DB')
        transfer_cost.post(c, num, req, cost_method_get(c), user['username'])
        result = {'num': num}
        if req.request_id:
            result, revision = transfer_cost.receipt(c, num, user['username'], req.request_id)
            _store_stock_request(c, user, 'transfer', req.request_id, num, digest + ':' + revision)
        c.commit()
    return result

# ---------- 退货 ----------
class ReturnItem(BaseModel):
    pid: StockId; qty: Number; price: Number; memo: str = ''
class ReturnReq(TradeRequest):
    mdate: StockDay; partner: str; wid: StockId; keyman: str = ''; memo: str = ''; items: list[ReturnItem]

@app.post('/api/sale_return')
def sale_return(req: ReturnReq, token: str = ''):
    return _posting.add(req, auth(token), 'XT', _insert_return)

@app.post('/api/purchase_return')
def purchase_return(req: ReturnReq, token: str = ''):
    return _posting.add(req, auth(token), 'CT', _insert_return)


def _insert_return(c, req, user, num):
    _validate_return(req)
    amounts = [bill_amount.line(i.qty, i.price) for i in req.items]
    total = bill_amount.money_sum(*amounts)
    inbound = num.startswith('XT')
    party = 'customers' if inbound else 'suppliers'
    keyman = req.keyman.strip() or user['realname']
    partners.entry(c, user, party, req.partner, balance=True)
    book = _inventory(c, num, req.wid, req.mdate, user, (i.pid for i in req.items))
    if inbound:
        c.execute("INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (num, req.mdate, '销售退货:' + req.partner, req.wid, keyman, total, 0, '-', req.memo, user['username']))
        for it, amount in zip(req.items, amounts, strict=True):
            unit, cost, batch = book.move(it.pid, it.qty, '销售退货', it.price)
            c.execute("INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo,batchno,cost_amount) "
                      "SELECT ?,id,code,name,?,?,?,?,?,? FROM products WHERE id=?",
                      (num, it.qty, it.price, amount, it.memo, batch, cost, it.pid))
    else:
        _check_outgoing(c, req.wid, req.items)
        c.execute("INSERT INTO sale_orders(num,mdate,customer,wid,keyman,total,paid,paytype,memo,operator) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (num, req.mdate, '采购退货:' + req.partner, req.wid, keyman, total, 0, '-', req.memo, user['username']))
        for it, amount in zip(req.items, amounts, strict=True):
            unit, cost, batch = book.move(it.pid, -it.qty, '采购退货', it.price)
            c.execute("INSERT INTO sale_items(num,pid,pcode,pname,qty,price,total,memo,discont,cost,cost_amount) "
                      "SELECT ?,id,code,name,?,?,?,?,100,?,? FROM products WHERE id=?",
                      (num, it.qty, it.price, amount, it.memo, unit, cost, it.pid))
    c.execute(f'UPDATE {party} SET money=jxc_sub(money,?) WHERE name=?', (total, req.partner))
    book.save()
    return total

def _validate_return(req):
    if not req.items or any(not math.isfinite(it.qty) or it.qty <= 0 or not math.isfinite(it.price) or it.price < 0 for it in req.items):
        raise HTTPException(400, '请检查退货数量和价格')


def _check_outgoing(c, wid, items):
    if not items:
        raise HTTPException(400, '明细为空')
    amounts = defaultdict(list)
    for it in items:
        pid, qty = (int(it['pid']), bill_amount.check(it.get('qty') or 0)) if isinstance(it, dict) else (it.pid, it.qty)
        if not math.isfinite(qty) or qty <= 0:
            raise HTTPException(400, '出库数量必须大于零')
        amounts[pid].append(qty)
    for pid, quantities in sorted(amounts.items()):
        row = _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (pid, wid))
        if not row or not math.isfinite(row['qty']) or row['qty'] < qsum(quantities):
            raise HTTPException(400, '库存不足 (商品ID %s)' % pid)


@app.delete('/api/purchase_return/{num}')
def purchase_return_del(num: str, token: str = ''):
    from inventory_sync import reverse
    user = auth(token)
    partners.check_document(user, 'purchase_return', read=True)
    if not num.startswith('CT'):
        raise HTTPException(400, '不是采购退货单')
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM sale_orders WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '退货单不存在')
        _open_periods(c, head['mdate'])
        actor = _trade_maker(c, user, head['mdate'])
        partners.check_document(actor, 'purchase_return', read=True)
        partners.lock_reversal(c, actor, 'suppliers', head['customer'].removeprefix('采购退货:'))
        invalidate_return(c, 'purchase_return', num)
        reverse(c, head, cost_method_get(c))
        c.execute('UPDATE suppliers SET money=jxc_add(money,?) WHERE name=?',
                  (head['total'], head['customer'].removeprefix('采购退货:')))
        c.execute('DELETE FROM sale_items WHERE num=?', (num,))
        c.execute('DELETE FROM sale_orders WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}


# ---------- 收付款 ----------
class PayReq(TradeRequest):
    mdate: str; partner: str; amount: Number; way: str = '现金'; memo: str = ''

@app.post('/api/payment')
def payment_add(req: PayReq, token: str = ''):
    return _partner_payment(req, auth(token), '收款单')

@app.post('/api/receipt')
def receipt_add(req: PayReq, token: str = ''):
    return _partner_payment(req, auth(token), '付款单')


def _partner_payment(req, user, btype):
    return dict(_post_funds(req, user, btype, BANK_PREFIX, partner_only=True), ok=1)

# ---------- 易特 jxc 迁移 ----------
class MigReq(BaseModel):
    server: str = '127.0.0.1,8888'; database: str = 'jxc'
    user: str = 'sa'; password: str = ''
    what: list[str] = ['products', 'customers', 'suppliers']

@app.post('/api/migrate')
def migrate(req: MigReq, token: str = ''):
    if not auth(token)['is_admin']:
        raise HTTPException(403, '仅管理员可迁移资料')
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
                vals = [code, row[1], row[2], row[3], row[4], bill_amount.check(row[5] or 0), bill_amount.check(row[6] or 0), bill_amount.check(row[7] or 0), row[8], 0, '']
                n += upsert('products', 'code', ['code','name','pym','sort','spec','price_in','price_sale','price_min','supplier','stop','memo'], vals)
            stats['商品'] = n
        if 'customers' in req.what:
            cur.execute("SELECT ISNULL(c_name,''),ISNULL(c_allname,''),ISNULL(c_person,''),ISNULL(c_phone,''),ISNULL(c_mobile,''),ISNULL(c_add,''),ISNULL(c_money,0) FROM Customer WHERE ISNULL(c_stop,'')<>'1'")
            stats['客户'] = partners.import_rows(dst, 'customers', (
                (*row[:6], bill_amount.check(row[6] or 0)) for row in cur.fetchall() if row[0]))
        if 'suppliers' in req.what:
            cur.execute("SELECT ISNULL(s_name,''),ISNULL(s_allname,''),ISNULL(s_person,''),ISNULL(s_phone,''),ISNULL(s_mobile,''),ISNULL(s_add,''),ISNULL(s_money,0) FROM Supplier WHERE ISNULL(s_stop,'')<>'1'")
            stats['供应商'] = partners.import_rows(dst, 'suppliers', (
                (*row[:6], bill_amount.check(row[6] or 0)) for row in cur.fetchall() if row[0]))
        dst.commit()
    finally:
        src.close(); dst.close()
    return {'stats': stats, 'msg': '迁移完成，已跳过重复或已有历史记录的往来单位'}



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
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO NOTHING',
                  (_backup_tasks.JOB_EPOCH_KEY, secrets.token_hex(16)))
        if 'perms' not in {r[1] for r in c.execute('PRAGMA table_info(users)')}:
            c.execute("ALTER TABLE users ADD COLUMN perms TEXT DEFAULT '{}'")
        c.commit(); c.close()


class CompanyReq(BaseModel):
    name: str = ''; address: str = ''; phone: str = ''
    bank: str = ''; banknum: str = ''; taxnum: str = ''; footer: str = ''
    province: str = ''; city: str = ''; town: str = ''; person: str = ''

_COMPANY_KEYS = ('company_name', 'company_addr', 'company_phone', 'company_bank', 'company_banknum',
                 'company_taxnum', 'company_footer', 'company_province', 'company_city', 'company_town', 'company_person')


def _read_settings(c, keys):
    if not keys:
        return {}
    marks = ','.join('?' for _ in keys)
    return {r['key']: r['value'] for r in c.execute(f'SELECT key,value FROM settings WHERE key IN ({marks})', tuple(keys))}


@app.get('/api/company')
def company_get(token: str = ''):
    auth(token)
    with closing(db()) as c:
        return _read_settings(c, _COMPANY_KEYS)

@app.post('/api/company')
def company_set(req: CompanyReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        current = _settings_actor(c, user)
        if not current['is_admin'] and (current['perms'].get('products') is False or current['perms'].get('menu:company') is False):
            raise HTTPException(403, '没有公司信息设置权限')
        for k, v in [('company_name', req.name), ('company_addr', req.address),
                     ('company_phone', req.phone), ('company_bank', req.bank),
                     ('company_banknum', req.banknum), ('company_taxnum', req.taxnum),
                     ('company_footer', req.footer), ('company_province', req.province),
                     ('company_city', req.city), ('company_town', req.town),
                     ('company_person', req.person)]:
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, v, v))
        c.commit()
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

class PermsReq(BaseModel, extra='forbid'):
    perms: dict

@app.put('/api/users/{uid}/perms')
def users_perms(uid: int, req: PermsReq, token: str = '', request: Request = None):
    user = _account_admin(token)
    _permission_flags(req.perms, saving=True)
    with DB_LOCK, closing(db()) as c:
        row = _account_for_update(c, user, uid, request)
        if row['is_admin']:
            raise HTTPException(400, '请选择普通操作员')
        if 'production' not in req.perms:
            try:
                old = _permission_flags(json.loads(row['perms'] or '{}'))
            except ValueError:
                raise HTTPException(409, '原权限配置损坏，请核对并一并提交生产权限') from None
            if 'production' in old:
                req.perms['production'] = old['production']
        access.validate(c, req.perms.get('production', {}))
        c.execute('UPDATE users SET perms=? WHERE id=?', (json.dumps(req.perms, ensure_ascii=False), uid))
        c.commit()
    return {'ok': 1}

_SHARED_REPORTS = {'r_sales', 'r_rank', 'r_profit', 'r_inventory', 'report2:shoufacun', 'report2:inout_summary'}


def _require_report_menu(user, menu):
    if not user['is_admin'] and (user['perms'].get('reports') is False or user['perms'].get('menu:' + menu) is False):
        raise HTTPException(403, '没有该报表的查看权限')


def _report_reader(c, user, kind):
    current = _receipt_actor(c, user)
    if 'job_scope' in user:
        # 即使生成文件前后权限相同，取数这一刻的客户或部门也必须和提交任务时一致。
        if kind == 'customers_credit' or kind.removeprefix('report2:') in _CUSTOMER_REPORTS:
            current['job_contacts'] = _read_contacts(c, current)
        if _export_scope(current, kind) != user['job_scope']:
            raise HTTPException(403, '报表权限已变更，请重新导出')
        return current
    if user.get('csv_export') or user.get('file_export'):
        _check_export(current, '')
    if kind.startswith('report2:'):
        _require_report2(current, kind.removeprefix('report2:'))
    elif kind == 'customers_credit':
        _require_biz(current, 'customers')
    else:
        _require_report_menu(current, kind)
    return current


def _report_result(token, kind, d1, d2, load):
    def reader(c, user):
        current = _report_reader(c, user, kind)
        if kind.startswith('report2:') and d1 and d2 and d1 > d2:
            raise HTTPException(400, '开始日期不能晚于结束日期')
        return current

    key = ('report', kind, d1, d2) if kind in _SHARED_REPORTS else None
    return _snapshot_rows(auth(token), key, reader, load)


@_rows_api('/api/report/sales_summary')
def report_sales(token: str = '', d1: str = '', d2: str = ''):
    sql = """SELECT mdate, COUNT(*) AS bills, jxc_sum(total) AS amount, jxc_sum(paid) AS paid,
             jxc_sum(jxc_sub(jxc_sub(jxc_add(jxc_add(total,COALESCE(freight,0)),COALESCE(misc_fee,0)),COALESCE(discount,0)),paid)) AS owe
             FROM trade_sales WHERE 1=1"""
    args = []
    if d1: sql += ' AND mdate>=?'; args.append(d1)
    if d2: sql += ' AND mdate<=?'; args.append(d2)
    sql += ' GROUP BY mdate ORDER BY mdate DESC'
    return _report_result(token, 'r_sales', d1, d2, lambda c, _: [dict(r) for r in c.execute(sql, args)])

@_rows_api('/api/report/product_rank')
def report_rank(token: str = '', d1: str = '', d2: str = ''):
    sql = "SELECT si.pcode, si.pname, jxc_sum(si.qty) AS qty, jxc_sum(si.total) AS amount FROM trade_sale_items si JOIN trade_sales so ON si.num=so.num WHERE 1=1"
    args = []
    if d1: sql += ' AND so.mdate>=?'; args.append(d1)
    if d2: sql += ' AND so.mdate<=?'; args.append(d2)
    sql += ' GROUP BY si.pcode, si.pname ORDER BY amount DESC'
    return _report_result(token, 'r_rank', d1, d2, lambda c, _: [dict(r) for r in c.execute(sql, args)])

@_rows_api('/api/report/profit')
def report_profit(token: str = '', d1: str = '', d2: str = ''):
    return _report_result(token, 'r_profit', d1, d2, lambda c, _: profit_reports.detail(c, d1, d2))


@_rows_api('/api/report/customer_account')
def report_customer(token: str = '', customer: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _report_reader(c, user, 'r_customer')
        funds.require_report(user, 'customer', 'flow')
        rows, opening = trade_ledger.window(c, 'customer', customer)
        for r in rows:
            r['customer'] = r['partner']
        s = trade_ledger.totals(rows, bill_amount.money_sum(*opening.values()))
        return {'rows': rows, 'total': s['payable'], 'paid': s['paid'], 'owe': s['total_owed']}

@_rows_api('/api/report/inventory_summary')
def report_inventory(token: str = ''):
    return _report_result(token, 'r_inventory', '', '', lambda c, _: inventory_reports.summary(c, cost_method_get(c)))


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


# ---------- 修改自己的密码 ----------
class PwdReq(BaseModel):
    old: str; new: str

@app.post('/api/changepassword')
def changepassword(req: PwdReq, token: str = ''):
    user = auth(token)
    username = user['username']
    with closing(db()) as conn:
        row = conn.execute('SELECT id,password FROM users WHERE username=? AND stop=0', (username,)).fetchone()
    if not row or row['id'] != user['id'] or not credentials.verify(username, row['password'], req.old)[0]:
        raise HTTPException(400, '原密码错误')
    if req.old == req.new:
        raise HTTPException(400, '新密码不能与原密码相同')
    new_hash = _new_hash(req.new)
    with DB_LOCK, closing(db()) as conn:
        current = _locked_row(conn, 'SELECT password FROM users WHERE id=? AND username=? AND stop=0', (row['id'], username))
        if not current or current['password'] != row['password']:
            raise HTTPException(409, '账号已变更，请重新登录')
        _check_write_session(conn, user)
        conn.execute('UPDATE users SET password=? WHERE id=?', (new_hash, row['id']))
        conn.execute('DELETE FROM auth_tokens WHERE username=?', (username,))
        conn.commit()
    return {'ok': 1}


# ---------- 订单通用 ----------
class POrderItem(BaseModel):
    pid: StockId; qty: Number; price: Number
class OrderBase(TradeRequest):
    mdate: str; wid: StockId; keyman: str = ''; memo: str = ''; items: list[POrderItem]
class POrderReq(OrderBase):
    partner: str
class QuoteReq(OrderBase):
    customer: str


def _porder_receipt(c, user, kind, request_id, digest=None):
    current = _receipt_actor(c, user)
    order_flow.require(current, kind, read=True)
    num, revision = _saved_request(c, current, order_flow.source_key(kind), request_id, digest, '订单或报价', '原单')
    result, actual = order_flow.creation(c, current, kind, num, request_id)
    if revision != actual:
        raise HTTPException(409, '订单或报价内容已变更，请核对原单')
    return dict(result, replayed=True)


def _lookup_order_creation(kind, request_id, token):
    user = auth(token)
    with closing(db()) as c:
        return _porder_receipt(c, user, kind, request_id)


def _porder_add(kind, req, user):
    order_flow.validate_date(req.mdate)
    table, itable = order_flow.tables(kind)
    prefix = {'quote': 'BJ', 'purchase': 'CGD', 'sale': 'XSD'}[kind]
    partner_col = 'supplier' if kind == 'purchase' else 'customer'
    partner = req.customer if kind == 'quote' else req.partner
    if not req.items or any(not math.isfinite(i.qty) or i.qty <= 0 or
                            not math.isfinite(i.price) or i.price < 0 for i in req.items):
        raise HTTPException(400, '请检查订单数量和价格')
    with DB_LOCK, closing(db()) as c:
        if req.request_id:
            key = order_flow.source_key(kind)
            payload = req.model_dump(exclude={'request_id'})
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            if not _claim_stock_request(c, user, key, req.request_id, digest):
                return _porder_receipt(c, user, kind, req.request_id, digest)
        actor = _trade_actor(c, user, lock=True)
        order_flow.require(actor, kind)
        partners.entry(c, actor, partner_col + 's', partner, required=user.get('registered_partners', False))
        catalog.warehouses(c, req.wid)
        products = catalog.products(c, (it.pid for it in req.items))
        amounts = [bill_amount.line(it.qty, it.price) for it in req.items]
        total = bill_amount.money_sum(*amounts)
        num = _reserve_number(c, prefix)
        c.execute(f'INSERT INTO {table}(num,mdate,{partner_col},wid,keyman,total,memo,operator,status) '
                  'VALUES(?,?,?,?,?,?,?,?,?)',
                  (num, req.mdate, partner, req.wid, req.keyman, total, req.memo, actor['username'], order_flow.STATES[kind][0]))
        c.executemany(f'INSERT INTO {itable}(num,pid,pcode,pname,qty,price,total) VALUES(?,?,?,?,?,?,?)',
                      [(num, it.pid, products[it.pid]['code'], products[it.pid]['name'], it.qty, it.price, amount)
                       for it, amount in zip(req.items, amounts, strict=True)])
        result = {'num': num, 'total': total}
        if req.request_id:
            result, revision = order_flow.creation(c, actor, kind, num, req.request_id)
            _store_stock_request(c, actor, key, req.request_id, num, digest + ':' + revision)
        c.commit()
    return result

def _porder_reader(c, user, kind):
    current = _read_actor(c, user)
    if not current['rights'].get(order_flow.source_key(kind), {}).get('read'):
        raise HTTPException(403, '没有该单据的查询权限')
    return current


def _porder_list(kind, token):
    user = auth(token)
    table, _ = order_flow.tables(kind)
    with closing(db()) as c:
        current = _porder_reader(c, user, kind)
        scope, args = partners.customer_filter(current, 'customer') if kind != 'purchase' else ('1=1', ())
        return [dict(r) for r in c.execute(f'SELECT * FROM {table} WHERE {scope} ORDER BY makedate DESC,num DESC', args)]

def _porder_detail(kind, num, token):
    user = auth(token)
    table, itable = order_flow.tables(kind)
    with closing(db()) as c:
        current = _porder_reader(c, user, kind)
        head = c.execute(f'SELECT * FROM {table} WHERE num=?', (num,)).fetchone()
        if not head or (kind != 'purchase' and not partners.can_contact(c, current, head['customer'])):
            raise HTTPException(404, '不存在')
        items = [dict(r) for r in c.execute(f'SELECT * FROM {itable} WHERE num=? ORDER BY id', (num,))]
    return {'head': dict(head), 'items': items}

def _porder_del(kind, num, token):
    user = auth(token)
    table, itable = order_flow.tables(kind)
    waiting, _ = order_flow.STATES[kind]
    with DB_LOCK, closing(db()) as c:
        user = _trade_actor(c, user, lock=True)
        order_flow.require(user, kind, read=True)
        head = _locked_row(c, 'SELECT * FROM ' + table + ' WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '订单不存在')
        if kind != 'purchase':
            partners.check_contact(c, user, head['customer'])
        if head['status'] != waiting or c.execute(
                'SELECT 1 FROM order_links WHERE order_num=?', (num,)).fetchone():
            raise HTTPException(409, '订单已转单，请先处理关联单据')
        c.execute("DELETE FROM %s WHERE num=?" % itable, (num,))
        c.execute("DELETE FROM %s WHERE num=?" % table, (num,))
        c.commit()
    return {'ok': 1}

# 采购订单
@app.get('/api/porder/purchase')
def porder_purchase_list(token: str = ''):
    return _porder_list('purchase', token)
@app.get('/api/porder/purchase/receipt')
def porder_purchase_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    return _lookup_order_creation('purchase', request_id, token)
@app.get('/api/porder/purchase/{num}')
def porder_purchase_detail(num: str, token: str = ''):
    return _porder_detail('purchase', num, token)
@app.post('/api/porder/purchase')
def porder_purchase_add(req: POrderReq, token: str = ''):
    return _porder_add('purchase', req, auth(token))
@app.delete('/api/porder/purchase/{num}')
def porder_purchase_del(num: str, token: str = ''):
    return _porder_del('purchase', num, token)

# 销售订单
@app.get('/api/porder/sale')
def porder_sale_list(token: str = ''):
    return _porder_list('sale', token)
@app.get('/api/porder/sale/receipt')
def porder_sale_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    return _lookup_order_creation('sale', request_id, token)
@app.get('/api/porder/sale/{num}')
def porder_sale_detail(num: str, token: str = ''):
    return _porder_detail('sale', num, token)
@app.post('/api/porder/sale')
def porder_sale_add(req: POrderReq, token: str = ''):
    return _porder_add('sale', req, auth(token))
@app.delete('/api/porder/sale/{num}')
def porder_sale_del(num: str, token: str = ''):
    return _porder_del('sale', num, token)

# 订单转单: 采购订单→采购入库
class ToBillReq(TradeRequest):
    num: str; mdate: str


@app.get('/api/order-receipt/{kind}')
def order_receipt(kind: Literal['purchase', 'sale', 'quote'],
                  request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return order_flow.receipt(c, _receipt_actor(c, user), kind, request_id)


def _restore_order(c, kind, num):
    link = c.execute('SELECT order_num,kind FROM order_links WHERE bill_num=?', (num,)).fetchone()
    if not link:
        return
    source = link['kind']
    if source != kind and not (kind == 'sale' and source == 'quote'):
        raise HTTPException(409, '来源单据类型不匹配，请核对原单')
    table, _ = order_flow.tables(source)
    waiting, done = order_flow.STATES[source]
    changed = c.execute(f'UPDATE {table} SET status=? WHERE num=? AND status=?',
                        (waiting, link['order_num'], done))
    if changed.rowcount != 1:
        raise HTTPException(409, '来源订单状态异常，请核对后再删除')
    c.execute('DELETE FROM order_links WHERE bill_num=?', (num,))


def _convert_order(kind, req, user):
    order_flow.validate_date(req.mdate)
    waiting, done = order_flow.STATES[kind]
    table, _ = order_flow.tables(kind)
    label = '报价单' if kind == 'quote' else '订单'
    with DB_LOCK, closing(db()) as c:
        # 先核对已用请求号。撤销后同一来源可以重新转单，但旧请求不能再次过账。
        user = _trade_maker(c, user, req.mdate)
        order_flow.require(user, kind, convert=True)
        if req.request_id:
            saved = order_flow.claim(c, user, kind, req)
            if saved:
                return saved
        head = _locked_row(c, f'SELECT * FROM {table} WHERE num=?', (req.num,))
        if not head:
            raise HTTPException(404, label + '不存在')
        if kind != 'purchase':
            partners.check_contact(c, user, head['customer'])
        if head['status'] != waiting or c.execute(
                'SELECT 1 FROM order_links WHERE order_num=?', (req.num,)).fetchone():
            raise HTTPException(409, '该' + label + '已转单')
        items = order_flow.items(c, kind, head)
        memo = f'由报价单 {req.num} 转入' if kind == 'quote' else f'由订单 {req.num} 转入 | 订单{req.num}'
        data = dict(mdate=req.mdate, wid=head['wid'], keyman=head['keyman'] or '',
                    memo=memo, items=items)
        if kind == 'purchase':
            num = _reserve_number(c, 'CG')
            total = _insert_purchase(c, PurchaseReq(supplier=head['supplier'], **data), user, num)
        else:
            num = _reserve_number(c, 'XS')
            total = _insert_sale(c, SaleReq(customer=head['customer'], **data), user, num, auto_price=False)
        if total != head['total']:
            raise HTTPException(409, '转单金额与原单不一致，请核对明细')
        c.execute('INSERT INTO order_links(order_num, bill_num, kind) VALUES(?,?,?)', (req.num, num, kind))
        c.execute(f'UPDATE {table} SET status=? WHERE num=?', (done, req.num))
        if req.request_id:
            order_flow.record(c, user, kind, req, num)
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
class BomReq(BaseModel, extra='forbid'):
    pid: int = Field(gt=0, strict=True)
    mid: int = Field(gt=0, strict=True)
    qty: Number = 1


_BomProductId = Annotated[int, Field(gt=0, le=2**63-1)]


def _require_bom(user, *, importing=False):
    if user['is_admin']:
        return
    if any(user['perms'].get(key) is False for key in ('products', 'stock', 'menu:bom')):
        raise HTTPException(403, '没有产品 BOM 维护权限')
    if importing and user['perms'].get('menu:dataimport') is False:
        raise HTTPException(403, '没有数据导入权限')


def _bom_rows(c, user, pid, review):
    stock = user['rights'].get('stock', {}).get('read')
    warehouse = c.execute(
        'SELECT id,name FROM warehouses WHERE COALESCE(stop,0)=0 ORDER BY id LIMIT 1'
    ).fetchone() if stock else None
    fields = 'b.id,b.mid,p.code AS mcode,p.name AS mname,p.unit,b.qty'
    fields += ',COALESCE(s.qty,0) AS stock_qty' if warehouse else ',NULL AS stock_qty'
    if review:
        fields += ',b.version,b.scrap,b.substitute,p.stop'
    sql = f'SELECT {fields} FROM boms b LEFT JOIN products p ON b.mid=p.id '
    if warehouse:
        sql += 'LEFT JOIN stock s ON s.pid=b.mid AND s.wid=? '
    rows = [dict(r) for r in c.execute(sql + 'WHERE b.pid=? ORDER BY b.id', (warehouse['id'], pid) if warehouse else (pid,))]
    if not review:
        return rows
    parent = c.execute('SELECT code,name,unit FROM products WHERE id=? AND COALESCE(stop,0)=0', (pid,)).fetchone()
    if not parent:
        raise HTTPException(409, '成品不存在或已停用，请重新选择')
    # 实时库存不属于配方。正常入库、出库不应使配方变更失效。
    parts = [{k: v for k, v in row.items() if k != 'stock_qty'} for row in rows]
    stamp = ['bom', user['job_epoch'], user['id'], pid, dict(parent), parts]
    return {'pid': pid, **dict(parent), 'rows': rows, 'warehouse': warehouse['name'] if warehouse else None,
            'expected': hashlib.sha256(json.dumps(stamp, sort_keys=True).encode()).hexdigest()}


def _bom_writer(c, user, *, importing=False):
    _require_bom(_settings_actor(c, user), importing=importing)
    # 跨成品的循环引用也要串行校验。普通查询不受这个写锁影响。
    if c._is_pg:
        c.execute('LOCK TABLE boms IN SHARE ROW EXCLUSIVE MODE')


def _check_bom_review(c, user, pid, request):
    if request is None:
        return
    expected = request.headers.getlist('X-JXC-Expected')
    packaged = request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
    if (packaged or expected) and expected != [_bom_rows(c, user, pid, True)['expected']]:
        raise HTTPException(409, '成品、材料清单、操作员或账套已变化，请刷新核对 BOM')


@app.get('/api/bom/{pid}')
def bom_list(pid: _BomProductId, token: str = '', review: bool = False):
    user = auth(token)
    with closing(db()) as c:
        current = _read_actor(c, user)
        _require_bom(current)
        return _bom_rows(c, current, pid, review)


def _save_bom(user, req, request, **options):
    _require_bom(user)
    with DB_LOCK, closing(db()) as c:
        _bom_writer(c, user)
        _check_bom_review(c, user, req.pid, request)
        catalog.save_bom(c, req.pid, req.mid, req.qty, **options)
        c.commit()
    return {'ok': 1}


@app.post('/api/bom')
def bom_add(req: BomReq, token: str = '', request: Request = None):
    return _save_bom(auth(token), req, request)


@app.delete('/api/bom/{bid}')
def bom_del(bid: int, token: str = '', request: Request = None):
    user = auth(token)
    _require_bom(user)
    with DB_LOCK, closing(db()) as c:
        _bom_writer(c, user)
        row = c.execute('SELECT pid FROM boms WHERE id=?', (bid,)).fetchone()
        if not row:
            raise HTTPException(409, '该材料已移除，请刷新核对 BOM')
        _check_bom_review(c, user, row['pid'], request)
        c.execute('DELETE FROM boms WHERE id=? AND pid=?', (bid, row['pid']))
        c.commit()
    return {'ok': 1}

# ---------- 生产入库/领料 ----------
class ProdReq(BaseModel):
    mdate: str; wid: StockId; pid: StockId; qty: Number; memo: str = ''
    plan_num: str = ''
    dept: str = ''
    receiver: str = ''
    request_id: str = ''
    duplicate_confirmation: str = ''

@app.post('/api/production/in')
def production_in(req: ProdReq, token: str = ''):
    body = dict(mdate=req.mdate, wid=req.wid, dept=req.dept, memo=req.memo,
                plan_num=req.plan_num, items=[dict(pid=req.pid, qty=req.qty)])
    if 'request_id' in req.model_fields_set:
        body['request_id'] = req.request_id
    return production_in_batch(body, token)

@app.post('/api/production/out')
def production_out(req: ProdReq, token: str = ''):
    return _submit_issue(auth(token), dict(req, items=[dict(pid=req.pid, qty=req.qty)]), 'single')

@app.get('/api/current_user')
def current_user(token: str = ''):
    user = auth(token)
    result = {k: user[k] for k in ('username', 'realname', 'is_admin', 'perms')}
    with closing(db()) as c:
        result['restricted_customers'] = partners.restricted(c, user)
    return result


def _production_reader(c, user, key=None):
    # 生产查询依赖库存模块，不要求产品库存菜单。原单确认值沿用已复核的账套标识。
    current = _receipt_actor(c, user)
    if user.get('csv_export'):
        _check_export(current, '')
    if _ctx_web_user.get() and not current['production'].get(key, {}).get('read'):
        raise HTTPException(403, '当前账号没有此操作权限')
    if not current['is_admin'] and current['perms'].get('stock') is False:
        raise HTTPException(403, '没有该模块权限: stock')
    current['job_epoch'] = user['job_epoch']
    return current


@app.get('/api/production_permissions')
def production_permissions(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _production_reader(c, user)['production']


@app.get('/api/production_pending')
def production_pending(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return access.pending_counts(c, _production_reader(c, user))


@app.get('/api/productions')
def productions_list(token: str = '', d1: str = '', d2: str = '', ptype: str = '', pending: bool = False,
                     mine: bool = False, num: str = '', awaiting: bool = False):
    user = auth(token)
    key = access.KEYS.get(ptype)
    with closing(db()) as c:
        user = _production_reader(c, user, key)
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
        rows = [period_read.record(r) for r in c.execute(
            'SELECT pr.*, p.code AS pcode, p.name AS pname, w.name AS warehouse, '
            f"{period_read.column('pr')}, "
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
    return rows

# ---------- MRP 运算 ----------
def _require_mrp(user, menu, *, manual=False):
    if user['is_admin']:
        return
    perms = user['perms']
    if perms.get('products') is False or not user['rights'].get('stock', {}).get('read'):
        raise HTTPException(403, '物料需求运算需要产品模块和库存查询权限')
    if perms.get('menu:' + menu) is False and not (manual and perms.get('menu:bom_query') is not False):
        raise HTTPException(403, '没有该物料需求菜单权限')


def _mrp_all_orders(c, user):
    return bool(user['rights'].get('sale_order', {}).get('read')) and not partners.restricted(c, user)


def _mrp_rows(c, user, pid, qty, *, saving=False):
    manual = pid > 0 and qty > 0
    _require_mrp(user, 'mrp', manual=manual and not saving)
    if manual:
        if pid > 2**63 - 1:
            raise HTTPException(400, '成品编号超出范围')
        if saving:
            catalog.products(c, [pid])
        elif not c.execute('SELECT 1 FROM products WHERE id=? AND COALESCE(stop,0)=0', (pid,)).fetchone():
            raise HTTPException(400, '成品不存在或已停用')
    elif pid or qty:
        raise HTTPException(400, '手动齐套需要同时指定成品和大于零的计划数量')
    elif not _mrp_all_orders(c, user):
        # 部分客户的订单合计不能当作全账套需求，也不能暴露其他客户的单号。
        raise HTTPException(403, '汇总待出库订单需要全部客户的销售订单查询权限')
    return inventory_reports.requirements(c, pid, qty)


def _mrp_stamp(user, *fields):
    key = ['mrp', user['job_epoch'], user['id'], *fields]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def _check_web_review(request, expected, subject='运算结果'):
    if request is None:
        return
    provided = request.headers.getlist('X-JXC-Expected')
    packaged = request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
    if (provided or packaged) and provided != [expected]:
        raise HTTPException(409, f'{subject}、操作员或账套已变化，请重新查询并核对')


@app.get('/api/mrp')
def mrp_run(token: str = '', pid: int = 0, qty: Number = 0, review: bool = False):
    user = auth(token)
    with closing(db()) as c:
        user = _read_actor(c, user)
        out = _mrp_rows(c, user, pid, qty)
        if review:
            return {'rows': out, 'expected': _mrp_stamp(user, 'save', pid, float(qty), out)}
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


class MrpSaveReq(BaseModel, extra='forbid'):
    pid: int = Field(default=0, strict=True)
    qty: Number = 0
    note: str = ''

@app.post('/api/mrp/run')
def mrp_save(req: MrpSaveReq, token: str = '', request: Request = None):
    user = auth(token)
    _require_mrp(user, 'mrp')
    with DB_LOCK, closing(db()) as c:
        actor = _settings_actor(c, user)
        out = _mrp_rows(c, actor, req.pid, req.qty, saving=True)
        _check_web_review(request, _mrp_stamp(user, 'save', req.pid, float(req.qty), out))
        num = _reserve_number(c, 'MR')
        cur = c.cursor()
        cur.execute('INSERT INTO mrp_runs(num,mdate,pid,plan_qty,note,result,operator) VALUES(?,?,?,?,?,?,?)',
                    (num, datetime.now().strftime('%Y-%m-%d'), req.pid, req.qty, req.note,
                     json.dumps(out, ensure_ascii=False), user['username']))
        c.commit()
    _slog(user['username'], 'MRP运算', '保存 ' + num)
    return {'num': num, 'rows': out}

_MRP_HEAD = 'num,mdate,pid,plan_qty,note,operator,makedate'


def _mrp_history_scope(c, user):
    _require_mrp(user, 'mrp_log')
    # 历史订单汇总不保存逐客户分摊，不能靠截断的来源文本反推接洽范围。
    manual_only = not _mrp_all_orders(c, user)
    return ('pid>0 AND plan_qty>0' if manual_only else '1=1'), manual_only


def _mrp_may_delete(user, row):
    return user['is_admin'] or (user['perms'].get('menu:mrp') is not False and row['operator'] == user['username'])


@app.get('/api/mrp/runs')
def mrp_runs_list(token: str = '', review: bool = False):
    user = auth(token)
    with closing(db()) as c:
        user = _read_actor(c, user)
        scope, manual_only = _mrp_history_scope(c, user)
        rows = [dict(r) for r in c.execute(f'SELECT {_MRP_HEAD} FROM mrp_runs WHERE {scope} ORDER BY makedate DESC,num DESC')]
        if review:
            for row in rows:
                if _mrp_may_delete(user, row):
                    row['expected'] = _mrp_stamp(user, 'delete', row)
            return {'rows': rows, 'manual_only': manual_only}
        return rows

@app.get('/api/mrp/runs/{num}')
def mrp_runs_detail(num: str, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _read_actor(c, user)
        scope, _ = _mrp_history_scope(c, user)
        row = c.execute(f'SELECT * FROM mrp_runs WHERE num=? AND {scope}', (num,)).fetchone()
        if not row:
            raise HTTPException(404, '运算记录不存在或无权查看')
        return {**dict(row), 'result': json.loads(row['result'] or '[]')}

@app.delete('/api/mrp/runs/{num}')
def mrp_runs_del(num: str, token: str = '', request: Request = None):
    user = auth(token)
    _require_mrp(user, 'mrp_log')
    _require_mrp(user, 'mrp')
    with DB_LOCK, closing(db()) as c:
        actor = _settings_actor(c, user)
        _require_mrp(actor, 'mrp')
        scope, _ = _mrp_history_scope(c, actor)
        row = _locked_row(c, f'SELECT {_MRP_HEAD} FROM mrp_runs WHERE num=? AND {scope}', (num,))
        if not row:
            raise HTTPException(404, '运算记录不存在或无权查看')
        if not _mrp_may_delete(actor, row):
            raise HTTPException(403, '仅保存人或管理员可以删除运算记录')
        _check_web_review(request, _mrp_stamp(user, 'delete', dict(row)))
        c.execute('DELETE FROM mrp_runs WHERE num=?', (num,))
        c.commit()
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
    return {'checks': checks, 'version': 'v' + APP_VERSION, 'you_are_admin': bool(u.get('is_admin'))}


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
        if 'memo' not in {r[1] for r in c.execute('PRAGMA table_info(misc_stock_items)')}:
            c.execute('ALTER TABLE misc_stock_items ADD COLUMN memo TEXT DEFAULT \'\'')
        if not c.execute('SELECT 1 FROM bank_accounts').fetchone():
            c.execute("INSERT INTO bank_accounts(name,balance) VALUES('现金账户',0)")
            c.execute("INSERT INTO bank_accounts(name,balance) VALUES('银行账户',0)")
        c.commit(); c.close()


MISC_TYPES = {'misc_in': ('其它入库', +1), 'misc_out': ('其它出库', -1),
              'baoyi': ('报溢', +1), 'baosun': ('报损', -1), 'scrt': ('生产退料', +1)}

_STOCK_QUERY_MENUS = {'matplan': 'q_plan', 'wailiao': 'q_ww_ling', 'watui': 'q_ww_tui', 'wairu': 'q_ww_in'}


def _stock_document_rights(user, key):
    if key in _STOCK_QUERY_MENUS:
        perms = user['perms']
        def enabled(name):
            return bool(user['is_admin']) or perms.get(name) is not False
        read = enabled('stock') and enabled('menu:' + _STOCK_QUERY_MENUS[key])
        write = enabled('stock') and enabled('products') and enabled('menu:' + key)
    elif key in mobile_access.PAGES:
        rights = user['rights'].get(key, {})
        read, write = rights.get('read', False), rights.get('write', False)
    else:
        raise HTTPException(400, '未知库存单据类型')
    return read, write


def _require_stock_document(user, key, action='read'):
    read, write = _stock_document_rights(user, key)
    if (action != 'create' and not read) or (action != 'read' and not write):
        raise HTTPException(403, '没有该库存单据的操作权限')


def _require_stored_stock(user, bname, action='read'):
    _require_stock_document(user, _MISC_KEYS.get(bname), action)


def _inventory_actor(c, user):
    # 等待原单或期间锁时，可能已换账套、撤权、重置密码或换成同名账号。
    current = _load_account(c, user['username'], lock=True)
    if current['id'] != user['id']:
        raise HTTPException(403, '操作账号已变更，请重新登录')
    _check_write_session(c, user)
    current['job_epoch'] = user['job_epoch']
    return current


def _stock_actor(c, user, key, action):
    current = _inventory_actor(c, user)
    _require_stock_document(current, key, action)
    return current


def _stock_reader(c, user, key=None, action='read'):
    # 共用查询和原单详情按库中实际类型另行授权，确认值沿用同一快照核实的账套。
    current = _read_actor(c, user)
    if key is not None:
        _require_stock_document(current, key, action)
    return current


class MiscItem(BaseModel):
    pid: StockId; qty: Number; price: Number = 0; memo: str = ''
class MiscReq(BaseModel):
    mdate: StockDay; wid: StockId; reason: str = ''; keyman: str = ''; partner: str = ''; items: list[MiscItem]
    plan_num: Optional[str] = None

class MiscCreateReq(MiscReq, TradeRequest):
    pass

ReviewedMiscType = Literal['misc_in', 'misc_out']
DirectMiscType = Literal['scrt', 'baoyi', 'baosun', 'wailiao', 'watui', 'wairu']
MiscReceiptType = Literal[ReviewedMiscType, DirectMiscType]

@app.get('/api/misc/{btype}')
def misc_list(btype: str, token: str = '', d1: str = '', d2: str = '', pending: bool = False):
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    user = auth(token)
    conds, args = ['m.btype=?'], [info[0]]
    if pending: conds.append(period_read.pending('m'))
    if d1: conds.append('substr(m.mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(m.mdate,1,10)<=?'); args.append(d2)
    limit = '' if pending else ' LIMIT 5000'
    with closing(db()) as c:
        user = _stock_reader(c, user, btype)
        if pending and (btype not in ('misc_in', 'misc_out') or not user['rights'][btype]['write']):
            return []
        return [period_read.record(r) for r in c.execute(
            f"SELECT m.*, {period_read.column('m')}, w.name AS warehouse "
            'FROM misc_stock m LEFT JOIN warehouses w ON m.wid=w.id '
            'WHERE ' + ' AND '.join(conds) + ' ORDER BY m.makedate DESC' + limit, args)]

@app.get('/api/misc/misc_in/items')
def misc_in_items(token: str = '', d1: str = '', d2: str = ''):
    user = auth(token)
    conds, args = ["m.btype='其它入库'"], []
    if d1: conds.append('substr(m.mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(m.mdate,1,10)<=?'); args.append(d2)
    with closing(db()) as c:
        _stock_reader(c, user, 'misc_in')
        return [period_read.record(r) for r in c.execute(
            'SELECT m.num, m.mdate, m.btype, m.wid, w.name AS warehouse, '
            f"{period_read.column('m')}, "
            'COALESCE(m.audit,\'已审核\') AS audit, m.reason, m.operator, '
            'i.pcode, i.pname, i.qty, i.price, i.total '
            'FROM misc_stock m JOIN misc_stock_items i ON m.num=i.num '
            'LEFT JOIN warehouses w ON m.wid=w.id WHERE ' + ' AND '.join(conds) +
            ' ORDER BY m.makedate DESC, i.sort', args)]

def _posted_misc_evidence(c, head, lines, direction):
    num, kind = head['num'], head['btype']
    moves = [dict(r) for r in c.execute('SELECT id,btype,pid,wid,qty,price,direction,operator,mdate FROM stock_moves '
                                        'WHERE billnum=? ORDER BY id', (num,))]
    reversal = c.execute('SELECT state FROM inventory_reversals WHERE billnum=?', (num,)).fetchone()
    if not reversal or len(moves) != len(lines) or any(
            (m['btype'], m['wid'], m['direction'], m['pid'], m['qty']) !=
            (kind, head['wid'], direction, i['pid'], i['qty']) for m, i in zip(moves, lines)):
        raise HTTPException(409, f'{kind}明细或库存流水不完整，请先核对原单')
    # 只绑定原单和过账凭据，不依赖后续会变化的批次余额和计划进度。回执仅回显录入价。
    return [dict(head), lines, moves, reversal['state']]


def _reviewed_misc_evidence(c, head, lines, direction, expected):
    num = head['num']
    if head['audit'] == '待审核':
        _assert_clear(c, num)
    else:
        # 回执在只读快照中核对，不能使用审核写入时的行锁。
        _posted_misc_evidence(c, head, lines, direction)
    # 审核与反审不改变开单内容。修改会重建明细行，回执仍绑定首次保存的行号和确认值。
    original = {k: head[k] for k in head.keys() if k not in ('audit', 'stock_applied', 'inventory_tracked')}
    return [original, lines, expected]


def _misc_creation(c, btype, num, operator, request_id, expected=''):
    kind, direction = MISC_TYPES[btype]
    reviewed = btype in get_args(ReviewedMiscType)
    head = c.execute('SELECT num,mdate,btype,wid,plan_num,reason,keyman,partner,total,operator,audit,'
                     'stock_applied,inventory_tracked FROM misc_stock WHERE num=?', (num,)).fetchone()
    state = (head['audit'], head['stock_applied'], head['inventory_tracked']) if head else None
    if (not head or head['btype'] != kind or head['operator'] != operator or
            not (state == ('已审核', 1, 1) or (reviewed and state == ('待审核', 0, 0)))):
        raise HTTPException(409, f'原{kind}单已删除或变更，请先核对原单及库存流水')
    lines = [dict(r) for r in c.execute('SELECT id,pid,qty,price,total,memo FROM misc_stock_items '
                                        'WHERE num=? ORDER BY id', (num,))]
    if not lines:
        raise HTTPException(409, f'{kind}明细缺失，请先核对原单')
    evidence = (_reviewed_misc_evidence(c, head, lines, direction, expected) if reviewed else
                _posted_misc_evidence(c, head, lines, direction))
    revision = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    result = {k: head[k] for k in ('num', 'mdate', 'wid', 'plan_num', 'reason', 'keyman', 'partner', 'total', 'audit')}
    if reviewed:
        revision += ':' + expected
        if expected:
            result['expected'] = expected
    items = [dict(pid=r['pid'], qty=r['qty'], price=r['price'], memo=r['memo']) for r in lines]
    return dict(result, ok=1, kind=btype, request_id=request_id, items=items), revision


def _confirm_desktop_posting(c, request, user, result):
    # 不改变旧回执的过账凭据。在同一快照内另附电脑读回版本，识别内容相同的重新过账。
    key = result['kind']
    if (key in get_args(DirectMiscType) and request.headers.get('X-JXC-Client') == 'desktop-web'
            and not _ctx_web_user.get() and _stock_document_rights(user, key)[0]
            and _period_state(c, result['mdate'][:7])['status'] == '未结账'):
        result['expected'] = _misc_version(c, user, result['num'])
    return result


def _misc_receipt(c, request, user, btype, request_id, digest=None):
    kind = MISC_TYPES[btype][0]
    num, operator, revision = _saved_stock_request(c, user, btype, request_id, digest, kind)
    result, actual = _misc_creation(c, btype, num, operator, request_id, revision.partition(':')[2])
    if revision != actual:
        raise HTTPException(409, f'{kind}明细或库存流水已变更，请先核对原单')
    return _confirm_desktop_posting(c, request, user, dict(result, replayed=True))


@app.get('/api/misc/{btype}/receipt')
def misc_receipt(btype: MiscReceiptType, request: Request, request_id: str = Query(pattern=_TRADE_REQUEST_ID),
                 token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _misc_receipt(c, request, user, btype, request_id)


@app.get('/api/misc/{btype}/{num}')
def misc_detail(btype: str, num: str, token: str = ''):
    if btype not in MISC_TYPES:
        raise HTTPException(400, '未知类型')
    return _stock_detail(auth(token), num, expected=btype)

def _assert_clear(c, num):
    for table in ('stock_moves', 'inventory_reversals', 'batch_moves', 'cost_moves', 'inv_batches', 'cost_layers'):
        if c.execute(f'SELECT 1 FROM {table} WHERE billnum=? LIMIT 1', (num,)).fetchone():
            raise HTTPException(409, '待审核单据已有库存或成本记录，请核对原单')


def _verify_posted(c, num, kind, wid, items, direction):
    expected = Counter((kind, i['pid'], wid, i['qty'], direction) for i in items)
    if not expected or expected != Counter(_receipt_moves(c, num)):
        raise HTTPException(409, '原库存流水缺失或与明细不符，请核对原单')


def _post_document(c, num, kind, wid, day, items, direction, user, plan=None):
    _assert_clear(c, num)
    if direction < 0:
        _check_outgoing(c, wid, items)
    book = _inventory(c, num, wid, day, user, (i['pid'] for i in items))
    returns = plans.return_amounts(c, plan, num, items) if plan and kind == '生产退料' else None
    for index, item in enumerate(items):
        pid, qty = item['pid'], bill_amount.check(item['qty'])
        price = bill_amount.check(item.get('price') or 0)
        if qty <= 0 or price < 0:
            raise HTTPException(400, '数量须大于零，单价不能为负数')
        amount = returns[index] if returns is not None else None
        unit = bill_amount.ratio(amount, qty) if amount is not None else price or None
        book.move(pid, direction * qty, kind, unit_cost=unit, return_amount=amount)
    book.save()


def _undo_document(c, head, kind, items, direction):
    from inventory_sync import reverse_posting
    num, wid = head['num'], head['wid']
    _verify_posted(c, num, kind, wid, items, direction)
    if direction > 0:
        _check_outgoing(c, wid, items)
    if head['inventory_tracked']:
        reverse_posting(c, num, wid, cost_method_get(c))
        return
    # 旧版只记实存，不能用该路径撤销有成本或批次凭据的单据。
    for table in ('inventory_reversals', 'batch_moves', 'cost_moves', 'inv_batches', 'cost_layers'):
        if c.execute(f'SELECT 1 FROM {table} WHERE billnum=? LIMIT 1', (num,)).fetchone():
            raise HTTPException(409, '旧单据存在额外成本或批次记录，请先核对')
    for item in sorted(items, key=lambda i: i['pid']):
        pid = item['pid']
        row = _locked_row(c, 'SELECT qty,cost_amount FROM stock WHERE pid=? AND wid=?', (pid, wid))
        if not row or row['cost_amount'] is not None or item['qty'] <= 0:
            raise HTTPException(409, '旧单缺少成本回冲记录，请先核对库存')
        c.execute('UPDATE stock SET qty=? WHERE pid=? AND wid=?',
                  (qadd(row['qty'], -direction * item['qty']), pid, wid))
    c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))


def _misc_items(c, num):
    return [dict(r) for r in c.execute('SELECT pid,qty,price FROM misc_stock_items WHERE num=? ORDER BY id', (num,))]


def _misc_version(c, user, num):
    # 仅取原始单据字段，排除查询附带的仓库名称等信息。审核再反审时，日志行号仍会改变。
    head = dict(c.execute('SELECT * FROM misc_stock WHERE num=?', (num,)).fetchone())
    items = [dict(r) for r in c.execute('SELECT * FROM misc_stock_items WHERE num=? ORDER BY id', (num,))]
    period = _period_state(c, (head['mdate'] or '')[:7])
    last = c.execute('SELECT MAX(id) FROM approval_logs WHERE billnum=? AND btype=?', (num, head['btype'])).fetchone()[0]
    fields = ['misc', user['job_epoch'], user['id'], period['revision'], last, head, items]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _check_misc_version(c, user, num, expected, kind='出入库'):
    if not expected or expected != _misc_version(c, user, num):
        detail = (f'{kind}单已变更，本次操作未执行，请重新核对原单' if expected else
                  f'{kind}操作需要核对原单，请刷新页面或升级客户端')
        raise HTTPException(409, detail, headers={'X-JXC-Conflict': 'misc-version'})


def _miscq_expected(request: Request):
    # 只有完全未传确认头的旧集成可以沿用旧接口，过期网页和显式空值不能绕过核对。
    values = request.headers.getlist('X-JXC-Expected')
    if not values and request.headers.get('X-JXC-Client') not in ('desktop-web', 'mobile-web'):
        return None
    return values[0] if len(values) == 1 else ''


def _check_direct_misc(c, user, head, expected):
    if head['stock_applied'] != 1 or head['audit'] != '已审核':
        raise HTTPException(409, '库存状态异常，请核对原单')
    if expected is not None:
        _check_misc_version(c, user, head['num'], expected, head['btype'])


def _save_misc(c, btype, num, req, user, head=None, expected=''):
    kind, direction = MISC_TYPES[btype]
    pending = btype in get_args(ReviewedMiscType)
    if head:
        _open_periods(c, req.mdate, head['mdate'])
        user = _stock_actor(c, user, btype, 'change')
        if pending:
            _check_misc_version(c, user, num, expected)
            if head['audit'] != '待审核':
                raise HTTPException(400, '已审核单据请先反审后再修改')
        elif btype in get_args(DirectMiscType):
            _check_direct_misc(c, user, head, expected)
    plan = None
    if btype == 'scrt':
        old_plan = (head['plan_num'] or '') if head else ''
        plan_num = old_plan if req.plan_num is None else req.plan_num.strip()
        if old_plan and old_plan != plan_num:
            raise HTTPException(409, '已关联的退料单不能改换计划，请先撤销原退料')
        plan = plans.lock(c, plan_num)
    items = [it.model_dump() for it in req.items]
    plans.validate(c, plan, kind, req.wid, items)
    if any(i['price'] < 0 for i in items):
        raise HTTPException(400, '单价不能为负数')
    if head:
        if head['stock_applied']:
            if pending:
                raise HTTPException(409, '待审单据已过账，请核对库存')
            _undo_document(c, head, kind, _misc_items(c, num), direction)
        else:
            _assert_clear(c, num)
        c.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
    total = bill_amount.money_sum(*(bill_amount.line(i['qty'], i['price']) for i in items))
    audit = '待审核' if pending else '已审核'
    values = (req.mdate, req.wid, req.reason, req.keyman, total, req.partner or req.reason, audit,
              int(not pending), int(not pending), plan['num'] if plan else '', num)
    if head:
        c.execute("UPDATE misc_stock SET mdate=?,wid=?,reason=?,keyman=?,total=?,partner=?,audit=?,"
                  "stock_applied=?,inventory_tracked=?,plan_num=?,auditor='' WHERE num=?", values)
    else:
        c.execute('INSERT INTO misc_stock(mdate,wid,reason,keyman,total,partner,audit,stock_applied,'
                  'inventory_tracked,plan_num,num,btype,operator) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (*values, kind, user['username']))
    for it in req.items:
        c.execute('INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) '
                  'SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?',
                  (num, it.pid, it.qty, it.price, bill_amount.line(it.qty, it.price), it.memo, it.pid))
    if not pending:
        _post_document(c, num, kind, req.wid, req.mdate, items, direction, user, plan)
    elif direction < 0:
        _check_outgoing(c, req.wid, items)
    plans.refresh(c, plan)
    result = {'ok': 1, 'num': num, 'total': total, 'audit': audit}
    if ((pending and user['rights'][btype]['read']) or
            (head and btype in get_args(DirectMiscType) and expected is not None)):
        result['expected'] = _misc_version(c, user, num)
    return result


@app.post('/api/misc/{btype}')
def misc_add(btype: str, req: MiscCreateReq, request: Request, token: str = ''):
    user = auth(token)
    if btype not in MISC_TYPES:
        raise HTTPException(400, '未知类型')
    _require_stock_document(user, btype, 'create')
    prefixes = {'misc_in': 'QTR', 'misc_out': 'QTC', 'baoyi': 'BY', 'baosun': 'BS', 'scrt': 'TL', **MISC_PREFIX}
    request_id = req.request_id if btype in get_args(MiscReceiptType) else ''
    with DB_LOCK, closing(db()) as c:
        if request_id:
            payload = req.model_dump(exclude={'request_id'})
            payload['plan_num'] = (req.plan_num or '').strip() if btype == 'scrt' else ''
            digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
            if not _claim_stock_request(c, user, btype, request_id, digest):
                return _misc_receipt(c, request, user, btype, request_id, digest)
        _open_periods(c, req.mdate)
        user = _stock_actor(c, user, btype, 'create')
        num = _reserve_number(c, prefixes[btype])
        result = _save_misc(c, btype, num, req, user)
        if request_id:
            result, revision = _misc_creation(c, btype, num, user['username'], request_id, result.get('expected', ''))
            _store_stock_request(c, user, btype, request_id, num, digest + ':' + revision)
            _confirm_desktop_posting(c, request, user, result)
        c.commit()
        return result

@app.put('/api/misc/{btype}/{num}')
def misc_upd(btype: str, num: str, req: MiscReq, token: str = '', expected=Depends(_miscq_expected)):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    _require_stock_document(user, btype, 'change')
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            raise HTTPException(404, '单据不存在')
        result = _save_misc(c, btype, num, req, user, head, expected)
        c.commit()
        return result


def _audit_misc(c, head, status, user, expected):
    _require_stored_stock(user, head['btype'], 'change')
    if status not in ('已审核', '待审核'):
        raise HTTPException(400, '审核状态无效')
    num, kind = head['num'], head['btype']
    direction = 1 if kind == '其它入库' else -1
    old = head['audit'] or '待审核'
    if old not in ('已审核', '待审核') or head['stock_applied'] != int(old == '已审核'):
        raise HTTPException(409, '审核与库存状态不一致，请先核对原单')
    items = _misc_items(c, num)
    if old == '待审核':
        _assert_clear(c, num)
    else:
        _verify_posted(c, num, kind, head['wid'], items, direction)
    if old != status:
        _open_periods(c, head['mdate'])
    user = _stock_actor(c, user, _MISC_KEYS[kind], 'change')
    if old == status:
        return {'ok': 1, 'unchanged': True}
    _check_misc_version(c, user, num, expected)
    if status == '已审核':
        plans.validate(c, None, kind, head['wid'], items)
        _post_document(c, num, kind, head['wid'], head['mdate'], items, direction, user)
    else:
        _undo_document(c, head, kind, items, direction)
    posted = int(status == '已审核')
    c.execute('UPDATE misc_stock SET stock_applied=?,inventory_tracked=?,audit=?,auditor=? WHERE num=?',
              (posted, posted, status, user['realname'] or user['username'], num))
    _log_approval(c, num, kind, '审核' if posted else '反审核', user['username'])
    version = _misc_version(c, user, num)
    c.commit()
    return {'ok': 1, 'expected': version}

@app.post('/api/misc/{btype}/{num}/audit')
def misc_audit(btype: str, num: str, req: dict, token: str = '', expected: str = _BILL_EXPECTED):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    if btype not in ('misc_in', 'misc_out'):
        raise HTTPException(400, '仅其它入库/其它出库使用审核库存')
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            raise HTTPException(404, '单据不存在')
        return _audit_misc(c, head, req.get('status', '已审核'), user, expected)

@app.delete('/api/misc/{btype}/{num}')
def misc_del(btype: str, num: str, token: str = '', expected=Depends(_miscq_expected)):
    user = auth(token)
    info = MISC_TYPES.get(btype)
    if not info: raise HTTPException(400, '未知类型')
    _require_stock_document(user, btype, 'change')
    direction = info[1]
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=? AND btype=?', (num, info[0]))
        if not head:
            c.close(); raise HTTPException(404, '不存在')
        if _ctx_web_user.get():
            _check_pending_delete(head)
            _check_unposted(c, num, head['stock_applied'])
        if btype in ('misc_in', 'misc_out') and (head['audit'] or '已审核') == '已审核':
            c.close(); raise HTTPException(400, '已审核单据请先反审后再删除')
        _open_periods(c, head['mdate'])
        user = _stock_actor(c, user, btype, 'change')
        if btype in ('misc_in', 'misc_out'):
            _check_misc_version(c, user, num, expected)
        elif btype in get_args(DirectMiscType):
            _check_direct_misc(c, user, head, expected)
        plan = plans.lock(c, head['plan_num'])
        cur = c.cursor()
        if btype in ('misc_in', 'misc_out'):
            _check_unposted(c, num, head['stock_applied'])
            _assert_clear(c, num)
        elif head['stock_applied'] == 1:
            _undo_document(c, head, info[0], _misc_items(c, num), direction)
        else:
            raise HTTPException(409, '单据库存状态异常，请核对原单')
        cur.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
        cur.execute('DELETE FROM misc_stock WHERE num=?', (num,))
        plans.refresh(c, plan)
        c.commit(); c.close()
    if btype in get_args(DirectMiscType) and expected is not None:
        return {'ok': 1, 'num': num}
    return {'ok': 1}

class BankAcctReq(BaseModel):
    name: str; balance: Number = 0; stop: int = 0
    person: str = ''; bankname: str = ''; accountno: str = ''; isdefault: int = 0


@contextmanager
def _finance_read(token):
    # 直接下载、后台汇总和 CSV 都可能复用普通列表，导出标记只由服务端传入。
    user = auth(token)
    with closing(db()) as c:
        current = _receipt_actor(c, user)
        if not current['is_admin'] and current['perms'].get('bank') is False:
            raise HTTPException(403, '没有该模块权限: bank')
        if user.get('csv_export') or user.get('file_export'):
            _check_export(current, '')
            current['file_export'] = True
        yield c, current


@app.get('/api/bank/accounts')
def bank_accounts(token: str = ''):
    with _finance_read(token) as (c, user):
        if user.get('file_export'):
            funds.require_menu(user, 'bank_accounts')
        # 单据下拉框仍可选账户，不向没有账户设置权限的人返回账号等资料。
        columns = '*' if user['is_admin'] or user['perms'].get('menu:bank_accounts') is not False else 'name,stop'
        return [dict(r) for r in c.execute('SELECT ' + columns + ' FROM bank_accounts ORDER BY id')]

@app.post('/api/bank/accounts')
def bank_accounts_add(req: BankAcctReq, token: str = ''):
    user = auth(token)
    funds.require_menu(user, 'bank_accounts')
    if not req.name.strip() or req.balance < 0:
        raise HTTPException(400, '账户名不能为空，期初余额不能为负数')
    with DB_LOCK, closing(db()) as c:
        funds.require_menu(_trade_actor(c, user, lock=True), 'bank_accounts')
        data = req.model_dump() | {'name': req.name.strip()}
        inserted = c.execute('INSERT INTO bank_accounts(' + ','.join(data) + ') VALUES(' +
                             ','.join('?' for _ in data) + ') ON CONFLICT(name) DO NOTHING', tuple(data.values()))
        if not inserted.rowcount:
            raise HTTPException(400, '账户名已存在')
        c.commit()
    return {'ok': 1}

@app.put('/api/bank/accounts/{bid}')
def bank_accounts_upd(bid: int, req: BankAcctReq, token: str = ''):
    user = auth(token)
    funds.require_menu(user, 'bank_accounts')
    name = req.name.strip()
    if not name:
        raise HTTPException(400, '账户名不能为空')
    with DB_LOCK, closing(db()) as c:
        funds.require_menu(_trade_actor(c, user, lock=True), 'bank_accounts')
        old = _locked_row(c, 'SELECT name,balance FROM bank_accounts WHERE id=?', (bid,))
        if not old:
            raise HTTPException(404, '账户不存在')
        data = req.model_dump(exclude_unset=True) | {'name': name}
        changed = 'balance' in data and data['balance'] != old['balance']
        if changed and req.balance < 0:
            raise HTTPException(400, '期初余额不能为负数')
        if name != old['name'] or changed:
            if c.execute('SELECT 1 FROM bank_bills WHERE account=? OR account_to=? LIMIT 1',
                         (old['name'], old['name'])).fetchone():
                raise HTTPException(409, '账户已有流水，不可直接改名或修改余额')
            if name != old['name'] and any(c.execute(
                    f'SELECT 1 FROM {table} WHERE {field}=? LIMIT 1', (old['name'],)).fetchone()
                    for table, field in (('income_expense', 'account'), ('sale_orders', 'pay_account'),
                                         ('purchase_orders', 'pay_account'))):
                raise HTTPException(409, '账户已有业务单据，不可直接改名')
            if c.execute('SELECT 1 FROM bank_accounts WHERE name=? AND id<>?', (name, bid)).fetchone():
                raise HTTPException(400, '账户名已存在')
        _dyn_update(c, 'bank_accounts', data, bid)
        c.commit()
    return {'ok': 1}

class BankBillReq(TradeRequest):
    mdate: str; btype: str; account: str; account_to: str = ''
    partner: str = ''; amount: Number; way: str = '现金'; memo: str = ''; keyman: str = ''

BANK_PREFIX = {'收款单': 'SK', '付款单': 'FK', '银行存款': 'CK', '银行取款': 'QK', '银行转账': 'ZZ'}

@app.post('/api/bank/bill')
def bank_bill_add(req: BankBillReq, token: str = ''):
    return _post_funds(req, auth(token), req.btype, BANK_PREFIX)


def _post_funds(req, user, kind, prefixes, *, partner_only=False):
    if kind not in prefixes:
        raise HTTPException(400, '未知资金单据类型')
    funds.require(user, kind, 'write')
    funds.positive(req.amount)
    if kind in ('收款单', '付款单', '预收款', '预付款') and not req.partner.strip():
        raise HTTPException(400, '请选择往来单位')
    with DB_LOCK, closing(db()) as c:
        actor = _trade_maker(c, user, req.mdate)
        funds.require(actor, kind, 'write')
        entry = funds.bank_entry(req, kind, actor, partner_only=partner_only)
        if req.request_id:
            existing = funds.claim(c, actor, kind, req.request_id, entry)
            if existing:
                return existing
        _open_periods(c, req.mdate)
        num = _reserve_number(c, prefixes[kind])
        funds.record(c, actor, kind, req, entry, num)
        c.commit()
    return {'num': num}


@app.get('/api/bank/receipt')
def bank_receipt(btype: str, request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return funds.receipt(c, _receipt_actor(c, user), btype, request_id)


@app.get('/api/bank/bills')
def bank_bills(btype: str = '', token: str = ''):
    with _finance_read(token) as (c, user):
        if btype in BANK_PREFIX:
            funds.require(user, btype)
        else:
            funds.require_menu(user, 'bank_flow')
            if btype in PREPAID_PREFIX:
                funds.require(user, btype)
        if btype:
            scope, args = funds.document_filter(user, btype)
            sql = f'SELECT * FROM bank_bills WHERE btype=? AND {scope} ORDER BY makedate DESC,num DESC'
            return [dict(r) for r in c.execute(sql, (btype, *args))]
        # 旧版全表还包含未入账户的原单，不能删行后冒充完整银行流水。
        if partners.restricted(c, user):
            raise HTTPException(403, '已限定可接洽客户，请分单据类型查询或使用银行流水账')
        return [dict(r) for r in c.execute('SELECT * FROM bank_bills ORDER BY makedate DESC,num DESC')]


def _fund_action_actor(c, user, row, kind):
    # 原单、期间、操作员依次加锁。等待期间可能已撤权、停用或换成同名账号。
    actor = _trade_maker(c, user, row['mdate'] or '')
    funds.require(actor, kind)
    funds.require(actor, kind, 'write')
    if kind in ('收款单', '预收款'):
        partners.check_contact(c, actor, row['partner'])
    _open_periods(c, row['mdate'])
    return actor


@app.delete('/api/bank/bill/{num}')
def bank_bill_del(num: str, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT * FROM bank_bills WHERE num=?', (num,))
        if not row:
            c.close(); raise HTTPException(404, '不存在')
        if row['btype'] not in BANK_PREFIX:
            raise HTTPException(409, '请从原业务单据删除此流水')
        actor = _fund_action_actor(c, user, row, row['btype'])
        _check_pending_delete(row)
        funds.verify_recorded(c, num, deleting=True)
        if row['btype'] in ('收款单', '付款单'):
            table = 'customers' if row['btype'] == '收款单' else 'suppliers'
            partners.lock_reversal(c, actor, table, row['partner'])
            c.execute('UPDATE ' + table + ' SET money=jxc_add(money,?) WHERE name=?', (row['amount'], row['partner']))
        if row['account'] or row['btype'] not in ('收款单', '付款单'):
            funds.post(c, row['btype'], row['amount'], row['account'], row['account_to'], reverse=True)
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
        if 'partner' not in {r[1] for r in c.execute('PRAGMA table_info(misc_stock)')}:
            c.execute("ALTER TABLE misc_stock ADD COLUMN partner TEXT DEFAULT ''")
        c.commit(); c.close()


# ---------- 销售报价单 ----------
@app.get('/api/quote')
def quote_list(token: str = ''):
    return _porder_list('quote', token)

@app.get('/api/quote/receipt')
def quote_creation_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    return _lookup_order_creation('quote', request_id, token)

@app.get('/api/quote/{num}')
def quote_detail(num: str, token: str = ''):
    return _porder_detail('quote', num, token)

@app.post('/api/quote')
def quote_add(req: QuoteReq, token: str = ''):
    return _porder_add('quote', req, auth(token))

@app.delete('/api/quote/{num}')
def quote_del(num: str, token: str = ''):
    return _porder_del('quote', num, token)

@app.post('/api/quote/tosale')
def quote_tosale(req: ToBillReq, token: str = ''):
    return _convert_order('quote', req, auth(token))

# ---------- 客户协议价 ----------
class CustPriceReq(BaseModel, extra='forbid'):
    customer: str; pid: StockId; price: Number


_CUSTOMER_ITEMS = {'custprice': ('customer_prices', 'price'), 'partno': ('customer_partno', 'partno')}
_CustomerItemId = Annotated[int, Field(gt=0, le=2**63-1)]


def _customer_item_review(user, key, row):
    data = dict(row)
    fields = [key, user['job_epoch'], user['id'], data.pop('customer_id'), data]
    data['expected'] = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    return data


def _customer_pair(c, user, key, customer, pid):
    partners.check_contact(c, user, customer)
    table, field = _CUSTOMER_ITEMS[key]
    row = c.execute(f'SELECT a.id AS customer_id,a.name AS customer,p.id AS pid,p.code,p.name,i.id,i.{field} '
                    f'FROM customers a CROSS JOIN products p LEFT JOIN {table} i ON i.customer=a.name AND i.pid=p.id '
                    'WHERE a.name=? AND p.id=? AND COALESCE(a.stop,0)=0 AND COALESCE(p.stop,0)=0',
                    (customer, pid)).fetchone()
    if not row:
        raise HTTPException(409, '客户或商品已变化，请刷新后重新选择')
    return _customer_item_review(user, key, row)


def _customer_item_rows(c, user, key, *, review, customer='', item_id=None):
    table, field = _CUSTOMER_ITEMS[key]
    where, args = partners.customer_filter(user, 'i.customer')
    if customer:
        where += ' AND i.customer=?'
        args += (customer,)
    if item_id is not None:
        where += ' AND i.id=?'
        args += (item_id,)
    extra = ',a.id AS customer_id' if review else ''
    join = 'LEFT JOIN customers a ON a.name=i.customer ' if review else ''
    product_join = 'LEFT JOIN' if item_id is not None else 'JOIN'
    sql = (f'SELECT i.id,i.customer,i.pid,p.code,p.name,i.{field}{extra} FROM {table} i '
           f'{product_join} products p ON p.id=i.pid {join}WHERE {where} ORDER BY i.customer,p.code')
    return [_customer_item_review(user, key, row) if review else dict(row) for row in c.execute(sql, args)]


def _customer_items(user, key, customer, review, pid):
    with closing(db()) as c:
        current = _partner_reader(c, user, key)
        if review and pid is not None:
            return _customer_pair(c, current, key, customer, pid)
        return _customer_item_rows(c, current, key, review=review, customer=customer)


def _save_customer_item(user, key, req, request):
    partners.check_menu(user, key)
    table, field = _CUSTOMER_ITEMS[key]
    value = getattr(req, field)
    if key == 'custprice' and value < 0:
        raise HTTPException(400, '协议价不能为负数')
    if key == 'partno' and not value.strip():
        raise HTTPException(400, '客户料号不能为空，请填写料号或删除已有记录')
    with DB_LOCK, closing(db()) as c:
        user = _partner_writer(c, user, key)
        partners.entry(c, user, 'customers', req.customer, required=True)
        # 首次新增还没有资料行可锁。保存和删除均先锁商品，再核对原值。
        catalog.products(c, [req.pid], exclusive=True)
        pair = _customer_pair(c, user, key, req.customer, req.pid)
        _check_web_review(request, pair['expected'], '客户、商品或原记录')
        c.execute(f'INSERT INTO {table}(customer,pid,{field}) VALUES(?,?,?) '
                  f'ON CONFLICT(customer,pid) DO UPDATE SET {field}=excluded.{field}',
                  (req.customer, req.pid, value))
        c.commit()
    return {'ok': 1}


def _delete_customer_item(user, key, item_id, request):
    partners.check_menu(user, key)
    table, _ = _CUSTOMER_ITEMS[key]
    with DB_LOCK, closing(db()) as c:
        user = _partner_writer(c, user, key)
        where, args = partners.customer_filter(user, 'i.customer')
        item = c.execute(f'SELECT i.pid FROM {table} i WHERE i.id=? AND {where}', (item_id, *args)).fetchone()
        if not item:
            raise HTTPException(404, '资料不存在或未授权')
        # 停用商品和旧库中已无商品的孤立记录仍允许清理。
        _locked_row(c, 'SELECT id FROM products WHERE id=?', (item['pid'],))
        rows = _customer_item_rows(c, user, key, review=True, item_id=item_id)
        if not rows or rows[0]['pid'] != item['pid']:
            raise HTTPException(409, '原记录已变化，请刷新后核对')
        _check_web_review(request, rows[0]['expected'], '客户、商品或原记录')
        if c.execute(f'DELETE FROM {table} WHERE id=?', (item_id,)).rowcount != 1:
            raise HTTPException(409, '原记录已被删除，请刷新后核对')
        c.commit()
    return {'ok': 1}


@app.get('/api/custprice')
def custprice_list(customer: str = '', token: str = '', review: bool = False, pid: int | None = Query(None, gt=0, le=2**63-1)):
    return _customer_items(auth(token), 'custprice', customer, review, pid)

@app.post('/api/custprice')
def custprice_set(req: CustPriceReq, token: str = '', request: Request = None):
    return _save_customer_item(auth(token), 'custprice', req, request)

@app.delete('/api/custprice/{cid}')
def custprice_del(cid: _CustomerItemId, token: str = '', request: Request = None):
    return _delete_customer_item(auth(token), 'custprice', cid, request)

# 报价/订单自动使用客户协议价
@app.get('/api/custprice/get')
def custprice_get(customer: str, pid: _CustomerItemId, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        current = _partner_reader(c, user, 'custprice')
        where, args = partners.customer_filter(current, 'customer')
        row = c.execute(f'SELECT price FROM customer_prices WHERE customer=? AND pid=? AND {where}',
                        (customer, pid, *args)).fetchone()
    return {'price': row['price'] if row else None}

# ---------- 材料领用计划 ----------
class MatPlanReq(TradeRequest):
    mdate: str
    wid: StockId
    pid: StockId
    qty: Number
    memo: str = ''


def _plan_creation(c, num, operator, request_id):
    # 领料、退料、入库会改变计划状态。仅核对建单时固化的用料，不重算当前 BOM 或库存。
    head = c.execute('SELECT num,mdate,wid,pid,plan_qty,memo,operator,makedate FROM material_plans '
                     'WHERE num=? AND operator=?', (num, operator)).fetchone()
    lines = [dict(r) for r in c.execute('SELECT id,pid,pcode,pname,qty,stock_qty,sort FROM material_plan_items '
                                        'WHERE num=? ORDER BY id', (num,))]
    if not head or not lines:
        raise HTTPException(409, '原材料领用计划已删除或不完整，请核对计划列表')
    revision = hashlib.sha256(json.dumps([dict(head), lines], sort_keys=True).encode()).hexdigest()
    result = dict(kind='matplan', request_id=request_id, num=num, materials=len(lines), mdate=head['mdate'],
                  wid=head['wid'], pid=head['pid'], qty=head['plan_qty'], memo=head['memo'])
    return result, revision


def _plan_receipt(c, user, request_id, digest=None):
    num, operator, revision = _saved_stock_request(c, user, 'matplan', request_id, digest, '材料领用计划')
    result, actual = _plan_creation(c, num, operator, request_id)
    if revision != actual:
        raise HTTPException(409, '材料领用计划或用料明细已变更，请核对原计划')
    return dict(result, replayed=True)


@app.get('/api/matplan/receipt')
def matplan_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _plan_receipt(c, user, request_id)


@app.post('/api/matplan')
def matplan_add(req: MatPlanReq, token: str = ''):
    user = auth(token)
    _require_stock_document(user, 'matplan', 'create')
    order_flow.validate_date(req.mdate)
    if not math.isfinite(req.qty) or req.qty <= 0:
        raise HTTPException(400, '生产数量必须大于零')
    with DB_LOCK, closing(db()) as c:
        try:
            if req.request_id:
                payload = req.model_dump(exclude={'request_id'})
                digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
                if not _claim_stock_request(c, user, 'matplan', req.request_id, digest):
                    return _plan_receipt(c, user, req.request_id, digest)
            user = _stock_actor(c, user, 'matplan', 'create')
            num = _reserve_number(c, 'JH')
            catalog.warehouses(c, req.wid)
            bom = c.execute('SELECT b.mid,b.qty,COALESCE(s.qty,0) AS stock_qty FROM boms b '
                            'LEFT JOIN stock s ON s.pid=b.mid AND s.wid=? WHERE b.pid=? ORDER BY b.id',
                            (req.wid, req.pid)).fetchall()
            if not bom:
                raise HTTPException(400, '该成品没有BOM, 请先在产品BOM管理里设置')
            products = catalog.products(c, {req.pid} | {b['mid'] for b in bom})
            items = []
            for b in bom:
                need = bill_amount.line(b['qty'], req.qty)
                if b['mid'] == req.pid or not math.isfinite(need) or need <= 0:
                    raise HTTPException(400, '请核对 BOM 用量')
                product = products[b['mid']]
                items.append((num, b['mid'], need, b['stock_qty'], product['code'], product['name']))
            c.execute('INSERT INTO material_plans(num,mdate,wid,pid,plan_qty,memo,operator) VALUES(?,?,?,?,?,?,?)',
                      (num, req.mdate, req.wid, req.pid, req.qty, req.memo, user['username']))
            c.executemany('INSERT INTO material_plan_items(num,pid,qty,stock_qty,pcode,pname) VALUES(?,?,?,?,?,?)',
                          items)
            result = {'num': num, 'materials': len(bom)}
            if req.request_id:
                result, revision = _plan_creation(c, num, user['username'], req.request_id)
                _store_stock_request(c, user, 'matplan', req.request_id, num, digest + ':' + revision)
            c.commit()
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, str(e))
    return result

@app.get('/api/matplan/options')
def matplan_options(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _stock_reader(c, user)
        if not any(mobile_access.can_fill_form(user['rights'], key, user['production'])
                   for key in (*access.TYPES, 'scrt')):
            raise HTTPException(403, '没有使用材料计划的权限')
        return plans.choices(c)


def _may_delete_plan(user, plan):
    # Both callers already checked plan query permission.
    return user['is_admin'] or (plan['operator'] == user['username'] and
                                _stock_document_rights(user, 'matplan')[1])


def _plan_delete_stamp(user, plan):
    fields = ('num', 'mdate', 'wid', 'pid', 'plan_qty', 'status', 'memo', 'operator', 'makedate')
    stamp = ['delete-plan', user['job_epoch'], user['id'], *(plan[k] for k in fields)]
    return hashlib.sha256(json.dumps(stamp).encode()).hexdigest()


@app.get('/api/matplan')
def matplan_list(token: str = '', review: bool = False, workspace: Literal['', 'entry', 'query'] = ''):
    user = auth(token)
    entry = workspace == 'entry' and not user.get('csv_export')
    links = (',EXISTS(SELECT 1 FROM productions WHERE plan_num=m.num) OR '
             'EXISTS(SELECT 1 FROM misc_stock WHERE plan_num=m.num) AS linked' if review else '')
    with closing(db()) as c:
        user = _stock_reader(c, user)
        can_read, can_create = _stock_document_rights(user, 'matplan')
        # 只可开单的用户仍能填写计划，但不加载历史或返回计划操作权限。
        if entry and can_create and not can_read:
            return dict(rows=[], can_read=False, can_create=True, can_convert=False, can_export=False)
        _require_stock_document(user, 'matplan')
        rows = [dict(r) for r in c.execute(f'SELECT m.*,p.name AS pname,w.name AS warehouse{links} FROM material_plans m '
                                           'LEFT JOIN products p ON p.id=m.pid LEFT JOIN warehouses w ON w.id=m.wid '
                                           'ORDER BY m.makedate DESC,m.num DESC')]
    if review:
        for row in rows:
            if not row.pop('linked') and row['status'] == '待领料' and _may_delete_plan(user, row):
                row['expected'] = _plan_delete_stamp(user, row)
    if workspace:
        try:
            _check_export(user, 'report2:matplan')
            can_export = True
        except HTTPException as exc:
            if exc.status_code != 403:
                raise
            can_export = False
        return dict(rows=rows, can_read=True, can_create=can_create,
                    can_convert=user['production']['prod_out']['create'], can_export=can_export)
    return rows

@app.get('/api/matplan/{num}')
def matplan_detail(num: str, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _stock_reader(c, user, 'matplan')
        head = c.execute('SELECT * FROM material_plans WHERE num=?', (num,)).fetchone()
        if not head:
            raise HTTPException(404, '不存在')
        data = plans.summary(c, head)
        scope, args = access.condition(user)
        permitted = {r[0] for r in c.execute('SELECT pr.num FROM productions pr WHERE pr.plan_num=? AND ' + scope,
                                            [num, *args])}
    if not user['rights'].get('stock', {}).get('read'):
        for item in data['items']:
            item['stock_qty'] = None
    returns = user['rights'].get('scrt', {}).get('read')
    data['documents'] = [d for d in data['documents'] if
                         (d['kind'] in access.KEYS and d['num'] in permitted) or
                         (d['kind'] == '生产退料' and returns)]
    return {'head': dict(head), 'can_link': bool(user['is_admin']), **data}

@app.delete('/api/matplan/{num}')
def matplan_del(num: str, token: str = '', request: Request = None):
    user = auth(token)
    _require_stock_document(user, 'matplan', 'change')
    with DB_LOCK, closing(db()) as c:
        # 与计划转领料、生产退料保持相同锁顺序：账号在计划之前。
        actor = _stock_actor(c, user, 'matplan', 'change')
        plan = plans.lock(c, num)
        if not plan or plan['num'] != num:
            raise HTTPException(404, '材料领用计划不存在')
        if not _may_delete_plan(actor, plan):
            raise HTTPException(403, '仅制单人或管理员可以删除材料领用计划')
        if plan['status'] != '待领料' or plans.linked(c, num):
            raise HTTPException(409, '已有业务单据的计划不能删除')
        _check_web_review(request, _plan_delete_stamp(actor, plan), '材料领用计划')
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
    user = auth(token)
    _require_stock_document(user, 'matplan')
    result = _submit_issue(user, dict(req), 'plan')
    if req.request_id:
        # 新建和重试均已核对请求内容，不改写旧版保存的回执。
        return dict(result, request_id=req.request_id, plan_num=req.num.strip())
    return result


class LinkIssue(BaseModel):
    issue_num: str


@app.post('/api/matplan/{num}/link')
def link_issue(num: str, req: LinkIssue, token: str = ''):
    user = auth(token)
    if not user['is_admin']:
        raise HTTPException(403, '请由管理员核对并关联已有领料单')
    issue = req.issue_num.strip()
    with DB_LOCK, closing(db()) as c:
        rows = _locked_production(c, issue)
        _open_periods(c, rows[0]['mdate'])
        user = _inventory_actor(c, user)
        if not user['is_admin']:
            raise HTTPException(403, '请由管理员核对并关联已有领料单')
        plan = plans.lock(c, num)
        if not plan or any(r['ptype'] != '生产领料' or r['audit'] != '已审核' or not r['stock_applied']
                           or r['plan_num'] or r['wid'] != plan['wid'] for r in rows):
            raise HTTPException(409, '请选择同仓库、已审核且未关联的生产领料单')
        expected = Counter(('生产领料', r['pid'], r['wid'], r['qty'], -1) for r in rows)
        if Counter(_receipt_moves(c, issue)) != expected:
            raise HTTPException(409, '该领料单与库存流水不一致，不能关联')
        plans.validate(c, plan, '生产领料', plan['wid'], rows)
        c.execute('UPDATE productions SET plan_num=? WHERE num=?', (plan['num'], issue))
        c.execute('INSERT INTO production_audit_logs(num,action,from_status,to_status,username,realname,memo,created_at) '
                  'VALUES(?,?,?,?,?,?,?,?)', (issue, '关联计划', '已审核', '已审核', user['username'],
                  user.get('realname') or user['username'], plan['num'], datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        plans.refresh(c, plan)
        c.commit()
    return {'ok': 1}

# ---------- 委外加工(复用misc_stock体系) ----------
MISC_TYPES['wailiao'] = ('委外加工领料', -1)
MISC_TYPES['watui'] = ('委外加工退料', +1)
MISC_TYPES['wairu'] = ('委外加工入库', +1)
_WEB_MISC = {'check': '盘点', 'transfer': '调拨', **{k: v[0] for k, v in MISC_TYPES.items()}}
_MISC_KEYS = {name: key for key, name in _WEB_MISC.items()}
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


# ---------- 往来账务(单据流水+滚动余额) ----------
@app.get('/api/finance/flow')
def finance_flow(kind: str, partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_report(user, kind, 'flow')
        return trade_ledger.flow(c, kind, partner, d1, d2)

@app.get('/api/finance/summary')
def finance_summary(kind: str, token: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_report(user, kind, 'summary')
        return [dict(partner=x['partner'], total_bills=x['payable'], paid=x['paid'], balance=x['owed'])
                for x in trade_ledger.summary(c, kind, d1, d2, include_empty=True)]

# ---------- 发票管理 ----------
class InvoiceReq(TradeRequest):
    mdate: str; itype: str; partner: str; amount: Number
    billnum: str = ''; invoicenum: str = ''; memo: str = ''


@app.get('/api/invoices')
def invoice_list(itype: str = '', partner: str = '', token: str = ''):
    with _finance_read(token) as (c, user):
        for kind in ([itype] if itype else invoicing.PREFIX):
            invoicing.require(user, kind, 'read')
        scope, values = partners.customer_filter(user, 'partner')
        sql = f"SELECT * FROM invoices WHERE (itype='供应商发票' OR (itype='客户发票' AND {scope}))"
        args = list(values)
        if itype:
            sql += ' AND itype=?'; args.append(itype)
        if partner:
            sql += ' AND partner=?'; args.append(partner)
        return [dict(r) for r in c.execute(sql + ' ORDER BY makedate DESC,num DESC', args)]


@app.get('/api/invoices/receipt')
def invoice_receipt(itype: str, request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return invoicing.receipt(c, _receipt_actor(c, user), itype, request_id)


@app.post('/api/invoices')
def invoice_add(req: InvoiceReq, token: str = ''):
    user = auth(token)
    source = req.billnum.strip()
    invoicing.require(user, req.itype, 'write', linked=bool(source))
    funds.positive(req.amount)
    if len(req.mdate) != 10:
        raise HTTPException(400, '开票日期格式应为 YYYY-MM-DD')
    with DB_LOCK, closing(db()) as c:
        # 和修改、审批使用同一顺序：先锁原单，再锁开票期间和账号。允许当期补开已结账原单。
        head = _lock_bill(c, invoicing.SOURCE[req.itype], source) if source else None
        actor = _trade_maker(c, user, req.mdate)
        invoicing.require(actor, req.itype, 'write', linked=bool(source))
        if head and req.itype == '客户发票':
            partners.check_contact(c, actor, head['customer'])
        entry = dict(mdate=req.mdate, itype=req.itype, amount=req.amount, partner=req.partner, billnum=source,
                     invoicenum=req.invoicenum.strip(), memo=req.memo, operator=actor['username'])
        if req.request_id:
            saved = invoicing.claim(c, actor, req.request_id, entry)
            if saved:
                return saved
        _open_periods(c, req.mdate)
        invoicing.validate(c, actor, entry, head)
        num = _reserve_number(c, invoicing.PREFIX[req.itype])
        invoicing.record(c, actor, req.request_id, entry, num)
        c.commit()
    return {'num': num}

@app.delete('/api/invoices/{num}')
def invoice_del(num: str, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        row = _locked_row(c, 'SELECT * FROM invoices WHERE num=?', (num,))
        if not row:
            raise HTTPException(404, '发票不存在')
        actor = _trade_maker(c, user, row['mdate'] or '')
        invoicing.require(actor, row['itype'], 'read')
        invoicing.require(actor, row['itype'], 'write')
        if row['itype'] == '客户发票':
            partners.check_contact(c, actor, row['partner'])
        _open_periods(c, row['mdate'])
        invoicing.invalidate(c, row)
        c.execute('DELETE FROM invoices WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}

# ---------- 收入/支出管理 ----------
class IEItem(TradeRequest):
    mdate: str; ietype: str; category: str = ''; account: str = '';
    amount: Number; way: str = '现金'; memo: str = ''; keyman: str = ''

IE_PREFIX = {'收入': 'SR', '支出': 'ZC'}
PREPAID_PREFIX = {'预收款': 'YS', '预付款': 'YF'}


def _ie_read(user, ietype):
    if ietype and ietype not in IE_PREFIX:
        raise HTTPException(400, '未知收支类型')
    for kind in ([ietype] if ietype else IE_PREFIX):
        funds.require(user, kind)


def _locked_fund(c, user, num, *, prepaid, mobile_key=None):
    table, field, types = (('bank_bills', 'btype', PREPAID_PREFIX) if prepaid else
                           ('income_expense', 'ietype', IE_PREFIX))
    row = _locked_row(c, f'SELECT * FROM {table} WHERE num=?', (num,))
    if not row or row[field] not in types or (mobile_key and funds.FUNDS[row[field]] != mobile_key):
        raise HTTPException(404, '单据不存在或类型不匹配')
    return row, _fund_action_actor(c, user, row, row[field])


@app.get('/api/income_expense')
def ie_list(ietype: str = '', token: str = '', pending: bool = False):
    sql = f'SELECT doc.*, {period_read.column()} FROM income_expense doc WHERE 1=1'
    args = []
    if ietype:
        sql += ' AND ietype=?'
        args.append(ietype)
    if pending:
        sql += ' AND ' + period_read.pending()
    with _finance_read(token) as (c, user):
        _ie_read(user, ietype)
        return [period_read.record(r) for r in c.execute(sql + ' ORDER BY makedate DESC', args)]

@app.post('/api/income_expense')
def ie_add(req: IEItem, token: str = ''):
    return _post_funds(req, auth(token), req.ietype, IE_PREFIX)

@app.delete('/api/income_expense/{num}')
def ie_del(num: str, token: str = ''):
    return _delete_income_expense(auth(token), num)


def _delete_income_expense(user, num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        row, _ = _locked_fund(c, user, num, prepaid=False, mobile_key=mobile_key)
        _check_pending_delete(row)
        kind = '银行' + row['ietype']
        mirror = _locked_row(c, 'SELECT * FROM bank_bills WHERE num=?', (num,))
        if bool(row['account']) != bool(mirror) or (mirror and (
                mirror['btype'] != kind or any(mirror[k] != row[k] for k in ('account', 'mdate', 'amount')))):
            raise HTTPException(409, '收支单与银行流水不符，请先核对原单')
        funds.verify_recorded(c, num, deleting=True)
        if row['account']:
            funds.post(c, kind, row['amount'], row['account'], reverse=True)
            c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        c.execute('DELETE FROM income_expense WHERE num=?', (num,))
        c.commit()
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

_TRADE_REPORTS = {
    'sale_quote': 'quote', 'sale_order': 'sale_order', 'purchase_order': 'purchase_order',
    'sale_out': 'sale', 'purchase_in': 'purchase',
}
_CUSTOMER_REPORTS = {'sale_quote', 'sale_order', 'sale_out'}


_STOCK_REPORT_PAGES = {'diaobo': 'transfer', 'pandian': 'check', 'baoyi': 'baoyi', 'baosun': 'baosun',
                       'misc_in': 'misc_in', 'misc_out': 'misc_out'}
_REPORT_TYPES = {*BILL_REPORTS, *MISC_REPORTS, 'diaobo', 'pandian', 'inout_summary', 'shoufacun', 'jingying', 'matplan'}


def _require_report2(user, rtype):
    if rtype not in _REPORT_TYPES:
        raise HTTPException(400, '不支持该报表')
    _require_report_menu(user, 'r2_' + rtype)
    key = _TRADE_REPORTS.get(rtype)
    if key and not user['rights'].get(key, {}).get('read'):
        raise HTTPException(403, '没有来源单据的查询权限')
    if rtype in _STOCK_QUERY_MENUS or rtype in _STOCK_REPORT_PAGES:
        _require_stock_document(user, _STOCK_REPORT_PAGES.get(rtype, rtype))
    if rtype in ('inout_summary', 'shoufacun') and not user['is_admin'] and user['perms'].get('stock') is False:
        raise HTTPException(403, '没有该库存查询权限')
    _production_report_key(user, rtype)


def _production_report_key(user, rtype):
    key = {'production_out': 'prod_out', 'production_in': 'prod_in'}.get(rtype)
    if key and not user['production'][key]['read']:
        raise HTTPException(403, '没有该生产报表的查看权限')
    return key


@_rows_api('/api/report2/{rtype}')
def report2(rtype: str, token: str = '', d1: str = '', d2: str = ''):
    return _report_result(token, 'report2:' + rtype, d1, d2,
                          lambda c, user: _report_rows(c, rtype, d1, d2, user))


def _report_rows(c, rtype, d1, d2, user):
    def dated(sql, field='mdate', args=(), scope=''):
        # 仅使用下方固定的单据 SQL 与日期字段，筛选值单独绑定。
        head, sep, order = sql.rpartition(' ORDER BY ')
        if not sep:
            raise ValueError('报表缺少排序规则')
        params = list(args)
        if scope:
            head += (' AND ' if ' WHERE ' in head else ' WHERE ') + scope
        for op, day in (('>=', d1), ('<=', d2)):
            if day:
                head += (' AND ' if ' WHERE ' in head else ' WHERE ') + f'substr({field},1,10){op}?'
                params.append(day)
        return [dict(r) for r in c.execute(head + sep + order, params)]

    rows, cols, title = [], [], rtype
    if rtype in BILL_REPORTS:
        title, sql, cols = BILL_REPORTS[rtype]
        key = _production_report_key(user, rtype)
        if key:
            scope, args = access.condition(user, key)
            rows = dated(sql + ' WHERE ' + scope + ' ORDER BY pr.makedate DESC, pr.id', 'pr.mdate', args)
        elif rtype in _CUSTOMER_REPORTS:
            scope, args = partners.customer_filter(user, 'o.customer')
            rows = dated(sql, 'o.mdate', args, scope)
        else:
            rows = dated(sql, 'o.mdate')
    elif rtype in MISC_REPORTS:
        title = MISC_REPORTS[rtype]
        rows = dated("""SELECT ms.num AS "单号", ms.mdate AS "日期", w.name AS "仓库",
                       ms.reason AS "事由", ms.total AS "金额", ms.operator AS "操作员"
                       FROM misc_stock ms LEFT JOIN warehouses w ON ms.wid=w.id WHERE ms.btype=? ORDER BY ms.makedate DESC""",
                     'ms.mdate', (MISC_TYPES[rtype][0],))
        cols = ['单号', '日期', '仓库', '事由', '金额', '操作员']
    elif rtype == 'diaobo':
        title = '调拨报表'
        rows = dated("""SELECT m.billnum AS num, m.mdate, m.pid, COALESCE(src.name,'') AS from_warehouse,
                       COALESCE(dst.name,'') AS to_warehouse, m.qty, m.operator, ms.keyman
                       FROM stock_moves m LEFT JOIN misc_stock ms ON ms.num=m.billnum
                       LEFT JOIN warehouses src ON src.id=ms.wid_from LEFT JOIN warehouses dst ON dst.id=m.wid
                       WHERE m.btype='库存调拨' AND m.direction>0 ORDER BY m.mdate DESC,m.id DESC""", 'm.mdate')
        cols = ['单号', '日期', '商品ID', '调出仓库', '调入仓库', '数量', '操作员', '经手人']
    elif rtype == 'pandian':
        title = '盘点报表'
        rows = dated("""SELECT o.num, o.mdate, COALESCE(w.name,'') AS warehouse, o.total, o.operator
                       FROM purchase_orders o LEFT JOIN warehouses w ON w.id=o.wid WHERE o.num LIKE 'PD%' ORDER BY o.makedate DESC""", 'o.mdate')
        cols = ['单号', '日期', '仓库', '金额', '操作员']
    elif rtype == 'inout_summary':
        title = '出入库汇总'
        rows = inventory_reports.inout(c, d1, d2)
        cols = ['编码', '商品', '单位', '入库数量', '出库数量']
    elif rtype == 'shoufacun':
        title = '收发存报表'
        rows = inventory_reports.period(c, d1, d2)
        cols = ['编码', '商品', '单位', '期初', '本期收入', '本期发出', '期末结存']
    elif rtype == 'jingying':
        title = '经营分析'
        conds, args = ['1=1'], []
        if d1: conds.append('mdate>=?'); args.append(d1)
        if d2: conds.append('mdate<=?'); args.append(d2)
        w = ' AND '.join(conds)
        sale = c.execute('SELECT COALESCE(jxc_sum(total),0) FROM trade_sales WHERE ' + w, args).fetchone()[0]
        purchase = c.execute('SELECT COALESCE(jxc_sum(total),0) FROM trade_purchases WHERE ' + w, args).fetchone()[0]
        income = c.execute("SELECT COALESCE(jxc_sum(amount),0) FROM income_expense WHERE ietype='收入' AND " + w, args).fetchone()[0]
        expense = c.execute("SELECT COALESCE(jxc_sum(amount),0) FROM income_expense WHERE ietype='支出' AND " + w, args).fetchone()[0]
        profit = profit_reports.gross(c, d1, d2)
        rows = [{'item': '销售额', 'amount': sale}, {'item': '销售毛利', 'amount': profit},
                {'item': '采购额', 'amount': purchase}, {'item': '其它收入', 'amount': income},
                {'item': '费用支出', 'amount': expense},
                {'item': '净利(毛利+收入-费用)', 'amount': bill_amount.money_sum(profit, income, -expense)}]
        cols = ['项目', '金额']
    elif rtype == 'matplan':
        title = '材料领用计划报表'
        rows = dated('SELECT num, mdate, pid, plan_qty, status, memo, operator FROM material_plans ORDER BY makedate DESC')
        cols = ['计划单号', '日期', '成品ID', '计划数量', '状态', '备注', '操作员']
    if rtype == 'production_out':
        dept_map = {int(r['id']): r['name'] for r in c.execute('SELECT id,name FROM departments')}
        for r in rows:
            dv = r.get('部门')
            if dv is not None and str(dv).strip().isdigit() and int(dv) in dept_map:
                r['部门'] = dept_map[int(dv)]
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
def _recent_sales(c, user):
    sale = user['rights'].get('sale', {}).get('read')
    returns = user['rights'].get('sale_return', {}).get('read')
    if not sale and not returns:
        return []
    scope, args = partners.customer_filter(user, 'customer')
    if not sale:
        scope += " AND num LIKE 'XT%'"
    elif not returns:
        scope += " AND num NOT LIKE 'XT%'"
    return [dict(r) for r in c.execute(
        f'SELECT num,mdate,customer,total,operator FROM trade_sales WHERE {scope} ORDER BY makedate DESC,num DESC LIMIT 8', args)]


@app.get('/api/dashboard')
def dashboard(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _report_reader(c, user, 'dashboard')
        today = datetime.now().strftime('%Y-%m-%d')
        month = today[:8] + '01'
        d = {}
        month_end = profit_reports.month_after(today[:7])
        sales = c.execute("""SELECT COALESCE(jxc_sum(CASE WHEN substr(mdate,1,10)=? THEN total END),0) AS today_sale,
                                    COALESCE(jxc_sum(total),0) AS month_sale,
                                    COUNT(CASE WHEN substr(mdate,1,10)=? THEN 1 END) AS today_bills
                               FROM trade_sales WHERE mdate>=? AND mdate<?""", (today, today, month, month_end)).fetchone()
        d.update(dict(sales))
        d['month_profit'] = profit_reports.gross(c, month, month_end, exclusive_end=True)
        d['receivable'] = c.execute('SELECT COALESCE(jxc_sum(money),0) FROM customers').fetchone()[0]
        d['payable'] = c.execute('SELECT COALESCE(jxc_sum(money),0) FROM suppliers').fetchone()[0]
        d['stock_value'] = transfer_cost.total(c, cost_method_get(c))
        d['cash_total'] = c.execute('SELECT COALESCE(jxc_sum(balance),0) FROM bank_accounts').fetchone()[0]
        d['low_stock'] = [dict(r) for r in c.execute('SELECT p.code, p.name, COALESCE(jxc_sum(s.qty),0) AS qty FROM products p LEFT JOIN stock s ON s.pid=p.id WHERE p.stop=0 GROUP BY p.id HAVING COALESCE(jxc_sum(s.qty),0) <= 5 ORDER BY COALESCE(jxc_sum(s.qty),0) LIMIT 10')]
        d['recent_bills'] = _recent_sales(c, user)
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
    idcard: str = ''; ticheng: Number = 0; inservice: int = 1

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
        _dyn_insert(c, 'staff', req.model_dump())
        c.commit(); c.close()
    return {'ok': 1}

@app.put('/api/staff/{sid}')
def staff_upd(sid: int, req: StaffReq, token: str = ''):
    auth(token)
    with DB_LOCK:
        c = db()
        _dyn_update(c, 'staff', req.model_dump(), sid)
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

_PERSONAL_KEYS = {'ui_theme', 'ui_default_wid', 'ui_home_tabs'}
_GOAL_KEYS = {'dash_goal_sale', 'dash_goal_profit', 'dash_goal_purchase'}
_SMS_CONFIG = {'sms_provider', 'sms_key', 'sms_secret', 'sms_sign'}
_CONFIG_GROUPS = {
    'general': {'sys_print_copies', 'sys_bill_rows', 'sys_bill_prefix_sale', 'sys_bill_prefix_purchase',
                'sys_auto_pym', 'sys_warn_days'},
    'express': {'express_list'},
    'personal': _PERSONAL_KEYS,
    'dashboard': _GOAL_KEYS,
    'sms': {'sms_last_to', 'sms_last_content'},
}


def _config_keys(user, *, writing=False):
    keys = set()
    for menu, fields in _CONFIG_GROUPS.items():
        if menu == 'sms' and not writing:
            continue
        if not user['is_admin']:
            module = {'dashboard': 'reports', 'sms': 'admin'}.get(menu)
            if user['perms'].get('menu:' + menu) is False or (module and user['perms'].get(module) is False):
                continue
        keys.update(fields)
    if writing and user['is_admin']:
        keys.update(_SMS_CONFIG)
    return keys


def _preferences(c, user):
    return {r['pkey']: r['pvalue'] for r in c.execute(
        'SELECT p.pkey,p.pvalue FROM user_prefs p JOIN users u ON u.username=p.username '
        'WHERE u.username=? AND u.id=? AND u.stop=0', (user['username'], user['id']))}


def _settings_actor(c, user):
    current = _load_account(c, user['username'], lock=True)
    if current['id'] != user['id']:
        raise HTTPException(403, '操作员已变更，请重新登录')
    _check_write_session(c, user)
    return current


def _save_preference(c, user, key, value):
    c.execute('INSERT INTO user_prefs(username,pkey,pvalue) VALUES(?,?,?) '
              'ON CONFLICT(username,pkey) DO UPDATE SET pvalue=excluded.pvalue', (user['username'], key, str(value)))


@app.get('/api/sysconfig')
def sysconfig_get(token: str = '', section: Literal['', 'sms'] = ''):
    user = auth(token)
    with closing(db()) as c:
        if section == 'sms':
            if not user['is_admin']:
                raise HTTPException(403, '仅管理员可查看短信服务商配置')
            return _read_settings(c, _SMS_CONFIG)
        keys = _config_keys(user)
        result = _read_settings(c, keys)
        # 兼容旧版公共默认值；个人选择只覆盖当前账号。
        if keys & _PERSONAL_KEYS:
            result.update({k: v for k, v in _preferences(c, user).items() if k in _PERSONAL_KEYS})
        return result

@app.post('/api/sysconfig')
def sysconfig_set(req: SysConfigReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        actor = _settings_actor(c, user)
        keys = _config_keys(actor, writing=True)
        if req.kv.keys() - keys - {'cost_method', 'credit_mode'}:
            raise HTTPException(403, '没有权限或该设置需通过专用入口修改')
        for k, v in req.kv.items():
            if k == 'cost_method':
                _require_biz_stock(actor)
                if str(v) != cost_method_get(c):
                    raise HTTPException(409, '请通过成本核算设置变更计价方式')
                continue
            if k == 'credit_mode':
                _require_biz(actor, 'customers')
                if str(v) != _setting_get(c, k, 'warn'):
                    raise HTTPException(409, '请通过信用看板变更信用模式')
                continue
            if k in _PERSONAL_KEYS:
                _save_preference(c, user, k, v)
                continue
            if k in _GOAL_KEYS:
                v = bill_amount.check(v)
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, str(v), str(v)))
        c.commit()
    _slog(user['username'], '系统设置', ','.join(req.kv.keys()))
    return {'ok': 1}

# ---------- 用户个人偏好 ----------
class UserPrefsReq(BaseModel):
    kv: dict

@app.get('/api/userprefs')
def userprefs_get(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        defaults = _read_settings(c, _PERSONAL_KEYS)
        return defaults | _preferences(c, user)

@app.post('/api/userprefs')
def userprefs_set(req: UserPrefsReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        current = _settings_actor(c, user)
        if req.kv.keys() & _PERSONAL_KEYS and _config_keys(current).isdisjoint(_PERSONAL_KEYS):
            raise HTTPException(403, '没有个性化设置权限')
        for k, v in req.kv.items():
            _save_preference(c, user, k, v)
        c.commit()
    return {'ok': 1}

# ---------- 系统日志 ----------
@app.get('/api/syslog')
def syslog_list(username: str = '', action: str = '', token: str = ''):
    user = auth(token)
    if not user['is_admin'] and user['perms'].get('menu:syslog') is False:
        raise HTTPException(403, '没有系统日志查询权限')
    sql = 'SELECT * FROM system_log WHERE 1=1'
    args = []
    if not _can_biz(user, 'bank'):
        sql += " AND action NOT IN ('期末结账','反结账')"
    if username:
        sql += ' AND username=?'; args.append(username)
    if action:
        sql += ' AND action=?'; args.append(action)
    with closing(db()) as c:
        return [dict(r) for r in c.execute(sql + ' ORDER BY id DESC LIMIT 500', args)]

# ---------- 数据备份（全库） ----------
BACKUP_DIR = _backup_tasks.BACKUP_DIR
os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)

class BackupConfigReq(BaseModel):
    hour: int = 2
    keep_days: int = 7
    max_files: int = 10

def _backup_admin(user):
    if not user.get('is_admin'):
        raise HTTPException(403, '仅管理员可操作备份')

def _backup_path(name: str):
    if '/' in name or '\\' in name or '..' in name:
        raise HTTPException(400, '非法文件名')
    for path, filename, _, _ in _backup_tasks._backup_files():
        if name == filename:
            return path
    raise HTTPException(404, '备份文件不存在')

@app.get('/api/backup/config')
def backup_config_get(token: str = ''):
    _backup_admin(auth(token))
    return _backup_tasks.get_backup_config()

@app.post('/api/backup/config')
def backup_config_set(req: BackupConfigReq, token: str = ''):
    user = auth(token); _backup_admin(user)
    if req.hour < 0 or req.hour > 23: raise HTTPException(400, '备份小时必须在 0-23')
    if req.keep_days < 0 or req.max_files < 0: raise HTTPException(400, '保留天数/文件数不能为负数')
    with DB_LOCK, closing(db()) as c:
        _backup_admin(_settings_actor(c, user))
        for k, v in [('backup_hour', req.hour), ('backup_keep_days', req.keep_days), ('backup_max_files', req.max_files)]:
            v = str(v)
            c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=?', (k, v, v))
        c.commit()
    _slog(user['username'], '修改备份配置', 'hour=%s keep_days=%s max_files=%s' % (req.hour, req.keep_days, req.max_files))
    return {'ok': 1}

@app.get('/api/backups')
def backup_list(token: str = ''):
    _backup_admin(auth(token))
    entries = sorted(_backup_tasks._backup_files(), key=lambda item: item[2], reverse=True)
    return [{'name': name, 'size': size, 'mtime': mtime,
             'format': 'sql.gz' if name.endswith('.sql.gz') else ('sqlite' if name.endswith('.db') else 'legacy')}
            for _, name, mtime, size in entries]

@app.post('/api/backup')
def backup_create(token: str = ''):
    user = auth(token); _backup_admin(user)
    try:
        r = _backup_tasks.create_full_backup('manual')
    except Exception:
        raise HTTPException(500, '备份未完成，请核对数据库、磁盘空间和备份目录权限') from None
    _slog(user['username'], '全库备份', r['file'])
    return r

@app.get('/api/backup/{name}/download')
def backup_download(name: str, token: str = ''):
    _backup_admin(auth(token))
    p = _backup_path(name)
    media = 'application/gzip' if name.endswith('.gz') else 'application/octet-stream'
    return FileResponse(p, filename=name, media_type=media)

@app.post('/api/backup/restore')
def backup_restore(file: UploadFile = File(...), confirm: str = Form(''), token: str = ''):
    user = auth(token); _backup_admin(user)
    if confirm != 'RESTORE':
        raise HTTPException(400, '请输入确认文本 RESTORE')
    dsn = (os.environ.get('JXC_DB_DSN') or '').strip()
    if not dsn:
        raise HTTPException(400, 'SQLite 请停服并保留原始库、WAL 和 SHM 后离线恢复')
    if file.size and file.size > _backup_tasks._MAX_UPLOAD:
        raise HTTPException(413, '备份超过网页恢复上限 1 GiB')
    name = file.filename or ''
    try:
        size = _backup_tasks.restore_postgres(file.file, name, dsn)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except Exception:
        raise HTTPException(500, '恢复未完成，请核对备份的数据库结构版本、磁盘空间、数据库状态与客户端版本') from None
    _slog(user['username'], '恢复全库备份', name)
    return {'ok': 1, 'file': name, 'bytes': size}

@app.delete('/api/backup/{name}')
def backup_del(name: str, token: str = ''):
    user = auth(token); _backup_admin(user)
    p = _backup_path(name)
    os.remove(p)
    _slog(user['username'], '删除备份', name)
    return {'ok': 1}

# ---------- 系统初始化 ----------
class InitReq(BaseModel, extra='forbid'):
    confirm: str
    clear_products: int = Field(strict=True, ge=0, le=1)
    clear_partners: int = Field(strict=True, ge=0, le=1)
    clear_bills: int = Field(strict=True, ge=0, le=1)
    clear_stock: int = Field(strict=True, ge=0, le=1)

@app.post('/api/init_data')
def init_data(req: InitReq, token: str = ''):
    user = auth(token)
    if not user.get('is_admin'): raise HTTPException(403, '仅管理员可初始化')
    if req.confirm != 'RESET': raise HTTPException(400, '请输入确认文本 RESET')
    with DB_LOCK, closing(db()) as c:
        reset_guard.lock(c)
        if not _settings_actor(c, user)['is_admin']:
            raise HTTPException(403, '仅管理员可初始化')
        cleared = reset_guard.clear(c, req)
        if cleared:
            c.execute('UPDATE settings SET value=? WHERE key=?', (secrets.token_hex(16), _backup_tasks.JOB_EPOCH_KEY))
        c.commit()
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


class CsvImportReq(BaseModel, extra='forbid'):
    kind: Literal['products', 'customers', 'suppliers']
    text: str


def _require_data_import(user, kind):
    if not user['is_admin'] and user['perms'].get('menu:dataimport') is False:
        raise HTTPException(403, '没有数据导入权限')
    if kind in ('customers', 'suppliers'):
        partners.check_menu(user, kind)
    elif kind == 'products':
        _require_product_write(user)


@app.post('/api/import/csv')
def import_csv(req: CsvImportReq, token: str = ''):
    _require_data_import(auth(token), req.kind)
    rows = catalog_csv.read_rows(req.kind, req.text, IMPORT_FIELDS[req.kind])
    return import_data(ImportReq(kind=req.kind, rows=rows), token)


def _import_bom(user, rows):
    _require_bom(user, importing=True)
    added = 0
    with DB_LOCK, closing(db()) as c:
        _bom_writer(c, user, importing=True)
        for row in rows:
            codes = [row.get(k) for k in ('pcode', 'mcode')]
            if not all(isinstance(code, str) and code.strip() for code in codes) or codes[0] == codes[1]:
                continue
            if row.get('qty') is None or not str(row['qty']).strip():
                continue
            sql = 'SELECT id,code FROM products WHERE code IN (?,?) ORDER BY id'
            refs = {r['code']: r['id'] for r in c.execute(sql + (' FOR SHARE' if c._is_pg else ''), codes)}
            if len(refs) != 2:
                continue
            pid, mid = (refs[s] for s in codes)
            if c.execute('SELECT 1 FROM boms WHERE pid=? AND mid=?', (pid, mid)).fetchone():
                continue
            qty = bill_amount.check(row['qty'])
            try:
                catalog.save_bom(c, pid, mid, qty)
            except HTTPException as exc:
                if exc.status_code != 400:
                    raise
                continue
            added += 1
        c.commit()
    skipped = len(rows) - added
    _slog(user['username'], '数据导入', f'bom 新增{added} 跳过{skipped}')
    return {'added': added, 'skipped': skipped}


def _import_products(user, rows):
    added = 0
    with DB_LOCK, closing(db()) as c:
        user = _product_writer(c, user, importing=True)
        for row in rows:
            text = [row.get(key, '') for key in IMPORT_FIELDS['products'][:6]]
            if any(not isinstance(v, (str, int, float)) or isinstance(v, bool) for v in text):
                continue
            if not all(str(v).strip() for v in text[:2]):
                continue
            prices = [bill_amount.check(row.get(key)) for key in ('price_in', 'price_sale')]
            # 避免一次重复编码使 PostgreSQL 整批回滚，而响应仍报告部分成功。
            result = c.execute('INSERT INTO products(code,name,pym,sort,spec,unit,price_in,price_sale) '
                               'VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(code) DO NOTHING',
                               [*map(str, text), *prices])
            added += result.rowcount
        c.commit()
    skipped = len(rows) - added
    _slog(user['username'], '数据导入', f'products 新增{added} 跳过{skipped}')
    return {'added': added, 'skipped': skipped}


@app.post('/api/import')
def import_data(req: ImportReq, token: str = ''):
    user = auth(token)
    if req.kind not in IMPORT_FIELDS: raise HTTPException(400, '未知导入类型')
    _require_data_import(user, req.kind)
    fields = IMPORT_FIELDS[req.kind]
    if req.kind == 'bom':
        return _import_bom(user, req.rows)
    if req.kind == 'products':
        return _import_products(user, req.rows)
    if req.kind in ('customers', 'suppliers'):
        with DB_LOCK, closing(db()) as c:
            user = _inventory_actor(c, user)
            _require_data_import(user, req.kind)
            if req.kind == 'customers' and partners.restricted(c, user):
                raise HTTPException(403, '已限定可接洽客户，不能批量新增客户')
            values = [tuple(str(row.get(key) or '') for key in fields) + (0,) for row in req.rows
                      if isinstance(row.get('name'), str)]
            added = partners.import_rows(c, req.kind, values)
            skipped = len(req.rows) - added
            c.commit()
        _slog(user['username'], '数据导入', f'{req.kind} 新增{added} 跳过{skipped}')
        return {'added': added, 'skipped': skipped}
    added, skipped = 0, 0
    with DB_LOCK:
        c = db()
        cur = c.cursor()
        for row in req.rows:
            try:
                vals = [row.get(f, '') for f in fields]
                if req.kind == 'staff':
                    if not vals[0]:
                        skipped += 1; continue
                    cur.execute('INSERT INTO staff(name,sex,position,phone,idcard) VALUES(?,?,?,?,?)', vals)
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


@app.get('/api/product_img/{pid}')
def product_img_get(pid: int, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _product_reader(c, user, image=True)
        row = c.execute('SELECT img FROM product_images WHERE pid=?', (pid,)).fetchone()
    return {'img': row['img'] if row else ''}

@app.post('/api/product_img/{pid}')
def product_img_set(pid: int, req: dict, token: str = ''):
    user = auth(token)
    img = (req or {}).get('img', '')
    if not isinstance(img, str): raise HTTPException(400, '图片格式无效')
    if len(img) > 500000: raise HTTPException(400, '图片太大(限300KB)')
    with DB_LOCK, closing(db()) as c:
        _product_writer(c, user)
        catalog.products(c, [pid], active=False)
        c.execute('INSERT INTO product_images(pid,img) VALUES(?,?) ON CONFLICT(pid) DO UPDATE SET img=?', (pid, img, img))
        c.commit()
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


# ---------- 客户资料授权(接洽权) ----------
class CustAuthReq(BaseModel):
    username: str; customers: list[str] = []
    expected: list[str] | None = None

@app.get('/api/custauth')
def custauth_list(username: str = '', token: str = ''):
    actor = _account_admin(token)
    with closing(db()) as c:
        _admin_reader(c, actor)
        if username:
            return [dict(r) for r in c.execute('SELECT * FROM customer_auth WHERE username=? ORDER BY customer', (username,))]
        return [dict(r) for r in c.execute('SELECT * FROM customer_auth ORDER BY username, customer')]

@app.post('/api/custauth')
def custauth_set(req: CustAuthReq, token: str = ''):
    user = _account_admin(token)
    customers = list(dict.fromkeys(req.customers))
    with DB_LOCK, closing(db()) as c:
        _lock_admin_change(c, user)
        if not _locked_row(c, 'SELECT id FROM users WHERE username=?', (req.username,)):
            raise HTTPException(404, '操作员不存在')
        if req.expected is not None:
            current = {r[0] for r in c.execute('SELECT customer FROM customer_auth WHERE username=?', (req.username,))}
            if current != set(req.expected):
                raise HTTPException(409, '该操作员的授权已更新，请刷新后再保存')
        for start in range(0, len(customers), 400):
            batch = customers[start:start + 400]
            marks = ','.join('?' for _ in batch)
            sql = f'SELECT id FROM customers WHERE name IN ({marks}) ORDER BY id'
            if len(c.execute(sql + (' FOR SHARE' if c._is_pg else ''), batch).fetchall()) != len(batch):
                raise HTTPException(409, '客户名单已变更，请刷新后重新授权')
        c.execute('DELETE FROM customer_auth WHERE username=?', (req.username,))
        if customers:
            c.executemany('INSERT INTO customer_auth(username,customer) VALUES(?,?)',
                          [(req.username, name) for name in customers])
        c.commit()
    _slog(user['username'], '客户资料授权', req.username + ' ' + str(len(customers)) + '个客户')
    return {'ok': 1}

def _customer_choices(c, user, fields, *, active=False, order='id'):
    condition, args = partners.customer_filter(user)
    if active:
        condition += ' AND COALESCE(stop,0)=0'
    return [dict(r) for r in c.execute(f'SELECT {fields} FROM customers WHERE {condition} ORDER BY {order}', args)]


# ---------- 客户料号维护 ----------
class PartNoReq(BaseModel, extra='forbid'):
    customer: str; pid: StockId; partno: str

@app.get('/api/partno')
def partno_list(customer: str = '', token: str = '', review: bool = False, pid: int | None = Query(None, gt=0, le=2**63-1)):
    return _customer_items(auth(token), 'partno', customer, review, pid)

@app.post('/api/partno')
def partno_set(req: PartNoReq, token: str = '', request: Request = None):
    return _save_customer_item(auth(token), 'partno', req, request)

@app.delete('/api/partno/{pid2}')
def partno_del(pid2: _CustomerItemId, token: str = '', request: Request = None):
    return _delete_customer_item(auth(token), 'partno', pid2, request)



# ==================== 老板看板图表数据 ====================
_dashboard_lock = threading.Lock()
_dashboard_cache = None


@app.get('/api/dashboard2')
def dashboard2(token: str = ''):
    user = auth(token)
    _require_report_menu(user, 'dashboard')
    if not dbcompat._PG:
        if os.getenv('JXC_SQLITE_REUSE') != '1' or os.getenv('JXC_DASHBOARD_REUSE', '1') == '0':
            return _dashboard_snapshot(user)
        # 限于所有获准用户共享的经营汇总。每次都先鉴权，其他业务表单不使用它。
        global _dashboard_cache
        with _dashboard_lock:
            today = date.today()
            revision = dbcompat.local_revision()
            key = (today, revision, user['job_epoch'])
            if revision is not None and _dashboard_cache and _dashboard_cache[0] == key:
                with closing(db()) as c:
                    _report_reader(c, user, 'dashboard')
                    if revision == dbcompat.local_revision():
                        return deepcopy(_dashboard_cache[1])
            result = _dashboard_snapshot(user)
            # 在读取过程中有提交时，只将一致性快照返回给当前读者，不发布给后续请求。
            if revision is not None and today == date.today() and revision == dbcompat.local_revision():
                _dashboard_cache = (key, deepcopy(result))
            return result
    generation = RX.cache_generation()
    _ck = f'dashboard2:v4:{user["job_epoch"]}:{date.today().isoformat()}:{generation}' if generation else None
    _hit = RX.cache_get(_ck)
    if _hit is not None:
        with closing(db()) as c:
            _report_reader(c, user, 'dashboard')
        return _hit
    data = _dashboard_snapshot(user)
    RX.cache_set(_ck, data, int(os.environ.get('JXC_CACHE_TTL', '60')))
    return data


def _dashboard_snapshot(user):
    with closing(db()) as c:
        _report_reader(c, user, 'dashboard')
        today = datetime.now().strftime('%Y-%m-%d')
        month = today[:7]
        d = {}
        d['today_sale'] = c.execute('SELECT COALESCE(jxc_sum(total),0) FROM trade_sales WHERE substr(mdate,1,10)=?', (today,)).fetchone()[0]
        d['trend'] = profit_reports.trend(c, month)
        d['month_sale'] = d['trend'][-1]['sale']
        d['huikuan'] = c.execute("SELECT COALESCE(jxc_sum(amount),0) FROM bank_bills WHERE btype='收款单'").fetchone()[0]
        d['purchase_total'] = c.execute('SELECT COALESCE(jxc_sum(total),0) FROM trade_purchases').fetchone()[0]
        totals = profit_reports.dashboard_totals(c, month)
        d['gross'] = totals['gross']
        d['month_profit'] = totals['month_profit']
        d['receivable'] = c.execute('SELECT COALESCE(jxc_sum(money),0) FROM customers').fetchone()[0]
        d['payable'] = c.execute('SELECT COALESCE(jxc_sum(money),0) FROM suppliers').fetchone()[0]
        d['margin_rate'] = bill_amount.display_ratio(d['month_profit'], d['month_sale'], 100) if d['month_sale'] else 0
        d['loop_order'] = c.execute("SELECT COALESCE(jxc_sum(total),0) FROM sale_porders WHERE substr(mdate,1,7)=?", (month,)).fetchone()[0]
        d['loop_out'] = d['month_sale']
        d['loop_pay'] = c.execute("SELECT COALESCE(jxc_sum(amount),0) FROM bank_bills WHERE btype='收款单' AND substr(mdate,1,7)=?", (month,)).fetchone()[0]
        d['huikuan_rate'] = bill_amount.display_ratio(d['loop_pay'], d['month_sale'], 100) if d['month_sale'] else 0
        d['cust_rank'] = [dict(r) for r in c.execute('SELECT customer AS name, jxc_sum(total) AS amount FROM trade_sales GROUP BY customer ORDER BY amount DESC LIMIT 10')]
        d['supp_rank'] = [dict(r) for r in c.execute('SELECT supplier AS name, jxc_sum(total) AS amount FROM trade_purchases GROUP BY supplier ORDER BY amount DESC LIMIT 10')]
        d['staff_rank'] = [dict(r) for r in c.execute("SELECT COALESCE(NULLIF(keyman,''),'未填') AS name, jxc_sum(total) AS amount FROM trade_sales GROUP BY keyman ORDER BY amount DESC LIMIT 10")]
        d['hot_prod'] = [dict(r) for r in c.execute('SELECT pname AS name, jxc_sum(qty) AS qty, jxc_sum(total) AS amount FROM trade_sale_items GROUP BY pname ORDER BY amount DESC LIMIT 10')]
        # 同一快照取得库存金额、在库品种数和今日无销售的库存金额，避免重复扫描 FIFO 成本层。
        amount, layer_join = transfer_cost.valuation_sql(cost_method_get(c))
        inventory = c.execute(f"""WITH active AS (
                SELECT DISTINCT si.pid FROM trade_sale_items si JOIN trade_sales so ON si.num=so.num WHERE so.mdate>=?
            ) SELECT COALESCE(jxc_sum({amount}),0) AS stock_value,
                     COUNT(DISTINCT CASE WHEN s.qty>0 THEN s.pid END) AS sku_count,
                     COALESCE(jxc_sum(CASE WHEN s.qty>0 AND a.pid IS NULL THEN {amount} END),0) AS stale_value
                FROM stock s JOIN products p ON p.id=s.pid JOIN warehouses w ON w.id=s.wid
                     {layer_join} LEFT JOIN active a ON a.pid=s.pid
               WHERE s.qty<>0""", (today,)).fetchone()
        d['stock_value'] = inventory['stock_value']
        d['sku_count'] = inventory['sku_count']
        d['stale_value'] = inventory['stale_value']
        cost30 = totals['month_cost']
        d['turnover_days'] = bill_amount.display_ratio(d['stock_value'], cost30, 30) if cost30 > 0 else 0
        d['out_sku'] = c.execute("""SELECT COUNT(*) FROM (
            SELECT p.id FROM products p LEFT JOIN stock s ON s.pid=p.id
             WHERE p.stop=0 AND p.lowqty>0 GROUP BY p.id,p.lowqty
            HAVING COALESCE(jxc_sum(s.qty),0)<p.lowqty) below_min""").fetchone()[0]
        d['low_stock'] = [dict(r) for r in c.execute('SELECT p.code, p.name, COALESCE(jxc_sum(s.qty),0) AS qty FROM products p LEFT JOIN stock s ON s.pid=p.id WHERE p.stop=0 GROUP BY p.id HAVING COALESCE(jxc_sum(s.qty),0) <= 5 ORDER BY COALESCE(jxc_sum(s.qty),0) LIMIT 10')]
        rows = _read_settings(c, _GOAL_KEYS)
        for key in _GOAL_KEYS:
            try:
                amount = bill_amount.check(rows.get(key))
            except bill_amount.AmountError:
                # 旧配置错误不能阻断整张看板，也不在查询时覆盖原值。
                amount = 0
            d[key.removeprefix('dash_')] = amount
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


def _payable(total, freight, misc_fee, discount):
    return bill_amount.net(total, freight, misc_fee, discount)



# ---------- 审核/反审 ----------
class AuditReq(BaseModel):
    status: str
    auditor: str = ''


class TradeAuditReq(AuditReq, extra='forbid'):
    action: Literal['audit', 'recall', 'reverse'] = Field(default_factory=str)
    expected: str = Field(default_factory=str, pattern=r'^[0-9a-f]{64}$')


_BILL_TABLES = {'销售单': 'sale_orders', '采购单': 'purchase_orders'}
_BILL_KEYS = {'销售单': 'sale', '采购单': 'purchase'}


def _bill_readable(user, btype):
    return user['rights'].get(_BILL_KEYS.get(btype), {}).get('read', False)


def _bill_items(c, key, num):
    table = 'sale_items' if key == 'sale' else 'purchase_items'
    return [dict(r) for r in c.execute(
        f'SELECT i.*,p.unit FROM {table} i LEFT JOIN products p ON i.pid=p.id WHERE i.num=? ORDER BY i.id', (num,))]


def _bill_review(c, user, btype, head, items, levels=None):
    num = head['num']
    if num.startswith(('CT', 'XT', 'PD')):
        return {}
    steps = [dict(r) for r in c.execute('SELECT * FROM bill_approvals WHERE billnum=? AND btype=? ORDER BY level,id',
                                        (num, btype))]
    logs = [dict(r) for r in c.execute('SELECT * FROM approval_logs WHERE billnum=? AND btype=? ORDER BY id',
                                       (num, btype))]
    result = {'steps': steps, 'logs': logs, 'review': None, 'changes': None}
    state = head['audit'] or '待审核'
    action = {'待审核': 'audit', '审批中': 'recall', '已审核': 'reverse'}.get(state)
    if (not action or head['period_closed'] or not _bill_readable(user, btype)
            or not user['rights'][_BILL_KEYS[btype]].get('write')
            or (action == 'recall' and not user['is_admin'] and user['username'] != head['operator'])):
        return result
    if levels is None:
        levels = _flow_levels(c, btype) if action == 'audit' else []
    # 同一单可多次回到相同状态。日志区分轮次，步骤区分级别，明细和流程防止审批未核对过的改动。
    period = (head['mdate'] or '')[:7]
    revision = _period_state(c, period)['revision']

    def stamp(intent, flow):
        fields = [user['job_epoch'], user['id'], btype, intent, revision,
                  head, items, flow, steps, logs[-1]['id'] if logs else None]
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()

    result['review'] = {'action': action, 'status': '已审核' if action == 'audit' else '待审核',
                        'expected': stamp(action, levels)}
    if state == '待审核':
        # 重记时更换明细行号，保留原过账时记一次修改日志。相同内容也不能复用原确认。
        result['changes'] = {intent: stamp(intent, []) for intent in ('edit', 'delete')}
    return result


def _bill_actor(c, user, btype, head, *new_dates, write=False):
    _open_periods(c, head['mdate'], *new_dates)
    actor = _reviewer(c, user, lock=True)
    if not _bill_readable(actor, btype):
        raise HTTPException(403, '没有该单据的查询权限')
    if write:
        partners.check_document(actor, _BILL_KEYS[btype], read=True)
    if btype == '销售单':
        partners.check_contact(c, actor, head['customer'])
    actor['job_epoch'] = user['job_epoch']
    actor['registered_partners'] = user.get('registered_partners', False)
    actor['confirm_sale_price'] = user.get('confirm_sale_price', False)
    return actor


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


def _editable_bill(c, user, btype, num, intent, expected, *new_dates):
    head = _lock_bill(c, btype, num)
    actor = _bill_actor(c, user, btype, head, *new_dates, write=True)
    conflict = {'X-JXC-Conflict': 'bill-version'}
    if (head['audit'] or '待审核') != '待审核':
        raise HTTPException(409, '请先反审或撤回审批，再修改或删除单据', headers=conflict)
    if not expected:
        raise HTTPException(409, '修改或删除需要核对原单，请刷新页面或升级客户端后重试', headers=conflict)
    items = _bill_items(c, _BILL_KEYS[btype], num)
    current = _bill_review(c, actor, btype, dict(head, period_closed=False), items, levels=[])
    if expected != current['changes'][intent]:
        raise HTTPException(409, '单据已变更，本次操作未执行，请重新核对原单', headers=conflict)
    order_flow.verify_original(c, num)
    c.execute('DELETE FROM bill_approvals WHERE billnum=? AND btype=?', (num, btype))
    # 保留已用请求号，只有修改或删除真正提交后，原开单回执才失效。
    c.execute('UPDATE trade_requests SET billnum=NULL WHERE billnum=?', (num,))
    return head, actor, items


def _audit_bill(num, btype, req, user):
    if req.status not in ('待审核', '已审核'):
        raise HTTPException(400, '无效的审核状态')
    partners.check_document(user, _BILL_KEYS[btype], read=True)
    with DB_LOCK, closing(db()) as c:
        head = _lock_bill(c, btype, num)
        actor = _bill_actor(c, user, btype, head, write=True)
        if not req.action or not req.expected:
            raise HTTPException(409, '购销审核需要核对原单，请刷新页面或升级客户端后重试')
        if req.action == 'recall' and not actor['is_admin'] and actor['username'] != head['operator']:
            raise HTTPException(403, '只有制单人或管理员可以撤回审批')
        if req.action == 'audit' and c._is_pg:
            # 包括无审批级别的情况，避免核对后、写入前切换到另一套流程。
            c.execute('LOCK TABLE approval_flows IN SHARE MODE')
        levels = _flow_levels(c, btype) if req.action == 'audit' else []
        items = _bill_items(c, _BILL_KEYS[btype], num)
        current = _bill_review(c, actor, btype, dict(head, period_closed=False), items, levels)
        if current['review'] != {'action': req.action, 'status': req.status, 'expected': req.expected}:
            raise HTTPException(409, '单据或审批流程已变更，请刷新原单后重新核对')
        if req.action == 'audit':
            funds.trade_entry(c, head, sale=btype == '销售单')
        if levels:
            _check_approvers(c, btype, levels, head)
        c.execute('DELETE FROM bill_approvals WHERE billnum=? AND btype=?', (num, btype))
        status = '审批中' if levels else req.status
        for i, lv in enumerate(levels):
            c.execute('INSERT INTO bill_approvals(billnum,btype,level,status,approver) VALUES(?,?,?,?,?)',
                      (num, btype, lv['level'], '待审批' if i == 0 else '未开始', lv['approver']))
        auditor = (actor['realname'] or actor['username']) if status == '已审核' else ''
        c.execute('UPDATE ' + _BILL_TABLES[btype] + ' SET audit=?,auditor=? WHERE num=?', (status, auditor, num))
        action = '提交审批' if levels else {'audit': '已审核', 'recall': '撤回审批', 'reverse': '反审'}[req.action]
        level = next((s['level'] for s in current['steps'] if s['status'] == '待审批'), 1)
        _log_approval(c, num, btype, action, actor['username'], level=level)
        c.execute('INSERT INTO system_log(username,action,detail) VALUES(?,?,?)', (actor['username'], btype + action, num))
        c.commit()
    return {'ok': 1, 'status': status, 'levels': len(levels)}


@app.post('/api/purchase/{num}/audit')
def purchase_audit(num: str, req: TradeAuditReq, token: str = ''):
    return _audit_bill(num, '采购单', req, auth(token))

@app.post('/api/sale/{num}/audit')
def sale_audit(num: str, req: TradeAuditReq, token: str = ''):
    return _audit_bill(num, '销售单', req, auth(token))

def _retain_settlement(old, req, party):
    # 先记录原始提交范围；给模型赋值也会把字段标为已提交。
    supplied = req.model_fields_set.copy()
    for field in ('paytype', 'pay_date', 'pay_account'):
        if field not in supplied:
            setattr(req, field, old[field] or '')
    for field in ('freight', 'misc_fee', 'discount', 'paid'):
        if field not in supplied:
            setattr(req, field, old[field] or 0)
    if 'paid' in supplied and req.paid == 0 and 'pay_account' not in supplied:
        req.pay_account = ''
    if req.paid <= 0 or {'paid', 'pay_account'} <= supplied:
        return
    # 不能靠推断的账户扣款，也不能把原收付悄悄转给另一家或移到另一个期间。
    if (req.pay_account != (old['pay_account'] or '') or (req.pay_account and req.paid != old['paid'])
            or (old['paid'] and (old[party] != getattr(req, party) or old['mdate'] != req.mdate))):
        raise HTTPException(409, '随单收付有变动，请核对后同时提交已收付金额和账户，未指定账户请明确传空')


def _prepare_trade_lines(old, rows, req, *, sale):
    """明细仍按原行次对应时补齐未传字段，返回是否可以保留原库存过账。"""
    party = 'customer' if sale else 'supplier'
    if (old['wid'] != req.wid or old['mdate'] != req.mdate or old[party] != getattr(req, party)
            or not rows or len(rows) != len(req.items)):
        return False
    groups = defaultdict(list)
    for row, item in zip(rows, req.items, strict=True):
        if (row['pid'], row['qty']) != (item.pid, item.qty):
            return False
        groups[item.pid, item.qty].append((row, item))

    # 同品同量的行改价、换批或改折扣时可能已经换序，不能猜测有差异的原字段属于哪一行。
    terms = ('batchno', 'discont') if sale else ('batchno',)
    for group in groups.values():
        if len(group) == 1 or not any(
                row['price'] != item.price or any(k in item.model_fields_set and row[k] != getattr(item, k) for k in terms)
                for row, item in group):
            continue
        for field in (*terms, 'memo'):
            if len({row[field] for row, _ in group}) > 1 and any(field not in item.model_fields_set for _, item in group):
                raise HTTPException(409, '同商品同数量的多行明细可能已换序，请逐行确认批号、折扣和备注后再保存')

    keep = True
    for row, item in zip(rows, req.items, strict=True):
        for field in ('batchno', 'memo'):
            if field not in item.model_fields_set:
                setattr(item, field, row[field] or '')
        if sale and 'discont' not in item.model_fields_set:
            if row['discont'] is None:
                raise HTTPException(409, '原销售行缺少折扣，请先核对原单')
            item.discont = row['discont']
        if (row['batchno'] or '') != item.batchno or (not sale and row['price'] != item.price):
            keep = False
    return keep


def _update_sale_terms(c, old, rows, req, lines):
    # 过账按行顺序写入明细和流水，同商品可有多种售价。不能仅按商品编号更新。
    moves = c.execute('SELECT id,pid,wid,btype,direction,mdate,qty,price FROM stock_moves '
                      'WHERE billnum=? ORDER BY id' + (' FOR UPDATE' if c._is_pg else ''), (old['num'],)).fetchall()
    if len(moves) != len(rows) or old['total'] != bill_amount.money_sum(*(r['total'] for r in rows)):
        raise HTTPException(409, '销售原单与明细或流水不符，请先核对原单')
    for row, move, item, amount in zip(rows, moves, req.items, lines, strict=True):
        if (move['btype'] != '销售出库' or move['direction'] != -1 or move['wid'] != old['wid']
                or move['mdate'] != old['mdate'] or any(move[k] != row[k] for k in ('pid', 'qty', 'price'))
                or row['total'] != bill_amount.line(row['qty'], row['price'], row['discont'])):
            raise HTTPException(409, '销售明细与原始金额或出库流水不符，请先核对原单')
        if row['price'] != item.price:
            c.execute('UPDATE stock_moves SET price=? WHERE id=?', (item.price, move['id']))
        if (row['price'], row['discont'], row['memo']) != (item.price, item.discont, item.memo):
            c.execute('UPDATE sale_items SET price=?,discont=?,total=?,memo=? WHERE id=? AND num=?',
                      (item.price, item.discont, amount, item.memo, row['id'], old['num']))


def _keep_trade_lines(c, user, old, rows, req, lines, total, btype):
    if btype == '销售单':
        _update_sale_terms(c, old, rows, req, lines)
    else:
        if old['total'] != total or any(row['total'] != amount for row, amount in zip(rows, lines, strict=True)):
            raise HTTPException(409, '原单金额与明细不符，请先核对原单')
        for row, item in zip(rows, req.items, strict=True):
            if row['memo'] != item.memo:
                c.execute('UPDATE purchase_items SET memo=? WHERE id=? AND num=?', (item.memo, row['id'], old['num']))
    _log_approval(c, old['num'], btype, '修改单据', user['username'], level=0)


# ---------- 单据修改(PUT): 库存依据不变时保留原批次和已结转成本 ----------
@app.put('/api/purchase/{num}')
def purchase_upd(num: str, req: PurchaseReq, token: str = '', expected: str = _BILL_EXPECTED):
    user = auth(token)
    partners.check_document(user, 'purchase', read=True)
    if not req.items: raise HTTPException(400, '明细为空')
    with DB_LOCK, closing(db()) as c:
        old, user, old_items = _editable_bill(c, user, '采购单', num, 'edit', expected, req.mdate)
        _retain_settlement(old, req, 'supplier')
        partners.lock_reversal(c, user, 'suppliers', old['supplier'], req.supplier)
        order_flow.check_edit(c, 'purchase', num, req)
        keep = _prepare_trade_lines(old, old_items, req, sale=False)
        cur = c.cursor()
        try:
            _reverse_purchase(c, num, old['wid'], old_items, new_items=req.items, check_only=keep)
            if not keep:
                cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
            old_pay = _payable(old['total'], old['freight'], old['misc_fee'], old['discount'])
            cur.execute('UPDATE suppliers SET money=jxc_sub(money,?) WHERE name=?', (bill_amount.money_sum(old_pay, -old['paid']), old['supplier']))
            products, lines, total = _posting.prepare(c, req, user, sale=False)
            pay = _payable(total, req.freight, req.misc_fee, req.discount)
            invoicing.check_link(c, num, '供应商发票', req.supplier, pay)
            cur.execute('UPDATE purchase_orders SET mdate=?,supplier=?,wid=?,keyman=?,total=?,paid=?,paytype=?,memo=?,custom_num=?,pay_date=?,invoice_type=?,deal_type=?,contact=?,mobile=?,pay_account=?,freight=?,misc_fee=?,discount=? WHERE num=?',
                        (req.mdate, req.supplier, req.wid, req.keyman, total, req.paid, req.paytype, req.memo,
                         req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount, num))
            cur.execute('UPDATE suppliers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(pay, -req.paid), req.supplier))
            if keep:
                _keep_trade_lines(c, user, old, old_items, req, lines, total, '采购单')
            else:
                cur.execute('DELETE FROM purchase_items WHERE num=?', (num,))
                _posting.purchase_stock(c, num, req, user, products, lines)
            funds.settle_trade(c, user, num, sale=False, req=req, old=old)
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': total}

@app.put('/api/sale/{num}')
def sale_upd(num: str, req: SaleReq, token: str = '', expected: str = _BILL_EXPECTED):
    user = auth(token)
    partners.check_document(user, 'sale', read=True)
    with DB_LOCK, closing(db()) as c:
        old, user, old_items = _editable_bill(c, user, '销售单', num, 'edit', expected, req.mdate)
        _retain_settlement(old, req, 'customer')
        partners.lock_reversal(c, user, 'customers', old['customer'], req.customer)
        agreed = order_flow.check_edit(c, 'sale', num, req)
        keep = _prepare_trade_lines(old, old_items, req, sale=True)
        cur = c.cursor()
        try:
            old_pay = _payable(old['total'], old['freight'], old['misc_fee'], old['discount'])
            cur.execute('UPDATE customers SET money=jxc_sub(money,?) WHERE name=?', (bill_amount.money_sum(old_pay, -old['paid']), old['customer']))
            # 先按原单扣除应收并确定实际售价。只有重记时才还原数量、检查可出库量。
            products, lines, total = _posting.prepare(c, req, user, sale=True, auto_price=not agreed, defer_outgoing=True)
            _restore_sale(c, num, old['wid'], old_items, check_only=keep)
            if not keep:
                for it in old_items:
                    stock_add(c, it['pid'], old['wid'], it['qty'], None, +1, tracked=True)
                cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
                _check_outgoing(c, req.wid, req.items)
            pay = _payable(total, req.freight, req.misc_fee, req.discount)
            invoicing.check_link(c, num, '客户发票', req.customer, pay)
            cur.execute('UPDATE sale_orders SET mdate=?,customer=?,wid=?,keyman=?,total=?,paid=?,paytype=?,memo=?,custom_num=?,pay_date=?,invoice_type=?,deal_type=?,contact=?,mobile=?,pay_account=?,freight=?,misc_fee=?,discount=? WHERE num=?',
                        (req.mdate, req.customer, req.wid, req.keyman, total, req.paid, req.paytype, req.memo,
                         req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount, num))
            cur.execute('UPDATE customers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(pay, -req.paid), req.customer))
            if keep:
                _keep_trade_lines(c, user, old, old_items, req, lines, total, '销售单')
            else:
                cur.execute('DELETE FROM sale_items WHERE num=?', (num,))
                _reserve_sale_batches(c, num, req)
                for it, amount in zip(req.items, lines, strict=True):
                    product = products[it.pid]
                    _sale_line(c, num, req, it, amount, product['code'], product['name'])
                    stock_add(c, it.pid, req.wid, it.qty, None, -1, tracked=True)
                    cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                                (num, '销售出库', it.pid, req.wid, it.qty, it.price, -1, user['username'], req.mdate))
            funds.settle_trade(c, user, num, sale=True, req=req, old=old)
            c.commit()
        except HTTPException:
            c.rollback(); c.close(); raise
        except Exception as e:
            c.rollback(); c.close(); raise HTTPException(400, str(e))
        c.close()
    return {'num': num, 'total': total}



# ==================== 字典管理(综合信息设置) ====================
def _ensure_dicts():
    with DB_LOCK:
        c = db()
        c.execute("CREATE TABLE IF NOT EXISTS dicts(dict_type TEXT, name TEXT, sortcode INTEGER DEFAULT 0, UNIQUE(dict_type, name))")
        have = {r[1] for r in c.execute('PRAGMA table_info(categories)')}
        if 'parent' not in have:
            c.execute("ALTER TABLE categories ADD COLUMN parent TEXT DEFAULT 'TOP'")
        if 'sortcode' not in have:
            c.execute("ALTER TABLE categories ADD COLUMN sortcode INTEGER DEFAULT 0")
        c.commit(); c.close()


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
def _require_bom_query(user):
    if not user['is_admin'] and any(user['perms'].get(k) is False for k in ('products', 'menu:bom_query')):
        raise HTTPException(403, '没有产品 BOM 查询权限')


# 保留缺档材料的行数。无效行的金额为 NULL，与有效的零进价区分。
_BOM_AMOUNT = 'CASE WHEN p.id<>b.pid AND b.qty>0 THEN jxc_mul(b.qty,COALESCE(p.price_in,0)) END'


def _bom_products(c, kw, pid=None):
    where = ' WHERE b.pid=?' if pid is not None else ''
    args = [pid] if pid is not None else []
    sql = ('SELECT p.id, p.code, p.name, p.pym, p.barcode, p.unit, p.spec, p.color, p.brand,'
           'p.sort, p.supplier, p.lowqty, p.maxqty, p.price_in, p.price_maxin, p.price_min,'
           'p.price_sale, p.price_sale2, p.price_sale3, p.price_sale4, p.memo,'
           ' bom.mats, bom.bomcost '
           ' FROM products p '
           ' JOIN (SELECT pid, COUNT(*) AS mats, CASE WHEN COUNT(amount)=COUNT(*) THEN jxc_sum(amount) END AS bomcost '
           f' FROM (SELECT b.pid,{_BOM_AMOUNT} AS amount FROM boms b LEFT JOIN products p ON b.mid=p.id{where}) lines '
           ' GROUP BY pid) bom ON bom.pid = p.id '
           ' WHERE 1=1')
    if kw:
        sql += ' AND (p.code LIKE ? OR p.name LIKE ? OR p.pym LIKE ? OR p.barcode LIKE ?)'
        args += ['%' + kw + '%'] * 4
    return [dict(r) for r in c.execute(sql + ' ORDER BY p.code', args)]


@app.get('/api/bom_query')
def bom_query(kw: str = '', token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _require_bom_query(_read_actor(c, user))
        return _bom_products(c, kw)


@app.get('/api/bom_cost/{pid}')
def bom_cost_detail(pid: _BomProductId, token: str = '', review: bool = False, kw: str = '', plan_qty: Number | None = None):
    user = auth(token)
    with closing(db()) as c:
        current = _read_actor(c, user)
        _require_bom_query(current)
        if plan_qty is not None and (not review or plan_qty <= 0):
            raise HTTPException(400, '齐套需要核对成品和大于零的计划数量')
        can_plan = bool(current['rights'].get('stock', {}).get('read'))
        stock = 'COALESCE((SELECT jxc_sum(s.qty) FROM stock s WHERE s.pid=b.mid),0)' if can_plan else 'NULL'
        rows = [dict(r) for r in c.execute(
            'SELECT b.mid, p.code, p.name, p.unit, p.spec, p.color, p.brand, b.qty,'
            f' COALESCE(p.price_in,0) AS costprice, {_BOM_AMOUNT} AS amount, '
            f'{stock} AS stock FROM boms b LEFT JOIN products p ON b.mid=p.id WHERE b.pid=? ORDER BY p.code', (pid,))]
        if any(row['amount'] is None for row in rows):
            raise HTTPException(409, '材料缺失、与成品相同或用量无效，请核对 BOM')
        if not review:
            return rows
        # 成品行、材料和单品齐套使用同一快照，不能把已删空的 BOM 当作成品需求。
        products = _bom_products(c, kw, pid)
        if not products or not rows:
            raise HTTPException(409, '成品或材料清单已变化，请刷新核对')
        result = {'product': products[0], 'rows': rows, 'can_plan': can_plan}
        if plan_qty is not None:
            result['plan'] = _mrp_rows(c, current, pid, plan_qty)
        return result


@app.get('/api/bom_reverse')
def bom_reverse(kw: str = '', token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _require_bom_query(_read_actor(c, user))
        return [dict(r) for r in c.execute(
            ' SELECT DISTINCT p.id, p.code, p.name, m.code AS mcode, m.name AS mname, b.qty '
            ' FROM boms b JOIN products p ON b.pid=p.id JOIN products m ON b.mid=m.id '
            ' WHERE m.code LIKE ? OR m.name LIKE ? ORDER BY p.code', ('%' + kw + '%', '%' + kw + '%'))]



# ---------- 销售退货单删除(回冲库存+客户应收) ----------
@app.delete('/api/sale_return/{num}')
def sale_return_del(num: str, token: str = ''):
    from inventory_sync import reverse
    user = auth(token)
    partners.check_document(user, 'sale_return', read=True)
    if not num.startswith('XT'):
        raise HTTPException(400, '不是销售退货单')
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM purchase_orders WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '退货单不存在')
        _open_periods(c, head['mdate'])
        actor = _trade_maker(c, user, head['mdate'])
        partners.check_document(actor, 'sale_return', read=True)
        partners.lock_reversal(c, actor, 'customers', head['supplier'].removeprefix('销售退货:'))
        invalidate_return(c, 'sale_return', num)
        reverse(c, head, cost_method_get(c))
        c.execute('UPDATE customers SET money=jxc_add(money,?) WHERE name=?',
                  (head['total'], head['supplier'].removeprefix('销售退货:')))
        c.execute('DELETE FROM purchase_items WHERE num=?', (num,))
        c.execute('DELETE FROM purchase_orders WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}



# ==================== 出入库明细专用查询 ====================
_MOVEMENT_ORDER = ' ORDER BY sm.mdate DESC, sm.id DESC'
_MOVEMENT_LIMIT = 1000


def _movement_filter(user, d1, d2, kw, pcode, billnum, pname, wid, direction, btype):
    if not user['rights'].get('moves', {}).get('read'):
        raise HTTPException(403, '没有出入库明细查询权限')
    try:
        for value in (d1, d2):
            if value and date.fromisoformat(value).isoformat() != value:
                raise ValueError
    except ValueError:
        raise HTTPException(400, '请核对出入库明细日期') from None
    if d1 and d2 and d1 > d2:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    scope, args = access.movement_condition(user)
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
    return ' AND '.join(conds), args


@app.get('/api/moves')
def moves_query(token: str = '', d1: str = '', d2: str = '', kw: str = '', pcode: str = '',
                billnum: str = '', pname: str = '', wid: int = 0, direction: int = 0, btype: str = '',
                preview: bool = False):
    user = auth(token)
    sql = (
        'SELECT sm.mdate, sm.billnum, sm.btype, '
        'COALESCE(po.custom_num, so.custom_num, "") AS custom_num, '
        'w.name AS warehouse, '
        'COALESCE(po.supplier, so.customer, ms.partner, ms.reason, "") AS partner, '
        'COALESCE(po.auditor, so.auditor, ms.auditor, "") AS auditor, '
        'p.code, p.barcode, p.name, p.unit, p.spec, p.color, p.brand, '
        'sm.qty, sm.price, jxc_mul(sm.qty,sm.price) AS amount, '
        'COALESCE(po.memo, so.memo, ms.reason, "") AS memo1, p.memo AS memo2, '
        'sm.direction, sm.operator '
        'FROM stock_moves sm JOIN products p ON sm.pid=p.id JOIN warehouses w ON sm.wid=w.id '
        'LEFT JOIN purchase_orders po ON po.num=sm.billnum '
        'LEFT JOIN sale_orders so ON so.num=sm.billnum '
        'LEFT JOIN misc_stock ms ON ms.num=sm.billnum '
        'WHERE ')
    with closing(db()) as c:
        current = _stock_reader(c, user, 'moves')
        condition, args = _movement_filter(current, d1, d2, kw, pcode, billnum, pname, wid, direction, btype)
        sql += condition + _MOVEMENT_ORDER + ' LIMIT ?'
        rows = [dict(r) for r in c.execute(sql, [*args, _MOVEMENT_LIMIT + int(preview)])]
    if preview:
        return {'rows': rows[:_MOVEMENT_LIMIT], 'has_more': len(rows) > _MOVEMENT_LIMIT}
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
    states = {(r['ptype'], r['audit'] or '待审核', r['stock_applied'], r['plan_num'],
               r['wid'], r['mdate'], r['inventory_tracked']) for r in rows}
    head = rows[0]
    if (len(states) != 1 or head['stock_applied'] not in (0, 1) or head['ptype'] not in access.KEYS
            or (head['audit'] or '待审核') not in ('已审核', '待审核')):
        raise HTTPException(409, '生产单明细状态不一致，请核对原单及库存流水')
    if not head['stock_applied']:
        if head['audit'] == '已审核' or head['inventory_tracked'] or any(r['receipt_moves_hash'] for r in rows):
            raise HTTPException(409, '生产单状态与库存流水不一致，请核对原单')
        _assert_clear(c, num)
    elif head['ptype'] == '生产领料':
        _verify_posted(c, num, head['ptype'], head['wid'], rows, -1)
    elif head['inventory_tracked']:
        _verify_posted(c, num, head['ptype'], head['wid'], rows, 1)
        if {r['receipt_moves_hash'] for r in rows} != {_receipt_hash(_receipt_moves(c, num))}:
            raise HTTPException(409, '生产入库流水已变动，请核对原单')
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
    if not math.isfinite(have) or have < qty:
        p = c.execute('SELECT name FROM products WHERE id=?', (pid,)).fetchone()
        msg = '库存不足，无法反审' if reversal else '库存不足'
        raise HTTPException(400, f"{msg}: {p['name'] if p else pid} (现有 {have}, 需 {qty})")
    c.execute('UPDATE stock SET qty=?,cost_amount=NULL WHERE pid=? AND wid=?', (qadd(have, -qty), pid, wid))


def _undo_production(c, rows):
    head = rows[0]
    if head['ptype'] == '生产入库' and not head['inventory_tracked']:
        _reverse_receipt(c, rows, head['num'])
    else:
        _undo_document(c, head, head['ptype'], rows, -1 if head['ptype'] == '生产领料' else 1)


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
        delta = qsum(amounts)
        if delta < 0:
            _deduct_receipt_stock(c, pid, wid, -delta, reversal=True)
        elif delta > 0:
            row = _locked_row(c, 'SELECT qty FROM stock WHERE pid=? AND wid=?', (pid, wid))
            if row is None:
                raise HTTPException(409, '原材料库存记录缺失，请核对后再操作')
            c.execute('UPDATE stock SET qty=?,cost_amount=NULL WHERE pid=? AND wid=?', (qadd(row['qty'], delta), pid, wid))
    c.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
    c.execute('UPDATE productions SET receipt_moves_hash=NULL WHERE num=?', (num,))


def _production_lines(req):
    # 批量开单和编辑保留原始请求供领料重试核对，禁止 int() 把小数或布尔值转成其他编号。
    wid, items = req.get('wid'), req.get('items')
    if type(wid) is not int or not 0 < wid <= 2**63-1:
        raise HTTPException(400, '请核对生产单仓库编号')
    if not isinstance(items, list) or not items:
        raise HTTPException(400, '请填写生产单明细')
    for index, item in enumerate(items, 1):
        pid = item.get('pid') if isinstance(item, dict) else None
        if type(pid) is not int or not 0 < pid <= 2**63-1:
            raise HTTPException(400, f'请核对生产单第 {index} 行商品编号')
    if 'plan_num' in req and not isinstance(req['plan_num'], str):
        raise HTTPException(400, '请核对材料领用计划号')
    return wid, items


def _production_maker(c, user, key, dept):
    current = _inventory_actor(c, user)
    access.require_entry(current, key, dept)
    return current


def _production_change(c, user, num, action, mobile_key, new_date=None):
    rows = _locked_production(c, num)
    access.require(user, rows, action, mobile_key)
    dates = [rows[0]['mdate']]
    if new_date:
        dates.append(new_date)
    _open_periods(c, *dates)
    actor = _inventory_actor(c, user)
    access.require(actor, rows, action, mobile_key)
    return rows, actor


def _production_version(c, user, num):
    # 必须在原单读取快照或写事务中取值。重建明细、重走审核和反结账都会使旧版本失效。
    rows = [dict(r) for r in c.execute('SELECT * FROM productions WHERE num=? ORDER BY id', (num,))]
    head = rows[0]
    if not access.allowed(user, head):
        return None
    period = _period_state(c, (head['mdate'] or '')[:7])
    last = c.execute('SELECT MAX(id) FROM production_audit_logs WHERE num=?', (num,)).fetchone()[0]
    fields = ['production', user['job_epoch'], user['id'], period['revision'], last, rows]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def _check_production_version(c, user, num, expected):
    if not expected or expected != _production_version(c, user, num):
        detail = ('生产单已变更，本次操作未执行，请重新核对原单' if expected else
                  '生产操作需要核对原单，请刷新页面或升级客户端')
        raise HTTPException(409, detail, headers={'X-JXC-Conflict': 'production-version'})


def _production_receipt_rows(c, num):
    return [dict(r) for r in c.execute(
        'SELECT id,ptype,mdate,wid,dept,receiver,operator,keyman,plan_num,pid,qty,price,memo,audit '
        'FROM productions WHERE num=? ORDER BY id', (num,))]


def _production_revision(user, rows):
    # 审核、反审不改变开单内容。编辑会重新生成明细行；关联计划也可能原地变更。
    lines = [{k: v for k, v in r.items() if k != 'audit'} for r in rows]
    return hashlib.sha256(json.dumps([user['id'], lines], sort_keys=True).encode()).hexdigest()


def _in_receipt_result(request_id, num, rows, expected, *, replayed=False):
    head = rows[0]
    total = bill_amount.money_sum(*(bill_amount.line(r['qty'], r['price']) for r in rows))
    result = dict(request_id=request_id, kind='prod_in', num=num, audit=head['audit'], total=total,
                  wid=head['wid'], mdate=head['mdate'], plan_num=head['plan_num'], dept=head['dept'],
                  materials=0, expected=expected)
    if expected or replayed:
        result['items'] = [dict(pid=r['pid'], qty=r['qty'], price=r['price']) for r in rows]
    if replayed:
        result['replayed'] = True
    return result


def _in_receipt(c, user, request_id, digest=None):
    current = _receipt_actor(c, user)
    rule = current['production']['prod_in']
    if not rule['read'] or not rule['create']:
        raise HTTPException(403, '核对生产入库回执需要查询和新建权限')
    saved = c.execute("SELECT billnum,payload_hash FROM trade_requests WHERE user_id=? AND kind='prod_in' AND request_id=?",
                      (current['id'], request_id)).fetchone()
    if not saved:
        raise HTTPException(404, '未找到生产入库回执，请核对原单')
    proof = saved['payload_hash'].split(':')
    rows = _production_receipt_rows(c, saved['billnum'])
    if not rows:
        raise HTTPException(409, '原入库单已删除，请先核对原单')
    access.require(current, rows, 'read', 'prod_in')
    access.require_entry(current, 'prod_in', rows[0]['dept'])
    if (len(proof) != 3 or proof[1] != _production_revision(current, rows) or
            rows[0]['operator'] != current['username'] or len({r['audit'] for r in rows}) != 1 or
            rows[0]['audit'] not in ('待审核', '已审核')):
        raise HTTPException(409, '原入库单已变更，请先核对原单，勿重复提交')
    if digest is not None and digest != proof[0]:
        raise HTTPException(409, '入库请求编号已使用，提交内容不同，请先核对原单')
    # 回执只说明原单已建，不为后续审核、反审或反结账签发新的操作版本。
    return _in_receipt_result(request_id, saved['billnum'], rows, proof[2] or None, replayed=True)


@app.get('/api/production/in-receipt')
def production_in_receipt(request_id: str = Query(pattern=_TRADE_REQUEST_ID), token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _in_receipt(c, user, request_id)


@app.post('/api/production/in_batch')
def production_in_batch(req: dict, token: str = ''):
    user = auth(token)
    access.require_entry(user, 'prod_in', req.get('dept'))
    mdate = req.get('mdate', date.today().isoformat())
    order_flow.validate_date(mdate)
    wid, items = _production_lines(req)
    dept = str(req.get('dept') or '').strip()
    keyman = req.get('keyman', ''); memo = req.get('memo', '')
    request_id = req.get('request_id')
    if 'request_id' in req:
        if not isinstance(request_id, str) or not re.fullmatch(_TRADE_REQUEST_ID, request_id):
            raise HTTPException(400, '入库请求编号无效')
        # 按原请求核对，不能用重试当天的日期或商品现价代替开单时的缺省值。
        payload = [req.get('mdate'), wid, dept, keyman, memo, req.get('plan_num', '').strip(), items]
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with DB_LOCK, closing(db()) as c:
        cur = c.cursor()
        try:
            if request_id and not _claim_stock_request(c, user, 'prod_in', request_id, digest):
                return _in_receipt(c, user, request_id, digest)
            _open_periods(c, mdate)
            user = _production_maker(c, user, 'prod_in', dept)
            plan = plans.lock(c, req.get('plan_num'))
            products = plans.validate(c, plan, '生产入库', wid, items)
            lines, total_amt = plans.priced_lines(items, products, issue=False)
            num = _next_production_num(c, 'SCR')
            for it in lines:
                cur.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,audit,price,stock_applied,keyman,plan_num) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (num, mdate, '生产入库', it['pid'], wid, it['qty'], user['username'], memo or it.get('memo', ''),
                             dept, '待审核', it['price'], 0, keyman, plan['num'] if plan else ''))
            expected = _production_version(c, user, num)
            if request_id:
                rows = _production_receipt_rows(c, num)
                proof = ':'.join((digest, _production_revision(user, rows), expected or ''))
                _store_stock_request(c, user, 'prod_in', request_id, num, proof)
                result = _in_receipt_result(request_id, num, rows, expected)
            else:
                result = dict(num=num, total=total_amt, materials=0, audit='待审核', expected=expected)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return result

class ProdAuditReq(BaseModel):
    status: str
    auditor: str = ''

@app.post('/api/production/{num}/audit')
def production_audit(num: str, req: ProdAuditReq, token: str = '', expected: str = _BILL_EXPECTED):
    return _audit_production(auth(token), num, req, expected)


def _audit_production(user, num, req, expected, mobile_key=None):
    """生产入库/领料审核与反审：保存待审核不动库存，审核时执行库存，反审时回冲。"""
    if req.status not in ('已审核', '待审核'):
        raise HTTPException(400, '生产单审核状态无效')
    with DB_LOCK, closing(db()) as c:
        action = 'audit' if req.status == '已审核' else 'reverse'
        rows, user = _production_change(c, user, num, action, mobile_key)
        old_audit = rows[0].get('audit') or '待审核'
        if old_audit == req.status:
            return {'ok': 1, 'unchanged': True}
        _check_production_version(c, user, num, expected)
        head = rows[0]
        ptype = head['ptype']
        plan = plans.lock(c, head['plan_num'])
        try:
            if old_audit == '已审核':
                _undo_production(c, rows)
                c.execute('UPDATE productions SET stock_applied=0,inventory_tracked=0,receipt_moves_hash=NULL WHERE num=?', (num,))
            elif not head['stock_applied']:
                plans.validate(c, plan, ptype, head['wid'], rows)
                _post_document(c, num, ptype, head['wid'], head['mdate'], rows,
                               -1 if ptype == '生产领料' else 1, user)
                digest = _receipt_hash(_receipt_moves(c, num)) if ptype == '生产入库' else None
                c.execute('UPDATE productions SET stock_applied=1,inventory_tracked=1,receipt_moves_hash=? WHERE num=?',
                          (digest, num))
            act = '反审' if old_audit == '已审核' and req.status != '已审核' else '审核'
            c.execute('INSERT INTO production_audit_logs(num,action,from_status,to_status,username,realname,memo,created_at) VALUES(?,?,?,?,?,?,?,?)',
                      (num, act, old_audit, req.status, user['username'], user.get('realname') or user['username'], req.auditor or '', datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            c.execute('UPDATE productions SET audit=?, auditor=? WHERE num=?',
                      (req.status, user.get('realname') or user['username'], num))
            plans.refresh(c, plan, reversing_issue=ptype == '生产领料' and old_audit == '已审核')
            updated = _production_version(c, user, num)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return {'ok': 1, 'expected': updated}



@app.get('/api/production/{num}')
def production_get(num: str, token: str = ''):
    user = auth(token)
    return _get_production(user, num)


def _get_production(user, num, mobile_key=None):
    with closing(db()) as c:
        user = _production_reader(c, user, mobile_key)
        rows = [period_read.record(r) for r in c.execute(
            'SELECT pr.*, p.code AS pcode, p.name AS pname, p.unit AS unit, p.spec AS spec, w.name AS wid_name, '
            f"{period_read.column('pr')}, "
            'EXISTS(SELECT 1 FROM material_requisitions mr WHERE mr.production_num=pr.num) AS mobile_posted '
            'FROM productions pr LEFT JOIN products p ON pr.pid=p.id LEFT JOIN warehouses w ON pr.wid=w.id '
            'WHERE pr.num=? ORDER BY pr.id', (num,))]
        if not rows:
            raise HTTPException(404, '生产单不存在')
        access.require(user, rows, 'read', mobile_key)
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
        expected = _production_version(c, user, num)
    head = {k: r0.get(k) for k in ['num', 'mdate', 'ptype', 'wid', 'wid_name', 'receiver', 'keyman', 'memo', 'audit', 'auditor', 'operator', 'makedate']}
    head['dept'] = dept or ''
    head['mobile_posted'] = bool(r0['mobile_posted'])
    head['period_closed'] = any(r['period_closed'] for r in rows)
    head['actions'] = [] if head['period_closed'] else access.actions(user, r0)
    if _ctx_web_user.get():
        head['unposted'] = unposted
        head['revision'] = r0['id']
        if not unposted:
            head['actions'] = [a for a in head['actions'] if a not in ('edit', 'delete')]
    head['plan_num'] = r0['plan_num'] or ''
    if head['actions']:
        head['expected'] = expected
    items = [{'pid': r['pid'], 'pcode': r.get('pcode', ''), 'pname': r.get('pname', ''),
              'unit': r.get('unit', ''), 'spec': r.get('spec', ''), 'qty': r.get('qty', 0),
              'price': r.get('price', 0), 'memo': r.get('memo', '')} for r in rows]
    return {'head': head, 'items': items, 'logs': logs}

@app.put('/api/production/{num}')
def production_update(num: str, req: dict, token: str = '', expected: str = _BILL_EXPECTED):
    return _update_production(auth(token), num, req, expected)


def _update_production(user, num, req, expected, mobile_key=None):
    wid, items = _production_lines(req)
    if 'mdate' in req:
        order_flow.validate_date(req['mdate'])
    dept = str(req.get('dept') or '').strip()
    if not isinstance(req.get('receiver', ''), str):
        raise HTTPException(400, '请核对领料人')
    receiver = (req.get('receiver') or '').strip()
    if not dept: raise HTTPException(400, '生产部门必填')
    with DB_LOCK, closing(db()) as c:
        old, user = _production_change(c, user, num, 'edit', mobile_key, req.get('mdate'))
        if mobile_key:
            if old[0]['audit'] != '待审核':
                raise HTTPException(409, '只能修改待审核单据，请刷新后核对')
            _check_unposted(c, num, old[0]['stock_applied'])
            if req.get('revision') != old[0]['id']:
                raise HTTPException(409, '单据已被修改，请返回详情刷新后再编辑')
        access.require_entry(user, access.KEYS[old[0]['ptype']], dept, 'edit')
        if any((r.get('audit') or '待审核') == '已审核' for r in old):
            raise HTTPException(400, '已审核单据请先反审后再修改')
        _check_production_version(c, user, num, expected)
        ptype = old[0].get('ptype') or '生产领料'
        is_issue = ptype == '生产领料'
        if is_issue and not receiver: raise HTTPException(400, '领料人必填')
        old_applied = any(int(r.get('stock_applied') or 0) == 1 for r in old)
        plan_num = str(req.get('plan_num', old[0]['plan_num']) or '').strip()
        locked = {n: plans.lock(c, n) for n in sorted({old[0]['plan_num'] or '', plan_num}) if n}
        products = plans.validate(c, locked.get(plan_num), ptype, wid, items)
        lines, _ = plans.priced_lines(items, products, issue=is_issue, original=old)
        cur = c.cursor()
        try:
            # 修改前回冲原单据已执行的库存（兼容旧版本保存即扣库存的单据）
            if old_applied:
                _undo_production(c, old)
            # 领料单编辑后仍为待审核，不立即扣库存；审核时统一扣减
            if is_issue:
                _check_outgoing(c, wid, items)
            c.execute('DELETE FROM productions WHERE num=?', (num,))
            for it in lines:
                cur.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,receiver,audit,price,stock_applied,keyman) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (num, req.get('mdate') or old[0].get('mdate'), ptype, it['pid'], wid, it['qty'],
                             old[0].get('operator') or user['username'], it.get('memo', req.get('memo', '')),
                             dept, receiver, old[0].get('audit') or '待审核', it['price'], 0, req.get('keyman', '') or old[0].get('keyman', '')))
            c.execute('UPDATE productions SET plan_num=? WHERE num=?', (plan_num, num))
            for plan in locked.values():
                plans.refresh(c, plan)
            updated = _production_version(c, user, num)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
    return {'ok': 1, 'num': num, 'expected': updated}

@app.delete('/api/production/{num}')
def production_delete(num: str, token: str = '', expected: str = _BILL_EXPECTED):
    return _delete_production(auth(token), num, expected)


def _delete_production(user, num, expected, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        rows, user = _production_change(c, user, num, 'delete', mobile_key)
        if mobile_key:
            for row in rows:
                _check_pending_delete(row, 'ptype', _WEB_PROD[mobile_key])
            _check_unposted(c, num, rows[0]['stock_applied'])
        if any((r.get('audit') or '待审核') == '已审核' for r in rows):
            raise HTTPException(400, '已审核单据请先反审后再删除')
        _check_production_version(c, user, num, expected)
        plan = plans.lock(c, rows[0]['plan_num'])
        try:
            if any(int(r.get('stock_applied') or 0) == 1 for r in rows):
                _undo_production(c, rows)
            c.execute('DELETE FROM productions WHERE num=?', (num,))
            plans.refresh(c, plan)
            c.commit()
        except HTTPException:
            c.rollback(); raise
        except Exception as e:
            c.rollback(); raise HTTPException(400, str(e))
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
        can_read = access.document_allowed(user, rows)
        reference = f" {num}（{head['audit']}，{head['makedate']}）" if can_read else ''
        msg = (f"近 {ISSUE_WINDOW} 分钟已有相同领料单{reference}。"
               "领料日期、部门、领料人、仓库、物料和数量均相同。请核对是否确需再领一次。")
        raise HTTPException(409, msg, headers={'X-JXC-Duplicate': challenge})


def _replay_issue(c, user, req, source, stored):
    current = _production_maker(c, user, 'prod_out', req.get('dept'))
    if source == 'plan':
        _require_stock_document(current, 'matplan')
    if not current['production']['prod_out']['read']:
        raise HTTPException(403, '没有领料单查询权限，请联系有权人员核对原单')
    try:
        result = json.loads(stored)
    except (TypeError, ValueError):
        result = None
    if not isinstance(result, dict) or not isinstance(result.get('num'), str) or not result.get('_revision'):
        raise HTTPException(409, '旧领料回执无法确认原单版本，请先核对原单，勿重复提交')
    rows = _production_receipt_rows(c, result['num'])
    if not rows:
        raise HTTPException(409, '原领料单已删除，请先核对原单')
    access.require(current, rows, 'read', 'prod_out')
    if (result.pop('_revision') != _production_revision(current, rows) or
            len({r['audit'] for r in rows}) != 1 or rows[0]['audit'] not in ('待审核', '已审核')):
        raise HTTPException(409, '原领料单已变更，请先核对原单，勿重复提交')
    return dict(result, audit=rows[0]['audit'], replayed=True)


def _submit_issue(user, req, source):
    access.require_entry(user, 'prod_out', req.get('dept'))
    order_flow.validate_date(req.get('mdate'))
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
                return _replay_issue(c, user, req, source, row['result'])
        _open_periods(c, req.get('mdate'))
        user = _production_maker(c, user, 'prod_out', req.get('dept'))
        if source == 'plan':
            _require_stock_document(user, 'matplan')
        plan = plans.lock(c, req.get('num') if source == 'plan' else req.get('plan_num'))
        if source == 'plan':
            if not plan or plan['status'] != '待领料':
                raise HTTPException(409, '该计划已转领料，请核对现有领料单')
            req = dict(req, wid=plan['wid'], memo='由领料计划转入', keyman=user.get('realname') or username,
                       items=[dict(r) for r in c.execute('SELECT pid,qty FROM material_plan_items WHERE num=?', (plan['num'],))])
        result = _save_issue(c, user, req, plan, 'SCQ' if source == 'batch' else 'SCL', digest)
        result['expected'] = _production_version(c, user, result['num'])
        if request_id:
            revision = _production_revision(user, _production_receipt_rows(c, result['num']))
            c.execute('UPDATE issue_requests SET result=? WHERE username=? AND request_id=?',
                      (json.dumps(dict(result, _revision=revision)), username, request_id))
        c.commit()
        return result


def _save_issue(c, user, req, plan, prefix, digest):
    wid, mdate, items = req['wid'], req['mdate'], req['items']
    dept, receiver = req['dept'].strip(), req['receiver'].strip()
    memo, keyman = req.get('memo', ''), req.get('keyman', '')
    products = plans.validate(c, plan, '生产领料', wid, items)
    lines, total = plans.priced_lines(items, products, issue=True)
    # 相同物料的并发保存先按顺序锁定库存，再核对刚提交的单据。
    _check_outgoing(c, wid, items)
    now = datetime.now()
    _check_recent_issues(c, user, mdate, wid, dept, receiver, items, now, digest, req.get('duplicate_confirmation'))
    num = _next_production_num(c, prefix)
    for it in lines:
        c.execute('INSERT INTO productions(num,mdate,ptype,pid,wid,qty,operator,memo,dept,receiver,audit,price,stock_applied,keyman,plan_num,makedate) '
                  'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (num, mdate, '生产领料', it['pid'], wid, it['qty'], user['username'], memo or it.get('memo', ''),
                   dept, receiver, '待审核', it['price'], 0, keyman, plan['num'] if plan else '',
                   now.strftime('%Y-%m-%d %H:%M:%S')))
    plans.refresh(c, plan)
    return {'num': num, 'total': total, 'audit': '待审核', 'materials': len(items)}


@app.post('/api/production/out_batch')
def production_out_batch(req: dict, token: str = ''):
    user = auth(token)
    _production_lines(req)
    dept = str(req.get('dept') or '').strip()
    if not isinstance(req.get('receiver', ''), str):
        raise HTTPException(400, '请核对领料人')
    receiver = req.get('receiver', '').strip()
    if not dept: raise HTTPException(400, '领料部门必填')
    if not receiver: raise HTTPException(400, '领料人必填')
    return _submit_issue(user, dict(req, dept=dept, receiver=receiver), 'batch')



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


@_rows_api('/api/stock2')
def stock2_list(wid: int = 0, kw: str = '', hide0: int = 0, token: str = ''):
    return _snapshot_rows(auth(token), ('stock2', wid, kw, hide0), _inventory_reader,
                          lambda c, _: _stock2_rows(c, wid, kw, hide0))


def _stock2_rows(c, wid, kw, hide0):
    method = cost_method_get(c)
    amount, join = transfer_cost.valuation_sql(method)
    # 按每个商品和仓库的有序索引查最近一次盘点与出库。无需每次搜索都扫描历史流水。
    sql = f'''
           SELECT s.pid,s.wid,w.name AS warehouse,p.code,p.name,p.unit,p.spec,p.color,p.brand,
                  p.sort,p.price_in,p.price_maxin,p.price_min,s.qty,
                  {transfer_cost.unit_sql(method, amount)} AS cost,
                  CASE WHEN s.qty=0 THEN 0 ELSE {amount} END AS amount,
                  p.lowqty,p.maxqty,s.pos,
                  (SELECT MAX(substr(mdate,1,10)) FROM stock_moves WHERE pid=s.pid AND wid=s.wid
                   AND btype IN ('盘点','库存盘点')) AS last_check,
                  (SELECT MAX(substr(mdate,1,10)) FROM stock_moves WHERE pid=s.pid AND wid=s.wid
                   AND btype='销售出库' AND direction=-1) AS last_sale
           FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id
           {join} WHERE 1=1'''
    args = []
    if wid: sql += ' AND s.wid=?'; args.append(wid)
    if kw:
        sql += ' AND (p.code LIKE ? OR p.name LIKE ? OR p.pym LIKE ? OR p.barcode LIKE ? OR p.spec LIKE ?)'
        args += ['%' + kw + '%'] * 5
    if hide0: sql += ' AND s.qty <> 0'
    sql += ' ORDER BY w.name, p.code'
    return [dict(r) for r in c.execute(sql, args)]

def _adjustment_user(token):
    # 调整属于电脑端的产品库存菜单；手机上的库存查询始终只读。
    user = auth(token)
    if _ctx_web_user.get():
        raise HTTPException(403, '手机端不支持直接调整库存')
    _require_stock_document(user, 'stock')
    return user


def _adjustment_view(c, user, pid, wid, method):
    # 与库存表使用相同的计价口径。尚未建库存行的商品也可核对零余额。
    amount, join = transfer_cost.valuation_sql(method)
    row = c.execute(f'''
        SELECT p.id AS pid,w.id AS wid,p.code,p.name,w.name AS warehouse,
               COALESCE(s.qty,0) AS qty,COALESCE(s.pos,'') AS pos,p.price_in,
               {transfer_cost.unit_sql(method, amount)} AS cost,
               CASE WHEN COALESCE(s.qty,0)=0 THEN 0 ELSE {amount} END AS amount,
               (SELECT MAX(m.id) FROM stock_moves m WHERE m.pid=p.id AND m.wid=w.id) AS last_move
        FROM products p CROSS JOIN warehouses w LEFT JOIN stock s ON s.pid=p.id AND s.wid=w.id
        {join} WHERE p.id=? AND w.id=? AND COALESCE(w.stop,0)=0''', (pid, wid)).fetchone()
    if not row:
        raise HTTPException(404, '商品或仓库不可用，请刷新库存')
    view = dict(row)
    for key in ('qty', 'cost', 'amount'):
        view[key] = float(view[key] or 0)
    fields = ['stock-adjust', user['job_epoch'], user['id'], method, view]
    view['expected'] = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
    del view['last_move']
    return view


@app.get('/api/stock/adjust')
def adjustment_view(pid: int = Query(gt=0, le=2**63-1), wid: int = Query(gt=0, le=2**63-1), token: str = ''):
    user = _adjustment_user(token)
    with closing(db()) as c:
        user = _stock_reader(c, user, 'stock')
        return _adjustment_view(c, user, pid, wid, cost_method_get(c))


def _lock_adjustment(c, user, req, request):
    actor = _stock_actor(c, user, 'stock', 'read')
    method = cost_method_get(c)
    pid, wid = req.pid, req.wid
    catalog.warehouses(c, wid)
    # 零库存调增会使用档案进价。锁住商品与库存后再核对，首次建行也按同一顺序。
    if not c.execute('SELECT id FROM products WHERE id=?' + (' FOR SHARE' if c._is_pg else ''), (pid,)).fetchone():
        raise HTTPException(404, '商品不存在，请刷新库存')
    c.execute('INSERT INTO stock(pid,wid,qty,price,cost) VALUES(?,?,0,0,0) ON CONFLICT(pid,wid) DO NOTHING',
              (pid, wid))
    _locked_row(c, 'SELECT pid FROM stock WHERE pid=? AND wid=?', (pid, wid))
    view = _adjustment_view(c, actor, pid, wid, method)
    if request.headers.getlist('X-JXC-Expected') != [view['expected']]:
        raise HTTPException(409, '调整依据缺失或已变化，未保存，请刷新库存后重新核对',
                            headers={'X-JXC-Conflict': 'stock-version'})
    return actor, method, view


class StockTarget(BaseModel):
    wid: StockId
    pid: StockId


class StockAdjReq(StockTarget):
    value: Number
    mode: str = 'add'   # add=增减, set=设为

@app.post('/api/stock/adjust')
def stock_adjust(req: StockAdjReq, request: Request, token: str = ''):
    user = _adjustment_user(token)
    if req.mode not in ('add', 'set') or not math.isfinite(req.value):
        raise HTTPException(400, '库存调整方式或数量无效')
    value = bill_amount.check(req.value)
    with DB_LOCK, closing(db()) as c:
        now = datetime.now()
        day = now.date().isoformat()
        _open_periods(c, day)
        user, _, _ = _lock_adjustment(c, user, req, request)
        num = 'ADJ' + now.strftime('%Y%m%d%H%M%S%f') + secrets.token_hex(4)
        book = _inventory(c, num, req.wid, day, user, [req.pid])
        old = book.before[req.pid]['qty']
        newqty = value if req.mode == 'set' else qadd(old, value)
        if newqty < 0:
            raise HTTPException(400, '调整后库存不能为负数')
        diff = qadd(newqty, -old)
        if diff:
            book.move(req.pid, diff, '调整')
            c.commit()
    return {'ok': 1, 'qty': newqty}

class StockCostReq(StockTarget):
    cost: Number

@app.post('/api/stock/adjcost')
def stock_adjcost(req: StockCostReq, request: Request, token: str = ''):
    user = _adjustment_user(token)
    if req.cost < 0:
        raise HTTPException(400, '成本不能为负数')
    with DB_LOCK, closing(db()) as c:
        _open_periods(c, date.today().isoformat())
        _, method, row = _lock_adjustment(c, user, req, request)
        if method == 'fifo' and c.execute(
                'SELECT 1 FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 LIMIT 1',
                (req.pid, req.wid)).fetchone():
            raise HTTPException(409, '当前库存按先进先出分层计价，请核对原入库单成本')
        # 移动平均单价只保留十位小数，未改价时不能用它反算并覆盖精确结存金额。
        if req.cost == row['cost']:
            return {'ok': 1}
        bill_amount.line(row['qty'], req.cost)
        c.execute('UPDATE stock SET cost=?,cost_amount=NULL WHERE pid=? AND wid=?', (req.cost, req.pid, req.wid))
        c.commit()
    return {'ok': 1}

class StockPosReq(StockTarget):
    pos: str

@app.post('/api/stock/adjpos')
def stock_adjpos(req: StockPosReq, request: Request, token: str = ''):
    user = _adjustment_user(token)
    with DB_LOCK, closing(db()) as c:
        _lock_adjustment(c, user, req, request)
        c.execute('UPDATE stock SET pos=? WHERE pid=? AND wid=?', (req.pos, req.pid, req.wid))
        c.commit()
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


@app.get('/api/miscq')
def miscq_list(bname: str, token: str = '', d1: str = '', d2: str = '', wfrom: int = 0, wto: int = 0,
               wid: int = 0, audit: str = '', kw: str = '', pending: bool = False):
    user = auth(token)
    with closing(db()) as c:
        current = _stock_reader(c, user)
        return _miscq_rows(c, current, bname, d1, d2, wfrom, wto, wid, audit, kw, pending)


def _miscq_rows(c, user, bname, d1, d2, wfrom, wto, wid, audit, kw, pending=False):
    _require_stored_stock(user, bname)
    if pending and (bname not in ('调拨', '盘点') or not user['rights'][_MISC_KEYS[bname]]['write']):
        return []
    conds, args = ['ms.btype=?'], [bname]
    if pending: conds.append(period_read.pending('ms'))
    if d1: conds.append("substr(ms.mdate,1,10)>=?"); args.append(d1)
    if d2: conds.append("substr(ms.mdate,1,10)<=?"); args.append(d2)
    if wfrom: conds.append('ms.wid_from=?'); args.append(wfrom)
    if wto: conds.append('ms.wid_to=?'); args.append(wto)
    if wid: conds.append('ms.wid=?'); args.append(wid)
    if audit: conds.append("COALESCE(ms.audit,'待审核')=?"); args.append(audit)
    if bname == '调拨' and re.fullmatch(r'DB[0-9]{11,}', kw.upper()):
        conds.append('ms.num=?')
        args.append(kw.upper())
    elif kw:
        fields = ['ms.num', 'ms.reason', 'ms.custom_num']
        if bname == '调拨':
            fields.append('ms.keyman')
        conds.append('(' + ' OR '.join(f'{column} LIKE ?' for column in fields) + ')')
        args += ['%' + kw + '%'] * len(fields)
    return [period_read.record(r) for r in c.execute(
        'SELECT ms.num, ms.mdate, ms.btype, ms.reason, ms.keyman, ms.operator, ms.total, '
        f"{period_read.column('ms')}, "
        'ms.wid, ms.wid_from, ms.wid_to, ms.custom_num, COALESCE(ms.audit,\'待审核\') AS audit, ms.auditor, '
        'w.name AS warehouse, wf.name AS wname_from, wt.name AS wname_to '
        'FROM misc_stock ms '
        'LEFT JOIN warehouses w ON ms.wid=w.id '
        'LEFT JOIN warehouses wf ON ms.wid_from=wf.id '
        'LEFT JOIN warehouses wt ON ms.wid_to=wt.id '
        'WHERE ' + ' AND '.join(conds) + ' ORDER BY ms.mdate DESC, ms.num DESC', args)]

@app.get('/api/miscq/{num}')
def miscq_detail(num: str, token: str = ''):
    return _stock_detail(auth(token), num)


def _stock_detail(user, num, expected=None):
    with closing(db()) as c:
        user = _stock_reader(c, user)
        head = c.execute(f'SELECT doc.*, {period_read.column()} FROM misc_stock doc WHERE num=?', (num,)).fetchone()
        if not head or (expected and head['btype'] != _WEB_MISC[expected]):
            raise HTTPException(404, '单据不存在或类型不匹配')
        _require_stored_stock(user, head['btype'])
        items = [dict(r) for r in c.execute('SELECT i.*,p.unit FROM misc_stock_items i '
                                             'LEFT JOIN products p ON p.id=i.pid WHERE i.num=? ORDER BY i.id', (num,))]
        public_head = period_read.record(head)
        public_head.pop('transfer_state', None)
        result = {'head': public_head, 'items': items}
        key = _MISC_KEYS[head['btype']]
        if key in get_args(DirectMiscType):
            # 委外只在电脑端操作，权限取自库存菜单；改删前必须核对所见版本。
            public_head['actions'] = []
            if (not _ctx_web_user.get() and not public_head['period_closed'] and _stock_document_rights(user, key)[1]
                    and head['audit'] == '已审核' and head['stock_applied'] == 1 and items):
                public_head['actions'] = ['edit', 'delete']
                public_head['expected'] = _misc_version(c, user, num)
            return result
        posted_on_save = head['btype'] in ('调拨', '盘点')
        if posted_on_save or head['btype'] in ('其它入库', '其它出库'):
            result['logs'] = [dict(r) for r in c.execute(
                'SELECT billnum,btype,action,username,ts FROM approval_logs WHERE billnum=? AND btype=? ORDER BY id',
                (num, head['btype']))]
            actions = []
            if not public_head['period_closed'] and user['rights'][key]['write']:
                if head['audit'] == '待审核' and head['stock_applied'] == int(posted_on_save):
                    actions = ['audit', 'delete'] if posted_on_save else ['edit', 'audit', 'delete']
                elif head['audit'] == '已审核' and head['stock_applied'] == 1:
                    actions = ['reverse']
            public_head['actions'] = actions
            if actions:
                public_head['expected'] = _misc_version(c, user, num)
        return result

class MiscqAuditReq(BaseModel):
    status: str
    auditor: str = ''


@app.post('/api/miscq/{num}/audit')
def miscq_audit(num: str, req: MiscqAuditReq, request: Request, token: str = ''):
    return _audit_miscq(auth(token), num, req.status, _miscq_expected(request))


def _check_posted_stock(c, user, head, expected, mobile_key):
    if head['stock_applied'] != 1 or head['audit'] not in ('待审核', '已审核'):
        raise HTTPException(409, '库存状态异常，请核对原单')
    if mobile_key or expected is not None:
        _check_misc_version(c, user, head['num'], expected, head['btype'])


def _audit_miscq(user, num, status, expected, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=?', (num,))
        if mobile_key and (not head or head['btype'] != _WEB_MISC[mobile_key]):
            raise HTTPException(404, '单据不存在或类型不匹配')
        if head and head['btype'] in ('其它入库', '其它出库'):
            return _audit_misc(c, head, status, user, expected)
        if not head or head['btype'] not in ('调拨', '盘点') or status not in ('待审核', '已审核'):
            raise HTTPException(409, '单据不存在或不支持此审核操作')
        _require_stored_stock(user, head['btype'], 'change')
        if head['audit'] != status:
            _open_periods(c, head['mdate'])
        user = _stock_actor(c, user, _MISC_KEYS[head['btype']], 'change')
        if head['audit'] == status:
            return {'ok': 1, 'num': num, 'unchanged': True}
        _check_posted_stock(c, user, head, expected, mobile_key)
        c.execute('UPDATE misc_stock SET audit=?,auditor=? WHERE num=?',
                  (status, user['realname'] or user['username'], num))
        _log_approval(c, num, head['btype'], '审核' if status == '已审核' else '反审核', user['username'])
        version = _misc_version(c, user, num)
        c.commit()
    return {'ok': 1, 'num': num, 'audit': status, 'expected': version}



def _reverse_check(c, head, moves):
    num, wid = head['num'], head['wid']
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
    from inventory_sync import reverse
    reverse(c, head, cost_method_get(c))
    c.execute('DELETE FROM purchase_items WHERE num=?', (num,))
    c.execute('DELETE FROM purchase_orders WHERE num=?', (num,))


@app.delete('/api/miscq/{num}')
def miscq_del(num: str, request: Request, token: str = ''):
    return _delete_miscq(auth(token), num, _miscq_expected(request))


def _delete_miscq(user, num, expected, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        head = _locked_row(c, 'SELECT * FROM misc_stock WHERE num=?', (num,))
        if not head:
            raise HTTPException(404, '不存在')
        if mobile_key:
            _check_pending_delete(head, 'btype', _WEB_MISC[mobile_key])
        _require_stored_stock(user, head['btype'], 'change')
        if head['btype'] == '生产退料':
            raise HTTPException(409, '请从生产退料查询撤销退料单')
        if head['btype'] not in ('盘点', '调拨'):
            raise HTTPException(409, '请从对应的出入库查询页面撤销单据')
        _open_periods(c, head['mdate'])
        user = _stock_actor(c, user, _MISC_KEYS[head['btype']], 'change')
        _check_posted_stock(c, user, head, expected, mobile_key)
        cur = c.cursor()
        if head['btype'] == '盘点' or num.startswith('PD'):
            moves = c.execute('SELECT btype,pid,wid,qty,direction FROM stock_moves WHERE billnum=?', (num,)).fetchall()
            _reverse_check(c, head, moves)
        else:
            transfer_cost.reverse(c, head, cost_method_get(c), mobile=bool(mobile_key))
        cur.execute('DELETE FROM stock_moves WHERE billnum=?', (num,))
        cur.execute('DELETE FROM misc_stock_items WHERE num=?', (num,))
        cur.execute('DELETE FROM misc_stock WHERE num=?', (num,))
        c.commit()
    return {'ok': 1, 'num': num}



# ==================== 财务往来账务(单据流水主从) ====================
@app.get('/api/finance/bills')
def finance_bills(kind: str = 'supplier', partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_report(user, kind, 'flow')
        return trade_ledger.window(c, kind, partner, d1, d2)[0][::-1]

@app.get('/api/finance/bill/{num}')
def finance_bill_detail(num: str, token: str = ''):
    with _finance_read(token) as (c, user):
        row = c.execute("SELECT 'customer' FROM trade_sales WHERE num=? UNION ALL "
                        "SELECT 'supplier' FROM trade_purchases WHERE num=?", (num, num)).fetchone()
        if not row:
            return dict(items=[])
        funds.require_report(user, row[0], 'flow')
        return dict(items=trade_ledger.details(c, num))



# ==================== 应付/应收 汇总(易特列: 应付/实付/优惠/欠款/已开票/未开票) ====================
@app.get('/api/finance/summary2')
def finance_summary2(kind: str = 'supplier', token: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_report(user, kind, 'summary')
        return trade_ledger.summary(c, kind, d1, d2)



# ==================== 对账单 ====================
@app.get('/api/finance/statement')
def finance_statement(kind: str = 'supplier', partner: str = '', token: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_report(user, kind, 'statement')
        # 手机从往来汇总进入对账详情，电脑的对账菜单独立授权。
        if _ctx_web_user.get():
            funds.require_report(user, kind, 'summary')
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


@app.get('/api/income_expense_q')
def ie_list_q(ietype: str = '', token: str = '', d1: str = '', d2: str = '', category: str = '', audit: str = ''):
    conds, args = [], []
    if ietype: conds.append('ietype=?'); args.append(ietype)
    if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
    if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
    if category: conds.append('category=?'); args.append(category)
    if audit: conds.append("COALESCE(audit,'待审核')=?"); args.append(audit)
    w = (' WHERE ' + ' AND '.join(conds)) if conds else ''
    with _finance_read(token) as (c, user):
        _ie_read(user, ietype)
        return [period_read.record(r) for r in c.execute(
            f'SELECT doc.*, {period_read.column()} FROM income_expense doc' + w + ' ORDER BY mdate DESC, num DESC', args)]

def _audit_fund(user, num, status, *, prepaid, mobile_key=None):
    if status not in ('待审核', '已审核'):
        raise HTTPException(400, '无效的审核状态')
    table = 'bank_bills' if prepaid else 'income_expense'
    with DB_LOCK, closing(db()) as c:
        row, actor = _locked_fund(c, user, num, prepaid=prepaid, mobile_key=mobile_key)
        funds.verify_recorded(c, num)
        old = row['audit'] or '待审核'
        if old not in ('待审核', '已审核'):
            raise HTTPException(409, '原单审核状态异常，请先核对')
        if status != old:
            auditor = (actor['realname'] or actor['username']) if status == '已审核' else ''
            c.execute(f'UPDATE {table} SET audit=?,auditor=? WHERE num=?', (status, auditor, num))
            if not prepaid and row['account']:
                changed = c.execute('UPDATE bank_bills SET audit=?,auditor=? WHERE num=? AND btype=? '
                                    'AND account=? AND amount=? AND mdate=?',
                                    (status, auditor, num, '银行' + row['ietype'], row['account'], row['amount'], row['mdate']))
                if not changed.rowcount:
                    raise HTTPException(409, '收支单与银行流水不符，请先核对原单')
            c.commit()
    return {'ok': 1, 'status': status}


@app.post('/api/income_expense/{num}/audit')
def ie_audit(num: str, req: AuditReq, token: str = ''):
    return _audit_fund(auth(token), num, req.status, prepaid=False)

@app.get('/api/bankflow')
def bankflow_list(token: str = '', account: str = '', d1: str = '', d2: str = ''):
    with _finance_read(token) as (c, user):
        funds.require_menu(user, 'bank_flow')
        return funds.flow(c, account, d1, d2)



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


@app.get('/api/fundbill')
def fundbill_list(btype: str, token: str = '', partner: str = '', d1: str = '', d2: str = '', audit: str = '',
                  pending: bool = False):
    if btype not in PREPAID_PREFIX:
        raise HTTPException(400, '未知预收付类型')
    with _finance_read(token) as (c, user):
        funds.require(user, btype)
        if pending and not user['rights'][funds.FUNDS[btype]]['write']:
            return []
        scope, values = funds.document_filter(user, btype)
        conds, args = ['btype=?', scope], [btype, *values]
        if pending: conds.append(period_read.pending())
        if partner: conds.append('partner=?'); args.append(partner)
        if d1: conds.append('substr(mdate,1,10)>=?'); args.append(d1)
        if d2: conds.append('substr(mdate,1,10)<=?'); args.append(d2)
        if audit: conds.append("COALESCE(audit,'待审核')=?"); args.append(audit)
        sql = f'SELECT doc.*, {period_read.column()} FROM bank_bills doc WHERE ' + ' AND '.join(conds) + ' ORDER BY mdate DESC, num DESC'
        return [period_read.record(r) for r in c.execute(sql, args)]

class FundBillReq(TradeRequest):
    btype: str
    partner: str
    mdate: str
    account: str = ''
    amount: Number = 0
    way: str = ''
    keyman: str = ''
    memo: str = ''

@app.post('/api/fundbill')
def fundbill_add(req: FundBillReq, token: str = ''):
    return _post_funds(req, auth(token), req.btype, PREPAID_PREFIX)

@app.delete('/api/fundbill/{num}')
def fundbill_del(num: str, token: str = ''):
    return _delete_fundbill(auth(token), num)


def _delete_fundbill(user, num, mobile_key=None):
    with DB_LOCK, closing(db()) as c:
        row, _ = _locked_fund(c, user, num, prepaid=True, mobile_key=mobile_key)
        _check_pending_delete(row)
        funds.verify_recorded(c, num, deleting=True)
        if row['account']:
            funds.post(c, row['btype'], row['amount'], row['account'], reverse=True)
        c.execute('DELETE FROM bank_bills WHERE num=?', (num,))
        c.commit()
    return {'ok': 1}

@app.post('/api/fundbill/{num}/audit')
def fundbill_audit(num: str, req: AuditReq, token: str = ''):
    return _audit_fund(auth(token), num, req.status, prepaid=True)



# ==================== B1: 信用额度 + 审核留痕 ====================
def _ensure_credit_tables():
    with DB_LOCK:
        cc = db()
        have = set(r[1] for r in cc.execute('PRAGMA table_info(customers)'))
        if 'credit_limit' not in have:
            cc.execute('ALTER TABLE customers ADD COLUMN credit_limit REAL DEFAULT 0')
        cc.execute('CREATE TABLE IF NOT EXISTS approval_logs(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, action TEXT, level INTEGER DEFAULT 1, username TEXT, remark TEXT, ts TEXT)')
        cc.commit(); cc.close()


def _setting_get(c, key, default=''):
    r = c.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return r['value'] if r else default

class CreditReq(BaseModel):
    credit_limit: Number

@app.post('/api/customer_credit/{cid}')
def customer_credit_set(cid: int, req: CreditReq, token: str = ''):
    user = auth(token)
    _require_biz(user, 'customers')
    if req.credit_limit < 0:
        raise HTTPException(400, '信用额度不能为负数')
    with DB_LOCK, closing(db()) as c:
        user = _settings_actor(c, user)
        _require_biz(user, 'customers')
        partners.locked_profile(c, user, 'customers', cid)
        c.execute('UPDATE customers SET credit_limit=? WHERE id=?', (req.credit_limit, cid))
        c.commit()
    return {'ok': 1}

class _ModeChange(BaseModel, extra='forbid'):
    expected: str = Field(default_factory=str, pattern=r'^[0-9a-f]{64}$')


def _mode_stamp(user, name, value):
    fields = [name, user['job_epoch'], user['id'], value]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _check_mode(request, user, key, current, expected):
    packaged = request is not None and request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
    if (packaged or expected) and expected != _mode_stamp(user, key, current):
        raise HTTPException(409, '设置、操作员或账套已变化，请刷新后重新核对')


class CreditModeReq(_ModeChange):
    mode: str   # off | warn | block

@app.get('/api/credit_mode')
def credit_mode_get(token: str = '', review: bool = False):
    user = auth(token)
    _require_biz(user, 'customers')
    with closing(db()) as c:
        result = {'mode': _setting_get(c, 'credit_mode', 'warn')}
        if review:
            result['expected'] = _mode_stamp(user, 'credit_mode', result['mode'])
        return result

@app.post('/api/credit_mode')
def credit_mode_set(req: CreditModeReq, token: str = '', request: Request = None):
    user = auth(token)
    _require_biz(user, 'customers')
    if req.mode not in ('off', 'warn', 'block'):
        raise HTTPException(400, '信用管控模式无效')
    with DB_LOCK, closing(db()) as c:
        _require_biz(_settings_actor(c, user), 'customers')
        if c._is_pg:
            # 首次设置时还没有可锁的配置行。
            c.execute('SELECT pg_advisory_xact_lock(72872,4)')
        _check_mode(request, user, 'credit_mode', _setting_get(c, 'credit_mode', 'warn'), req.expected)
        c.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                  ('credit_mode', req.mode))
        c.commit()
    return {'ok': 1}

@app.get('/api/customers_credit')
def customers_credit(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        user = _report_reader(c, user, 'customers_credit')
        rows = _customer_choices(c, user, 'id,name,COALESCE(money,0) AS receivable,'
                                 'COALESCE(credit_limit,0) AS credit_limit', order='receivable DESC,id')
    for r in rows:
        r['over'] = 1 if (r['credit_limit'] > 0 and r['receivable'] > r['credit_limit']) else 0
    return rows

@app.get('/api/approval/logs/{num}')
def approval_logs(num: str, token: str = ''):
    return _approval_history(auth(token), num, 'approval_logs', 'id')


def _approval_history(user, num, table, sort):
    with closing(db()) as c:
        user = _review_reader(c, user)
        rows = [dict(r) for r in c.execute(f'SELECT * FROM {table} WHERE billnum=? ORDER BY {sort}', (num,))]
        if any(not _bill_readable(user, row['btype']) for row in rows):
            raise HTTPException(403, '没有该单据的查询权限')
        # Logs survive deletion. A restricted account needs a visible original bill.
        if any(row['btype'] == '销售单' for row in rows) and partners.restricted(c, user):
            head = c.execute('SELECT customer FROM sale_orders WHERE num=?', (num,)).fetchone()
            if not head or not partners.can_contact(c, user, head['customer']):
                return []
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


def cost_method_get(c):
    # 计价方式在同一笔业务内必须一致。PG 共享事务锁允许不同商品并行过账。
    if c._is_pg:
        c.execute('SELECT pg_advisory_xact_lock_shared(72872,2)')
    return _setting_get(c, 'cost_method', 'moving')

def _require_biz_stock(user):
    _require_biz(user, 'stock')
    _require_stock_document(user, 'stock')


def _biz_stock_reader(c, user):
    current = _stock_reader(c, user)
    _require_biz_stock(current)
    return current


@app.get('/api/cost_method')
def api_cost_method_get(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _biz_stock_reader(c, user)
        return {'method': cost_method_get(c)}

class CostMethodReq(_ModeChange):
    method: str  # moving | fifo

@app.post('/api/cost_method')
def api_cost_method_set(req: CostMethodReq, token: str = '', request: Request = None):
    user = auth(token)
    _require_biz_stock(user)
    if req.method not in ('moving', 'fifo'):
        raise HTTPException(400, '请选择移动加权或先进先出')
    with DB_LOCK, closing(db()) as c:
        # 与过账顺序一致，先锁操作员再锁计价方法。SQLite 在锁定操作员时开始写事务。
        _require_biz_stock(_settings_actor(c, user))
        if c._is_pg:
            c.execute('SELECT pg_advisory_xact_lock(72872,2)')
        current = _setting_get(c, 'cost_method', 'moving')
        _check_mode(request, user, 'cost_method', current, req.expected)
        if req.method != current:
            from inventory_sync import verify_cost_change
            verify_cost_change(c, req.method)
            c.execute("INSERT INTO settings(key,value) VALUES('cost_method',?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (req.method,))
        c.commit()
    return {'ok': 1}


def _sale_line(c, num, req, it, total, code='', name=''):
    cur = c.cursor()
    cost, amount = cost_out(cur, c, it.pid, req.wid, it.qty, num, req.mdate, with_amount=True)
    if not it.batchno:
        batch_out(cur, c, it.pid, req.wid, it.qty, num)
    c.execute('INSERT INTO sale_items(num,pid,pcode,pname,qty,price,discont,total,memo,cost,cost_amount,batchno) '
              'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (num, it.pid, code, name, it.qty, it.price, it.discont, total,
                                                  it.memo, cost, amount, it.batchno))


def _purchase_line(c, num, req, it, total, product=None):
    if product is None:
        product = c.execute('SELECT code,name FROM products WHERE id=?', (it.pid,)).fetchone()
    if not math.isfinite(it.qty) or it.qty <= 0 or not product:
        raise HTTPException(400, '请检查采购商品和数量')
    code, name = product['code'], product['name']
    cur = c.cursor()
    original = stock_add(c, it.pid, req.wid, it.qty, it.price, 1, tracked=True)
    cost_in(cur, c, it.pid, req.wid, it.qty, it.price, num, req.mdate)
    bn = batch_in(cur, c, it.pid, req.wid, it.qty, it.price, num, req.mdate, it.batchno)
    c.execute('INSERT INTO purchase_items(num,pid,pcode,pname,qty,price,total,memo,batchno,cost_amount) '
              'VALUES(?,?,?,?,?,?,?,?,?,?)', (num, it.pid, code, name, it.qty, it.price, total, it.memo, bn, total))
    return original


def _cost_amount(row, qty=None):
    """旧库存和旧销售行没有总成本时才按单价重算，零金额也是有效的账面金额。"""
    if row is None:
        return 0
    if row['cost_amount'] is not None:
        return bill_amount.check(row['cost_amount'])
    return bill_amount.line(row['qty'] if qty is None else qty, row['cost'])


def _fifo_sale_restore_cost(c, pid, wid, stock, lines, layers, unlayered):
    """原成本层另行回冲。未分层期初按原销售结转额恢复，不沿用后来补货的单价。"""
    if not stock or (stock['cost_amount'] is not None and (stock['qty'] or stock['cost_amount'])):
        raise HTTPException(409, '库存与当前计价方法不一致，请先核对成本')
    cost = stock['cost'] or 0
    if any(r['cost_amount'] is None for r in layers):
        if unlayered:
            raise HTTPException(409, '历史销售单缺少分层金额，无法确认期初成本')
        return cost
    value = bill_amount.money_sum(*(_cost_amount(r) for r in lines), *(-r['cost_amount'] for r in layers))
    if not unlayered:
        if value and all(r['cost_amount'] is not None for r in lines):
            raise HTTPException(409, '销售结转金额与成本层不一致，请先核对原单')
        return cost
    active = c.execute('SELECT COALESCE(jxc_sum(qty_remain),0) FROM cost_layers '
                       'WHERE pid=? AND wid=? AND qty_remain>0', (pid, wid)).fetchone()[0]
    opening = qadd(stock['qty'], -active)
    if opening >= 0 and value >= 0:
        if transfer_cost.unlayered_cost(opening, unlayered, cost) == value:
            return cost
        if not opening:
            original = bill_amount.ratio(value, unlayered)
            if bill_amount.line(unlayered, original) == value:
                return original
    raise HTTPException(409, '期初库存的成本已变化，无法按原金额撤销销售，请核对后续业务')


def _restore_sale(c, num, wid, items, *, check_only=False):
    moving = cost_method_get(c) == 'moving'
    by_product = defaultdict(list)
    named = defaultdict(list)
    for item in items:
        by_product[item['pid']].append(item)
        if item['batchno']:
            named[item['pid'], item['batchno']].append(item['qty'])
    movements = {}
    for table, sql in (
        ('batch_moves', 'SELECT * FROM batch_moves WHERE billnum=?'),
        ('cost_moves', 'SELECT m.*,l.billnum AS layer_bill FROM cost_moves m '
                       'LEFT JOIN cost_layers l ON l.id=m.layer_id WHERE m.billnum=?'),
    ):
        movements[table] = defaultdict(list)
        for move in c.execute(sql, (num,)):
            if move['pid'] not in by_product or not move['qty'] or move['qty'] < 0:
                raise HTTPException(409, '原批次或成本层与销售明细不符，请核对原单')
            movements[table][move['pid']].append(move)
    for pid, lines in sorted(by_product.items()):
        stock = _locked_row(c, 'SELECT qty,cost,cost_amount FROM stock WHERE pid=? AND wid=?', (pid, wid))
        if check_only and (not stock or stock['qty'] < 0):
            raise HTTPException(409, '原销售库存记录异常，请先核对原单')
        batches = movements['batch_moves'][pid]
        layers = movements['cost_moves'][pid]
        sold = qsum(r['qty'] for r in lines)
        used = qsum(r['qty'] for r in batches)
        consumed = qsum(r['qty'] for r in layers)
        # 售罄后可能已切换计价方法。不可向移动平均恢复 FIFO 层，也不能只恢复有批次的实物。
        # 有来源单的层必须有实物批次。旧期初层可以没有来源单号和批次。
        sourced = qsum(r['qty'] for r in layers if r['layer_bill'])
        if (used > sold or consumed > sold or (moving and layers) or (not moving and not sourced <= used <= consumed)
                or any(r['wid'] != wid or (r['cost_amount'] or 0) < 0 for r in layers)):
            raise HTTPException(409, '销售原批次、成本层与当前计价方法不匹配，请核对原单和计价方法')
        if moving:
            # 调用方随后逐行恢复数量。先按同一商品归集实际结转额，避免用截断后的单价反算。
            qty = qsum([stock['qty'] if stock else 0, *(line['qty'] for line in lines)])
            value = bill_amount.money_sum(_cost_amount(stock), *(_cost_amount(line) for line in lines))
            cost = bill_amount.ratio(value, qty) if qty else 0
            if check_only:
                continue
            if stock:
                c.execute('UPDATE stock SET cost=?,cost_amount=? WHERE pid=? AND wid=?', (cost, value, pid, wid))
            else:
                c.execute('INSERT INTO stock(pid,wid,qty,cost,cost_amount) VALUES(?,?,0,?,?)', (pid, wid, cost, value))
        else:
            cost = _fifo_sale_restore_cost(c, pid, wid, stock, lines, layers, qadd(sold, -consumed))
            if not check_only:
                c.execute('UPDATE stock SET cost=?,cost_amount=NULL WHERE pid=? AND wid=?', (cost, pid, wid))
    # 旧销售没有记录 FIFO 分摊来源，不能从当前层余额猜原来用了哪一层。
    for item in items:
        if item['batchno'] is None and c.execute(
                'SELECT 1 FROM cost_layers WHERE pid=? AND wid=? LIMIT 1', (item['pid'], wid)).fetchone():
            raise HTTPException(409, '历史销售单无成本层分摊记录，请先核对成本')
    allocated = defaultdict(list)
    for table, source, key in (('inv_batches', 'batch_moves', 'batch_id'), ('cost_layers', 'cost_moves', 'layer_id')):
        grouped = defaultdict(list)
        for pid, parts in movements[source].items():
            for move in parts:
                grouped[move[key], pid].append(move)
        for (record, pid), changes in sorted(grouped.items()):
            row = _locked_row(c, f'SELECT * FROM {table} WHERE id=? AND pid=? AND wid=?', (record, pid, wid))
            if row is None:
                raise HTTPException(409, '原批次或成本层不存在，请先核对')
            balance = qsum([row['qty_remain'], *(move['qty'] for move in changes)])
            if table == 'inv_batches':
                if balance > row['qty_in']:
                    raise HTTPException(409, '原批次记录不匹配，请先核对')
                allocated[pid, row['batchno']].extend(move['qty'] for move in changes)
                if not check_only:
                    c.execute('UPDATE inv_batches SET qty_remain=? WHERE id=?', (balance, record))
            else:
                amounts = [move['cost_amount'] for move in changes]
                if None in amounts:  # 旧单没有逐层金额，沿用原层单价恢复。
                    value = bill_amount.line(balance, row['unit_cost'])
                else:
                    value = row['cost_amount']
                    if value is None:
                        value = bill_amount.line(row['qty_remain'], row['unit_cost'])
                    value = bill_amount.money_sum(value, *amounts)
                if not check_only:
                    c.execute('UPDATE cost_layers SET qty_remain=?,cost_amount=? WHERE id=?', (balance, value, record))
    # 同一批号可分多次入库，未指定的行也可能分到该批。实际扣减至少覆盖指定数量。
    if any(qsum(allocated[key]) < qsum(qtys) for key, qtys in named.items()):
        raise HTTPException(409, '指定批号的扣减记录与销售明细不符，请核对原单')
    if not check_only:
        c.execute('DELETE FROM batch_moves WHERE billnum=?', (num,))
        c.execute('DELETE FROM cost_moves WHERE billnum=?', (num,))


def _reverse_purchase(c, num, wid, items, *, new_items=(), check_only=False):
    from inventory_sync import purchase_reversal
    grouped = defaultdict(list)
    for item in items:
        grouped[item['pid']].append(item)
    method = cost_method_get(c)
    products = catalog.products(c, set(grouped) | {i.pid for i in new_items}, active=False, update_price=True)
    stocks = {pid: _locked_row(c, 'SELECT qty,price,cost,cost_amount FROM stock WHERE pid=? AND wid=?',
                               (pid, wid)) for pid in sorted(grouped)}
    if not stocks or not all(stocks.values()):
        raise HTTPException(409, '采购明细或库存记录缺失，请先核对原单')
    originals = purchase_reversal(c, num, wid, stocks, products, check_only=check_only)
    for pid, lines in sorted(grouped.items()):
        stock = stocks[pid]
        qty = qsum(r['qty'] for r in lines)
        batches = c.execute('SELECT qty_in,qty_remain FROM inv_batches WHERE pid=? AND wid=? AND billnum=?',
                            (pid, wid, num)).fetchall()
        layers = c.execute('SELECT qty_remain FROM cost_layers WHERE pid=? AND wid=? AND billnum=?',
                           (pid, wid, num)).fetchall()
        if (stock['qty'] < qty or bool(layers) != (method == 'fifo')
                or any(r['qty_in'] != r['qty_remain'] for r in batches)
                or qsum(r['qty_in'] for r in batches) != qty
                or (layers and qsum(r['qty_remain'] for r in layers) != qty)):
            raise HTTPException(409, '采购批次已耗用或记录不完整，不能直接修改或删除')
        left = qadd(stock['qty'], -qty)
        if layers:
            # 在删除前排除本单，保留原层的改单也执行相同校验。期初层的单号可以为空。
            remaining = c.execute(
                'SELECT COALESCE(jxc_sum(qty_remain),0) FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 '
                'AND (billnum IS NULL OR billnum<>?)', (pid, wid, num)).fetchone()[0]
            if remaining > left:
                raise HTTPException(409, '剩余成本层超过库存，请先核对成本')
            cost = stock['cost'] if left > remaining else 0
            if left and left == remaining:
                last = c.execute('SELECT unit_cost FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 '
                                 'AND (billnum IS NULL OR billnum<>?) ORDER BY id DESC LIMIT 1', (pid, wid, num)).fetchone()
                cost = bill_amount.cut(last[0])
            value = None
        else:
            value = bill_amount.money_sum(_cost_amount(stock), *(
                -bill_amount.line(r['qty'], r['price']) for r in lines))
            # 可能已按移动均价售出其他批次。不能因撤单后数量为零就抹掉已跟踪的差额。
            if not left and stock['cost_amount'] is None:
                value = 0  # 旧单仅留有近似单价，无法还原历史尾差。
            if value < 0 or (not left and value):
                raise HTTPException(409, '采购成本已被后续业务使用，请先核对成本')
            cost = bill_amount.ratio(value, left) if left else 0
        price, before = originals.get(pid, (stock['price'], None))
        if before:
            # 仅在完整回到采购前余额时保留原始单价精度、FIFO 兜底成本和旧期初的空金额。
            if before['qty'] != left or (method == 'moving' and _cost_amount(before) != value):
                raise HTTPException(409, '采购前后库存金额不符，请先核对成本')
            cost, value = before['cost'], before['cost_amount']
        if not check_only:
            c.execute('DELETE FROM inv_batches WHERE billnum=? AND pid=? AND wid=?', (num, pid, wid))
            c.execute('DELETE FROM cost_layers WHERE billnum=? AND pid=? AND wid=?', (num, pid, wid))
            c.execute('UPDATE stock SET qty=?,price=?,cost=?,cost_amount=? WHERE pid=? AND wid=?',
                      (left, price, cost, value, pid, wid))


def cost_in(cur, c, pid, wid, qty, unit_cost, billnum='', mdate='', *, exact_amount=None):
    """stock_add 已在事务内增加数量。按入库行账面金额增记成本。"""
    unit_cost = bill_amount.check(unit_cost)
    value = bill_amount.line(qty, unit_cost) if exact_amount is None else bill_amount.check(exact_amount)
    if cost_method_get(c) == 'moving':
        row = c.execute('SELECT qty,cost,cost_amount FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
        old_qty = qadd(row['qty'], -qty)
        if old_qty > 0:
            value = bill_amount.money_sum(_cost_amount(row, old_qty), value)
        cost = bill_amount.ratio(value, row['qty']) if old_qty > 0 else unit_cost
        c.execute('UPDATE stock SET cost=?,cost_amount=? WHERE pid=? AND wid=?', (cost, value, pid, wid))
    else:
        c.execute('INSERT INTO cost_layers(pid,wid,mdate,billnum,qty_remain,unit_cost,cost_amount) VALUES(?,?,?,?,?,?,?)',
                  (pid, wid, mdate, billnum, qty, unit_cost, value))
        # FIFO 未建层的期初数量仍按原成本估值，不能跟随新入库的单价变化。
        c.execute('UPDATE stock SET cost=CASE WHEN qty>(SELECT COALESCE(jxc_sum(qty_remain),0) '
                  'FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0) THEN cost ELSE ? END,'
                  'cost_amount=NULL WHERE pid=? AND wid=?', (pid, wid, unit_cost, pid, wid))


def cost_out(cur, c, pid, wid, qty, billnum='', mdate='', *, with_amount=False):
    """在扣减库存数量前结转成本，整批售罄时结转全部余额，包括分摊尾差。"""
    stock = c.execute('SELECT qty,cost,cost_amount FROM stock WHERE pid=? AND wid=?', (pid, wid)).fetchone()
    if not stock or qty <= 0 or stock['qty'] < qty:
        raise HTTPException(400, '出库数量无效或库存不足')
    left = qadd(stock['qty'], -qty)
    if cost_method_get(c) == 'moving':
        value = _cost_amount(stock)
        amount = transfer_cost.share(value, qty, stock['qty'])
        balance = bill_amount.money_sum(value, -amount)
        cost = bill_amount.ratio(balance, left) if left else stock['cost']
        c.execute('UPDATE stock SET cost=?,cost_amount=? WHERE pid=? AND wid=?', (cost, balance, pid, wid))
    else:
        if stock['cost_amount'] is not None:
            c.execute('UPDATE stock SET cost_amount=NULL WHERE pid=? AND wid=?', (pid, wid))
        remain = qty
        amounts = []
        for layer, take, moved in transfer_cost.take(c, 'cost_layers', pid, wid, qty):
            amounts.append(moved)
            c.execute('INSERT INTO cost_moves(billnum,layer_id,pid,wid,qty,cost_amount) VALUES(?,?,?,?,?,?)',
                      (billnum, layer['id'], pid, wid, take, moved))
            remain = qadd(remain, -take)
        if remain > 0:
            # 兼容没有对应成本层的期初库存，按该部分出库前后的账面金额差结转。
            amounts.append(transfer_cost.unlayered_cost(left, remain, stock['cost']))
        amount = bill_amount.money_sum(*amounts)
    unit = bill_amount.ratio(amount, qty)
    return (unit, amount) if with_amount else unit

def _cost_layers(c, user, pid=0, wid=0):
    scope, args = access.movement_condition(user, 'l')
    sql = 'SELECT l.*, p.code, p.name, w.name AS warehouse FROM cost_layers l JOIN products p ON l.pid=p.id JOIN warehouses w ON l.wid=w.id WHERE ' + scope
    if pid: sql += ' AND l.pid=?'; args.append(pid)
    if wid: sql += ' AND l.wid=?'; args.append(wid)
    return [dict(r) for r in c.execute(sql + ' ORDER BY l.id DESC LIMIT 500', args)]


@app.get('/api/cost/layers')
def cost_layers(pid: int = 0, wid: int = 0, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _cost_layers(c, _biz_stock_reader(c, user), pid, wid)

@app.get('/api/cost/valuation')
def cost_valuation(token: str = '', review: bool = False):
    user = auth(token)
    with closing(db()) as c:
        current = _biz_stock_reader(c, user)
        # 公司实存统一估值，只有可追溯到生产原单的成本层按操作员范围过滤。
        result = transfer_cost.valuation(c, cost_method_get(c))
        if review:
            result['layers'] = _cost_layers(c, current)
            result['expected'] = _mode_stamp(current, 'cost_method', result['method'])
        return result


# ==================== B2: 审批流引擎 ====================
def _ensure_approval_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS approval_flows(id INTEGER PRIMARY KEY AUTOINCREMENT, btype TEXT, level INTEGER, approver TEXT, UNIQUE(btype, level))')
        cc.execute('CREATE TABLE IF NOT EXISTS bill_approvals(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, btype TEXT, level INTEGER, status TEXT, approver TEXT, ts TEXT)')
        cc.commit(); cc.close()


class FlowLevel(BaseModel):
    level: int
    approver: str = ''

class FlowReq(BaseModel):
    levels: list[FlowLevel]
    expected: list[FlowLevel] | None = None


def _check_approvers(c, btype, levels, head=None):
    # Check all named levels before creating even the first pending step.
    checked = set()
    for level in levels:
        name = (level['approver'] or '').strip()
        if not name or name in checked:
            continue
        checked.add(name)
        sql = 'SELECT username,realname,is_admin,perms FROM users WHERE username=? AND stop=0'
        row = c.execute(sql + (' FOR SHARE' if c._is_pg else ''), (name,)).fetchone()
        account = _configure_account(c, row) if row else None
        if (not account or not _bill_readable(account, btype) or
                (head is not None and btype == '销售单' and not partners.can_contact(c, account, head['customer']))):
            raise HTTPException(409 if head is not None else 400,
                                f"第 {level['level']} 级审批人无法处理此单，请核对账号、单据查询权限及客户授权")

@app.get('/api/approval_flow/{btype}')
def approval_flow_get(btype: str, token: str = ''):
    if not auth(token)['is_admin']:
        raise HTTPException(403, '仅管理员可以查看审批流程配置')
    with closing(db()) as c:
        return _flow_levels(c, btype)

@app.post('/api/approval_flow/{btype}')
def approval_flow_set(btype: str, req: FlowReq, token: str = ''):
    user = auth(token)
    with DB_LOCK, closing(db()) as c:
        if not user['is_admin']:
            raise HTTPException(403, '仅管理员可以配置审批流程')
        # A flow with no levels has no row to lock. Serialize comparison and replacement.
        if c._is_pg:
            c.execute('LOCK TABLE approval_flows IN SHARE ROW EXCLUSIVE MODE')
        elif not c._raw.in_transaction:
            c.execute('BEGIN IMMEDIATE')
        if not _reviewer(c, user, lock=True)['is_admin']:
            raise HTTPException(403, '仅管理员可以配置审批流程')
        if btype not in _BILL_TABLES or [lv.level for lv in req.levels] != list(range(1, len(req.levels)+1)):
            raise HTTPException(400, '请检查单据类型和连续审批级别')
        if req.expected is not None and [lv.model_dump() for lv in req.expected] != _flow_levels(c, btype):
            raise HTTPException(409, '审批流程已变更，请刷新后重新核对')
        for lv in req.levels:
            lv.approver = lv.approver.strip()
        _check_approvers(c, btype, [lv.model_dump() for lv in req.levels])
        c.execute('DELETE FROM approval_flows WHERE btype=?', (btype,))
        for lv in req.levels:
            c.execute('INSERT INTO approval_flows(btype,level,approver) VALUES(?,?,?)', (btype, lv.level, lv.approver))
        c.commit()
    return {'ok': 1, 'levels': len(req.levels)}

def _reviewer(c, user, *, lock=False):
    sql = 'SELECT id,username,realname,is_admin,perms FROM users WHERE username=? AND stop=0'
    row = c.execute(sql + (' FOR SHARE' if lock and c._is_pg else ''), (user['username'],)).fetchone()
    account = _configure_account(c, row) if row else None
    if not account or account['id'] != user['id']:
        raise HTTPException(403, '审批账号已变更或停用，请重新登录')
    if lock:
        _check_write_session(c, user)
    return account


def _can_review(account, row):
    assigned = (row['approver'] or '').strip()
    return assigned == account['username'] if assigned else bool(account['is_admin'])


def _review_reader(c, user, key=None):
    _begin_snapshot(c)
    account = _reviewer(c, user)
    _check_session(c, user, lock=False)
    if user.get('csv_export'):
        _check_export(account, '')
    # 共用审批历史按实际单据类型核对；采购详情的空键是盘点，普通购销权限不可读取。
    if key is not None and not account['is_admin'] and not account['rights'].get(key, {}).get('read'):
        raise HTTPException(403, '当前账号没有此操作权限' if _ctx_web_user.get() else '没有该单据的查询权限')
    account['job_epoch'] = user['job_epoch']
    return account


@app.get('/api/approvals/pending')
def approvals_pending(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        return _pending_approvals(c, _review_reader(c, user))


def _pending_approvals(c, account):
    customers, args = partners.customer_filter(account, 'customer')
    # 兼容旧流程中同时标为待审批的多级记录。
    rows = c.execute(f"""SELECT a.* FROM bill_approvals a
        JOIN (SELECT num, '销售单' AS btype FROM sale_orders doc
              WHERE audit='审批中' AND {customers} AND NOT {period_read.closed()}
              UNION ALL SELECT num, '采购单' FROM purchase_orders doc
              WHERE audit='审批中' AND NOT {period_read.closed()}) h
          ON h.num=a.billnum AND h.btype=a.btype
        WHERE a.status='待审批' AND a.id=(
          SELECT b.id FROM bill_approvals b WHERE b.billnum=a.billnum AND b.btype=a.btype
          AND b.status<>'已审批' ORDER BY b.level,b.id LIMIT 1) ORDER BY a.id""", args)
    return [dict(r) for r in rows if _bill_readable(account, r['btype']) and _can_review(account, r)]

@app.get('/api/approvals/{num}')
def approvals_of_bill(num: str, token: str = ''):
    return _approval_history(auth(token), num, 'bill_approvals', 'level')

def _flow_levels(c, btype):
    return [dict(r) for r in c.execute("SELECT level,COALESCE(approver,'') AS approver FROM approval_flows "
                                      "WHERE btype=? ORDER BY level", (btype,))]

class ApprovalStep(BaseModel):
    id: int
    btype: str
    level: int


@app.post('/api/approve/{num}')
def approve_bill(num: str, req: ApprovalStep, token: str = ''):
    user = auth(token)
    if not _bill_readable(user, req.btype):
        raise HTTPException(403, '没有该单据的查询权限')
    with DB_LOCK, closing(db()) as c:
        head = _lock_bill(c, req.btype, num)
        account = _bill_actor(c, user, req.btype, head)
        steps = c.execute("SELECT * FROM bill_approvals WHERE billnum=? AND btype=? AND status<>'已审批' ORDER BY level,id",
                          (num, req.btype)).fetchall()
        if (head['audit'] != '审批中' or not steps or steps[0]['status'] != '待审批'
                or (steps[0]['id'], steps[0]['level']) != (req.id, req.level)):
            raise HTTPException(409, '审批步骤已失效，请刷新待办')
        if not _can_review(account, steps[0]):
            raise HTTPException(403, '当前级别未指派给此账号')
        funds.trade_entry(c, head, sale=req.btype == '销售单')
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


def _tier_access(user):
    _require_biz(user, 'products')
    if not user['rights'].get('products', {}).get('write'):
        raise HTTPException(403, '没有产品资料维护权限')
    partners.check_document(user, 'sale')


def _tier_rows(c, pid):
    sql = 'SELECT t.*, p.code, p.name FROM price_tiers t JOIN products p ON t.pid=p.id '
    if pid:
        return [dict(r) for r in c.execute(sql + 'WHERE t.pid=? ORDER BY t.min_qty,t.id', (pid,))]
    return [dict(r) for r in c.execute(sql + 'ORDER BY p.code,t.min_qty,t.id')]


def _tier_review(c, user, pid):
    product = c.execute('SELECT code,name,price_sale FROM products WHERE id=? AND COALESCE(stop,0)=0', (pid,)).fetchone()
    if not product:
        raise HTTPException(409, '请重新选择在用产品')
    rows = _tier_rows(c, pid)
    fields = ['tier', user['job_epoch'], user['id'], pid, product['code'], product['name'], product['price_sale'],
              [(r['id'], r['min_qty'], r['price']) for r in rows]]
    return {'pid': pid, **dict(product), 'rows': rows, 'expected': hashlib.sha256(json.dumps(fields).encode()).hexdigest()}


def _lock_tiers(c, user, pid, request):
    # 同一产品共用一把锁，首次建档和删除最后一档也必须串行核对。
    catalog.products(c, [pid], exclusive=True)
    if request is not None:
        expected = request.headers.getlist('X-JXC-Expected')
        packaged = request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
        if (packaged or expected) and expected != [_tier_review(c, user, pid)['expected']]:
            raise HTTPException(409, '产品、价格、操作员或账套已变化，请刷新后核对阶梯价')


@app.get('/api/price_tiers')
def price_tier_list(pid: int = 0, token: str = '', review: bool = False):
    user = auth(token)
    _tier_access(user)
    with closing(db()) as c:
        if review:
            _begin_snapshot(c)
            return _tier_review(c, user, pid)
        return _tier_rows(c, pid)


class TierReq(BaseModel, extra='forbid'):
    pid: int = Field(gt=0, strict=True)
    min_qty: Number
    price: Number


@app.post('/api/price_tiers')
def price_tier_add(req: TierReq, token: str = '', request: Request = None):
    user = auth(token)
    _tier_access(user)
    if req.min_qty <= 0 or req.price < 0:
        raise HTTPException(400, '阶梯起始数量必须大于零，单价不能为负数')
    with DB_LOCK, closing(db()) as c:
        _tier_access(_settings_actor(c, user))
        _lock_tiers(c, user, req.pid, request)
        c.execute('DELETE FROM price_tiers WHERE pid=? AND min_qty=?', (req.pid, req.min_qty))
        c.execute('INSERT INTO price_tiers(pid,min_qty,price) VALUES(?,?,?)', (req.pid, req.min_qty, req.price))
        c.commit()
    return {'ok': 1}


@app.delete('/api/price_tiers/{tid}')
def price_tier_del(tid: int, token: str = '', request: Request = None):
    user = auth(token)
    _tier_access(user)
    with DB_LOCK, closing(db()) as c:
        _tier_access(_settings_actor(c, user))
        tier = c.execute('SELECT pid FROM price_tiers WHERE id=?', (tid,)).fetchone()
        if not tier:
            raise HTTPException(409, '该档价格已变更或删除，请刷新后核对')
        _lock_tiers(c, user, tier['pid'], request)
        if c.execute('DELETE FROM price_tiers WHERE id=? AND pid=?', (tid, tier['pid'])).rowcount != 1:
            raise HTTPException(409, '该档价格已变更或删除，请刷新后核对')
        c.commit()
    return {'ok': 1}


@app.get('/api/price_lookup')
def price_lookup(pid: int, qty: Number = 1, token: str = ''):
    partners.check_document(auth(token), 'sale')
    if qty <= 0:
        raise HTTPException(400, '销售数量必须大于零')
    with closing(db()) as c:
        _begin_snapshot(c)
        product = c.execute('SELECT price_sale FROM products WHERE id=? AND COALESCE(stop,0)=0', (pid,)).fetchone()
        if not product:
            raise HTTPException(400, '商品不存在或已停用')
        r = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC,id LIMIT 1', (pid, qty)).fetchone()
        return {'price': r['price'] if r else (product['price_sale'] or 0), 'source': 'tier' if r else 'default'}



# ==================== B4: 批次管理 ====================
def _ensure_batch_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS inv_batches(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, batchno TEXT, mdate TEXT, qty_in REAL DEFAULT 0, qty_remain REAL DEFAULT 0, price REAL DEFAULT 0, billnum TEXT)')
        cc.execute('CREATE TABLE IF NOT EXISTS batch_moves(id INTEGER PRIMARY KEY AUTOINCREMENT, billnum TEXT, batch_id INTEGER, pid INTEGER, qty REAL, ts TEXT)')
        cc.commit(); cc.close()


def batch_in(cur, c, pid, wid, qty, price, billnum, mdate, batchno=''):
    price = bill_amount.check(price)
    bn = batchno or (billnum + '-' + datetime.now().strftime('%H%M%S%f')[:10])
    c.execute('INSERT INTO inv_batches(pid,wid,batchno,mdate,qty_in,qty_remain,price,billnum) VALUES(?,?,?,?,?,?,?,?)',
              (pid, wid, bn, mdate, qty, qty, price, billnum))
    return bn

def batch_out(cur, c, pid, wid, qty, billnum):
    used = []
    for r, take, _ in transfer_cost.take(c, 'inv_batches', pid, wid, qty):
        c.execute('INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)',
                  (billnum, r['id'], pid, take, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
        used.append({'batch_id': r['id'], 'qty': take})
    return used

@app.get('/api/batches')
def batch_list(pid: int = 0, wid: int = 0, only_remain: int = 0, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        current = _biz_stock_reader(c, user)
        scope, args = access.movement_condition(current, 'b')
        conds = [scope]
        if pid: conds.append('b.pid=?'); args.append(pid)
        if wid: conds.append('b.wid=?'); args.append(wid)
        if only_remain: conds.append('b.qty_remain>0')
        return [dict(r) for r in c.execute(
            'SELECT b.*, p.code, p.name, w.name AS warehouse FROM inv_batches b '
            'JOIN products p ON b.pid=p.id JOIN warehouses w ON b.wid=w.id WHERE ' + ' AND '.join(conds) +
            ' ORDER BY b.id DESC LIMIT 500', args)]

@app.get('/api/batch_moves/{billnum}')
def batch_moves_of(billnum: str, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        current = _biz_stock_reader(c, user)
        scope, args = access.movement_condition(current)
        return [dict(r) for r in c.execute('SELECT sm.* FROM batch_moves sm WHERE sm.billnum=? AND '
                                           + scope + ' ORDER BY sm.id', [billnum, *args])]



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


@app.get('/api/bom_tree/{pid}')
def bom_tree(pid: int, qty: Number = 1, depth: int = 6, token: str = ''):
    """多级 BOM 展开 + 齐套(缺口)分析"""
    user = auth(token)
    with closing(db()) as c:
        _require_bom_query(_biz_stock_reader(c, user))
        return inventory_reports.bom_tree(c, pid, qty, depth)

@app.get('/api/bom_version/{pid}')
def bom_version_list(pid: _BomProductId, token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _require_bom(_read_actor(c, user))
        return [dict(r) for r in c.execute(
            "SELECT DISTINCT COALESCE(version,'V1') AS version FROM boms WHERE pid=? ORDER BY version", (pid,))]

class BomItemUpd(BomReq):
    version: str = 'V1'
    scrap: Number = 0
    substitute: str = ''

@app.post('/api/bom_item')
def bom_item_set(req: BomItemUpd, token: str = '', request: Request = None):
    return _save_bom(auth(token), req, request, version=req.version, scrap=req.scrap, substitute=req.substitute)



# ==================== B7: 月结与自动凭证 ====================
def _ensure_gl_tables():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY AUTOINCREMENT, period TEXT, vno TEXT, vdate TEXT, summary TEXT, debit_acct TEXT, credit_acct TEXT, amount REAL, source TEXT, srcnum TEXT, ts TEXT)')
        cc.execute('CREATE TABLE IF NOT EXISTS periods(period TEXT PRIMARY KEY, status TEXT, closed_at TEXT)')
        cc.commit(); cc.close()


@app.get('/api/periods')
def periods_list(token: str = ''):
    _require_biz(auth(token), 'bank')
    c = db()
    rows = [dict(r) for r in c.execute('SELECT p.period, p.status, p.closed_at, '
        '(SELECT COUNT(*) FROM vouchers v WHERE v.period=p.period) AS vcount, '
        '(SELECT COALESCE(jxc_sum(v.amount),0) FROM vouchers v WHERE v.period=p.period) AS vamount '
        'FROM periods p ORDER BY p.period DESC')]
    c.close()
    return rows

@app.get('/api/vouchers')
def vouchers_list(period: str = '', token: str = ''):
    _require_biz(auth(token), 'bank')
    with closing(db()) as c:
        if period:
            return _period_vouchers(c, period)
        return [dict(r) for r in c.execute('SELECT * FROM vouchers ORDER BY id DESC LIMIT 500')]


def _period_vouchers(c, period):
    return [dict(r) for r in c.execute('SELECT * FROM vouchers WHERE period=? ORDER BY id', (period,))]

def _add_voucher(c, period, vno_seq, summary, debit, credit, amount, source, srcnum, vdate):
    if not amount: return vno_seq
    vno = 'PZ' + period.replace('-', '') + str(vno_seq).zfill(4)
    c.execute('INSERT INTO vouchers(period,vno,vdate,summary,debit_acct,credit_acct,amount,source,srcnum,ts) VALUES(?,?,?,?,?,?,?,?,?,?)',
              (period, vno, vdate, summary, debit, credit, bill_amount.cut(amount), source, srcnum, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
    return vno_seq + 1

def _validate_period(period):
    try:
        if len(period) != 7 or date.fromisoformat(period + '-01').isoformat()[:7] != period:
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(400, '期间格式应为 YYYY-MM')


def _period_lock(c, period, *, exclusive=False):
    _validate_period(period)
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


class PeriodChange(BaseModel, extra='forbid'):
    # 旧集成可以不传，显式提交的空值、无效值或拼错的字段不能退回无条件操作。
    expected: str = Field(default_factory=str, pattern=r'^[0-9a-f]{64}$')


def _period_expected(request, req):
    value = req.expected if req else ''
    if not value and request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web'):
        raise HTTPException(409, '月结页面已更新，请刷新后重新核对期间')
    return value


def _period_state(c, period):
    row = c.execute('SELECT status,closed_at,revision FROM periods WHERE period=?', (period,)).fetchone()
    if not row:
        return {'status': '未结账', 'closed_at': None, 'revision': 0}
    if row['status'] not in ('已结账', '未结账'):
        raise HTTPException(409, '期间状态异常，请先核对账套')
    return dict(row)


def _period_stamp(period, state, uid, epoch):
    # 恢复备份可能使期间修订号回到原值；页面只持有摘要，不接触内部账套标识。
    fields = [epoch, uid, period, state['status'], state['revision']]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _reviewed_period(c, period, uid, epoch, expected):
    state = _period_state(c, period)
    if expected and expected != _period_stamp(period, state, uid, epoch):
        raise HTTPException(409, '期间、账套或操作员已变更，请重新核对')
    return state


def _open_revision(c, period, uid, epoch, expected):
    state = _reviewed_period(c, period, uid, epoch, expected)
    if state['status'] == '已结账':
        raise HTTPException(400, '该期间已结账')
    if c.execute('SELECT 1 FROM vouchers WHERE period=? LIMIT 1', (period,)).fetchone():
        raise HTTPException(409, '未结账期间已有凭证，请先核对，原凭证已保留')
    return state['revision']


def _check_job_epoch(c, epoch):
    if not epoch or epoch != _setting_get(c, _backup_tasks.JOB_EPOCH_KEY):
        raise HTTPException(409, '账套已变更，请重新核对并提交')


def _period_account(c, username, uid, epoch, *, lock=False):
    _check_job_epoch(c, epoch)
    account = _load_account(c, username, lock=lock)
    if account['id'] != uid:
        raise HTTPException(403, '月结发起账号已变更')
    _require_biz(account, 'bank')


def _period_actor(c, period, username, uid, epoch):
    _period_lock(c, period, exclusive=True)
    if c._is_pg:
        c.execute('SELECT pg_advisory_xact_lock_shared(72872,0)')
    _period_account(c, username, uid, epoch, lock=True)


@app.get('/api/periods/{period}')
def period_review(period: str, token: str = ''):
    user = auth(token)
    _require_biz(user, 'bank')
    _validate_period(period)
    with closing(db()) as c:
        _begin_snapshot(c)
        _period_account(c, user['username'], user['id'], user['job_epoch'])
        state = _period_state(c, period)
        return {'period': period, 'status': state['status'],
                'closed_at': state['closed_at'] if state['status'] == '已结账' else None,
                'expected': _period_stamp(period, state, user['id'], user['job_epoch']),
                'vouchers': _period_vouchers(c, period), 'ledger': _period_ledger(c, period)}


@app.post('/api/month_close/{period}')
def month_close(period: str, request: Request, req: Optional[PeriodChange] = None, token: str = ''):
    """期末结账: 按期间生成凭证并锁定"""
    user = auth(token)
    _require_biz(user, 'bank')
    return _close_period(period, user['username'], user['id'], user['job_epoch'], expected=_period_expected(request, req))


def _close_period(period, username, uid, epoch, *, revision=None, expected=''):
    with DB_LOCK, closing(db()) as c:
        _period_actor(c, period, username, uid, epoch)
        current = _open_revision(c, period, uid, epoch, expected)
        if revision is not None and current != revision:
            raise HTTPException(409, '提交后期间已变更，请重新核对并提交月结')
        seq = 1
        # 1) 购销随保存记账，审核仅复核。退货与独立收付款另记。
        for sale in (True, False):
            for line in trade_ledger.voucher_lines(c, period, sale=sale):
                seq = _add_voucher(c, period, seq, *line)
        # 2) 销售成本结转
        for r in c.execute("SELECT so.num, so.mdate, COALESCE(jxc_sum(COALESCE(si.cost_amount,jxc_mul(si.qty,COALESCE(si.cost,0)))),0) AS cost FROM sale_orders so JOIN sale_items si ON si.num=so.num WHERE so.num NOT LIKE 'CT%' AND substr(so.mdate,1,7)=? GROUP BY so.num,so.mdate", (period,)):
            if (r['cost'] or 0) > 0:
                seq = _add_voucher(c, period, seq, '结转销售成本 ' + r['num'], '主营业务成本', '库存商品', r['cost'], '成本', r['num'], r['mdate'])
        # 3) 退货
        for line in trade_ledger.return_voucher_lines(c, period):
            seq = _add_voucher(c, period, seq, *line)
        # 4) 资金单据及其他收支
        for line in funds.voucher_lines(c, period):
            seq = _add_voucher(c, period, seq, *line)
        funds.verify_vouchers(c, period)
        c.execute("INSERT INTO periods(period,status,closed_at,revision) VALUES(?,'已结账',?,?) "
                  "ON CONFLICT(period) DO UPDATE SET status=excluded.status,closed_at=excluded.closed_at,revision=excluded.revision",
                  (period, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), current + 1))
        n = c.execute('SELECT COUNT(*) AS n FROM vouchers WHERE period=?', (period,)).fetchone()['n']
        c.execute('INSERT INTO system_log(username,action,detail) VALUES(?,?,?)',
                  (username, '期末结账', f'{period} 生成凭证 {n} 张，期间版本 {current + 1}'))
        c.commit()
    return {'ok': 1, 'period': period, 'vouchers': n}

@app.post('/api/period_reopen/{period}')
def period_reopen(period: str, request: Request, req: Optional[PeriodChange] = None, token: str = ''):
    user = auth(token)
    _require_biz(user, 'bank')
    expected = _period_expected(request, req)
    with DB_LOCK, closing(db()) as c:
        _period_actor(c, period, user['username'], user['id'], user['job_epoch'])
        state = _reviewed_period(c, period, user['id'], user['job_epoch'], expected)
        if state['status'] != '已结账':
            raise HTTPException(409, '该期间未结账，不能反结账')
        changed = c.execute("UPDATE periods SET status='未结账',closed_at=NULL,revision=revision+1 "
                            "WHERE period=? AND status='已结账' AND revision=?", (period, state['revision']))
        if changed.rowcount != 1:
            raise HTTPException(409, '期间已变更，请重新核对')
        n = c.execute('DELETE FROM vouchers WHERE period=?', (period,)).rowcount
        c.execute('INSERT INTO system_log(username,action,detail) VALUES(?,?,?)',
                  (user['username'], '反结账', f"{period} 撤销凭证 {n} 张，期间版本 {state['revision'] + 1}"))
        c.commit()
    return {'ok': 1}

@app.get('/api/ledger/{period}')
def ledger(period: str, token: str = ''):
    """期间试算平衡表(按科目汇总借贷)"""
    _require_biz(auth(token), 'bank')
    with closing(db()) as c:
        return _period_ledger(c, period)


def _period_ledger(c, period):
    rows = [dict(r) for r in c.execute(
        'SELECT acct, jxc_sum(debit) AS debit, jxc_sum(credit) AS credit FROM ('
        ' SELECT debit_acct AS acct, amount AS debit, 0 AS credit FROM vouchers WHERE period=?'
        ' UNION ALL'
        ' SELECT credit_acct AS acct, 0 AS debit, amount AS credit FROM vouchers WHERE period=?) x'
        ' GROUP BY acct ORDER BY acct', (period, period))]
    td = bill_amount.money_sum(*(r['debit'] for r in rows))
    tc = bill_amount.money_sum(*(r['credit'] for r in rows))
    return {'rows': rows, 'total_debit': td, 'total_credit': tc, 'balanced': abs(td - tc) < 0.01}



# ==================== 出库指定批次 + 序列号 ====================
def _reserve_sale_batches(c, num, req):
    """先扣指定批号，再由未指定的明细按 FIFO 分配，避免行次影响结果。"""
    # 调用方已用 _check_outgoing 锁定商品库存，SQLite 使用 IMMEDIATE 事务。
    requested = defaultdict(list)
    for item in req.items:
        if item.batchno:
            requested[item.pid, item.batchno].append(item.qty)
    for (pid, batchno), quantities in sorted(requested.items()):
        qty = qsum(quantities)
        sql = ('SELECT id, qty_remain FROM inv_batches WHERE pid=? AND wid=? '
               'AND batchno=? AND qty_remain>0 ORDER BY id')
        rows = c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (pid, req.wid, batchno)).fetchall()
        available = qsum(row['qty_remain'] for row in rows)
        if not rows or available < qty:
            raise HTTPException(400, f'商品 {pid} 指定批号「{batchno}」库存不足，'
                                     f'本仓可用 {available}，需要 {qty}。请核对批号或分行出库。')
        remaining = qty
        for row in rows:
            if remaining <= 0:
                break
            take = min(remaining, row['qty_remain'])
            changed = c.execute('UPDATE inv_batches SET qty_remain=? WHERE id=? AND qty_remain>=?',
                                (qadd(row['qty_remain'], -take), row['id'], take))
            if changed.rowcount != 1:
                raise HTTPException(409, '指定批次库存已变动，请刷新后重试')
            c.execute('INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)',
                      (num, row['id'], pid, take, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            remaining = qadd(remaining, -take)


def _ensure_serial_table():
    with DB_LOCK:
        cc = db()
        cc.execute('CREATE TABLE IF NOT EXISTS serials(id INTEGER PRIMARY KEY AUTOINCREMENT, pid INTEGER, wid INTEGER, sn TEXT, status TEXT DEFAULT \'在库\', billnum_in TEXT, mdate_in TEXT, billnum_out TEXT, mdate_out TEXT, UNIQUE(sn))')
        cc.commit(); cc.close()


class SerialReq(BaseModel, extra='forbid'):
    pid: int = Field(gt=0, strict=True)
    wid: int = Field(gt=0, strict=True)
    sns: list[str] = Field(min_length=1)
    billnum: str = ''
    expected: str = Field(default_factory=str, pattern=r'^[0-9a-f]{64}$')


def _serial_access(user):
    _require_biz_stock(user)
    _require_biz(user, 'products')


def _serial_stamp(c, user, pid, wid):
    row = c.execute('SELECT p.code,p.name,w.code AS wcode,w.name AS warehouse FROM products p CROSS JOIN warehouses w '
                    'WHERE p.id=? AND w.id=? AND COALESCE(p.stop,0)=0 AND COALESCE(w.stop,0)=0',
                    (pid, wid)).fetchone()
    if not row:
        raise HTTPException(409, '产品或仓库不可用，请重新选择')
    fields = ['serial', user['job_epoch'], user['id'], pid, wid, row['code'], row['name'], row['wcode'], row['warehouse']]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _serial_write(c, user, req, request):
    _serial_access(_settings_actor(c, user))
    catalog.warehouses(c, req.wid)
    catalog.products(c, [req.pid])
    packaged = request is not None and request.headers.get('X-JXC-Client') in ('desktop-web', 'mobile-web')
    if (packaged or req.expected) and req.expected != _serial_stamp(c, user, req.pid, req.wid):
        raise HTTPException(409, '产品、仓库、操作员或账套已变化，请重新核对序列号')
    numbers = sorted(sn.strip() for sn in req.sns)
    if not numbers[0] or len(set(numbers)) != len(numbers):
        raise HTTPException(400, '序列号不能为空或重复')
    return numbers


def _serial_exists(c, req, sn):
    row = c.execute('SELECT pid,wid FROM serials WHERE sn=?', (sn,)).fetchone()
    if row and (row['pid'], row['wid']) != (req.pid, req.wid):
        raise HTTPException(409, f'序列号 {sn} 与所选产品或仓库不符，整批未处理')
    return bool(row)


@app.post('/api/serials/in')
def serial_in(req: SerialReq, token: str = '', request: Request = None):
    user = auth(token)
    _serial_access(user)
    ok, dup = 0, 0
    with DB_LOCK, closing(db()) as c:
        numbers = _serial_write(c, user, req, request)
        day = date.today().isoformat()
        for sn in numbers:
            added = c.execute("INSERT INTO serials(pid,wid,sn,status,billnum_in,mdate_in) "
                              "VALUES(?,?,?,'在库',?,?) ON CONFLICT(sn) DO NOTHING",
                              (req.pid, req.wid, sn, req.billnum, day))
            if not added.rowcount:
                _serial_exists(c, req, sn)
                if req.expected:
                    raise HTTPException(409, f'序列号 {sn} 已登记，整批未处理')
            ok += added.rowcount
            dup += 1 - added.rowcount
        c.commit()
    return {'ok': ok, 'dup': dup}


@app.post('/api/serials/out')
def serial_out(req: SerialReq, token: str = '', request: Request = None):
    user = auth(token)
    _serial_access(user)
    done, miss, notin = 0, 0, 0
    with DB_LOCK, closing(db()) as c:
        numbers = _serial_write(c, user, req, request)
        day = date.today().isoformat()
        # 按统一顺序核销，状态和归属必须在同一次更新中成立。
        for sn in numbers:
            updated = c.execute("UPDATE serials SET status='已出', billnum_out=?, mdate_out=? "
                                "WHERE sn=? AND pid=? AND wid=? AND status='在库'",
                                (req.billnum, day, sn, req.pid, req.wid))
            if updated.rowcount:
                done += 1
            elif _serial_exists(c, req, sn):
                if req.expected:
                    raise HTTPException(409, f'序列号 {sn} 不在库，整批未处理')
                notin += 1
            else:
                if req.expected:
                    raise HTTPException(409, f'序列号 {sn} 未登记，整批未处理')
                miss += 1
        c.commit()
    return {'ok': done, 'miss': miss, 'not_in_stock': notin}

@app.get('/api/serials')
def serial_list(pid: int = 0, status: str = '', kw: str = '', token: str = '', wid: int = 0, review: bool = False):
    user = auth(token)
    conds, args = ['1=1'], []
    if pid: conds.append('s.pid=?'); args.append(pid)
    if wid: conds.append('s.wid=?'); args.append(wid)
    if status: conds.append('s.status=?'); args.append(status)
    if kw: conds.append('(s.sn LIKE ? OR p.code LIKE ? OR p.name LIKE ?)'); args += ['%' + kw + '%'] * 3
    with closing(db()) as c:
        current = _stock_reader(c, user)
        _serial_access(current)
        if review:
            expected = _serial_stamp(c, current, pid, wid)
        rows = [dict(r) for r in c.execute(
            'SELECT s.*, p.code, p.name, w.name AS warehouse FROM serials s JOIN products p ON s.pid=p.id '
            'LEFT JOIN warehouses w ON s.wid=w.id WHERE ' + ' AND '.join(conds) +
            ' ORDER BY s.id DESC LIMIT 500', args)]
        return {'rows': rows, 'expected': expected} if review else rows

@app.get('/api/serials/summary')
def serial_summary(token: str = ''):
    user = auth(token)
    with closing(db()) as c:
        _serial_access(_stock_reader(c, user))
        return [dict(r) for r in c.execute(
            "SELECT p.code, p.name, jxc_sum(CASE WHEN s.status='在库' THEN 1 ELSE 0 END) AS in_stock, "
            "jxc_sum(CASE WHEN s.status='已出' THEN 1 ELSE 0 END) AS out_stock, COUNT(*) AS total "
            "FROM serials s JOIN products p ON s.pid=p.id GROUP BY p.code, p.name ORDER BY p.code")]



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
    ('idx_approval_logs_bill_type_id', 'approval_logs(billnum,btype,id)'),
    ('idx_latest_sale_day', "stock_moves(pid,wid,substr(mdate,1,10)) WHERE btype='销售出库' AND direction=-1"),
    ('idx_latest_purchase_price', "stock_moves(pid,id) WHERE btype='采购入库' AND direction=1"),
    ('idx_latest_check_day', "stock_moves(pid,wid,substr(mdate,1,10)) WHERE btype IN ('盘点','库存盘点')"),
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
    ('idx_price_lookup', 'price_tiers(pid,min_qty DESC,id)'),
    ('idx_batch_number_open', 'inv_batches(pid,wid,batchno,id,qty_remain) WHERE qty_remain>0'),
    ('idx_inv_batches_pid', 'inv_batches(pid, wid, qty_remain)'),
    ('idx_serials_sn', 'serials(sn)'),
    ('idx_vouchers_period', 'vouchers(period)'),
    ('idx_invoice_source', 'invoices(trim(billnum))'),
    ('idx_invoice_partner', 'invoices(itype,partner)'),
    ('idx_auth_tokens_exp', 'auth_tokens(expires_at)'),
    ('idx_boms_parent_material', 'boms(pid,mid)'),
    ('idx_pending_sale_state', 'sale_porders(status,num)'),
    ('idx_pending_sale_item', 'sale_porder_items(num,pid)'),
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
                 SELECT substr(mdate,1,10),pid,wid,btype,direction,jxc_sum(qty),jxc_sum(jxc_mul(qty,price)),COUNT(*)
                 FROM stock_moves''' + where + ''' GROUP BY substr(mdate,1,10),pid,wid,btype,direction''', args)
    c.commit()

def _ensure_indexes():
    with DB_LOCK, closing(db()) as cc:
        if not cc._is_pg:
            cc.execute('CREATE INDEX IF NOT EXISTS idx_catalog_display ON products(' + _PRODUCT_ORDER + ')')
        for name, cols in INDEXES:
            cc.execute('CREATE INDEX IF NOT EXISTS %s ON %s' % (name, cols))
        cc.commit()


APP_START = datetime.now()

@app.get('/api/version')
def api_version():
    return {'name': 'jxc_new 进销存', 'version': APP_VERSION,
            'build': os.environ.get('JXC_BUILD', ''), 'started': APP_START.strftime('%Y-%m-%d %H:%M:%S'),
            'engine': dbcompat.engine_info().get('engine'), 'python': os.sys.version.split()[0]}
STATS = {'requests': 0, 'errors': 0, 'slow': 0, 'total_ms': 0.0}

@app.get('/api/health')
def health(response: Response):
    try:
        with closing(db()) as c:
            c.execute('SELECT revision FROM periods WHERE 1=0')
            c.execute('SELECT user_id,kind,request_id,payload_hash,billnum FROM trade_requests WHERE 1=0')
            c.execute('SELECT p.sortcode,p.discont_yn,w.code,w.person,w.phone,m.transfer_state,m.inventory_tracked,'
                      'x.custom_num,x.auditor,y.custom_num,y.auditor,q.custom_num '
                      'FROM products p, warehouses w, misc_stock m, purchase_porders x, sale_porders y, quote_orders q WHERE 1=0')
            c.execute('SELECT pr.inventory_tracked,i.username,i.request_id,i.payload_hash,i.result,r.state,s.legacy_opening '
                      'FROM productions pr, issue_requests i, inventory_reversals r, stock_moves s WHERE 1=0')
            dbok = True
    except Exception:
        response.status_code = 503
        dbok = False
    return {'status': 'ok' if dbok else 'degraded', 'version': APP_VERSION, 'db': dbok,
            'engine': dbcompat.engine_info().get('engine'), 'redis': RX.info(),
            'uptime_s': int((datetime.now() - APP_START).total_seconds()),
            'admission': app.state.gate.snapshot(), 'capacity': app.state.gate.capacity(),
            'native': native_core.status(), 'bill_writer': _posting.metrics(), 'snapshots': _snapshots.snapshot(),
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
    for key, value in app.state.gate.snapshot().items():
        kind = 'counter' if key.endswith('_total') else 'gauge'
        lines.extend((f'# TYPE jxc_admission_{key} {kind}', f'jxc_admission_{key} {value}'))
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse('\n'.join(lines) + '\n')



# ==================== 异步任务 (RQ) ====================
def _rq_queue():
    url = os.environ.get('REDIS_URL', '').strip()
    if not url:
        return None
    try:
        import redis as _redis
        from redis.backoff import NoBackoff
        from redis.retry import Retry
        from rq import Queue
        connection = _redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=5,
                                           retry=Retry(NoBackoff(), 0))
        return Queue('jxc', connection=connection)
    except (ImportError, ValueError, TypeError):
        raise HTTPException(503, '任务队列配置不可用，请检查配置') from None


def _enqueue(q, user, func, *args, timeout, **meta):
    # A timeout can occur after Redis has accepted the job. Never submit a second copy.
    jid = secrets.token_hex(16)
    try:
        job = q.enqueue(func, *args, job_id=jid, job_timeout=timeout, result_ttl=86400,
                        meta=dict(meta, owner=user['username'], owner_id=user['id'], epoch=user['job_epoch']))
    except Exception:
        raise HTTPException(503, f'入队结果未确认，请先核对任务 {jid}，勿重复提交') from None
    return {'mode': 'async', 'job_id': job.id, 'status': 'queued'}

class JobExportReq(BaseModel):
    kind: str
    d1: str = ''
    d2: str = ''
    ftype: str = 'supplier'

def _check_export(user, kind):
    if not user['is_admin'] and (user['perms'].get('export') is False or user['perms'].get('menu:export_all') is False):
        raise HTTPException(403, '没有导出权限')
    if kind.startswith('report2:'):
        _require_report2(user, kind.split(':', 1)[1])
    if kind == 'customers_credit':
        _require_biz(user, 'customers')


_EXPORT_KINDS = {'customers_credit', 'finance_summary', *('report2:' + name for name in _REPORT_TYPES)}


def _job_reader(user):
    # 等队列返回后再建立快照，列表中的任务共用同一份账号和客户范围。
    with closing(db()) as c:
        current = _receipt_actor(c, user)
        current['job_epoch'] = user['job_epoch']
        current['job_contacts'] = _read_contacts(c, current)
        return current


def _read_contacts(c, user):
    if user['is_admin']:
        return None
    return [r[0] for r in c.execute('SELECT customer FROM customer_auth WHERE username=? ORDER BY customer',
                                   (user['username'],))]


def _contact_scope(user):
    if 'job_contacts' in user:
        return user['job_contacts']
    with closing(db()) as c:
        return _read_contacts(c, user)


def _export_scope(user, kind, ftype='supplier'):
    if kind not in _EXPORT_KINDS:
        raise HTTPException(400, '不支持该报表')
    _check_export(user, kind)
    if kind == 'finance_summary':
        funds.require_report(user, ftype, 'summary')
        policy = ftype
    elif kind == 'customers_credit':
        policy = _contact_scope(user)
    elif kind[8:] in _TRADE_REPORTS:
        policy = user['rights'][_TRADE_REPORTS[kind[8:]]]
        if kind[8:] in _CUSTOMER_REPORTS:
            policy = dict(policy, customers=_contact_scope(user))
    else:
        key = _production_report_key(user, kind.split(':')[1])
        policy = user['production'][key] if key else None
        if key and policy['scope'] == 'all':
            # 全部门授权仍会隐藏制单人或部门混杂的旧单，只有管理员可见。
            policy = dict(policy, is_admin=bool(user['is_admin']))
    scope = json.dumps([user['id'], user['username'], kind, policy], sort_keys=True)
    return hashlib.sha256(scope.encode()).hexdigest()


def _check_export_job(user, job):
    args = getattr(job, 'args', ())
    params = args[1] if len(args) == 2 and isinstance(args[1], dict) else {}
    if (params.get('epoch') != user['job_epoch'] or
            params.get('requested_by') != user['username'] or params.get('user_id') != user['id'] or
            _export_scope(user, args[0], params.get('ftype', 'supplier')) != params.get('scope')):
        raise HTTPException(403, '当前账号无权访问此报表，请重新导出')


def _export_meta(result):
    return {k: v for k, v in result.items() if k != 'file'} if isinstance(result, dict) else result


def _job_visible(user, job):
    meta = job.meta or {}
    return (meta.get('owner') == user['username'] and meta.get('owner_id') == user['id']
            and meta.get('epoch') == user['job_epoch'])


def _check_job_access(user, job):
    if not _job_visible(user, job):
        raise HTTPException(404, '任务不存在或已过期')
    if job.func_name == 'tasks.export_excel':
        _check_export_job(user, job)
    elif job.func_name == 'tasks.month_close_job':
        if len(job.args) != 5 or job.args[1:3] != (user['username'], user['id']) or job.args[4] != user['job_epoch']:
            raise HTTPException(404, '任务不存在或已过期')
        _require_biz(user, 'bank')
    else:
        raise HTTPException(404, '任务不存在或已过期')


def _job_lookup(user, job_id):
    q = _rq_queue()
    if q is not None:
        from rq.exceptions import NoSuchJobError
        from rq.job import Job
        try:
            job = Job.fetch(job_id, connection=q.connection)
        except (NoSuchJobError, ValueError):
            raise HTTPException(404, '任务不存在或已过期') from None
        except Exception:
            raise HTTPException(503, '任务队列暂时不可用') from None
        if not _job_visible(user, job):
            raise HTTPException(404, '任务不存在或已过期')
        return job
    raise HTTPException(404, '任务不存在或已过期')


def _job_result(user, job):
    # Job.fetch 已取得状态，但结果可能还要等 Redis，返回前再按当前权限核对。
    status = job.get_status(refresh=False)
    result = job.result if status == 'finished' else None
    _check_job_access(_job_reader(user), job)
    return status, result


def _local_export(user, job_id):
    # 同步导出无需 Redis。按用户分开保存并沿用相同的下载入口。
    import re
    if not re.fullmatch(r'sync-[0-9a-f]{32}', job_id):
        raise HTTPException(404, '任务不存在或已过期')
    _check_export(user, '')
    # 同步文件也绑定生成时的权限，改权后旧下载地址自动失效。
    contacts = _contact_scope(user)
    scope = [user['job_epoch'], user['id'], user['username'], user['is_admin'], job_id,
             user['perms'], user['production'], contacts]
    # Old local files have no report metadata and may contain unfiltered sales.
    if contacts:
        scope.append('contact-filtered-sales-v1')
    key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    return os.path.join(_backup_tasks.EXPORT_DIR, 'local-' + key + '.xlsx')


@app.post('/api/jobs/export')
def job_export(req: JobExportReq, token: str = ''):
    user = _job_reader(auth(token))
    scope = _export_scope(user, req.kind, req.ftype)
    if req.d1 and req.d2 and req.d1 > req.d2:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    q = _rq_queue()
    params = dict(d1=req.d1, d2=req.d2, ftype=req.ftype,
                  requested_by=user['username'], user_id=user['id'], scope=scope, epoch=user['job_epoch'])
    if q is None:
        jid = 'sync-' + secrets.token_hex(16)
        destination = _local_export(user, jid)
        res = _backup_tasks.export_excel(req.kind, params)
        try:
            os.replace(res['file'], destination)
        finally:
            Path(res['file']).unlink(missing_ok=True)
        return {'mode': 'sync', 'job_id': jid, 'status': 'finished', 'result': _export_meta(res)}
    return _enqueue(q, user, 'tasks.export_excel', req.kind, params, export_kind=req.kind, timeout=600)


class JobMonthReq(PeriodChange):
    period: str


@app.post('/api/jobs/month_close')
def job_month_close(req: JobMonthReq, request: Request, token: str = ''):
    user = auth(token)
    _require_biz(user, 'bank')
    expected = _period_expected(request, req)
    q = _rq_queue()
    if q is None:
        res = _close_period(req.period, user['username'], user['id'], user['job_epoch'], expected=expected)
        return {'mode': 'sync', 'status': 'finished', 'result': res}
    with closing(db()) as c:
        _period_lock(c, req.period)
        _check_job_epoch(c, user['job_epoch'])
        revision = _open_revision(c, req.period, user['id'], user['job_epoch'], expected)
    return _enqueue(q, user, 'tasks.month_close_job', req.period, user['username'], user['id'], revision,
                    user['job_epoch'], timeout=900)


def _local_ready(user, job_id):
    path = _local_export(_job_reader(user), job_id)
    if os.path.isfile(path) and not os.path.islink(path) and _time_mod.time() - os.path.getmtime(path) < 86400:
        return path
    raise HTTPException(404, '任务不存在或已过期')


@app.get('/api/jobs/{job_id}')
def job_status(job_id: str, token: str = ''):
    user = auth(token)
    if job_id.startswith('sync-'):
        _local_ready(user, job_id)
        return {'job_id': job_id, 'status': 'finished', 'result': {}, 'error': None}
    job = _job_lookup(user, job_id)
    status, result = _job_result(user, job)
    return {'job_id': job_id, 'status': status, 'result': _export_meta(result),
            'error': '任务执行失败，请联系管理员核对日志' if status == 'failed' else None}


@app.get('/api/jobs/{job_id}/download')
def job_download(job_id: str, token: str = ''):
    user = auth(token)
    if job_id.startswith('sync-'):
        fn = _local_ready(user, job_id)
    else:
        job = _job_lookup(user, job_id)
        status, res = _job_result(user, job)
        if job.func_name != 'tasks.export_excel' or status != 'finished':
            raise HTTPException(404, '文件不存在')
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
    from rq.exceptions import NoSuchJobError
    from rq.job import Job
    jobs = []
    try:
        ids = q.get_job_ids(offset=0, length=50)
        for jid in ids:
            try:
                jobs.append(Job.fetch(jid, connection=q.connection))
            except NoSuchJobError:
                continue
    except Exception:
        raise HTTPException(503, '任务队列暂时不可用') from None
    user = _job_reader(user)
    out = []
    for j in jobs:
        try:
            _check_job_access(user, j)
        except HTTPException:
            continue
        desc = j.meta.get('export_kind') or '月结 ' + j.args[0]
        out.append({'job_id': j.id, 'status': j.get_status(refresh=False), 'desc': desc, 'enqueued': str(j.enqueued_at)})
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
def _web_scope(key=None, verb='read'):
    user = _ctx_web_user.get()
    if not user or (key and not user['rights'].get(key, {}).get(verb)):
        raise HTTPException(403, '请使用有权限的手机账号登录')
    return user


@app.get('/api/mobile/queue')
def web_open_documents(include_created: bool = False):
    """Shared work by document type, separate from personally assigned approval steps."""
    user = _web_scope()
    queue = []
    with closing(db()) as c:
        user = _receipt_actor(c, user)
        rights = user['rights']
        def count(key, table, state='待审核', subtype=None):
            access = rights.get(key, {})
            if not access.get('read') or not access.get('write'):
                return
            # Orders and quotes can still be converted into a different, open month.
            review = state == '待审核'
            sql = f'SELECT COUNT(DISTINCT num) FROM {table} doc WHERE ' + (period_read.pending() if review else 'status=?')
            args = [] if review else [state]
            if subtype:
                sql += ' AND ' + subtype[0] + '=?'
                args.append(subtype[1])
            if key == 'purchase':
                sql += " AND num NOT LIKE 'XT%' AND num NOT LIKE 'PD%'"
            if key == 'sale':
                sql += " AND num NOT LIKE 'CT%'"
            if key in ('sale', 'sale_order', 'quote'):
                scope, values = partners.customer_filter(user, 'customer')
                sql += ' AND ' + scope
                args.extend(values)
            if table == 'bank_bills':
                scope, values = funds.document_filter(user, subtype[1])
                sql += ' AND ' + scope
                args.extend(values)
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
    tasks = []
    warehouses = {}
    # 菜单、客户范围、审批任务和仓库必须来自同一个读取快照。
    with closing(db()) as c:
        user = _review_reader(c, user)
        rights = user['rights']
        if 'customers' in rights and partners.restricted(c, user):
            rights['customers']['write'] = False
        if any(rights.get(k, {}).get('read') for k in ('purchase', 'sale')):
            for step in _pending_approvals(c, user):
                tasks.append(dict(step, key=_BILL_KEYS[step['btype']], num=step['billnum']))
        if any(k in rights for k in mobile_access.LINES):
            warehouses = {r[0]: r[1] for r in c.execute('SELECT id,name FROM warehouses')}
    delete_impact = {k: text for k, text in mobile_access.DELETE_IMPACT.items()
                     if rights.get(k, {}).get('read') and
                     (user['production'][k]['delete'] != 'none' if k in access.TYPES else rights[k]['write'])}
    return dict(username=user['username'], realname=user['realname'], rights=rights, delete_impact=delete_impact,
                production=user['production'], production_views=True, stock_report_scope_applied=True, is_admin=user['is_admin'],
                tasks=tasks, warehouses=warehouses, today=date.today().isoformat(), version=APP_VERSION)


def _web_form_user(c, user, key):
    # 选项、部门及库存可见范围必须使用读取时同一快照中的权限。
    current = _receipt_actor(c, user)
    if not mobile_access.can_fill_form(current['rights'], key, current['production']):
        raise HTTPException(403, '当前账号没有此操作权限')
    return current


@app.get('/api/mobile/options/{key}')
def web_options(key: str):
    """Only the fields needed by the current form, never bank or partner balances."""
    user = _web_scope()
    result = {}
    with closing(db()) as c:
        user = _web_form_user(c, user, key)
        def choices(sql):
            return [dict(r) for r in c.execute(sql)]
        if key in mobile_access.LINES:
            result['warehouses'] = choices('SELECT id,name FROM warehouses WHERE COALESCE(stop,0)=0 ORDER BY id')
            if key == 'transfer':
                result['transfer_keyman'] = True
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
            result['partners'] = _customer_choices(c, user, 'name', active=True)
        if key in mobile_access.SUPPLIER:
            result['partners'] = choices('SELECT name FROM suppliers WHERE COALESCE(stop,0)=0 ORDER BY id')
    return result


@app.get('/api/mobile/options/{key}/products')
def web_products(key: str, kw: str = '', wid: int = 0):
    user = _web_scope()
    if key not in mobile_access.LINES:
        raise HTTPException(400, '该单据无商品明细')
    if key == 'check':
        return _count_choices(user, wid, kw)
    price = 'p.price_sale' if key in mobile_access.CUSTOMER else 'p.price_in'
    if key == 'transfer':
        price = '0'
    with closing(db()) as c:
        user = _web_form_user(c, user, key)
        fields = 'COALESCE(s.qty,0)' if user['rights'].get('stock', {}).get('read') else 'NULL'
        sql = f'''SELECT p.id,p.name,p.code,p.spec,p.unit,p.barcode,{price} AS price,{fields} AS available
                  FROM products p LEFT JOIN stock s ON p.id=s.pid AND s.wid=?
                  WHERE COALESCE(p.stop,0)=0'''
        args = [wid]
        if kw:
            sql += ' AND (' + ' OR '.join('LOWER(p.' + col + ') LIKE LOWER(?)'
                                          for col in ('name', 'code', 'pym', 'spec', 'barcode')) + ')'
            args += ['%' + kw + '%'] * 5
        return [dict(r) for r in c.execute(sql + ' ORDER BY CASE WHEN p.barcode=? OR p.code=? THEN 0 ELSE 1 END,p.id LIMIT 80',
                                           args + [kw, kw])]


_WEB_PROD = {'prod_in': '生产入库', 'prod_out': '生产领料'}
_WEB_FUNDS = {key: name for name, key in funds.FUNDS.items()}


@app.get('/api/mobile/document/{key}/{num}')
def web_document(key: str, num: str):
    user = _web_scope(key)
    if key in _WEB_PROD:
        return _get_production(user, num, key)
    if key in _WEB_MISC:
        return _stock_detail(user, num, expected=key)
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
def web_document_update(key: str, num: str, req: dict, expected: str = _BILL_EXPECTED):
    if key not in _WEB_PROD:
        raise HTTPException(403, '该单据不支持手机修改')
    return _update_production(_web_scope(key), num, req, expected, key)


@app.delete('/api/mobile/document/{key}/{num}')
def web_document_delete(key: str, num: str, expected: str = _BILL_EXPECTED):
    user = _web_scope(key)
    if key not in mobile_access.DELETE_IMPACT:
        raise HTTPException(403, '此类单据不支持手机删除')
    if key in _WEB_PROD:
        return _delete_production(user, num, expected, key)
    _web_scope(key, 'write')
    if key in ('misc_in', 'misc_out'):
        return misc_del(key, num, expected=expected)
    if key in ('transfer', 'check'):
        return _delete_miscq(user, num, expected, key)
    if key in ('income', 'expense'):
        return _delete_income_expense(user, num, key)
    if key in ('c_prepaid', 's_prepaid'):
        return _delete_fundbill(user, num, key)
    if num.startswith(('XT', 'CT', 'PD')):
        raise HTTPException(404, '单据类型不匹配')
    if key == 'sale':
        return sale_del(num, expected=expected)
    if key == 'purchase':
        return purchase_del(num, expected=expected)
    raise HTTPException(403, '不支持删除')


@app.post('/api/mobile/document/{key}/{num}/audit')
def web_document_audit(key: str, num: str, req: AuditReq, expected: str = _BILL_EXPECTED):
    if key in _WEB_PROD:
        return _audit_production(_web_scope(key), num, ProdAuditReq(status=req.status), expected, key)
    user = _web_scope(key, 'write')
    if req.status != '已审核':
        raise HTTPException(400, '仅支持审核')
    if key in _WEB_FUNDS:
        return _audit_fund(user, num, req.status, prepaid=key in ('c_prepaid', 's_prepaid'), mobile_key=key)
    if key in ('misc_in', 'misc_out'):
        return misc_audit(key, num, {'status': req.status}, expected=expected)
    if key in ('transfer', 'check'):
        return _audit_miscq(user, num, req.status, expected, key)
    if key not in _WEB_MISC:
        raise HTTPException(404, '无此单据类型')
    raise HTTPException(400, '该单据不支持审核')


# ---------- 静态客户端 ----------
@app.get('/m')
def mobile_index():
    return FileResponse(os.path.join(STATIC, 'mobile', 'index.html'))


@app.get('/')
def index():
    return FileResponse(os.path.join(STATIC, 'index.html'))


# 每个应用进程与后台任务都走同一条初始化路径。持有跨进程锁直至索引就绪。
def _initialize_database():
    with migrations.startup_lock():
        init_db()
        _ensure_auth_tokens()
        _ensure_print_templates()
        _ensure_phase3()
        _ensure_phase4()
        _ensure_mrp_runs()
        _ensure_batch1()
        _ensure_batch2()
        _ensure_batch3()
        _ensure_batch5()
        _ensure_batch6()
        _ensure_pimg()
        _ensure_batch9()
        _ensure_billcols()
        _ensure_dicts()
        _ensure_prodbills()
        _ensure_stockcols()
        _ensure_misccols()
        _ensure_iecols()
        _ensure_bankbillcols()
        _ensure_credit_tables()
        _ensure_cost_tables()
        _ensure_approval_tables()
        _ensure_price_tiers()
        _ensure_batch_tables()
        _ensure_bomcols()
        _ensure_gl_tables()
        _ensure_serial_table()
        _ensure_summary_tables()
        migrations.apply_all()
        _ensure_indexes()


_posting = PostingService(
    connect=db, lock=DB_LOCK, writer=local_writer(dbcompat._PG),
    trade_maker=_trade_maker,
    reserve_number=_reserve_number, open_periods=_open_periods,
    check_outgoing=_check_outgoing, setting_get=_setting_get,
    reserve_sale_batches=_reserve_sale_batches, sale_line=_sale_line,
    stock_add=stock_add, purchase_line=_purchase_line,
)
# Order conversion and quotations already own their transaction. Reuse the same posting rules.
_insert_sale, _insert_purchase = _posting.sale, _posting.purchase
app.add_middleware(Admission, postgres=dbcompat._PG, state=app.state, bill_slots=_posting.slots)
_initialize_database()

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=8899, access_log=False)
