# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""采购、销售、退货和独立收付款共用的往来计算。"""
from collections import defaultdict
from fastapi import HTTPException

import funds
from amounts import cut, money_sum, net


def voucher_lines(c, period, *, sale):
    """保留商品原额与原成本口径；随单收付只有匹配到实际流水才记银行。"""
    if sale:
        view, prefix, name, main, counter = 'trade_sales', 'XT%', '销售', '销售收入', '主营业务收入'
        control, payment = '应收账款', '随单收款'
    else:
        view, prefix, name, main, counter = 'trade_purchases', 'CT%', '采购', '采购入库', '库存商品'
        control, payment = '应付账款', '随单付款'
    party = 'customer' if sale else 'supplier'
    sql = f"""SELECT t.num,t.mdate,t.total,t.freight,t.misc_fee,t.discount,t.paid,t.pay_account,
                     t.paytype,t.{party},{funds.TRADE_ENTRY}
              FROM {view} t LEFT JOIN bank_bills b ON b.num=t.num
              WHERE t.num NOT LIKE ? AND substr(t.mdate,1,7)=? ORDER BY t.num"""
    for r in c.execute(sql, (prefix, period)):
        # 同一行已包含单头和银行字段。仅按单号连接，避免跨月错账被误判为无流水。
        if r['bank_num'] is not None:
            funds.check_trade_entry(r, r, sale=sale)
        settlement = '银行存款' if r['bank_num'] is not None else '随单收付待核'
        for label, account, amount in (
            (main, counter, r['total']),
            (name + '运费', name + '运费', r['freight']),
            (name + '杂费', name + '杂费', r['misc_fee']),
            (name + '优惠', name + '优惠', -(r['discount'] or 0)),
            (payment, settlement, -(r['paid'] or 0)),
        ):
            if not amount:
                continue
            debit, credit = (control, account) if (amount > 0) == sale else (account, control)
            yield (label + ' ' + r['num'], debit, credit, abs(amount),
                   name if label == main else label, r['num'], r['mdate'])


def _verify_return_postings(c, period, table, prefix):
    """按原始入出库记录核对跟踪单，不读取可能已被后续业务改变的批次余额。"""
    if table == 'sale':
        kind, direction = '采购退货', -1
        # 出库单价是按实发成本倒算的，不能反乘单价，避免把分摊尾差判成错误。
        cost_ok = 'i.cost=jxc_div(i.cost_amount,NULLIF(i.qty,0))'
    else:
        kind, direction = '销售退货', 1
        cost_ok = """EXISTS (SELECT 1 FROM inv_batches b WHERE b.billnum=d.num AND b.batchno=i.batchno
                    AND b.pid=i.pid AND b.wid=d.wid AND b.qty_in=i.qty AND b.price>=0
                    AND i.cost_amount=jxc_mul(b.qty_in,b.price))"""
    # 同一商品可以有多行完全相同的明细，逐组抵消行数才能发现缺失的零价行。
    bad = c.execute(f"""WITH docs AS (
            SELECT o.num,o.wid,o.mdate FROM {table}_orders o
            JOIN inventory_reversals r ON r.billnum=o.num
            WHERE o.num LIKE ? AND substr(o.mdate,1,7)=?
        ), postings AS (
            SELECT d.num,d.wid,d.mdate,i.pid,i.qty,i.price,? AS btype,? AS direction,1 AS delta,
                   CASE WHEN i.qty>0 AND i.price>=0 AND i.total=jxc_mul(i.qty,i.price)
                             AND i.cost_amount>=0 AND {cost_ok} THEN 1 ELSE 0 END AS valid
              FROM docs d JOIN {table}_items i ON i.num=d.num
            UNION ALL
            SELECT m.billnum,m.wid,m.mdate,m.pid,m.qty,m.price,m.btype,m.direction,-1,1
              FROM docs d JOIN stock_moves m ON m.billnum=d.num
        ) SELECT num FROM postings GROUP BY num,wid,mdate,pid,qty,price,btype,direction
          HAVING SUM(delta)<>0 OR MIN(valid)=0 ORDER BY num LIMIT 1""",
                    (prefix, period, kind, direction)).fetchone()
    if bad:
        raise HTTPException(409, f'退货单 {bad[0]} 与库存流水、成本或结算明细不符，请核对原单')


def return_voucher_lines(c, period):
    """退货结算额与库存成本分别入账；沿用原单成本，不按月末成本重算。"""
    for table, prefix in (('sale', 'CT%'), ('purchase', 'XT%')):
        _verify_return_postings(c, period, table, prefix)
        sql = f"""SELECT o.num,o.mdate,o.total,r.billnum AS tracked,COUNT(i.id) AS lines,
                         COUNT(i.cost_amount) AS priced,COUNT(i.total) AS settled,MIN(i.cost_amount) AS lowest,
                         jxc_sum(i.cost_amount) AS cost,jxc_sum(i.total) AS settlement
                    FROM {table}_orders o LEFT JOIN {table}_items i ON i.num=o.num
                    LEFT JOIN inventory_reversals r ON r.billnum=o.num
                   WHERE o.num LIKE ? AND substr(o.mdate,1,7)=?
                   GROUP BY o.num,o.mdate,o.total,r.billnum ORDER BY o.num"""
        for row in c.execute(sql, (prefix, period)):
            num, day, total = row['num'], row['mdate'], row['total']
            if total is None or total < 0:
                raise HTTPException(409, f'退货单 {num} 结算金额异常，请核对原单')
            if not row['tracked'] and not row['priced']:
                # 旧单无回冲快照且整单无历史成本，不能用今天的库存估值补算。
                cost = total if table == 'sale' else 0
            elif (not row['lines'] or row['lines'] != row['priced'] or row['lowest'] < 0
                  or row['settled'] != row['lines'] or row['settlement'] != total):
                raise HTTPException(409, f'退货单 {num} 成本或结算明细异常，请核对原单')
            else:
                cost = row['cost']
            if table == 'purchase':
                yield ('销售退货 ' + num, '主营业务收入', '应收账款', total, '销售退货', num, day)
                yield ('退回销售成本 ' + num, '库存商品', '主营业务成本', cost, '退货成本', num, day)
                continue
            yield ('采购退货 ' + num, '应付账款', '库存商品', min(total, cost), '采购退货', num, day)
            difference = money_sum(total, -cost)
            if difference:
                debit, credit = ('应付账款', '采购退货价差') if difference > 0 else ('采购退货价差', '库存商品')
                yield ('采购退货价差 ' + num, debit, credit, abs(difference), '采购退货价差', num, day)


def entries(c, kind, partner=''):
    if kind == 'supplier':
        view, account, payment, normal, returned = 'trade_purchases', 'suppliers', '付款单', '采购入库', '采购退货'
    elif kind == 'customer':
        view, account, payment, normal, returned = 'trade_sales', 'customers', '收款单', '销售出库', '销售退货'
    else:
        raise HTTPException(400, '未知的往来类型')
    # 在同一个查询快照中读取余额和全部变动，避免并发收款被重复计入期初。
    sql = f"""WITH events AS (
        SELECT t.num,t.mdate,t.{kind} AS partner,t.total,t.freight,t.misc_fee,t.discount,t.paid,
               t.custom_num,t.pay_account AS bank,t.keyman,t.auditor,t.operator,t.memo,w.name AS warehouse,
               CASE WHEN substr(t.num,1,2) IN ('CT','XT') THEN ? ELSE ? END AS btype,t.paytype
          FROM {view} t LEFT JOIN warehouses w ON w.id=t.wid
          {f'WHERE t.{kind}=?' if partner else ''}
        UNION ALL
        SELECT num,mdate,partner,0,0,0,0,amount,'',account,keyman,auditor,operator,memo,'',btype,way
          FROM bank_bills WHERE btype=? AND COALESCE(partner,'')<>''
          {'AND partner=?' if partner else ''}
    ), combined AS (
        SELECT e.*,a.money FROM events e LEFT JOIN {account} a ON a.name=e.partner
        UNION ALL
        SELECT '', '', a.name,0,0,0,0,0,'','','','','','','','','',a.money FROM {account} a
         WHERE NOT EXISTS(SELECT 1 FROM events e WHERE e.partner=a.name)
           {'AND a.name=?' if partner else ''}
    ) SELECT * FROM combined"""
    args = [returned, normal, partner, payment, partner, partner] if partner else [returned, normal, payment]
    opening = {}
    movements = defaultdict(list)
    rows = []
    for row in c.execute(sql + ' ORDER BY mdate,num', args):
        r = dict(row)
        name = r['partner']
        balance = r.pop('money')
        if balance is not None and name not in opening:
            opening[name] = cut(balance)
        if not r['num']:
            continue
        r['mdate'] = (r['mdate'] or '')[:10]
        for col in ('total', 'freight', 'misc_fee', 'discount', 'paid'):
            r[col] = cut(r[col] or 0)
        r['total'] = net(r['total'], r['freight'], r['misc_fee'], r['discount'])
        r['owe'] = money_sum(r['total'], -r['paid'])
        movements[name].append(-r['owe'])
        rows.append(r)
    # 老账套没有独立期初表。保留导入余额与可追溯流水之间的差额。
    return rows, {name: money_sum(value, *movements[name]) for name, value in opening.items()}


def window(c, kind, partner='', d1='', d2=''):
    rows, opening = entries(c, kind, partner)
    selected = []
    for row in rows:
        name = row['partner']
        if d1 and row['mdate'] < d1:
            opening[name] = money_sum(opening.get(name, 0), row['owe'])
        elif not d2 or row['mdate'] <= d2:
            selected.append(row)
    return selected, opening


def flow(c, kind, partner, d1, d2):
    rows, opening = window(c, kind, partner, d1, d2)
    balance = money_sum(*opening.values())
    for r in rows:
        balance = money_sum(balance, r['owe'])
        r.update(billtype=r['btype'], debit=max(r['total'], 0),
                 credit=money_sum(r['paid'], max(-r['total'], 0)), balance=balance)
    return {'rows': rows, 'final_balance': balance}


def totals(rows, opening):
    payable = money_sum(*(r['total'] for r in rows))
    paid = money_sum(*(r['paid'] for r in rows))
    discount = money_sum(*(r['discount'] for r in rows))
    return dict(payable=payable, paid=paid, discount=discount, prev_owed=opening,
                cur_owed=money_sum(payable, -paid), total_owed=money_sum(opening, payable, -paid))


def summary(c, kind, d1, d2, *, include_empty=False):
    rows, opening = window(c, kind, d1=d1, d2=d2)
    groups = defaultdict(list)
    for r in rows:
        groups[r['partner']].append(r)
    for name, value in opening.items():
        if value or include_empty:
            groups.setdefault(name, [])
    sql = 'SELECT partner,jxc_sum(amount) AS amount FROM invoices WHERE itype=?'
    args = ['供应商发票' if kind == 'supplier' else '客户发票']
    if d1:
        sql += ' AND mdate>=?'
        args.append(d1)
    if d2:
        sql += ' AND substr(mdate,1,10)<=?'
        args.append(d2)
    invoices = {r['partner']: r['amount'] or 0 for r in c.execute(sql + ' GROUP BY partner', args)}
    result = []
    # 当期可能只补开以前已结清的单据，没有往来流水和期初欠款。
    for name in sorted(groups.keys() | invoices.keys(), key=lambda n: n or ''):
        s = totals(groups[name], opening.get(name, 0))
        invoiced = invoices.get(name, 0)
        s.update(partner=name, owed=s['total_owed'], invoiced=invoiced, uninvoiced=money_sum(s['payable'], -invoiced))
        result.append(s)
    return result


def _items(c, table, numbers):
    for start in range(0, len(numbers), 400):
        group = numbers[start:start + 400]
        marks = ','.join('?' for _ in group)
        sql = (f'SELECT i.*,p.unit,p.spec FROM {table} i LEFT JOIN products p ON p.id=i.pid '
               f'WHERE i.num IN ({marks}) ORDER BY i.num,i.id')
        for row in c.execute(sql, group):
            item = dict(row)
            if item['num'].startswith(('XT', 'CT')):
                item['total'] *= -1
                item['qty'] *= -1
            yield item


def details(c, num):
    purchase = c.execute('SELECT 1 FROM purchase_orders WHERE num=?', (num,)).fetchone()
    return list(_items(c, 'purchase_items' if purchase else 'sale_items', [num]))


def statement(c, kind, partner, d1, d2):
    if not partner:
        raise HTTPException(400, '请选择往来单位')
    bills, opening = window(c, kind, partner, d1, d2)
    # 退货沿用相反方向的明细表；独立收付款没有商品行。
    grouped = defaultdict(list)
    for table, types in (('sale_items', ('销售出库', '采购退货')), ('purchase_items', ('采购入库', '销售退货'))):
        numbers = [bill['num'] for bill in bills if bill['btype'] in types]
        for item in _items(c, table, numbers):
            grouped[item['num']].append(item)
    rows = []
    for bill in bills:
        num = bill['num']
        items = grouped.pop(num, [])
        adjustments = [('运费', bill['freight']), ('杂费', bill['misc_fee']), ('优惠', -bill['discount']),
                       (bill['btype'] if bill['btype'] in ('收款单', '付款单') else '随单收付', -bill['paid'])]
        if not items and bill['total']:
            adjustments.insert(0, (bill['btype'], money_sum(bill['total'], -bill['freight'], -bill['misc_fee'], bill['discount'])))
        for name, amount in adjustments:
            if amount:
                items.append(dict(pcode='', pname=name, unit='', spec='', qty=0, price=0, total=amount))
        for item in items:
            item.update(num=num, mdate=bill['mdate'], btype=bill['btype'])
            rows.append(item)
    comp = c.execute("SELECT value FROM settings WHERE key='company_name'").fetchone()
    return dict(company=comp[0] if comp else '', partner=partner, d1=d1, d2=d2, rows=rows,
                summary=totals(bills, opening.get(partner, 0)))
