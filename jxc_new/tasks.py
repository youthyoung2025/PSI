# -*- coding: utf-8 -*-
"""tasks.py — RQ 异步任务: 导出Excel / 月结 / 数据快照
被 worker 容器执行: rq worker jxc --url $REDIS_URL
"""
import os, json, gzip, datetime, time, subprocess, shutil, re

EXPORT_DIR = os.environ.get('EXPORT_DIR', '/app/backups/exports')
BACKUP_DIR = os.environ.get('BACKUP_DIR', '/app/backups')


def _sys_token():
    import server
    tok = 'sysjob-' + str(time.time_ns())
    server._token_put(tok, 'admin', '系统任务', 1, {})
    return tok


def _collect(kind, params):
    """返回 (title, cols, rows)"""
    import server
    d1 = params.get('d1', '') if params else ''
    d2 = params.get('d2', '') if params else ''
    if kind in ('report2:production_in', 'report2:production_out'):
        user = server._web_account(params['requested_by'])
        if params['production_scope'] != server._production_export_scope(user, kind):
            raise ValueError('生产单据权限已变更，请重新导出')
        previous = server._ctx_account.set(user)
        try:
            d = server.report2(kind.split(':')[1], d1=d1, d2=d2)
            return d['title'], d['cols'], d['rows']
        finally:
            server._ctx_account.reset(previous)
    tok = _sys_token()
    if kind.startswith('report2:'):
        rtype = kind.split(':', 1)[1]
        d = server.report2(rtype, token=tok, d1=d1, d2=d2)
        return d['title'], d['cols'], d['rows']
    if kind == 'finance_summary':
        rows = server.finance_summary2(kind=params.get('ftype', 'supplier'), token=tok, d1=d1, d2=d2)
        cols = list(rows[0].keys()) if rows else []
        return '往来汇总', cols, rows
    if kind == 'customers_credit':
        rows = server.customers_credit(token=tok)
        return '客户信用看板', list(rows[0].keys()) if rows else [], rows
    raise ValueError('未知导出类型: ' + kind)


def export_excel(kind, params=None):
    """生成 xlsx 到 EXPORT_DIR, 返回文件路径(结果)"""
    try:
        from rq import get_current_job
        _job = get_current_job()
        job_id = _job.id if _job else ('sync' + str(time.time_ns()))
    except Exception:
        job_id = 'sync' + str(time.time_ns())
    import openpyxl
    from openpyxl.utils import get_column_letter
    title, cols, rows = _collect(kind, params or {})
    os.makedirs(EXPORT_DIR, exist_ok=True)
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet(title=(title or 'Sheet1')[:28])
    ws.append(list(cols))
    for r in rows:
        if isinstance(r, dict):
            ws.append([r.get(c, '') for c in cols])
        else:
            ws.append(list(r))
    fn = os.path.join(EXPORT_DIR, '%s.xlsx' % job_id)
    wb.save(fn)
    return {'file': fn, 'rows': len(rows), 'title': title}


def month_close_job(period):
    import server
    tok = _sys_token()
    return server.month_close(period, token=tok)


def snapshot_db(prefix='snap'):
    """全库主要表 JSON 快照(替代 pg_dump 的轻量备份)"""
    import server
    tables = ['products', 'customers', 'suppliers', 'warehouses', 'stock', 'sale_orders', 'sale_items',
              'purchase_orders', 'purchase_items', 'stock_moves', 'bank_bills', 'income_expense',
              'inv_batches', 'serials', 'vouchers', 'periods', 'auth_tokens', 'boms', 'price_tiers']
    out = {'ts': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'tables': {}}
    c = server.db()
    try:
        for t in tables:
            try:
                rows = [dict(r) for r in c.execute('SELECT * FROM %s' % t)]
                out['tables'][t] = rows
            except Exception:
                out['tables'][t] = []
    finally:
        c.close()
    os.makedirs('/app/backups', exist_ok=True)
    fn = '/app/backups/%s_%s.json.gz' % (prefix, datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    with gzip.open(fn, 'wt', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, default=str)
    return {'file': fn, 'tables': len(out['tables'])}


# ==================== 全库备份 ====================
def get_backup_config():
    """读取定时备份配置；默认每天 02:00，保留 7 天 / 最多 10 个文件。"""
    import server
    vals = {}
    try:
        c = server.db()
        rows = c.execute("SELECT key,value FROM settings WHERE key IN ('backup_hour','backup_keep_days','backup_max_files')").fetchall()
        vals = {r['key']: r['value'] for r in rows}
        c.close()
    except Exception:
        vals = {}
    def as_int(key, default):
        try:
            return int(str(vals.get(key, '')).strip())
        except Exception:
            return default
    return {
        'hour': max(0, min(23, as_int('backup_hour', int(os.environ.get('SNAPSHOT_HOUR', '2'))))),
        'keep_days': max(0, as_int('backup_keep_days', 7)),
        'max_files': max(0, as_int('backup_max_files', 10)),
    }


def _backup_files():
    try:
        names = os.listdir(BACKUP_DIR)
    except Exception:
        return []
    out = []
    for name in names:
        p = os.path.join(BACKUP_DIR, name)
        if not os.path.isfile(p):
            continue
        if not (name.endswith('.sql.gz') or name.endswith('.db') or name.endswith('.json.gz')):
            continue
        try:
            st = os.stat(p)
            out.append((p, name, st.st_mtime, st.st_size))
        except Exception:
            pass
    return out


def cleanup_backups():
    """按保留天数和最大文件数清理全库备份，保留最新文件。"""
    cfg = get_backup_config()
    keep_days = cfg.get('keep_days', 0)
    max_files = cfg.get('max_files', 0)
    files = sorted(_backup_files(), key=lambda x: x[2], reverse=True)
    now = time.time()
    removed = []
    for idx, (p, name, mtime, size) in enumerate(files):
        too_old = keep_days > 0 and (now - mtime) > keep_days * 86400
        too_many = max_files > 0 and idx >= max_files
        if too_old or too_many:
            try:
                os.remove(p); removed.append(name)
            except Exception:
                pass
    return removed


def create_full_backup(prefix='manual'):
    """PostgreSQL 使用 pg_dump 生成可移植 .sql.gz；SQLite 直接复制 .db。"""
    import server
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    dsn = (os.environ.get('JXC_DB_DSN') or '').strip()
    if dsn:
        fn = os.path.join(BACKUP_DIR, 'jxc_full_%s_%s.sql.gz' % (stamp, prefix))
        cmd = ['pg_dump', '--dbname=' + dsn, '--format=plain', '--clean', '--if-exists',
               '--no-owner', '--no-privileges', '--no-tablespaces', '--encoding=UTF8']
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        if p.returncode != 0:
            raise RuntimeError('pg_dump 失败: ' + p.stderr.decode('utf-8', 'replace')[-1000:])
        # pg_dump 17 会写 transaction_timeout，而目标 postgres:16 不识别，移除以保证跨容器恢复
        raw = re.sub(rb'(?m)^SET transaction_timeout[^\n]*\n', b'', p.stdout)
        with gzip.open(fn, 'wb') as f:
            f.write(raw)
        fmt = 'postgresql'
    else:
        src = os.path.join(os.path.dirname(os.path.abspath(server.__file__)), 'jxc_new.db')
        if not os.path.exists(src):
            raise RuntimeError('SQLite 数据库文件不存在: ' + src)
        fn = os.path.join(BACKUP_DIR, 'jxc_full_%s_%s.db' % (stamp, prefix))
        shutil.copy2(src, fn)
        fmt = 'sqlite'
    # 每次备份后执行保留策略
    cleanup_backups()
    return {'file': os.path.basename(fn), 'size': os.path.getsize(fn), 'format': fmt}
