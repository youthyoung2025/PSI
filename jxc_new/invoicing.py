"""Invoice registration and receipt checks. The caller owns the transaction and locks."""
import hashlib
import json

from fastapi import HTTPException

import partner_guard as partners
from amounts import money_sum, net


PREFIX = {'客户发票': 'KP', '供应商发票': 'GP'}
SOURCE = {'客户发票': '销售单', '供应商发票': '采购单'}
_FIELDS = ('mdate', 'itype', 'partner', 'amount', 'billnum', 'invoicenum', 'memo', 'operator')


def require(user, kind, verb, *, linked=False):
    if kind not in PREFIX:
        raise HTTPException(400, '未知发票类型')
    key, source = ('c_inv', 'sale') if kind == '客户发票' else ('s_inv', 'purchase')
    if not user['rights'].get(key, {}).get(verb):
        raise HTTPException(403, '没有该发票的操作权限')
    if linked and not user['rights'].get(source, {}).get('read'):
        raise HTTPException(403, '没有关联单据的查询权限')


def _digest(row):
    payload = json.dumps([row[key] for key in _FIELDS], allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def receipt(c, user, kind, request_id, digest=None):
    require(user, kind, 'read')
    require(user, kind, 'write')
    row = c.execute("SELECT r.payload_hash,i.* FROM trade_requests r LEFT JOIN invoices i ON i.num=r.billnum "
                    "WHERE r.kind='invoice' AND r.user_id=? AND r.request_id=?", (user['id'], request_id)).fetchone()
    if not row:
        raise HTTPException(404, '暂未查到发票回执，请核对登记记录')
    if (not row['num'] or row['operator'] != user['username'] or row['itype'] != kind
            or _digest(row) != row['payload_hash'] or (digest and digest != row['payload_hash'])):
        raise HTTPException(409, '发票已删除、已变更或提交内容不同，请先核对登记记录')
    if kind == '客户发票':
        partners.check_contact(c, user, row['partner'])
    require(user, kind, 'read', linked=bool(row['billnum']))
    return dict(num=row['num'], request_id=request_id, replayed=True, mdate=row['mdate'], itype=kind,
                partner=row['partner'], amount=row['amount'], billnum=row['billnum'], invoicenum=row['invoicenum'])


def claim(c, user, request_id, entry):
    digest = _digest(entry)
    claimed = c.execute("INSERT INTO trade_requests(user_id,kind,request_id,payload_hash) VALUES(?,'invoice',?,?) "
                        "ON CONFLICT(user_id,kind,request_id) DO NOTHING", (user['id'], request_id, digest))
    if not claimed.rowcount:
        return receipt(c, user, entry['itype'], request_id, digest)


def invalidate(c, row):
    saved = c.execute("SELECT payload_hash FROM trade_requests WHERE kind='invoice' AND billnum=?",
                      (row['num'],)).fetchone()
    if saved:
        if _digest(row) != saved[0]:
            raise HTTPException(409, '发票与登记回执不符，请先核对原单')
        c.execute("UPDATE trade_requests SET billnum=NULL WHERE kind='invoice' AND billnum=?", (row['num'],))


def check_link(c, num, kind, partner, limit, *, added=0):
    # 登记、修改、删除共用同一把购销原单锁。跨期开票累计按原单净额，不扣除随单收付。
    row = c.execute("""SELECT jxc_sum(amount) AS billed,
                       COUNT(*) AS items,
                       COUNT(CASE WHEN itype=? AND partner=? AND amount>0 THEN 1 END) AS matched
                       FROM invoices WHERE trim(billnum)=?""", (kind, partner, num)).fetchone()
    if row['items'] and limit is None:
        raise HTTPException(409, '此单已关联发票，请先核对并撤销发票登记')
    if row['items'] != row['matched']:
        raise HTTPException(409, '关联发票的单位、类型或金额不符，请先核对发票登记')
    if limit is not None and money_sum(row['billed'], added) > limit:
        raise HTTPException(409, '累计开票金额不能超过关联单据净额')


def validate(c, user, entry, head):
    kind, partner, number = entry['itype'], entry['partner'], entry['invoicenum']
    customer = kind == '客户发票'
    # 有票号时按单位串行查重，同一张票换制单人或请求号仍不能再登记。
    partners.entry(c, user, 'customers' if customer else 'suppliers', partner, required=True, balance=bool(number))
    if number and c.execute('SELECT 1 FROM invoices WHERE itype=? AND partner=? '
                            'AND upper(trim(invoicenum))=upper(?) LIMIT 1', (kind, partner, number)).fetchone():
        raise HTTPException(409, '该单位已登记此发票号码，请核对发票代码和号码')
    if head is not None:
        if head['customer' if customer else 'supplier'] != partner:
            raise HTTPException(409, '往来单位与关联单据不符')
        limit = net(head['total'], head['freight'], head['misc_fee'], head['discount'])
        check_link(c, head['num'], kind, partner, limit, added=entry['amount'])


def record(c, user, request_id, entry, num):
    columns = ','.join(_FIELDS)
    marks = ','.join('?' for _ in _FIELDS)
    c.execute(f'INSERT INTO invoices(num,{columns}) VALUES(?,{marks})', (num, *(entry[k] for k in _FIELDS)))
    if request_id:
        c.execute("UPDATE trade_requests SET billnum=? WHERE user_id=? AND kind='invoice' AND request_id=?",
                  (num, user['id'], request_id))
