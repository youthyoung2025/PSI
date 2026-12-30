# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""库存报表及同一查询快照中的物料需求分析。"""
from fastapi import HTTPException

from amounts import check, line, money_sum
from quantities import qadd
from transfer_cost import valuation_sql


def _quantity_sum(c, condition='', value='qty'):
    # PostgreSQL 沿用 jxc_acc 的十进制转换和最终截断，避免每行调用自定义累加函数。
    if c._is_pg:
        where = f' FILTER (WHERE {condition})' if condition else ''
        return f'jxc_finish(SUM(({value})::text::numeric){where})'
    return f'jxc_sum(CASE WHEN {condition} THEN {value} END)' if condition else f'jxc_sum({value})'


def history(c, day, wid=0):
    """与收发存期末同口径：每个仓库的实存扣除指定日之后的净变动，保留无流水期初。"""
    where = 'WHERE wid=?' if wid else ''
    args = [wid, day, wid] if wid else [day]
    sql = f"""WITH amounts AS (
               SELECT pid,wid,qty FROM stock {where}
               UNION ALL
               SELECT pid,wid,jxc_mul(qty,-direction) AS qty FROM stock_moves
               WHERE substr(mdate,1,10)>? {'AND wid=?' if wid else ''}
           ), balances AS (
               SELECT pid,wid,{_quantity_sum(c)} AS qty FROM amounts GROUP BY pid,wid
           )
           SELECT p.code,p.name,p.unit,p.spec,w.name AS warehouse,COALESCE(b.qty,0) AS qty
           FROM balances b JOIN products p ON p.id=b.pid JOIN warehouses w ON w.id=b.wid
           ORDER BY p.code,w.id"""
    return [dict(r) for r in c.execute(sql, args)]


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
           WHERE COALESCE(p.stop,0)=0 OR COALESCE(f.inbound,0)<>0 OR COALESCE(f.outbound,0)<>0
                 OR COALESCE(b.qty,0)<>COALESCE(f.future_qty,0) ORDER BY p.code"""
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
           LEFT JOIN purchases i ON p.id=i.pid
           WHERE COALESCE(p.stop,0)=0 OR b.pid IS NOT NULL OR i.pid IS NOT NULL OR s.pid IS NOT NULL
           ORDER BY p.code"""
    return [dict(r) for r in c.execute(sql)]


# 账面数保留全部结存。仓库已停用或资料缺失时，其结存不能抵减生产需求。
_PLANNING_STOCK = """SELECT s.pid, jxc_sum(s.qty) AS qty,
                    jxc_sum(CASE WHEN w.id IS NOT NULL THEN s.qty ELSE 0 END) AS active_qty
                    FROM stock s LEFT JOIN warehouses w ON w.id=s.wid AND COALESCE(w.stop,0)=0"""


def requirements(c, pid, qty):
    """保留原有按一层 BOM 展开和缺料排序逻辑，按订单合并需求，一次查得用量与库存。"""
    if pid and qty:
        demand = """SELECT CAST(? AS BIGINT) AS pid, CAST(? AS DOUBLE PRECISION) AS qty,
                           '手动计划' AS src, 0 AS invalid"""
        args = (pid, check(qty))
    else:
        # 先保留空单和异常行的标记，避免汇总后遗漏空单或正负数量相抵。
        demand = """SELECT i.pid, jxc_sum(i.qty) AS qty, '销售订单 ' || o.num AS src,
                           MAX(CASE WHEN i.qty IS NULL OR i.qty<=0 THEN 1 ELSE 0 END) AS invalid
                    FROM sale_porders o LEFT JOIN sale_porder_items i ON i.num=o.num
                    WHERE o.status='待出库' GROUP BY i.pid,o.num"""
        args = ()
    # 只有成品确实没有配方行，才按成品计。缺失的材料或用量不能默认为成品或 1。
    sql = f"""WITH demand AS ({demand}), details AS (
           SELECT d.src,d.invalid,d.pid,fg.code AS fg_code,fg.stop AS fg_stop,b.id AS bid,
                  CASE WHEN b.id IS NULL THEN d.pid ELSE b.mid END AS mid,
                  CASE WHEN b.id IS NULL THEN d.qty
                       WHEN b.mid<>d.pid AND b.qty>0 THEN jxc_mul(d.qty,b.qty) END AS need
           FROM demand d LEFT JOIN products fg ON fg.id=d.pid LEFT JOIN boms b ON b.pid=d.pid),
           balances AS ({_PLANNING_STOCK} WHERE s.pid IN (SELECT mid FROM details) GROUP BY s.pid)
           SELECT d.*,p.code,p.name,p.unit,p.stop,COALESCE(s.qty,0) AS stock,
                  COALESCE(s.active_qty,0) AS active_stock
           FROM details d LEFT JOIN products p ON p.id=d.mid LEFT JOIN balances s ON s.pid=d.mid
           ORDER BY d.mid,d.src"""
    out = {}
    for r in c.execute(sql, args):
        src = r['src']
        if r['invalid']:
            raise HTTPException(409, f'{src}：缺少明细或数量无效，请核对原单')
        if not r['fg_code'] or r['fg_stop']:
            raise HTTPException(409, f"{src}：成品 {r['fg_code'] or r['pid'] or ''} 缺失或已停用，请核对产品资料")
        key = r['mid']
        if not r['code'] or r['stop']:
            raise HTTPException(409, f"{src}：{r['fg_code']} 的材料 {r['code'] or key or ''} 缺失或已停用，请核对 BOM")
        if not r['need'] or r['need'] < 0:
            raise HTTPException(409, f"{src}：请核对 {r['fg_code']} 的 BOM 用量、材料及需求精度")
        if r['bid'] is None:
            src += '(无BOM,按成品计)'
        if key not in out:
            out[key] = dict(pid=key, code=r['code'], name=r['name'] or '', unit=r['unit'] or '',
                            need=0, stock=r['stock'], active_stock=r['active_stock'], short=0, src='')
        line = out[key]
        line['need'] = money_sum(line['need'], r['need'])
        if len(line['src']) < 120:
            line['src'] = (line['src'] + ('; ' if line['src'] else '') + src)[:120]
    for line in out.values():
        line['short'] = max(0, money_sum(line['need'], -line['active_stock']))
    return sorted(out.values(), key=lambda x: -x['short'])


_TREE_LIMIT = 10000


def bom_tree(c, pid, qty, depth):
    """按路径展开含损耗的毛需求。同种材料的在用仓库存只抵扣一次，不实际占用。"""
    if not 0 < pid <= 2**63 - 1 or qty <= 0 or not 1 <= depth <= 32:
        raise HTTPException(400, '请选择成品，计划数量须大于零，展开层数须为 1 至 32')
    root = c.execute('SELECT code,name,stop FROM products WHERE id=?', (pid,)).fetchone()
    if not root:
        raise HTTPException(404, '产品不存在')
    if root['stop'] or not root['code']:
        raise HTTPException(409, '成品已停用或编码缺失，请先核对产品资料')

    # UNION 按产品去重，旧数据有循环也能终止。原料复用时不重复查配方和库存。
    sql = f"""WITH RECURSIVE nodes(pid) AS (
                 SELECT CAST(? AS BIGINT)
                 UNION SELECT CAST(b.mid AS BIGINT) FROM boms b JOIN nodes n ON n.pid=b.pid
             ), balances AS (
                 {_PLANNING_STOCK} JOIN nodes n ON n.pid=s.pid GROUP BY s.pid
             )
             SELECT b.pid,b.mid,b.qty,COALESCE(b.scrap,0) AS scrap,COALESCE(b.substitute,'') AS substitute,
                    p.code,p.name,p.unit,p.stop,COALESCE(s.qty,0) AS stock,COALESCE(s.active_qty,0) AS active_stock
             FROM boms b JOIN nodes n ON n.pid=b.pid
             LEFT JOIN products p ON p.id=b.mid LEFT JOIN balances s ON s.pid=b.mid
             ORDER BY b.pid,p.code,b.mid LIMIT ?"""
    children = {}
    for i, row in enumerate(c.execute(sql, (pid, _TREE_LIMIT + 1))):
        if i >= _TREE_LIMIT:
            raise HTTPException(409, 'BOM 材料项过多，请分成品核对')
        children.setdefault(row['pid'], []).append(row)

    details, summary = [], {}

    def expand(parent, amount, ancestors, path):
        if parent not in children:
            return
        if len(ancestors) > depth:
            raise HTTPException(409, f'BOM 超过 {depth} 层，无法完整展开，请核对清单或增加展开层数')
        for row in children[parent]:
            mid = row['mid']
            if len(details) >= _TREE_LIMIT:
                raise HTTPException(409, 'BOM 展开明细过多，请分成品核对')
            if mid in ancestors:
                raise HTTPException(409, 'BOM 存在循环引用，请核对 ' + path)
            if not row['code'] or row['stop']:
                raise HTTPException(409, '材料缺失或已停用，请核对 ' + path)
            if not row['qty'] or row['qty'] < 0 or row['scrap'] < 0:
                raise HTTPException(409, '材料用量或损耗无效，请核对 ' + row['code'])
            rate = money_sum(100, row['scrap'])
            total = line(row['qty'], amount, rate)
            if total <= 0:
                raise HTTPException(409, '需求量小于最小计量精度，请核对 ' + row['code'])
            detail = dict(level=len(ancestors), code=row['code'], name=row['name'], unit=row['unit'],
                          qty_per=line(row['qty'], 1, rate), total_qty=total, stock=row['stock'],
                          active_stock=row['active_stock'], substitute=row['substitute'], path=path)
            # 明细列只计本路径新增的缺口，避免重复使用其他路径已抵扣的库存。
            item = summary.setdefault(mid, dict(detail, total_qty=0, short=0, occurrences=0))
            item['occurrences'] += 1
            item['total_qty'] = qadd(item['total_qty'], total)
            shortage = max(qadd(item['total_qty'], -row['active_stock']), 0)
            detail['short'] = qadd(shortage, -item['short'])
            item['short'] = shortage
            details.append(detail)
            expand(mid, total, ancestors + (mid,), path + '/' + row['code'])

    expand(pid, qty, (pid,), root['code'])
    return dict(root=root['code'] + ' ' + (root['name'] or ''), qty=qty, details=details, summary=list(summary.values()))
