# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""采购、销售、退货和独立收付款共用的往来计算。"""
from collections import defaultdict
from fastapi import HTTPException

from amounts import cut, money_sum, net


def voucher_lines(c, period, *, sale):
    """保留商品原额与原成本口径；随单收付只有匹配到实际流水才记银行。"""
    if sale:
        view, prefix, name, main, counter = 'trade_sales', 'XT%', '销售', '销售收入', '主营业务收入'
        control, payment = '应收账款', '随单收款'
    else:
        view, prefix, name, main, counter = 'trade_purchases', 'CT%', '采购', '采购入库', '库存商品'
        control, payment = '应付账款', '随单付款'
    sql = f"""SELECT t.num,t.mdate,t.total,t.freight,t.misc_fee,t.discount,t.paid,b.num AS matched
              FROM {view} t LEFT JOIN bank_bills b ON b.num=t.num AND b.btype=?
                AND b.account=t.pay_account AND b.account<>'' AND b.amount=t.paid AND b.mdate=t.mdate
              WHERE t.num NOT LIKE ? AND substr(t.mdate,1,7)=? ORDER BY t.num"""
    for r in c.execute(sql, (payment, prefix, period)):
        settlement = '银行存款' if r['matched'] else '随单收付待核'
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
    for name in sorted(groups, key=lambda n: n or ''):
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
