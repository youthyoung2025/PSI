# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""Material plan snapshots and stock document links. All writes use the caller's transaction."""
from collections import Counter, defaultdict
import json
import math
import re
import catalog_guard as catalog
from fastapi import HTTPException
from decimal import Decimal, localcontext
from amounts import check, line, money_sum, ratio
from inventory_sync import material_lines
from quantities import qadd, qsum
from transfer_cost import share, unlayered_cost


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


def _index_plan_items(rows):
    # 计划按 BOM 每种材料一行，实际领退料单仍允许同一材料分行。
    items = {}
    for row in rows:
        pid = row['pid']
        if pid in items:
            raise HTTPException(409, '材料领用计划存在重复材料，请核对原计划')
        items[pid] = row
    return items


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
        allowed = _index_plan_items(c.execute('SELECT pid FROM material_plan_items WHERE num=?', (plan['num'],)))
        if not pids <= allowed.keys():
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


def _legacy_amount(c, num, wid, pid, before, after, delta, moves):
    # 旧签名包含后续会变的批次余量。改用原始快照、结转记录和过账单价交叉核对。
    if delta > 0:
        batches = [(r[0], r[1]) for r in c.execute(
            'SELECT qty_in,price FROM inv_batches WHERE billnum=? AND wid=? AND pid=? ORDER BY id', (num, wid, pid))]
        if batches != moves:
            raise ValueError
        amount = money_sum(*(line(qty, unit) for qty, unit in moves))
        if after['cost_amount'] is not None:
            old = before['cost_amount']
            if old is None:
                old = line(before['qty'], before['cost'] or 0)
            if money_sum(old, amount) != after['cost_amount']:
                raise ValueError
        return amount
    if after['cost_amount'] is not None:
        old = before['cost_amount']
        if old is None:
            old = line(before['qty'], before['cost'] or 0)
        qty, balance = before['qty'], old
        for change, unit in moves:
            amount = share(balance, -change, qty)
            if ratio(amount, -change) != unit:
                raise ValueError
            qty, balance = qadd(qty, change), money_sum(balance, -amount)
        if balance != after['cost_amount']:
            raise ValueError
        return money_sum(old, -balance)
    layers = c.execute('SELECT m.qty,m.cost_amount,l.id FROM cost_moves m LEFT JOIN cost_layers l '
                       'ON l.id=m.layer_id AND l.pid=m.pid AND l.wid=m.wid '
                       'WHERE m.billnum=? AND m.pid=? AND m.wid=?', (num, pid, wid)).fetchall()
    if any(not r['id'] or not r['qty'] or r['qty'] < 0 or r['cost_amount'] is None or r['cost_amount'] < 0
           for r in layers):
        raise ValueError
    remaining = qadd(-delta, -qsum(r['qty'] for r in layers))
    if remaining < 0:
        raise ValueError
    if remaining:
        # 无分层的旧期初可以没有成本层，但已核销的实物批次必须有对应层。
        used = c.execute('SELECT COALESCE(jxc_sum(qty),0) FROM batch_moves WHERE billnum=? AND pid=?',
                         (num, pid)).fetchone()[0]
        if used > qadd(-delta, -remaining):
            raise ValueError
    amount = money_sum(unlayered_cost(after['qty'], remaining, before['cost'] or 0),
                       *(r['cost_amount'] for r in layers))
    # 同一材料可跨多行、多层。流水每行单价向零截断至十位，实际总额必须落在该区间。
    with localcontext() as ctx:
        ctx.prec = 40
        low = sum(Decimal(str(-q)) * Decimal(str(unit)) for q, unit in moves)
        if not low <= Decimal(str(amount)) < low + Decimal(str(-delta)) * Decimal('1e-10'):
            raise ValueError
    return amount


def _material_amounts(c, num, wid, raw, moves):
    state = json.loads(raw)
    rows = state['rows']
    by_pid = defaultdict(list)
    for pid, delta, unit in moves:
        if not delta or not math.isfinite(delta) or unit is None or check(unit) < 0:
            raise ValueError
        by_pid[pid].append((delta, unit))
    if (not re.fullmatch('[a-f0-9]{64}', state['signature']) or len(rows) != len(by_pid)
            or {r[0] for r in rows} != by_pid.keys()):
        raise ValueError
    values = defaultdict(list)
    lines = material_lines(num, wid, state)
    if lines is not None:
        if [tuple(row[:3]) for row in lines] != moves:
            raise ValueError
        for pid, delta, unit, amount in lines:
            if amount is None or check(amount) < 0 or ratio(amount, abs(delta)) != unit:
                raise ValueError
            values[pid].append(amount)
    results = {}
    for pid, before, after, _ in rows:
        delta = qsum(q for q, _ in by_pid[pid])
        if not delta or min(before['qty'], after['qty']) < 0 or qadd(after['qty'], -before['qty']) != delta:
            raise ValueError
        amount = (money_sum(*values[pid]) if lines is not None else
                  _legacy_amount(c, num, wid, pid, before, after, delta, by_pid[pid]))
        if amount < 0:
            raise ValueError
        results[pid] = (delta, amount)
    return results


def _material_line(row, wid):
    qty = row['qty']
    if row['wid'] != wid or not row['pid'] or not qty or qty < 0 or not math.isfinite(qty):
        raise HTTPException(409, '计划领退料记录不完整，请核对原单')
    direction = -1 if row['ptype'] == '生产领料' else 1
    return row['ptype'], row['pid'], wid, direction, qty


def _check_material_postings(c, docs, wid, *, with_cost):
    """计划汇总和退料共用逐行流水核对，只有核算退料成本时才读取成本快照。"""
    postings = {}
    numbers = sorted(docs)
    for start in range(0, len(numbers), 300):
        group = numbers[start:start + 300]
        marks = ','.join('?' for _ in group)
        if with_cost:
            states = dict((r[0], r[1]) for r in c.execute(
                f'SELECT billnum,state FROM inventory_reversals WHERE billnum IN ({marks})', group))
        history = defaultdict(list)
        first = {}
        for r in c.execute(f'SELECT id,billnum,btype,pid,wid,direction,qty,price FROM stock_moves '
                           f'WHERE billnum IN ({marks}) ORDER BY id', group):
            first.setdefault(r['billnum'], r['id'])
            history[r['billnum']].append((r['btype'], r['pid'], r['wid'], r['direction'], r['qty'], r['price']))
        for num in group:
            if Counter(docs[num]) != Counter(m[:-1] for m in history[num]):
                raise HTTPException(409, '计划领退料明细与库存流水不符，请核对原单')
            if not with_cost:
                continue
            try:
                moves = [(pid, d * qty, price) for _, pid, _, d, qty, price in history[num]]
                postings[first[num]] = _material_amounts(c, num, wid, states[num], moves)
            except (ValueError, TypeError, KeyError, IndexError, OverflowError):
                raise HTTPException(409, '计划领退料成本或流水不完整，请核对原单') from None
    return postings


def material_balances(c, plan, current=''):
    """在计划锁内按实际过账顺序复核，不能用后一次领料填上已退完批次的差额。"""
    docs = defaultdict(list)
    wid = plan['wid']
    for r in c.execute("""
        SELECT num,ptype,pid,wid,qty,inventory_tracked FROM productions
        WHERE plan_num=? AND ptype='生产领料' AND audit='已审核' AND stock_applied=1
        UNION ALL
        SELECT m.num,m.btype,i.pid,m.wid,i.qty,m.inventory_tracked FROM misc_stock m
        LEFT JOIN misc_stock_items i ON i.num=m.num WHERE m.plan_num=? AND m.btype='生产退料'
        AND m.audit='已审核' AND m.stock_applied=1 AND m.num<>?""", (plan['num'], plan['num'], current)):
        if r['inventory_tracked'] != 1:
            raise HTTPException(409, '计划领退料记录不完整，请核对原单')
        docs[r['num']].append(_material_line(r, wid))
    postings = _check_material_postings(c, docs, wid, with_cost=True)
    balances = defaultdict(lambda: (0, 0))
    for key in sorted(postings):
        for pid, (delta, amount) in postings[key].items():
            qty, value = balances[pid]
            qty, value = qadd(qty, -delta), money_sum(value, -amount if delta > 0 else amount)
            if qty < 0 or value < 0 or (not qty and value):
                raise HTTPException(409, '计划领退料数量或金额不平，请先核对领料及后续退料')
            balances[pid] = qty, value
    return balances


def return_amounts(c, plan, current, items):
    """改退料单时原记录已回冲，本次明细尚未过账。"""
    balances = material_balances(c, plan, current)
    amounts = []
    for item in items:
        pid, qty = item['pid'], item['qty']
        left, value = balances[pid]
        if qty > left:
            raise HTTPException(409, '退料超过已审核领料，请核对退料单')
        # 按尚未退回的实际成本分摊，末次退完时全额带回尾差。
        amount = share(value, qty, left)
        balances[pid] = qadd(left, -qty), money_sum(value, -amount)
        amounts.append(amount)
    return amounts


def summary(c, plan):
    num = plan['num']
    items = _index_plan_items(dict(r, issued=0, returned=0, amount=0) for r in c.execute(
        'SELECT i.*,p.unit,COALESCE(p.price_in,0) AS price FROM material_plan_items i '
        'LEFT JOIN products p ON p.id=i.pid WHERE i.num=? ORDER BY i.id', (num,)))
    docs = {}
    materials = defaultdict(list)
    received = 0
    for row in c.execute("""
        SELECT num,ptype,audit,pid,qty,price,stock_applied,wid FROM productions WHERE plan_num=?
        UNION ALL
        SELECT m.num,m.btype,m.audit,i.pid,i.qty,i.price,m.stock_applied,m.wid FROM misc_stock m
        LEFT JOIN misc_stock_items i ON m.num=i.num WHERE m.plan_num=? AND m.btype='生产退料'
        ORDER BY num""", (num, num)):
        kind = row['ptype']
        docs[row['num']] = dict(num=row['num'], kind=kind, audit=row['audit'])
        if row['stock_applied'] != 1 or row['audit'] != '已审核':
            continue
        if kind == '生产入库':
            received = qadd(received, row['qty'])
        elif kind in ('生产领料', '生产退料'):
            materials[row['num']].append(_material_line(row, plan['wid']))
            item = items.get(row['pid'])
            if item is None:
                raise HTTPException(409, '已审核的领退料与计划明细不符，请核对原计划')
            if kind == '生产领料':
                item['issued'] = qadd(item['issued'], row['qty'])
                item['amount'] = money_sum(item['amount'], line(row['qty'], row['price']))
            else:
                item['returned'] = qadd(item['returned'], row['qty'])
    _check_material_postings(c, materials, plan['wid'], with_cost=False)
    for item in items.values():
        issued = item['issued']
        item['net'] = qadd(issued, -item['returned'])
        item['expected'] = _scale(item['qty'], received, plan['plan_qty'])
        item['variance'] = qadd(item['net'], -item['expected'])
        item['amount'] = _scale(item['amount'], item['net'], issued)
    return dict(received=received, items=list(items.values()), documents=list(docs.values()))


def refresh(c, plan, *, reversing_issue=False):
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
    if reversing_issue and any(i['returned'] for i in data['items']):
        material_balances(c, plan)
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
