# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
# -*- coding: utf-8 -*-
# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md.
"""tasks.py — RQ 异步任务: 导出Excel / 月结 / 数据快照
被 worker 容器执行: rq worker jxc --url $REDIS_URL
"""
import os, json, gzip, datetime, time, subprocess, shutil, re
import secrets, sqlite3, stat, tempfile, threading, zlib
from contextlib import closing
from pathlib import Path

BACKUP_DIR = (os.environ.get('BACKUP_DIR') or
              ('/app/backups' if os.path.isdir('/app/backups') else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')))


EXPORT_DIR = os.environ.get('EXPORT_DIR', os.path.join(BACKUP_DIR, 'exports'))
JOB_EPOCH_KEY = '_psi_job_epoch'


def _export_account(kind, params):
    import server
    if not params.get('requested_by') or not params.get('user_id'):
        raise ValueError('缺少导出账号，请重新导出')
    user = server._web_account(params['requested_by'])
    if params.get('epoch') != user['job_epoch']:
        raise ValueError('账套已变更，请重新导出')
    if (user['id'] != params['user_id'] or
            params.get('scope') != server._export_scope(user, kind, params.get('ftype', 'supplier'))):
        raise ValueError('报表权限已变更，请重新导出')
    return user


def _collect(kind, params):
    """返回 (title, cols, rows)"""
    import server
    user = _export_account(kind, params)
    previous = server._ctx_user.set(dict(user, file_export=True, job_scope=params['scope']))
    web = server._ctx_web_user.set(None)
    try:
        return _collect_rows(server, kind, params, params.get('d1', ''), params.get('d2', ''))
    finally:
        server._ctx_web_user.reset(web)
        server._ctx_user.reset(previous)


def _collect_rows(server, kind, params, d1, d2):
    if kind.startswith('report2:'):
        rtype = kind.split(':', 1)[1]
        d = server.report2(rtype, d1=d1, d2=d2)
        return d['title'], d['cols'], d['rows']
    if kind == 'finance_summary':
        rows = server.finance_summary2(kind=params.get('ftype', 'supplier'), d1=d1, d2=d2)
        cols = list(rows[0].keys()) if rows else []
        return '往来汇总', cols, rows
    if kind == 'customers_credit':
        rows = server.customers_credit()
        return '客户信用看板', list(rows[0].keys()) if rows else [], rows
    raise ValueError('未知导出类型: ' + kind)


def export_excel(kind, params=None):
    """生成 xlsx 到 EXPORT_DIR, 返回文件路径(结果)"""
    try:
        from rq import get_current_job
    except ImportError:
        job = None
    else:
        job = get_current_job()
    # 交给本人下载路径前，并发请求可能读到相同的系统时间，不能用时间戳共用文件。
    job_id = job.id if job else 'sync-' + secrets.token_hex(16)
    import fast_sheet
    import native_core
    title, cols, rows = _collect(kind, params or {})
    os.makedirs(EXPORT_DIR, exist_ok=True)
    fn = os.path.join(EXPORT_DIR, '%s.xlsx' % job_id)
    sheet_name = (title or 'Sheet1')[:28]
    body = None
    lib = native_core.library()
    if lib is not None and rows and isinstance(rows[0], dict):
        # 中文标题可能与字段名不同。此时必须保留每行的原始字段顺序。
        keys = tuple(cols)
        if not all(key in rows[0] for key in keys):
            keys = tuple(rows[0])
            if any(not isinstance(row, dict) or tuple(row) != keys for row in rows):
                keys = ()
        if keys and len(keys) == len(cols):
            body = fast_sheet.xlsx(lib, rows, cols, title=sheet_name, columns=keys)
    fd, tmp = tempfile.mkstemp(prefix='.export-', suffix='.part', dir=EXPORT_DIR)
    os.close(fd)
    try:
        if body is not None:
            Path(tmp).write_bytes(body)
        else:
            _save_excel(tmp, sheet_name, cols, rows)
        # 查询或写表期间可能已恢复账套或撤销权限，发布前再核对一次。
        _export_account(kind, params)
        os.replace(tmp, fn)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {'file': fn, 'rows': len(rows), 'title': title}


def _save_excel(fn, sheet_name, cols, rows):
    import openpyxl
    from precision_input import excel_cell
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet(title=sheet_name)
    ws.append([excel_cell(ws, label) for label in cols])
    for r in rows:
        if isinstance(r, dict):
            if all(k in r for k in cols):
                r = [r[k] for k in cols]
            elif len(cols) == len(r):
                r = r.values()
            else:
                raise ValueError('列数与报表配置不匹配，无法导出')
        ws.append([excel_cell(ws, value) for value in r])
    wb.save(fn)


def month_close_job(period, requested_by, user_id=None, revision=None, epoch=None):
    import server
    if not user_id or revision is None or not epoch:
        raise ValueError('旧月结任务缺少账号、账套或期间版本，请重新提交')
    return server._close_period(period, requested_by, user_id, epoch, revision=revision)


def snapshot_db(prefix='snap'):
    """全库主要表 JSON 快照(替代 pg_dump 的轻量备份)"""
    import server
    tables = ['products', 'customers', 'suppliers', 'warehouses', 'stock', 'sale_orders', 'sale_items',
              'purchase_orders', 'purchase_items', 'stock_moves', 'bank_bills', 'income_expense',
              'inv_batches', 'serials', 'vouchers', 'periods', 'boms', 'price_tiers']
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
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    fn = os.path.join(BACKUP_DIR, '%s_%s.json.gz' % (prefix, datetime.datetime.now().strftime('%Y%m%d_%H%M%S')))
    with gzip.open(fn, 'wt', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, default=str)
    return {'file': fn, 'tables': len(out['tables'])}


# ==================== 全库备份 ====================
# 只处理程序生成的文件。临时文件、配置和其他系统的备份均不参与保留策略。
_FULL_NAME = re.compile(r"jxc_full_[0-9]{8}_[0-9]{6}_(?:manual|auto)(?:_[0-9a-f]{12})?\.(?:sql\.gz|db)")
_CHUNK = 1024 * 1024
_MAX_UPLOAD = 1024 * _CHUNK
_MAX_EXPANDED = 8 * _MAX_UPLOAD


def get_backup_config(*, strict=False):
    """数据库不可读时不执行清理，避免意外采用更短的默认保留期。"""
    import dbcompat
    try:
        with closing(dbcompat.get_db()) as c:
            rows = c.execute("SELECT key,value FROM settings WHERE key IN ('backup_hour','backup_keep_days','backup_max_files')").fetchall()
            vals = {r['key']: r['value'] for r in rows}
    except Exception:
        if strict:
            raise
        vals = {}

    def number(name, default, upper=None):
        try:
            value = int(vals.get(name, default))
            if value < 0 or (upper is not None and value > upper):
                raise ValueError
            return value
        except (ValueError, TypeError):
            if strict:
                raise ValueError('备份配置无效') from None
            return default

    return {
        'hour': number('backup_hour', int(os.environ.get('SNAPSHOT_HOUR', '2')), 23),
        'keep_days': number('backup_keep_days', 7),
        'max_files': number('backup_max_files', 10),
    }


def _backup_files():
    with os.scandir(BACKUP_DIR) as entries:
        for entry in entries:
            if not _FULL_NAME.fullmatch(entry.name) and not re.fullmatch(r'snap_\d{8}_\d{6}\.json\.gz', entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if stat.S_ISREG(st.st_mode):
                yield entry.path, entry.name, st.st_mtime, st.st_size


def cleanup_backups():
    """只在全库备份成功后执行。各引擎分别计算，始终保留最新一份。"""
    cfg = get_backup_config(strict=True)
    keep_days, max_files = cfg['keep_days'], cfg['max_files']
    now = time.time()
    removed = []
    files = sorted(_backup_files(), key=lambda f: (f[2], f[1]), reverse=True)
    for suffix in ('.sql.gz', '.db'):
        backups = [row for row in files if _FULL_NAME.fullmatch(row[1]) and row[1].endswith(suffix) and row[3] > 0]
        for idx, (path, name, mtime, _) in enumerate(backups[1:], start=1):
            if (keep_days and now - mtime > keep_days * 86400) or (max_files and idx >= max_files):
                try:
                    os.remove(path)
                    removed.append(name)
                except FileNotFoundError:
                    continue
    return removed


def _pg_args(dsn):
    """兼容旧 DSN 和 PGPASSWORD，口令不进入命令参数。"""
    from psycopg2.extensions import make_dsn, parse_dsn
    params = parse_dsn(dsn)
    env = os.environ.copy()
    env.pop('JXC_DB_DSN', None)
    env.pop('JXC_ADMIN_PASSWORD', None)
    if 'password' in params:
        env['PGPASSWORD'] = params.pop('password')
    return ['--no-password', '--dbname=' + make_dsn(**params)], env


def _pg_snapshot(dsn, target):
    args, env = _pg_args(dsn)
    cmd = ['pg_dump', *args, '--format=plain', '--clean', '--if-exists',
           '--no-owner', '--no-privileges', '--no-tablespaces', '--encoding=UTF8', '--exclude-table-data=public.auth_tokens']
    with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        watchdog = threading.Timer(600, proc.kill)
        watchdog.daemon = True
        watchdog.start()
        try:
            with gzip.open(target, 'wb', compresslevel=5) as out:
                # 只过滤 pg_dump 17+ 文件头的设置，避免改动 COPY 中的业务数据。
                for _ in range(64):
                    line = proc.stdout.readline(65536)
                    if not line:
                        break
                    if line.strip() != b'SET transaction_timeout = 0;':
                        out.write(line)
                    if line.startswith(b'SET client_encoding') or not line.endswith(b'\n'):
                        break
                shutil.copyfileobj(proc.stdout, out, length=_CHUNK)
            if proc.wait() != 0:
                raise RuntimeError('pg_dump 失败，请核对服务、磁盘空间和客户端版本')
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()


def _pace_snapshot(status, remaining, total):
    # 每批约 1 MiB，稍微让出磁盘，保留 SQLite 在线备份的一致性和完整性检查。
    if remaining and status == sqlite3.SQLITE_OK:
        time.sleep(0.015)


def _sqlite_snapshot(target, *, paced=False):
    import dbcompat
    src = Path(dbcompat.SQLITE_PATH).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(src, uri=True)) as original, closing(sqlite3.connect(target)) as snapshot:
        original.backup(snapshot, pages=256, progress=_pace_snapshot if paced else None)
        snapshot.execute('PRAGMA journal_mode=DELETE')
        if snapshot.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='auth_tokens'").fetchone():
            snapshot.execute('DELETE FROM auth_tokens')
        if snapshot.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            # 离线恢复后由首次启动生成新标识，重复恢复同一备份也不能沿用旧任务。
            snapshot.execute('DELETE FROM settings WHERE key=?', (JOB_EPOCH_KEY,))
        snapshot.commit()
        if snapshot.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise RuntimeError('SQLite 备份完整性校验失败')


def create_full_backup(prefix='manual'):
    if prefix not in ('manual', 'auto'):
        raise ValueError('未知备份类型')
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    dsn = (os.environ.get('JXC_DB_DSN') or '').strip()
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    suffix = '.sql.gz' if dsn else '.db'
    name = f'jxc_full_{stamp}_{prefix}_{secrets.token_hex(6)}{suffix}'
    fd, tmp = tempfile.mkstemp(prefix='.jxc-', suffix='.part', dir=BACKUP_DIR)
    os.close(fd)
    try:
        if dsn:
            _pg_snapshot(dsn, tmp)
        else:
            if prefix == 'auto' and os.getenv('JXC_LOCAL_MODE') == '1':
                _sqlite_snapshot(tmp, paced=True)
            else:
                _sqlite_snapshot(tmp)
        with open(tmp, 'r+b') as f:
            size = os.fstat(f.fileno()).st_size
            if not size:
                raise RuntimeError('空备份，未发布')
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(BACKUP_DIR, name))
    finally:
        Path(tmp).unlink(missing_ok=True)
    result = {'file': name, 'size': size, 'format': 'postgresql' if dsn else 'sqlite'}
    try:
        cleanup_backups()
    except Exception:
        result['warning'] = '备份已生成，旧文件清理未完成，请核对配置和目录权限'
    return result


def restore_postgres(upload, name, dsn):
    """上传只用于比对，仅从受信备份目录读取 SQL。校验完成后在单事务内执行。"""
    if not _FULL_NAME.fullmatch(name) or not name.endswith('.sql.gz'):
        raise ValueError('仅接受系统生成的原名 jxc_full_*.sql.gz 全库备份')
    path = Path(BACKUP_DIR) / name
    if path.is_symlink() or not path.is_file():
        raise ValueError('服务器缺少同名可信备份。异机迁移请先由管理员核实来源并放入备份目录')
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'rb') as trusted, tempfile.TemporaryFile() as sql:
        st = os.fstat(trusted.fileno())
        if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= _MAX_UPLOAD:
            raise ValueError('无效备份或超过网页恢复上限 1 GiB')
        # 逐块比对全部字节，无需将上传数据读入内存。
        for _ in range(0, st.st_size, _CHUNK):
            chunk = trusted.read(_CHUNK)
            if not chunk or chunk != upload.read(len(chunk)):
                raise ValueError('上传内容与服务器可信备份不一致')
        if upload.read(1) or trusted.read(1):
            raise ValueError('上传内容与服务器可信备份不一致')
        trusted.seek(0)
        size = 0
        tail = b''
        try:
            with gzip.GzipFile(fileobj=trusted, mode='rb') as packed:
                while block := packed.read(_CHUNK):
                    size += len(block)
                    if size > _MAX_EXPANDED:
                        raise ValueError('解压后超过网页恢复上限 8 GiB')
                    sql.write(block)
                    tail = (tail[-4096:] + block)[-4096:]
        except (gzip.BadGzipFile, EOFError, zlib.error):
            raise ValueError('备份已损坏或不完整') from None
        if b'-- PostgreSQL database dump complete' not in tail:
            raise ValueError('缺少 PostgreSQL 全库备份结束标记')
        sql.seek(0)
        args, env = _pg_args(dsn)
        # -1 需要 -f/-c。到达脚本末尾前的任一 SQL 错误都会使本次恢复回滚。
        import migrations
        versions = ','.join(str(int(v)) for v, _, _ in sorted(migrations.MIGRATIONS))
        postcheck = f"""DO $$ BEGIN
            IF (SELECT array_agg(version ORDER BY version) FROM public.schema_migrations)
                IS DISTINCT FROM ARRAY[{versions}] THEN
                RAISE EXCEPTION 'Backup schema differs from the installed application';
            END IF;
        END $$;
        DELETE FROM public.auth_tokens;
        INSERT INTO public.settings(key,value) VALUES('{JOB_EPOCH_KEY}','{secrets.token_hex(16)}')
        ON CONFLICT(key) DO UPDATE SET value=excluded.value;"""
        # 与启动建表、初始化互斥，等待正在提交的月结事务结束后才开始替换表。
        cmd = ['psql', *args, '--no-psqlrc', '--quiet', '--single-transaction', '--set=ON_ERROR_STOP=1',
               '--command=SELECT pg_advisory_xact_lock(72872,0)', '--file=-', '--command=' + postcheck]
        result = subprocess.run(cmd, env=env, stdin=sql, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
        if result.returncode:
            raise RuntimeError('恢复未完成，请核对数据库版本和日志')
    return size
