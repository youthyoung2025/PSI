"""PSI 2.8.0-local. Single source of posting rules for HTTP, quotations and orders."""
from contextlib import closing
import ctypes as ct
from functools import lru_cache
import hashlib
import json
import native_core
from dataclasses import dataclass
import os
from typing import Callable

from fastapi import HTTPException

import amounts as bill_amount
import catalog_guard as catalog
import funds
from inventory_sync import save_purchase
import partner_guard as partners
from bill_writer import Writer
from capacity import detect, plan


_KINDS = {'XS': 'sale', 'CG': 'purchase', 'XT': 'sale_return', 'CT': 'purchase_return'}
# 退货沿用反方向的出入库表；权限、回执和往来单位始终按实际业务区分。
_RETURNS = {'sale_return': ('XT', 'purchase', 'supplier', '销售退货:'),
            'purchase_return': ('CT', 'sale', 'customer', '采购退货:')}


def _return_stamp(c, kind, num):
    """只核对本单原始记录，不把后续出库会变动的现存量、成本层余额当作回执。"""
    prefix, table, party, label = _RETURNS[kind]
    head = c.execute(f"SELECT o.num,o.wid,o.mdate,o.{party} AS party,o.total,o.paid,o.memo,o.operator,o.keyman,r.state "
                     f"FROM {table}_orders o JOIN inventory_reversals r ON r.billnum=o.num WHERE o.num=?", (num,)).fetchone()
    if not head or not num.startswith(prefix) or not (head['party'] or '').startswith(label):
        raise HTTPException(409, '原退货单已变更或已删除，请核对原单')
    digest = hashlib.sha256(json.dumps(dict(head), sort_keys=True).encode())
    cost = ',cost,discont' if table == 'sale' else ''
    for sql in (
        f"SELECT id,pid,qty,price,total,cost_amount,batchno,memo{cost} FROM {table}_items WHERE num=? ORDER BY id",
        "SELECT id,btype,pid,wid,qty,price,direction,operator,mdate FROM stock_moves WHERE billnum=? ORDER BY id",
    ):
        digest.update(b'|')
        for row in c.execute(sql, (num,)):
            digest.update(json.dumps(dict(row), sort_keys=True).encode())
    return head, digest.hexdigest()


def _verify_return(c, kind, saved):
    head, stamp = _return_stamp(c, kind, saved['billnum'])
    payload, _, original = saved['payload_hash'].partition(':')
    if original != stamp:
        raise HTTPException(409, '退货记录与原回执不符，请先核对原单')
    return head, payload


def invalidate_return(c, kind, num):
    saved = c.execute('SELECT billnum,payload_hash FROM trade_requests WHERE kind=? AND billnum=?', (kind, num)).fetchone()
    if saved:
        _verify_return(c, kind, saved)
        c.execute('UPDATE trade_requests SET billnum=NULL WHERE kind=? AND billnum=?', (kind, num))


@lru_cache(maxsize=1)
def _calculator():
    lib = native_core.library()
    if lib is None:
        return None
    fn = lib['psi_bill_totals']
    fn.argtypes = (ct.POINTER(ct.c_double), ct.POINTER(ct.c_double), ct.c_uint32)
    fn.restype = ct.c_int
    return fn


def calculate(items, sale):
    # One call per invoice. Go applies the discount before truncation and
    # returns the sum of the posted lines. Keep the Decimal path for old data.
    n = len(items)
    fn = _calculator()
    if fn is not None and 0 < n <= 100000:
        raw = (ct.c_double * (3 * n))()
        out = (ct.c_double * (n + 1))()
        for i, line in enumerate(items):
            values = (line.qty, line.price, line.discont if sale else 100)
            if not all(type(v) is float or (type(v) is int and abs(v) < 2**53) for v in values):
                break
            raw[3*i:3*i+3] = values
        else:
            if fn(raw, out, n):
                return out[:n], out[n]
    lines = [bill_amount.line(it.qty, it.price, it.discont if sale else 100) for it in items]
    return lines, bill_amount.money_sum(*lines)


def local_writer(pg):
    if pg or os.getenv('JXC_LOCAL_MODE') != '1' or os.getenv('JXC_GROUP_COMMIT', '1') != '1':
        return None
    return Writer(batch_size=plan(os.environ, detect()).bills, wait_ms=1.0, max_pending=64)


@dataclass(frozen=True, slots=True)
class PostingService:
    connect: Callable
    lock: object
    writer: Writer | None
    trade_maker: Callable
    reserve_number: Callable
    open_periods: Callable
    check_outgoing: Callable
    setting_get: Callable
    reserve_sale_batches: Callable
    sale_line: Callable
    stock_add: Callable
    purchase_line: Callable

    @property
    def slots(self):
        return self.writer.size if self.writer else 0

    def metrics(self):
        return dict(enabled=True, **self.writer.snapshot()) if self.writer else dict(enabled=False)

    def add(self, req, user, prefix, insert):
        if not req.items:
            raise HTTPException(400, '明细为空')
        kind = _KINDS[prefix]
        returned = kind in _RETURNS
        if req.request_id:
            # 自动带价会修改明细，摘要取开单前的规范化请求，不按内容合并独立交易。
            payload = json.dumps(req.model_dump(exclude={'request_id'}), sort_keys=True, allow_nan=False)
            digest = hashlib.sha256(payload.encode()).hexdigest()
            key = (user['id'], kind, req.request_id)

        def post(c):
            # 请求号只决定是否核对回执，旧客户端同样需要在取号前复核写入权限。
            actor = self.trade_maker(c, user, req.mdate)
            partners.check_document(actor, kind)
            if req.request_id:
                claim = c.execute('INSERT INTO trade_requests(user_id,kind,request_id,payload_hash) VALUES(?,?,?,?) '
                                  'ON CONFLICT(user_id,kind,request_id) DO NOTHING', (*key, digest))
                if not claim.rowcount:
                    return self.receipt(c, actor, kind, req.request_id, digest)
            if returned:
                self.open_periods(c, req.mdate)
            num = self.reserve_number(c, prefix)
            total = insert(c, req, actor, num)
            if req.request_id:
                # 退货提交内容和实际过账各有一份摘要；同一事务提交，不增加历史表或补造旧回执。
                proof = digest + ':' + _return_stamp(c, kind, num)[1] if returned else digest
                c.execute('UPDATE trade_requests SET billnum=?,payload_hash=? WHERE user_id=? AND kind=? AND request_id=?',
                          (num, proof, *key))
            elif returned:
                return {'num': num}
            return {'num': num, 'total': total}

        if self.writer:
            return self.writer.write(self.connect, self.lock, post)
        with self.lock, closing(self.connect()) as c:
            result = post(c)
            c.commit()
            return result

    @staticmethod
    def receipt(c, user, kind, request_id, digest=None):
        # 只查本人的回执。查不到可能仍在提交，不能据此断定开单失败。
        partners.check_document(user, kind, read=True)
        if kind in _RETURNS:
            saved = c.execute('SELECT billnum,payload_hash FROM trade_requests WHERE user_id=? AND kind=? AND request_id=?',
                              (user['id'], kind, request_id)).fetchone()
            if not saved:
                raise HTTPException(404, '暂未查到退货回执，请核对原单')
            head, payload = _verify_return(c, kind, saved)
            if head['operator'] != user['username']:
                raise HTTPException(409, '原退货单制单人已变更，请核对原单')
            if kind == 'sale_return':
                partners.check_contact(c, user, head['party'].removeprefix(_RETURNS[kind][3]))
            if digest is not None and digest != payload:
                raise HTTPException(409, '该退货请求已保存且内容不同，请先核对原单')
            return dict(num=head['num'], total=head['total'], kind=kind, replayed=True)
        table, party = ('sale_orders', 'customer') if kind == 'sale' else ('purchase_orders', 'supplier')
        row = c.execute(f'SELECT r.payload_hash,b.num,b.total,b.audit,b.paid,b.{party} AS party FROM trade_requests r '
                        f'LEFT JOIN {table} b ON b.num=r.billnum AND b.operator=? '
                        'WHERE r.user_id=? AND r.kind=? AND r.request_id=?',
                        (user['username'], user['id'], kind, request_id)).fetchone()
        if not row:
            raise HTTPException(404, '暂未查到开单回执，请核对原单')
        if not row['num']:
            raise HTTPException(409, '原单已变更或已删除，请核对原单，不能重复开单')
        if kind == 'sale':
            partners.check_contact(c, user, row['party'])
        if row['paid']:
            funds.require(user, '收款单' if kind == 'sale' else '付款单', 'write')
        if digest is not None and row['payload_hash'] != digest:
            raise HTTPException(409, '该请求已保存且内容不同，请先核对原单')
        return {'num': row['num'], 'total': row['total'], 'audit': row['audit'] or '待审核', 'replayed': True}

    def prepare(self, c, req, user, *, sale, auto_price=True, defer_outgoing=False):
        if not req.items:
            raise HTTPException(400, '明细为空')
        partners.check_document(user, 'sale' if sale else 'purchase')
        party = partners.entry(c, user, 'customers' if sale else 'suppliers',
                               req.customer if sale else req.supplier, balance=True)
        catalog.warehouses(c, req.wid)
        products = catalog.products(c, (it.pid for it in req.items), update_price=not sale)
        if sale and not defer_outgoing:
            self.check_outgoing(c, req.wid, req.items)
        for index, it in enumerate(req.items, 1):
            if sale and auto_price and not it.price:
                t = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC,id LIMIT 1', (it.pid, it.qty)).fetchone()
                price = t['price'] if t else (products[it.pid]['price_sale'] or 0)
                # 旧接口用 0 请求自动取价；表单已按 0 显示合计，不能悄悄改价过账。
                if price and user.get('confirm_sale_price'):
                    raise HTTPException(409, f'第 {index} 行单价为 0，系统取价为 {price} 元，请核对并填写单价后再保存')
                it.price = price
            if it.qty <= 0 or it.price < 0 or (sale and it.discont < 0):
                raise HTTPException(400, '数量必须大于零，单价和折扣不能为负数')
        lines, total = calculate(req.items, sale)
        if min(req.freight, req.misc_fee, req.discount, req.paid) < 0:
            raise HTTPException(400, '运费、杂费、优惠及已收付金额不能为负数')
        if bill_amount.net(total, req.freight, req.misc_fee, req.discount) < 0:
            raise HTTPException(400, '优惠不能超过本单金额')
        if sale:
            self.check_credit(c, req, total, party)
        return products, lines, total

    def check_credit(self, c, req, total, cust):
        if not cust or (cust['credit_limit'] or 0) <= 0 or self.setting_get(c, 'credit_mode', 'warn') != 'block':
            return
        payable = bill_amount.net(total, req.freight, req.misc_fee, req.discount)
        debt = bill_amount.money_sum(cust['money'], payable, -req.paid)
        if debt > cust['credit_limit']:
            raise HTTPException(400, '客户[%s]信用超额: 额度 %s, 现应收 %s, 本单后应收 %s' %
                                (req.customer, cust['credit_limit'], cust['money'] or 0, debt))

    def sale(self, c, req, user, num, *, auto_price=True):
        self.open_periods(c, req.mdate)
        products, lines, total = self.prepare(c, req, user, sale=True, auto_price=auto_price)
        cur = c.cursor()
        cur.execute('INSERT INTO sale_orders(num,mdate,customer,wid,keyman,total,paid,paytype,memo,operator,custom_num,pay_date,invoice_type,deal_type,contact,mobile,pay_account,freight,misc_fee,discount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (num, req.mdate, req.customer, req.wid, req.keyman, total, req.paid, req.paytype, req.memo, user['username'],
                     req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount))
        self.reserve_sale_batches(c, num, req)
        for it, itotal in zip(req.items, lines, strict=True):
            product = products[it.pid]
            self.sale_line(c, num, req, it, itotal, product['code'], product['name'])
            # 成交价只记销售明细和流水，不能改写生产入库、盘点和调拨的回冲依据。
            self.stock_add(c, it.pid, req.wid, it.qty, None, -1, tracked=True)
            cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                        (num, '销售出库', it.pid, req.wid, it.qty, it.price, -1, user['username'], req.mdate))
        cur.execute('UPDATE customers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(bill_amount.net(total, req.freight, req.misc_fee, req.discount), -req.paid), req.customer))
        funds.settle_trade(c, user, num, sale=True, req=req)
        return total

    def purchase(self, c, req, user, num):
        self.open_periods(c, req.mdate)
        products, lines, total = self.prepare(c, req, user, sale=False)
        cur = c.cursor()
        cur.execute('INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator,custom_num,pay_date,invoice_type,deal_type,contact,mobile,pay_account,freight,misc_fee,discount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (num, req.mdate, req.supplier, req.wid, req.keyman, total, req.paid, req.paytype, req.memo, user['username'],
                     req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount))
        self.purchase_stock(c, num, req, user, products, lines)
        cur.execute('UPDATE suppliers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(bill_amount.net(total, req.freight, req.misc_fee, req.discount), -req.paid), req.supplier))
        funds.settle_trade(c, user, num, sale=False, req=req)
        return total

    def purchase_stock(self, c, num, req, user, products, lines):
        before, prices = {}, {}
        for it, amount in zip(req.items, lines, strict=True):
            original = self.purchase_line(c, num, req, it, amount, products[it.pid])
            before.setdefault(it.pid, original)
            prices[it.pid] = it.price
            c.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                      (num, '采购入库', it.pid, req.wid, it.qty, it.price, +1, user['username'], req.mdate))
        save_purchase(c, num, req.wid, before, products)
        for pid in sorted(prices):
            c.execute('UPDATE products SET price_in=? WHERE id=?', (prices[pid], pid))
