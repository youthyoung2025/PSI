# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""库存统计在同一条 SQL 的一致性快照中完成。"""
from fastapi import HTTPException

from amounts import check, money_sum
from transfer_cost import valuation_sql


def _quantity_sum(c, condition='', value='qty'):
    # PostgreSQL 沿用 jxc_acc 的十进制转换和最终截断，避免每行调用自定义累加函数。
    if c._is_pg:
        where = f' FILTER (WHERE {condition})' if condition else ''
        return f'jxc_finish(SUM(({value})::text::numeric){where})'
    return f'jxc_sum(CASE WHEN {condition} THEN {value} END)' if condition else f'jxc_sum({value})'


def period(c, start='', end=''):
    """从现存量扣除截止日后的净变动。无流水的导入库存视作期初余额。"""
    if start and end and start > end:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    args = []
    # 金额和库存避免直接联接流水明细，以免按仓库数重复累计。
    where = ''
    if start:
        where = 'WHERE substr(mdate,1,10)>=?'
        args.append(start)
    if end:
        args.insert(0, end)
        future = 'CASE WHEN substr(mdate,1,10)>? THEN 1 ELSE 0 END'
    else:
        future = '0'
    # 刚导入时商品行数可能被严重低估，避免 PG 逐商品重算两组汇总。PG 12 之前默认物化。
    materialized = 'MATERIALIZED ' if c._is_pg and c._raw.server_version >= 120000 else ''
    sql = f"""WITH changes AS (
              SELECT pid, direction, qty, {future} AS later FROM stock_moves {where}
           ), flows AS {materialized}(
              SELECT pid, {_quantity_sum(c, 'later=0 AND direction>0')} AS inbound,
                     {_quantity_sum(c, 'later=0 AND direction<0')} AS outbound,
                     {_quantity_sum(c, 'later=1', 'jxc_mul(qty,direction)')} AS future_qty
              FROM changes GROUP BY pid
           ), balances AS {materialized}(SELECT pid, {_quantity_sum(c)} AS qty FROM stock GROUP BY pid)
           SELECT p.code,p.name,p.unit,COALESCE(f.inbound,0) AS inq,COALESCE(f.outbound,0) AS outq,
                  jxc_sub(COALESCE(b.qty,0),COALESCE(f.future_qty,0)) AS ending
           FROM products p LEFT JOIN flows f ON p.id=f.pid LEFT JOIN balances b ON b.pid=p.id
           WHERE p.stop=0 ORDER BY p.code"""
    rows = []
    for r in c.execute(sql, args):
        begin = money_sum(r['ending'], -r['inq'], r['outq'])
        rows.append(dict(code=r['code'], name=r['name'], unit=r['unit'], begin=begin,
                         inq=r['inq'], outq=r['outq'], end=r['ending']))
    return rows


def inout(c, start='', end=''):
    """查询不再删除并重建共享的日汇总表，避免多用户读报表互相等待。"""
    if start and end and start > end:
        raise HTTPException(400, '开始日期不能晚于结束日期')
    conditions, args = [], []
    if start:
        conditions.append('substr(mdate,1,10)>=?')
        args.append(start)
    if end:
        conditions.append('substr(mdate,1,10)<=?')
        args.append(end)
    where = 'WHERE ' + ' AND '.join(conditions) if conditions else ''
    return [dict(r) for r in c.execute(f"""WITH movements AS (
        SELECT pid, {_quantity_sum(c, 'direction>0')} AS in_qty,
                    {_quantity_sum(c, 'direction<0')} AS out_qty
        FROM stock_moves {where} GROUP BY pid)
        SELECT p.code,p.name,p.unit,COALESCE(m.in_qty,0) AS in_qty,COALESCE(m.out_qty,0) AS out_qty
        FROM movements m JOIN products p ON p.id=m.pid ORDER BY p.code""", args)]


def summary(c, method):
    amount, join = valuation_sql(method)
    # 仅对采购、销售、库存三个分组结果做联接。负向单据的方向沿用贸易视图。
    sql = f"""WITH balances AS (
               SELECT s.pid, jxc_sum(s.qty) AS qty, jxc_sum({amount}) AS amount FROM stock s {join}
               WHERE s.qty<>0 GROUP BY s.pid
           ), sales AS (
               SELECT i.pid, jxc_sum(i.qty) AS sold FROM trade_sale_items i
               JOIN trade_sales o ON i.num=o.num GROUP BY i.pid
           ), purchases AS (
               SELECT pid, jxc_sum(qty) AS bought FROM (
                   SELECT i.pid,i.qty FROM purchase_items i JOIN trade_purchases o ON i.num=o.num
                   UNION ALL
                   SELECT i.pid,-i.qty FROM sale_items i JOIN trade_purchases o ON i.num=o.num
                   WHERE o.num LIKE 'CT%'
               ) t GROUP BY pid
           )
           SELECT p.code,p.name,p.sort,p.unit, COALESCE(b.qty,0) AS qty, COALESCE(b.amount,0) AS amount,
                  COALESCE(s.sold,0) AS sold, COALESCE(i.bought,0) AS bought
           FROM products p LEFT JOIN balances b ON p.id=b.pid LEFT JOIN sales s ON p.id=s.pid
           LEFT JOIN purchases i ON p.id=i.pid WHERE p.stop=0 ORDER BY p.code"""
    return [dict(r) for r in c.execute(sql)]


def requirements(c, pid, qty):
    """保留原有按一层 BOM 展开和缺料排序逻辑，按订单合并需求，一次查得用量与库存。"""
    if pid and qty:
        demand, args = "SELECT CAST(? AS BIGINT) AS pid, CAST(? AS DOUBLE PRECISION) AS qty, '手动计划' AS src", (pid, check(qty))
    else:
        demand = """SELECT i.pid, jxc_sum(i.qty) AS qty, '销售订单 ' || i.num AS src
                    FROM sale_porder_items i JOIN sale_porders o ON i.num=o.num
                    WHERE o.status='待出库' GROUP BY i.pid,i.num"""
        args = ()
    sql = f"""WITH demand AS ({demand}), details AS (
           SELECT COALESCE(b.mid,d.pid) AS mid, jxc_mul(d.qty,COALESCE(b.qty,1)) AS need,
                  CASE WHEN b.mid IS NULL THEN d.src || '(无BOM,按成品计)' ELSE d.src END AS src
           FROM demand d LEFT JOIN boms b ON b.pid=d.pid),
           balances AS (SELECT pid,jxc_sum(qty) AS qty FROM stock WHERE pid IN (SELECT mid FROM details) GROUP BY pid)
           SELECT d.mid,d.need,d.src,p.code,p.name,p.unit,COALESCE(s.qty,0) AS stock
           FROM details d LEFT JOIN products p ON p.id=d.mid LEFT JOIN balances s ON s.pid=d.mid
           ORDER BY d.mid,d.src"""
    out = {}
    for r in c.execute(sql, args):
        key = r['mid']
        if key not in out:
            out[key] = dict(pid=key, code=r['code'] or '', name=r['name'] or '', unit=r['unit'] or '',
                            need=0, stock=r['stock'], short=0, src='')
        line = out[key]
        line['need'] = money_sum(line['need'], r['need'])
        if len(line['src']) < 120:
            line['src'] = (line['src'] + ('; ' if line['src'] else '') + r['src'])[:120]
    for line in out.values():
        line['short'] = max(0, money_sum(line['need'], -line['stock']))
    return sorted(out.values(), key=lambda x: -x['short'])
