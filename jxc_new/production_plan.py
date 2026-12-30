# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""Material plan snapshots and stock document links. All writes use the caller's transaction."""
import math
import catalog_guard as catalog
from fastapi import HTTPException
from decimal import Decimal, localcontext
from amounts import check, line, money_sum, ratio
from quantities import qadd


def _scale(a, b, divisor):
    if not divisor:
        return 0
    with localcontext() as ctx:
        ctx.prec = 40
        return ratio(Decimal(str(a)) * Decimal(str(b)), divisor)



def lock(c, num):
    num = str(num or '').strip()
    if not num:
        return None
    if not c._is_pg and not c._raw.in_transaction:
        c.execute('BEGIN IMMEDIATE')
    sql = 'SELECT * FROM material_plans WHERE num=?'
    row = c.execute(sql + (' FOR UPDATE' if c._is_pg else ''), (num,)).fetchone()
    if not row:
        raise HTTPException(409, '材料领用计划不存在，请重新选择')
    return dict(row)


def choices(c):
    return [dict(r) for r in c.execute("""
        SELECT m.num,m.pid,m.wid,m.plan_qty,m.status,p.name AS pname,w.name AS warehouse,
               COALESCE(done.qty,0) AS received
        FROM material_plans m LEFT JOIN products p ON p.id=m.pid
        LEFT JOIN warehouses w ON w.id=m.wid
        LEFT JOIN (SELECT plan_num,jxc_sum(qty) AS qty FROM productions WHERE ptype='生产入库'
                   AND stock_applied=1 AND audit='已审核' AND plan_num<>'' GROUP BY plan_num) done
          ON done.plan_num=m.num
        ORDER BY m.mdate DESC,m.num DESC""")]


def validate(c, plan, kind, wid, items):
    if not items:
        raise HTTPException(400, '没有明细行')
    catalog.warehouses(c, wid)
    pids = set()
    for it in items:
        try:
            pid, qty = int(it['pid']), check(it['qty'])
        except (KeyError, ValueError, TypeError, OverflowError):
            raise HTTPException(400, '请核对商品与数量')
        if not math.isfinite(qty) or qty <= 0:
            raise HTTPException(400, '数量必须大于零')
        pids.add(pid)
    check_bom = not plan and kind == '生产入库'
    products = catalog.products(c, pids, check_bom=check_bom)
    if check_bom and any(p['has_bom'] for p in products.values()):
        raise HTTPException(409, '该成品有 BOM，请选择材料领用计划并核对已审核领料单')
    if not plan:
        return products
    if kind == '生产入库':
        if pids != {plan['pid']}:
            raise HTTPException(409, '入库成品与计划不一致，请按计划分单入库')
    else:
        if wid != plan['wid']:
            raise HTTPException(409, '领料、退料仓库须与计划的领料仓库一致')
        allowed = {r[0] for r in c.execute('SELECT pid FROM material_plan_items WHERE num=?', (plan['num'],))}
        if not pids <= allowed:
            raise HTTPException(409, '所选材料不属于该计划')
    return products


def linked(c, num):
    return bool(c.execute("SELECT 1 FROM productions WHERE plan_num=? UNION ALL "
                          "SELECT 1 FROM misc_stock WHERE plan_num=? LIMIT 1", (num, num)).fetchone())


def priced_lines(items, products, *, issue, original=()):
    # 领料估价由系统确定。入库可填正成本；零或缺省优先沿用同一商品的原单价。
    previous = {}
    for row in original:
        previous.setdefault(row['pid'], set()).add(row['price'] or 0)
    result, total = [], 0
    for item in items:
        pid, qty = item['pid'], check(item['qty'])
        price = check(item.get('price'))
        if price < 0:
            raise HTTPException(400, '生产单价不能为负数')
        if issue or not price:
            prices = previous.get(pid)
            if prices and len(prices) > 1:
                message = '同一材料存在多个领料估价，请核对原单' if issue else '同一成品存在多个原单价，请逐行填写入库成本'
                raise HTTPException(409, message)
            price = check(next(iter(prices)) if prices else products[pid]['price_in'] or 0)
            if price < 0:
                raise HTTPException(400, '请核对生产原单价或商品进价')
        total = money_sum(total, line(qty, price))
        result.append(dict(item, qty=qty, price=price))
    return result, total


def summary(c, plan):
    num = plan['num']
    items = {r['pid']: dict(r, issued=0, returned=0, amount=0) for r in c.execute(
        'SELECT i.*,p.unit,COALESCE(p.price_in,0) AS price FROM material_plan_items i '
        'LEFT JOIN products p ON p.id=i.pid WHERE i.num=? ORDER BY i.id', (num,))}
    docs = {}
    received = 0
    for row in c.execute("""
        SELECT num,ptype,audit,pid,qty,price,stock_applied FROM productions WHERE plan_num=?
        UNION ALL
        SELECT m.num,m.btype,m.audit,i.pid,i.qty,i.price,m.stock_applied FROM misc_stock m
        JOIN misc_stock_items i ON m.num=i.num WHERE m.plan_num=? AND m.btype='生产退料'
        ORDER BY num""", (num, num)):
        kind = row['ptype']
        docs[row['num']] = dict(num=row['num'], kind=kind, audit=row['audit'])
        if row['stock_applied'] != 1 or row['audit'] != '已审核':
            continue
        if kind == '生产入库':
            received = qadd(received, row['qty'])
        elif kind == '生产领料':
            item = items[row['pid']]
            item['issued'] = qadd(item['issued'], row['qty'])
            item['amount'] = money_sum(item['amount'], line(row['qty'], row['price']))
        elif kind == '生产退料':
            item = items[row['pid']]
            item['returned'] = qadd(item['returned'], row['qty'])
    for item in items.values():
        issued = item['issued']
        item['net'] = qadd(issued, -item['returned'])
        item['expected'] = _scale(item['qty'], received, plan['plan_qty'])
        item['variance'] = qadd(item['net'], -item['expected'])
        item['amount'] = _scale(item['amount'], item['net'], issued)
    return dict(received=received, items=list(items.values()), documents=list(docs.values()))


def refresh(c, plan):
    """Check the resulting balances while holding the plan lock, before committing stock."""
    if not plan:
        return
    data = summary(c, plan)
    received = data['received']
    target = plan['plan_qty']
    if not data['items'] or not target or target <= 0:
        raise HTTPException(409, '计划明细或数量异常，请核对原计划')
    complete = received == target
    if received > target:
        raise HTTPException(409, '累计入库数量超过计划数量，请核对分批入库记录')
    for item in data['items']:
        name = item['pname'] or str(item['pid'])
        if item['net'] < 0:
            raise HTTPException(409, f'{name} 的退料超过已审核领料，请核对退料单')
        if received and not item['net']:
            raise HTTPException(409, f'{name} 没有已审核的净领料。请先审核领料单，撤销领料前请先反审相关入库单')
    if received:
        status = '已入库' if complete else '部分入库'
    elif all(i['net'] > 0 for i in data['items']):
        status = '已领料'
    elif any(i['net'] > 0 for i in data['items']):
        status = '部分领料'
    elif any(d['kind'] == '生产领料' and d['audit'] != '已审核' for d in data['documents']):
        status = '领料待审'
    else:
        status = '待领料'
    c.execute('UPDATE material_plans SET status=? WHERE num=?', (status, plan['num']))
