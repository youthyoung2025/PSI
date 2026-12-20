#!/usr/bin/env python3
"""只读核对每仓每商品的库存、批次与成本层。退出码 0 无确定错误，1 有错误，2 无法检查。"""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext
import json
import os
from pathlib import Path
import sqlite3
import sys

DEFAULT_DB = Path(__file__).resolve().parents[1] / 'jxc_new' / 'jxc_new.db'
ZERO = Decimal(0)
UNIT = Decimal('1e-10')


class CheckError(Exception):
    """只对外显示不含连接参数的固定提示。"""


@contextmanager
def snapshot(path, pg):
    # 不导入 server、dbcompat 或 migrations，避免启动时执行初始化和迁移。
    if pg:
        dsn = os.environ.get('JXC_DB_DSN', '').strip()
        if not dsn:
            raise CheckError('使用 --pg 需要配置环境变量 JXC_DB_DSN。')
        try:
            import psycopg2
        except ImportError:
            raise CheckError('请先安装项目的 PostgreSQL 运行依赖。') from None
        with closing(psycopg2.connect(dsn, connect_timeout=8)) as conn:
            conn.set_session(isolation_level='REPEATABLE READ', readonly=True, autocommit=False)
            try:
                yield conn
            finally:
                conn.rollback()
    else:
        if not path.is_file():
            raise CheckError('SQLite 文件不存在，未创建新库。请检查 --sqlite 参数。')
        uri = path.resolve(strict=True).as_uri() + '?mode=ro&cache=private'
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.execute('PRAGMA query_only=ON')
            conn.execute('PRAGMA trusted_schema=OFF')
            conn.execute('BEGIN')
            try:
                yield conn
            finally:
                conn.rollback()


def text(value):
    if not value:
        return '0'
    fixed = format(value, 'f')
    return fixed.rstrip('0').rstrip('.') if '.' in fixed else fixed


def product(qty, cost):
    return (qty * cost).quantize(UNIT, rounding=ROUND_DOWN)


def number(row, raw, label):
    try:
        value = Decimal(str(raw)) if raw is not None and len(str(raw)) <= 128 else None
        if value is None or not value.is_finite() or abs(value.adjusted()) > 324:
            raise InvalidOperation
    except InvalidOperation:
        row['errors'].append(label + '不是有效数值，合计不完整')
        return ZERO
    if value < 0:
        row['errors'].append(label + '为负数')
    return value


def rows(conn, sql, pg):
    # PostgreSQL 用只读游标分批取回明细，避免把全部历史批次留在内存。
    with closing(conn.cursor(name='stock_inspect') if pg else conn.cursor()) as cur:
        cur.execute(sql)
        yield from cur


def document_checks(conn, pg):
    """旧库可能没有快照表或新列。缺少凭据只能证明需要复核。"""
    catalog = ("SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema()"
               if pg else "SELECT name FROM sqlite_master WHERE type='table'")
    tables = {r[0] for r in rows(conn, catalog, pg)}
    result = []

    def collect(query, reason):
        for num, kind in rows(conn, query, pg):
            result.append(dict(num=num, kind=kind, reason=reason))

    def columns(table):
        with closing(conn.cursor()) as cur:
            cur.execute('SELECT * FROM ' + table + ' WHERE 1=0')
            return {d[0] for d in cur.description}

    missing = ("NOT EXISTS (SELECT 1 FROM inventory_reversals r WHERE r.billnum=h.num)"
               if 'inventory_reversals' in tables else '1=1')
    if {'billnum', 'direction', 'price'} <= columns('stock_moves') and 'billnum' in columns('inv_batches'):
        collect("""SELECT DISTINCT m.billnum,m.btype FROM stock_moves m
                   JOIN stock s ON s.pid=m.pid AND s.wid=m.wid
                   WHERE m.btype='期初库存' AND m.direction=1 AND s.qty>0
                   AND NOT EXISTS (SELECT 1 FROM inv_batches b WHERE b.billnum=m.billnum
                                   AND b.pid=m.pid AND b.wid=m.wid)""", '期初未建批次，请核对期初单价及账面成本')
    if 'misc_stock' in tables:
        fields = columns('misc_stock')
        state = " AND COALESCE(transfer_state,'')=''" if 'transfer_state' in fields else ''
        collect("SELECT num,btype FROM misc_stock WHERE btype='调拨'" + state, '缺少调拨成本快照')
        collect("SELECT h.num,h.btype FROM misc_stock h WHERE h.btype='盘点' AND " + missing, '缺少盘点回冲记录')
        if {'audit', 'stock_applied'} <= fields:
            collect("""SELECT num,btype FROM misc_stock WHERE btype IN ('其它入库','其它出库')
                       AND COALESCE(stock_applied,-1)<>CASE WHEN audit='已审核' THEN 1 ELSE 0 END""",
                    '审核状态与库存执行标记不符')
            collect("""SELECT h.num,h.btype FROM misc_stock h WHERE h.btype NOT IN ('调拨','盘点')
                       AND h.stock_applied=1 AND """ + missing, '缺少出入库回冲记录')
    for table, prefix, kind in [('sale_orders', 'CT', '采购退货'), ('purchase_orders', 'XT', '销售退货')]:
        if table in tables:
            collect(f"SELECT h.num,'{kind}' FROM {table} h WHERE h.num LIKE '{prefix}%' AND " + missing,
                    '缺少退货回冲记录')
    if 'productions' in tables and {'audit', 'stock_applied'} <= columns('productions'):
        collect("""SELECT DISTINCT num,ptype FROM productions
                   WHERE COALESCE(stock_applied,-1)<>CASE WHEN audit='已审核' THEN 1 ELSE 0 END""",
                '审核状态与库存执行标记不符')
        collect("SELECT DISTINCT h.num,h.ptype FROM productions h WHERE h.stock_applied=1 AND " + missing,
                '未记录批次及成本回冲凭据，请核对原流水')
        collect("""WITH expected AS (
                     SELECT num,ptype,pid,wid,qty,COUNT(*) AS n FROM productions WHERE stock_applied=1
                     GROUP BY num,ptype,pid,wid,qty
                   ), actual AS (
                     SELECT billnum,btype,pid,wid,qty,COUNT(*) AS n FROM stock_moves
                     WHERE (btype='生产领料' AND direction=-1) OR (btype='生产入库' AND direction=1)
                     GROUP BY billnum,btype,pid,wid,qty
                   )
                   SELECT DISTINCT h.num,h.ptype FROM expected h LEFT JOIN actual s
                   ON s.billnum=h.num AND s.pid=h.pid AND s.wid=h.wid AND s.qty=h.qty AND s.btype=h.ptype
                   WHERE h.n<>COALESCE(s.n,0)""", '生产明细与库存流水数量或行数不符')
    return sorted(result, key=lambda r: (str(r['num']), r['reason']))


def inspect_stock(conn, pg=False):
    with closing(conn.cursor()) as cur:
        cur.execute('SELECT MAX(version) FROM schema_migrations')
        version = cur.fetchone()[0]
        cur.execute("SELECT value FROM settings WHERE key='cost_method'")
        setting = cur.fetchone()
        method = setting[0] if setting else 'moving'
        if method not in ('moving', 'fifo'):
            raise CheckError('成本核算方式无法识别，请核对系统设置。')

        def amount_column(table):
            cur.execute('SELECT * FROM ' + table + ' WHERE 1=0')
            return 'cost_amount' if any(d[0] == 'cost_amount' for d in cur.description) else 'NULL'

        stock_amount = amount_column('stock')
        layer_amount = amount_column('cost_layers')

    groups = {}

    def group(pid, wid):
        key = wid, pid
        if key not in groups:
            groups[key] = dict(pid=pid, wid=wid, code='', name='', warehouse='', has_stock=False,
                               qty=ZERO, batch_qty=ZERO, layer_qty=ZERO, layer_value=ZERO, unit_cost=ZERO,
                               moving_value=ZERO, stored_cost=False, opening=False, errors=[], review=[])
        return groups[key]

    sql = f"""SELECT s.pid,s.wid,p.code,p.name,w.name,s.qty,s.cost,
                     {'s.cost_amount' if stock_amount != 'NULL' else 'NULL'}
              FROM stock s LEFT JOIN products p ON p.id=s.pid LEFT JOIN warehouses w ON w.id=s.wid"""
    for pid, wid, code, name, warehouse, qty, cost, amount in rows(conn, sql, pg):
        r = group(pid, wid)
        if r['has_stock']:
            r['errors'].append('同仓同商品重复库存行')
        if name is None or warehouse is None:
            r['errors'].append('商品或仓库资料缺失')
        r.update(has_stock=True, code=code or '', name=name or '', warehouse=warehouse or '')
        r['qty'] = number(r, qty, '库存数量')
        r['unit_cost'] = number(r, cost, '库存单价')
        r['stored_cost'] = amount is not None
        r['moving_value'] = number(r, amount, '库存总成本') if amount is not None else product(r['qty'], r['unit_cost'])
        if not r['qty'] and r['moving_value']:
            r['errors'].append('库存已清零但仍有总成本')

    for pid, wid in rows(conn, "SELECT DISTINCT pid,wid FROM stock_moves WHERE btype='期初库存'", pg):
        if (wid, pid) in groups:
            groups[wid, pid]['opening'] = True

    for pid, wid, rid, incoming, left in rows(conn, 'SELECT pid,wid,id,qty_in,qty_remain FROM inv_batches', pg):
        if left == 0 and incoming is not None and isinstance(incoming, (int, float)) and 0 <= incoming < float('inf'):
            continue
        r = group(pid, wid)
        qty = number(r, left, f'批次 #{rid} 余量')
        if qty > number(r, incoming, f'批次 #{rid} 入库量'):
            r['errors'].append(f'批次 #{rid} 余量超过入库量')
        if qty > 0:
            r['batch_qty'] += qty

    sql = f'SELECT pid,wid,id,qty_remain,unit_cost,{layer_amount} FROM cost_layers'
    for pid, wid, rid, left, unit_cost, amount in rows(conn, sql, pg):
        r = group(pid, wid)
        qty = number(r, left, f'成本层 #{rid} 余量')
        cost = number(r, unit_cost, f'成本层 #{rid} 单价')
        value = number(r, amount, f'成本层 #{rid} 总成本') if amount is not None else product(qty, cost)
        if not qty and value:
            r['errors'].append(f'成本层 #{rid} 已耗尽但仍有金额')
        if qty > 0:
            r['layer_qty'] += qty
            r['layer_value'] += value

    data, counts = [], Counter()
    totals = dict(layer_value=ZERO, moving_value=ZERO, active_value=ZERO)
    for r in groups.values():
        if not r['has_stock'] and not r['errors'] and not (r['layer_qty'] or r['batch_qty']):
            continue
        if not r['has_stock'] and (r['batch_qty'] or (method == 'fifo' and r['layer_qty'])):
            r['errors'].append('未找到对应的库存行')
        qty = r['qty']
        hint = '有期初库存流水，请核查来源' if r['opening'] else '可能为期初、导入或历史未分配库存'
        for key, label in [('batch', '批次'), ('layer', 'FIFO 成本层')]:
            balance = r[key + '_qty']
            delta = qty - balance
            if key == 'layer' and method != 'fifo':
                r['layer_gap'] = None
                if balance:
                    r['review'].append('移动加权下仍有历史成本层，未计入现行估值')
                continue
            r[key + '_gap'] = delta
            if delta < 0 and qty >= 0:
                r['errors'].append(f'{label}余额超过库存 {text(-delta)}')
            elif delta > 0:
                r['review'].append(f'{label}缺口 {text(delta)}，{hint}')
        if method == 'fifo':
            r['active_value'] = r['layer_value'] + product(max(ZERO, r['layer_gap']), r['unit_cost'])
        else:
            r['active_value'] = r['moving_value']
        r['status'] = 'error' if r['errors'] else 'review' if r['review'] else 'ok'
        counts[r['status']] += 1
        for key in totals:
            totals[key] += r[key]
        data.append(r)

    data.sort(key=lambda r: (str(r['wid']), str(r['pid'])))
    return dict(engine='PostgreSQL' if pg else 'SQLite', version=version, method=method, groups=len(data),
                errors=counts['error'], review=counts['review'], ok=counts['ok'], totals=totals, rows=data,
                documents=document_checks(conn, pg))


def run(path=DEFAULT_DB, pg=False):
    with snapshot(Path(path), pg) as conn, localcontext() as context:
        context.prec = 1500
        return inspect_stock(conn, pg)


def display(report, show_all):
    method = '先进先出' if report['method'] == 'fifo' else '移动加权'
    print(f"{report['engine']}  迁移版本 {report['version']}  {method}  只读检查")
    print("共 {groups} 个仓库商品组合，正常 {ok}，待复核 {review}，错误 {errors}。".format(**report))
    totals = report['totals']
    print(f"当前估值 {text(totals['active_value'])}  剩余 FIFO 层金额 {text(totals['layer_value'])}  "
          f"移动口径金额 {text(totals['moving_value'])}")
    print('两种口径不累加。未保存总成本时按数量乘单价估算，先进先出缺层部分按库存单价估算。')
    if report['errors']:
        print('存在异常，上述汇总仅供排查。无效数值按零占位，批次和成本层仅汇总正余量。')
    for r in report['rows']:
        if not show_all and r['status'] == 'ok':
            continue
        title = {'ok': '正常', 'error': '错误', 'review': '复核'}[r['status']]
        print(f"[{title}] 仓 {r['wid']} {r['warehouse']}  商品 {r['pid']} {r['code']} {r['name']}  "
              f"库存 {text(r['qty'])}  批次 {text(r['batch_qty'])}  FIFO 数量 {text(r['layer_qty'])}  "
              f"层金额 {text(r['layer_value'])}  移动金额 {text(r['moving_value'])}")
        for issue in r['errors'] + r['review']:
            print('  - ' + issue)
    print(f"单据复核事项 {len(report['documents'])} 条。缺少历史凭据的单据需核对原账，不直接判定为错账。")
    for item in report['documents']:
        print("[复核] {kind} {num}  {reason}".format(**item))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    backend = parser.add_mutually_exclusive_group()
    backend.add_argument('--sqlite', type=Path, default=DEFAULT_DB, help='默认使用项目内 jxc_new/jxc_new.db')
    backend.add_argument('--pg', action='store_true', help='仅此模式读取环境变量 JXC_DB_DSN')
    parser.add_argument('--json', action='store_true', help='输出全部明细，数量和金额为十进制字符串')
    parser.add_argument('--all', action='store_true', help='中文输出同时列出正常组合')
    args = parser.parse_args()
    try:
        result = run(args.sqlite, args.pg)
    except Exception as error:
        # 驱动异常可能带有数据库连接参数，禁止直接打印。
        message = str(error) if isinstance(error, CheckError) else '读取失败，请检查数据库连接、只读权限和表结构。'
        if args.json:
            print(json.dumps({'error': message}, ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, default=text, allow_nan=False))
    else:
        display(result, args.all)
    return 1 if result['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
