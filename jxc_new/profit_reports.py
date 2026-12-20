# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""销售报表与看板共用销售明细的成本快照。"""
from datetime import date, timedelta


# 与月结一致。采购退货不参与销售核算，销售退货冲减当单保存的退货成本。
# 旧销售按成交单位成本计算，旧退货缺失成本时按 0 处理，不能拿今天的进价补历史。
# 直接连接单头和本表明细，避免按单号、商品回连多条同品明细造成重复。
_LINES = """
    SELECT o.mdate,o.num,i.id AS line_id,i.pname,i.qty,i.price,i.total,
           COALESCE(i.cost,0) AS price_in,
           COALESCE(i.cost_amount,jxc_mul(i.qty,COALESCE(i.cost,0))) AS cost
      FROM sale_orders o JOIN sale_items i ON i.num=o.num
     WHERE o.num NOT LIKE 'CT%'
    UNION ALL
    SELECT o.mdate,o.num,i.id,i.pname,-i.qty,i.price,-i.total,
           CASE WHEN i.cost_amount IS NOT NULL AND i.qty<>0 THEN jxc_div(i.cost_amount,i.qty) ELSE 0 END,
           -COALESCE(i.cost_amount,0)
      FROM purchase_orders o JOIN purchase_items i ON i.num=o.num
     WHERE o.num LIKE 'XT%'
"""


def month_after(month):
    year, number = map(int, month.split('-'))
    return date(year + number // 12, number % 12 + 1, 1).isoformat()


def _window(d1, d2, *, exclusive_end=False):
    filters, args = [], []
    if d1:
        filters.append('mdate>=?')
        args.append(d1)
    if d2:
        filters.append('mdate<?' if exclusive_end else 'mdate<=?')
        args.append(d2)
    return (' WHERE ' + ' AND '.join(filters) if filters else ''), args


def detail(c, d1, d2):
    where, args = _window(d1, d2)
    sql = f"""SELECT mdate,pname,qty,price,total,price_in,cost,jxc_sub(total,cost) AS profit
                FROM ({_LINES}) lines {where}
               ORDER BY mdate DESC,num DESC,line_id"""
    return [dict(r) for r in c.execute(sql, args)]


def gross(c, d1, d2, *, exclusive_end=False):
    where, args = _window(d1, d2, exclusive_end=exclusive_end)
    return c.execute(f'SELECT COALESCE(jxc_sum(jxc_sub(total,cost)),0) FROM ({_LINES}) lines' + where, args).fetchone()[0]


def dashboard_totals(c, month):
    """一次汇总全部毛利、本月毛利和本月结转成本。"""
    sql = f"""SELECT COALESCE(jxc_sum(jxc_sub(total,cost)),0) AS gross,
                     COALESCE(jxc_sum(CASE WHEN mdate>=? AND mdate<? THEN jxc_sub(total,cost) END),0) AS month_profit,
                     COALESCE(jxc_sum(CASE WHEN mdate>=? AND mdate<? THEN cost END),0) AS month_cost
                FROM ({_LINES}) lines"""
    start, end = month + '-01', month_after(month)
    return c.execute(sql, (start, end, start, end)).fetchone()


def trend(c, month):
    """近 12 个月仅查询一次。先按月聚合各账簿，再填补没有交易的月份。"""
    first = date.fromisoformat(month + '-01')
    months = []
    for _ in range(12):
        months.append(first.isoformat()[:7])
        first = (first - timedelta(days=1)).replace(day=1)
    bounds = months[-1] + '-01', month_after(month)
    sql = """SELECT substr(mdate,1,7) AS period, 'sale' AS kind, jxc_sum(total) AS amount
               FROM trade_sales WHERE mdate>=? AND mdate<? GROUP BY substr(mdate,1,7)
             UNION ALL
             SELECT substr(mdate,1,7), 'purchase', jxc_sum(total)
               FROM trade_purchases WHERE mdate>=? AND mdate<? GROUP BY substr(mdate,1,7)
             UNION ALL
             SELECT substr(mdate,1,7), 'expense', jxc_sum(amount)
               FROM income_expense WHERE ietype='支出' AND mdate>=? AND mdate<? GROUP BY substr(mdate,1,7)"""
    data = {m: dict(month=m[5:] + '月', sale=0, purchase=0, expense=0) for m in reversed(months)}
    for row in c.execute(sql, bounds * 3):
        if row['period'] in data:
            data[row['period']][row['kind']] = row['amount'] or 0
    return list(data.values())
