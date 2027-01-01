"""Source documents, converted bills and their receipts share one transaction."""
from collections import defaultdict
from datetime import date
import hashlib
import json

from fastapi import HTTPException

import amounts
import partner_guard as partners
from quantities import qsum


STATES = {'purchase': ('待入库', '已入库'), 'sale': ('待出库', '已出库'), 'quote': ('待下单', '已下单')}
_CONFLICT = '转单记录已变更或已撤销，请核对来源及出入库单据'


def tables(kind):
    return ('quote_orders', 'quote_order_items') if kind == 'quote' else (f'{kind}_porders', f'{kind}_porder_items')


def validate_date(value):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise HTTPException(400, '请填写有效日期，格式为 YYYY-MM-DD') from None
    return value


def source_key(kind):
    return 'quote' if kind == 'quote' else kind + '_order'


def require(user, kind, *, convert=False, read=False):
    partners.check_document(user, source_key(kind), read=convert or read)
    if convert:
        partners.check_document(user, 'purchase' if kind == 'purchase' else 'sale', read=read)


def creation(c, user, kind, num, request_id):
    # 转单和撤销只改变状态。新建回执核对来源单本身，不带出下游单据或当前状态。
    table, detail = tables(kind)
    field = 'supplier' if kind == 'purchase' else 'customer'
    head = c.execute(f'SELECT num,mdate,{field},wid,keyman,total,memo,operator,makedate FROM {table} '
                     'WHERE num=? AND operator=?', (num, user['username'])).fetchone()
    if not head:
        raise HTTPException(409, '原订单或报价已删除或制单人已变更，请核对原单')
    if kind != 'purchase':
        partners.check_contact(c, user, head[field])
    lines = [dict(r) for r in c.execute(f'SELECT id,pid,pcode,pname,qty,price,total,sort FROM {detail} '
                                        'WHERE num=? ORDER BY id', (num,))]
    if not lines:
        raise HTTPException(409, '订单或报价明细不完整，请核对原单')
    revision = hashlib.sha256(json.dumps([dict(head), lines], sort_keys=True).encode()).hexdigest()
    result = dict(kind=source_key(kind), request_id=request_id, num=num, mdate=head['mdate'], wid=head['wid'],
                  keyman=head['keyman'], total=head['total'], memo=head['memo'],
                  items=[dict(pid=r['pid'], qty=r['qty'], price=r['price']) for r in lines])
    result['customer' if kind == 'quote' else 'partner'] = head[field]
    return result, revision


def items(c, kind, head):
    _, detail = tables(kind)
    rows = c.execute(f'SELECT pid,qty,price,total FROM {detail} WHERE num=? ORDER BY id', (head['num'],)).fetchall()
    # 历史单据不经过新建请求的字段校验。转单前阻止将异常来源编号带到库存单据。
    if any(type(key) is not int or not 0 < key <= 2**63-1 for key in (head['wid'], *(r['pid'] for r in rows))):
        raise HTTPException(409, '订单或报价的仓库或商品编号异常，请核对原单')
    try:
        if (not rows or any(r['price'] is None or amounts.check(r['qty']) <= 0 or amounts.check(r['price']) < 0
                            or amounts.line(r['qty'], r['price']) != r['total'] for r in rows)
                or amounts.money_sum(*(r['total'] for r in rows)) != head['total']):
            raise ValueError
    except (TypeError, ValueError):
        raise HTTPException(409, '订单或报价明细不完整，请核对原单') from None
    return [dict(pid=r['pid'], qty=r['qty'], price=r['price']) for r in rows]


def _proof(c, kind, num):
    # 只核对原始单据和关联。审核、后续出库及余额变动不应使回执失效。
    source, detail = tables(kind)
    side, field = ('purchase', 'supplier') if kind == 'purchase' else ('sale', 'customer')
    row = c.execute(f"""SELECT l.kind,l.order_num,l.bill_num AS billnum,b.operator,b.mdate,b.wid,b.total,b.{field} AS party
                        FROM order_links l JOIN {source} s ON s.num=l.order_num
                        JOIN {side}_orders b ON b.num=l.bill_num
                        WHERE l.bill_num=? AND l.kind=? AND s.status=? AND s.{field}=b.{field}
                          AND s.total=b.total AND s.wid=b.wid""", (num, kind, STATES[kind][1])).fetchone()
    if not row:
        raise HTTPException(409, _CONFLICT)
    digest = hashlib.sha256(json.dumps(dict(row), sort_keys=True).encode())
    for table, number in ((detail, row['order_num']), (side + '_items', num)):
        digest.update(b'|')
        for item in c.execute(f'SELECT pid,qty,price,total FROM {table} WHERE num=? ORDER BY id', (number,)):
            digest.update(json.dumps(dict(item), sort_keys=True).encode())
    return row, digest.hexdigest()


def receipt(c, user, kind, request_id, req=None):
    require(user, kind, convert=True, read=True)
    saved = c.execute("SELECT billnum,payload_hash FROM trade_requests WHERE user_id=? AND kind='conversion' AND request_id=?",
                      (user['id'], request_id)).fetchone()
    if not saved:
        raise HTTPException(404, '暂未查到转单回执，请核对来源和出入库单据')
    row, proof = _proof(c, kind, saved['billnum'])
    if proof != saved['payload_hash'] or row['operator'] != user['username']:
        raise HTTPException(409, _CONFLICT)
    if kind != 'purchase':
        partners.check_contact(c, user, row['party'])
    if req and (row['order_num'] != req.num or row['mdate'] != req.mdate):
        raise HTTPException(409, '此请求已用于其他单据或日期，请核对转单记录')
    return dict(order_num=row['order_num'], billnum=row['billnum'], kind=kind, mdate=row['mdate'],
                total=row['total'], request_id=request_id, replayed=True)


def claim(c, user, kind, req):
    claimed = c.execute("INSERT INTO trade_requests(user_id,kind,request_id,payload_hash) VALUES(?,'conversion',?,'') "
                        "ON CONFLICT(user_id,kind,request_id) DO NOTHING", (user['id'], req.request_id))
    if not claimed.rowcount:
        return receipt(c, user, kind, req.request_id, req)


def record(c, user, kind, req, num):
    _, proof = _proof(c, kind, num)
    c.execute("UPDATE trade_requests SET billnum=?,payload_hash=? WHERE user_id=? AND kind='conversion' AND request_id=?",
              (num, proof, user['id'], req.request_id))


def verify_original(c, num):
    saved = c.execute("SELECT r.payload_hash,l.kind FROM trade_requests r LEFT JOIN order_links l ON l.bill_num=r.billnum "
                      "WHERE r.billnum=? AND r.kind='conversion'", (num,)).fetchone()
    if saved and (saved['kind'] not in STATES or saved['payload_hash'] != _proof(c, saved['kind'], num)[1]):
        raise HTTPException(409, _CONFLICT)


def check_edit(c, side, num, req):
    link = c.execute('SELECT order_num,kind FROM order_links WHERE bill_num=?', (num,)).fetchone()
    if not link:
        return False
    kind = link['kind']
    if kind != side and not (side == 'sale' and kind == 'quote'):
        raise HTTPException(409, _CONFLICT)
    table, detail = tables(kind)
    field = 'supplier' if side == 'purchase' else 'customer'
    row = c.execute(f'SELECT {field},status FROM {table} WHERE num=?', (link['order_num'],)).fetchone()
    if not row or row['status'] != STATES[kind][1]:
        raise HTTPException(409, _CONFLICT)
    if row[field] != getattr(req, field):
        raise HTTPException(409, '往来单位必须与来源订单或报价单一致，请撤销转单后另行开单')
    if side == 'sale' and any(not it.price for it in req.items):
        # 可拆行、换序，但不能让任意新增行沿用其他商品的约定零价。
        allowed, wanted = defaultdict(list), defaultdict(list)
        for r in c.execute(f'SELECT pid,qty FROM {detail} WHERE num=? AND price=0', (link['order_num'],)):
            allowed[r['pid']].append(r['qty'])
        for it in req.items:
            if not it.price:
                wanted[it.pid].append(it.qty)
        if any(qsum(qtys) > qsum(allowed[pid]) for pid, qtys in wanted.items()):
            raise HTTPException(409, '零单价商品或数量超出来源单据约定，请核对单价')
    return True
