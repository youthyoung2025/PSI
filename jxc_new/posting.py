"""PSI 2.8.0-local. Single source of posting rules for HTTP, quotations and orders."""
from contextlib import closing
import ctypes as ct
from functools import lru_cache
import native_core
from dataclasses import dataclass
import os
from typing import Callable

from fastapi import HTTPException

import amounts as bill_amount
import catalog_guard as catalog
import funds
import partner_guard as partners
from bill_writer import Writer
from capacity import detect, plan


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
    pg: bool
    writer: Writer | None
    new_number: Callable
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
        reserved = self.new_number(prefix) if self.pg else None

        def post(c):
            num = reserved or self.reserve_number(c, prefix)
            return {'num': num, 'total': insert(c, req, user, num)}

        if self.writer:
            return self.writer.write(self.connect, self.lock, post)
        with self.lock, closing(self.connect()) as c:
            result = post(c)
            c.commit()
            return result

    def prepare(self, c, req, user, *, sale, auto_price=True):
        if not req.items:
            raise HTTPException(400, '明细为空')
        partners.check_document(user, 'sale' if sale else 'purchase')
        party = partners.entry(c, user, 'customers' if sale else 'suppliers',
                               req.customer if sale else req.supplier, balance=True)
        catalog.warehouses(c, req.wid)
        products = catalog.products(c, (it.pid for it in req.items))
        if sale:
            self.check_outgoing(c, req.wid, req.items)
        for it in req.items:
            if sale and auto_price and not it.price:
                t = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC,id LIMIT 1', (it.pid, it.qty)).fetchone()
                it.price = t['price'] if t else (products[it.pid]['price_sale'] or 0)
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
            self.stock_add(c, it.pid, req.wid, it.qty, it.price, -1, tracked=True)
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
        for it, itotal in zip(req.items, lines, strict=True):
            self.purchase_line(c, num, req, it, itotal, products[it.pid])
            cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                        (num, '采购入库', it.pid, req.wid, it.qty, it.price, +1, user['username'], req.mdate))
        # 采购同步更新商品进价
        self.update_prices(c, req.items)
        cur.execute('UPDATE suppliers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(bill_amount.net(total, req.freight, req.misc_fee, req.discount), -req.paid), req.supplier))
        funds.settle_trade(c, user, num, sale=False, req=req)
        return total

    @staticmethod
    def update_prices(c, items):
        prices = {it.pid: it.price for it in items}
        for pid in sorted(prices):
            c.execute('UPDATE products SET price_in=? WHERE id=?', (prices[pid], pid))
