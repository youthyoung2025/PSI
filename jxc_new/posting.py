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
    locked_row: Callable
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

    def sale(self, c, req, user, num):
        self.open_periods(c, req.mdate)
        self.check_outgoing(c, req.wid, req.items)
        products = {}
        for it in req.items:
            p = products.get(it.pid)
            if p is None:
                p = products[it.pid] = c.execute('SELECT code,name,price_sale FROM products WHERE id=?', (it.pid,)).fetchone()
            if not p: raise HTTPException(400, f'商品 {it.pid} 不存在')
            if not it.price:
                t = c.execute('SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC,id LIMIT 1', (it.pid, it.qty)).fetchone()
                it.price = (t['price'] if t else (p['price_sale'] or 0))
        lines, total = calculate(req.items, True)
        # 信用额度校验
        cust = self.locked_row(c, 'SELECT money, credit_limit FROM customers WHERE name=?', (req.customer,))
        if cust:
            mode = self.setting_get(c, 'credit_mode', 'warn')
            limit = cust['credit_limit'] or 0
            payable_now = bill_amount.net(total,req.freight,req.misc_fee,req.discount)
            debt_after = bill_amount.money_sum(cust['money'], payable_now, -(req.paid or 0))
            if mode != 'off' and limit > 0 and debt_after > limit:
                msg = '客户[%s]信用超额: 额度 %s, 现应收 %s, 本单后应收 %s' % (req.customer, limit, cust['money'] or 0, debt_after)
                if mode == 'block':
                    raise HTTPException(400, msg)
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
        return total

    def purchase(self, c, req, user, num):
        self.open_periods(c, req.mdate)
        lines, total = calculate(req.items, False)
        cur = c.cursor()
        cur.execute('INSERT INTO purchase_orders(num,mdate,supplier,wid,keyman,total,paid,paytype,memo,operator,custom_num,pay_date,invoice_type,deal_type,contact,mobile,pay_account,freight,misc_fee,discount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (num, req.mdate, req.supplier, req.wid, req.keyman, total, req.paid, req.paytype, req.memo, user['username'],
                     req.custom_num, req.pay_date, req.invoice_type, req.deal_type, req.contact, req.mobile, req.pay_account, req.freight, req.misc_fee, req.discount))
        products = {}
        for it, itotal in zip(req.items, lines, strict=True):
            if it.pid not in products:
                products[it.pid] = c.execute('SELECT code,name FROM products WHERE id=?', (it.pid,)).fetchone()
                if products[it.pid] is None:
                    raise HTTPException(400, '请检查采购商品和数量')
            self.purchase_line(c, num, req, it, itotal, products[it.pid])
            cur.execute('INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) VALUES(?,?,?,?,?,?,?,?,?)',
                        (num, '采购入库', it.pid, req.wid, it.qty, it.price, +1, user['username'], req.mdate))
        # 采购同步更新商品进价
        for it in req.items:
            cur.execute('UPDATE products SET price_in=? WHERE id=?', (it.price, it.pid))
        cur.execute('UPDATE suppliers SET money=jxc_add(money,?) WHERE name=?', (bill_amount.money_sum(bill_amount.net(total, req.freight, req.misc_fee, req.discount), -req.paid), req.supplier))
        return total
