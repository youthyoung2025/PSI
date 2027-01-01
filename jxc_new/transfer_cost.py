# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md.
"""调拨与撤销共用调用方的事务。批次与 FIFO 成本层独立分摊，按原记录回冲。"""
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, localcontext

from fastapi import HTTPException

import catalog_guard as catalog
from amounts import check, line, money_sum, ratio
from inventory_sync import verify_balance
from quantities import qadd, qsum


TRANSFER_DDL = [
    "ALTER TABLE misc_stock ADD COLUMN transfer_state TEXT",
    "CREATE INDEX IF NOT EXISTS idx_layer_open ON cost_layers(pid,wid,id) WHERE qty_remain>0",
    "CREATE INDEX IF NOT EXISTS idx_batch_open ON inv_batches(pid,wid,id) WHERE qty_remain>0",
    "CREATE INDEX IF NOT EXISTS idx_batch_bill ON inv_batches(billnum)",
    "CREATE INDEX IF NOT EXISTS idx_layer_bill ON cost_layers(billnum)",
    "CREATE INDEX IF NOT EXISTS idx_batch_move_bill ON batch_moves(billnum)",
    "CREATE INDEX IF NOT EXISTS idx_transfer_latest ON stock_moves(pid,wid,id)",
]


def _lock(c, pids, src, dst, create):
    # 双向调拨统一按 (商品, 仓库) 锁行，SQLite 由调用方提前 BEGIN IMMEDIATE。
    stock = {}
    for pid in sorted(set(pids)):
        for wid in sorted((src, dst)):
            if create and wid == dst:
                c.execute("INSERT INTO stock(pid,wid,qty,price,cost) VALUES(?,?,0,0,0) "
                          "ON CONFLICT(pid,wid) DO NOTHING", (pid, wid))
            row = c.execute("SELECT qty,price,cost,cost_amount FROM stock WHERE pid=? AND wid=?" +
                            (" FOR UPDATE" if c._is_pg else ""), (pid, wid)).fetchone()
            if not row or row["qty"] < 0:
                raise HTTPException(400 if create else 409, f"库存不足或记录缺失 (商品ID {pid})")
            stock[pid, wid] = dict(row)
    return stock


def share(amount, qty, total_qty):
    """先乘后除，整批转出时带走全部账面余额。"""
    if qty == total_qty:
        return amount
    # 两个 double 的十进制最短表示各最多 17 位有效数字。
    with localcontext() as ctx:
        ctx.prec = 40
        return ratio(Decimal(str(amount)) * Decimal(str(qty)), total_qty)


def split_layer(layer, part):
    """按层金额差分摊，部分调入形成的尾数随下次转出一起结转。"""
    unit = layer["unit_cost"] or 0
    original = layer["cost_amount"]
    if original is None:
        original = line(layer["qty_remain"], unit)
    remaining = line(qadd(layer["qty_remain"], -part), unit)
    # 旧账若已记过尾差，剩余金额最多为原余额，不能凭空结转负成本。
    remaining = min(max(0, remaining), original) if original >= 0 else max(min(0, remaining), original)
    return money_sum(original, -remaining), remaining


def unlayered_cost(remaining, part, price):
    """未分层的期初库存同样按金额差结转，避免多次拆分吞掉尾数。"""
    return money_sum(line(qadd(remaining, part), price), -line(remaining, price))


def take(c, table, pid, wid, qty):
    """只扣有记录的部分。无批次期初库存不虚构批号。"""
    if table not in ("cost_layers", "inv_batches"):
        raise ValueError("不支持的库存明细类型")
    last = 0
    while qty > 0:
        rows = c.execute(f"SELECT * FROM {table} WHERE pid=? AND wid=? AND qty_remain>0 AND id>? "
                         "ORDER BY id LIMIT 128" + (" FOR UPDATE" if c._is_pg else ""), (pid, wid, last)).fetchall()
        if not rows:
            break
        for row in rows:
            if qty <= 0:
                return
            last = row["id"]
            taken = min(row["qty_remain"], qty)
            remain = qadd(row["qty_remain"], -taken)
            value = None
            if table == "cost_layers":
                value, balance = split_layer(row, taken)
                updated = c.execute("UPDATE cost_layers SET qty_remain=?,cost_amount=? WHERE id=? AND qty_remain>=?",
                                    (remain, balance, last, taken))
            else:
                updated = c.execute("UPDATE inv_batches SET qty_remain=? WHERE id=? AND qty_remain>=?",
                                    (remain, last, taken))
            if updated.rowcount != 1:
                raise HTTPException(409, "库存明细已变化，请刷新后重试")
            qty = qadd(qty, -taken)
            yield row, taken, value
        if len(rows) < 128:
            break


def _moving_amount(row):
    amount = row["cost_amount"]
    return amount if amount is not None else line(row["qty"], row["cost"] or 0)


def _move(c, num, req, item, stock, method, operator):
    pid, qty, src, dst = item.pid, item.qty, req.wid_from, req.wid_to
    a, b = stock[pid, src], stock[pid, dst]
    price = a["cost"] or 0
    new_qty = qadd(b["qty"], qty)
    if method == "fifo":
        left, values = qty, []
        for layer, part, value in take(c, "cost_layers", pid, src, qty):
            c.execute("INSERT INTO cost_moves(billnum,layer_id,pid,wid,qty,cost_amount) VALUES(?,?,?,?,?,?)",
                      (num, layer["id"], pid, src, part, value))
            values.append((part, layer["unit_cost"] or 0, value))
            left = qadd(left, -part)
        # 与销售出库同口径，期初缺层部分以来源仓原成本补足，避免与目标仓成本混合。
        if left > 0:
            values.append((left, price, unlayered_cost(qadd(a["qty"], -qty), left, price)))
        for part, unit, value in values:
            c.execute("INSERT INTO cost_layers(pid,wid,mdate,billnum,qty_remain,unit_cost,cost_amount) "
                      "VALUES(?,?,?,?,?,?,?)", (pid, dst, req.mdate, num, part, unit, value))
        total = money_sum(*(value for _, _, value in values))
        price = ratio(total, qty)
        a["cost_amount"] = b["cost_amount"] = None
        # 保持目标仓原有未分层数量的兜底成本。
        if not b["qty"]:
            b["cost"] = values[-1][1]
    else:
        # 均价可能是无限小数，按金额结转，最后一笔调出带走全部尾差。
        source = _moving_amount(a)
        total = share(source, qty, a["qty"])
        price = ratio(total, qty)
        a["cost_amount"] = money_sum(source, -total)
        b["cost_amount"] = money_sum(_moving_amount(b), total)
        b["cost"] = ratio(b["cost_amount"], new_qty)
    unbatched = qty
    for batch, part, _ in take(c, "inv_batches", pid, src, qty):
        unbatched = qadd(unbatched, -part)
        c.execute("INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)",
                  (num, batch["id"], pid, part, datetime.now().isoformat(" ", timespec="seconds")))
        c.execute("INSERT INTO inv_batches(pid,wid,batchno,mdate,qty_in,qty_remain,price,billnum) "
                  "VALUES(?,?,?,?,?,?,?,?)", (pid, dst, batch["batchno"], req.mdate, part, part, batch["price"], num))
    if unbatched:
        # 无供应商批号的期初调入也有真实来源，保留空批号并按调拨单追溯。
        c.execute("INSERT INTO inv_batches(pid,wid,batchno,mdate,qty_in,qty_remain,price,billnum) "
                  "VALUES(?,?,'',?,?,?,?,?)", (pid, dst, req.mdate, unbatched, unbatched, price, num))
    a["qty"] = qadd(a["qty"], -qty)
    if method != "fifo" and a["qty"]:
        a["cost"] = ratio(a["cost_amount"], a["qty"])
    b["qty"] = new_qty
    b["price"] = price
    for wid, direction in ((src, -1), (dst, 1)):
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) "
                  "VALUES(?,'库存调拨',?,?,?,?,?,?,?)", (num, pid, wid, qty, price, direction, operator, req.mdate))
    inserted = c.execute("INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) "
                     "SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?",
                     (num, pid, qty, price, total, item.memo, pid))
    if inserted.rowcount != 1:
        raise HTTPException(400, "调拨商品不存在")
    return total


def _signature(c, num, before, method):
    # 只允许原明细和当前余额均吻合的末笔调拨撤销，不能拿后来补入的库存抵账。
    digest = hashlib.sha256(json.dumps([before, method], sort_keys=True).encode())
    # 旧调拨单签名没有金额列，按原列集验签。
    legacy = len(before[0]) == 5
    moved = "" if legacy else ",m.cost_amount AS moved_amount"
    tie_break = "" if legacy else ",m.cost_amount"
    for sql in (
        "SELECT num,mdate,wid_from,wid_to,total FROM misc_stock WHERE num=?",
        "SELECT id,pid,qty,price,total FROM misc_stock_items WHERE num=? ORDER BY id",
        "SELECT m.id,m.pid,m.wid,m.qty,m.price,m.direction,m.btype,m.mdate,s.qty AS balance,s.cost,s.price AS last_price,s.cost_amount,"
        "(SELECT MAX(id) FROM stock_moves WHERE pid=m.pid AND wid=m.wid) AS latest "
        "FROM stock_moves m JOIN stock s ON s.pid=m.pid AND s.wid=m.wid WHERE m.billnum=? ORDER BY m.id",
        "SELECT b.*,m.qty FROM batch_moves m JOIN inv_batches b ON b.id=m.batch_id WHERE m.billnum=? ORDER BY m.id",
        f"SELECT l.*,m.qty{moved} FROM cost_moves m JOIN cost_layers l ON l.id=m.layer_id "
        f"WHERE m.billnum=? ORDER BY l.id,m.qty{tie_break}",
        "SELECT * FROM inv_batches WHERE billnum=? ORDER BY id",
        "SELECT * FROM cost_layers WHERE billnum=? ORDER BY id",
    ):
        records = [dict(r) for r in c.execute(sql, (num,))]
        if legacy:
            for row in records:
                row.pop("cost_amount", None)
        digest.update(json.dumps(records, sort_keys=True).encode())
    return digest.hexdigest()


def receipt(c, num, operator, request_id):
    # 回执只绑定本单不变的记录。撤销签名还依赖当前余额，后续正常出入库会使它失效。
    head = c.execute("SELECT num,btype,mdate,wid,wid_from,wid_to,reason,total,operator,transfer_state,audit,keyman "
                     "FROM misc_stock WHERE num=?", (num,)).fetchone()
    if (not head or head["btype"] != "调拨" or head["operator"] != operator or not head["transfer_state"]
            or head["audit"] not in ("待审核", "已审核")):
        raise HTTPException(409, "原调拨单已删除或变更，请先核对原单及库存流水")
    lines = [dict(r) for r in c.execute("SELECT id,pid,qty,price,total,memo FROM misc_stock_items WHERE num=? ORDER BY id", (num,))]
    moves = [dict(r) for r in c.execute("SELECT id,btype,pid,wid,qty,price,direction,operator,mdate "
                                        "FROM stock_moves WHERE billnum=? ORDER BY id", (num,))]
    if not lines or len(moves) != 2 * len(lines):
        raise HTTPException(409, "调拨明细或库存流水不完整，请先核对原单")
    fields = dict(head)
    audit = fields.pop("audit")
    # 旧调拨单的经手人为 NULL，其回执和凭据中没有这个字段。
    if fields["keyman"] is None:
        fields.pop("keyman")
    revision = hashlib.sha256(json.dumps([fields, lines, moves], sort_keys=True).encode()).hexdigest()
    result = dict(kind="transfer", request_id=request_id, num=num, audit=audit, mdate=head["mdate"],
                  wid_from=head["wid_from"], wid_to=head["wid_to"], memo=head["reason"],
                  items=[dict(pid=r["pid"], qty=r["qty"], memo=r["memo"]) for r in lines])
    if "keyman" in fields:
        result["keyman"] = fields["keyman"]
    return result, revision


def post(c, num, req, method, operator):
    src, dst = req.wid_from, req.wid_to
    catalog.warehouses(c, src, dst)
    required = defaultdict(list)
    for item in req.items:
        if not math.isfinite(item.qty) or item.qty <= 0:
            raise HTTPException(400, "调拨数量必须大于零")
        required[item.pid].append(check(item.qty))
    catalog.products(c, required, active=False)
    stock = _lock(c, required, src, dst, True)
    for (pid, wid), balance in stock.items():
        verify_balance(c, pid, wid, balance, method)
    for pid, amounts in required.items():
        if qsum(amounts) > stock[pid, src]["qty"]:
            raise HTTPException(400, f"调出仓库库存不足 (商品ID {pid})")
    before = [[pid, wid, s["qty"], s["price"], s["cost"], s["cost_amount"]] for (pid, wid), s in stock.items()]
    total = money_sum(*(_move(c, num, req, i, stock, method, operator) for i in req.items))
    for (pid, wid), s in stock.items():
        c.execute("UPDATE stock SET qty=?,price=?,cost=?,cost_amount=? WHERE pid=? AND wid=?",
                  (s["qty"], s["price"], s["cost"], s["cost_amount"], pid, wid))
    c.execute("INSERT INTO misc_stock(num,mdate,btype,wid,wid_from,wid_to,reason,total,operator,keyman,audit) "
              "VALUES(?,?,'调拨',?,?,?,?,?,?,?,'待审核')",
              (num, req.mdate, src, src, dst, req.memo, total, operator, req.keyman or None))
    state = dict(before=before, signature=_signature(c, num, before, method))
    c.execute("UPDATE misc_stock SET transfer_state=? WHERE num=?", (json.dumps(state), num))


def reverse(c, head, method, *, mobile=False):
    num, src, dst = head["num"], head["wid_from"], head["wid_to"]
    if head["btype"] != "调拨" or not num.startswith("DB") or (head["audit"] or "待审核") != "待审核":
        raise HTTPException(409, "请检查调拨单类型并先反审")
    if not head["transfer_state"]:
        raise HTTPException(409, "旧调拨单无成本回冲记录，请先核对库存")
    try:
        state = json.loads(head["transfer_state"])
        before, expected = state["before"], state["signature"]
        pids = {row[0] for row in before}
        if (not pids or len(before) != len(pids) * 2 or len(before[0]) not in (5, 6)
                or any(len(row) != len(before[0]) for row in before)):
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        raise HTTPException(409, "调拨回冲记录损坏，请先核对库存") from None
    stock = _lock(c, pids, src, dst, False)
    if mobile:
        for pid, wid, qty, *_ in before:
            if wid == dst:
                incoming = qsum(r[0] for r in c.execute(
                    "SELECT qty FROM stock_moves WHERE billnum=? AND pid=? AND wid=? AND direction=1",
                    (num, pid, dst)))
                if stock[pid, dst]["qty"] < incoming:
                    raise HTTPException(400, "调入仓库存不足，无法撤销调拨")
    if _signature(c, num, before, method) != expected:
        raise HTTPException(409, "调拨后有其他业务或原记录不符，请先核对并撤销后续业务")
    for table, moves, key in (("inv_batches", "batch_moves", "batch_id"), ("cost_layers", "cost_moves", "layer_id")):
        grouped = defaultdict(list)
        for m in c.execute(f"SELECT * FROM {moves} WHERE billnum=?", (num,)):
            grouped[m[key]].append(m)
        for record, changes in sorted(grouped.items()):
            row = c.execute(f"SELECT * FROM {table} WHERE id=? AND wid=?" +
                            (" FOR UPDATE" if c._is_pg else ""), (record, src)).fetchone()
            if not row:
                raise HTTPException(409, "原批次或成本层缺失，请核对调拨单")
            restored = qsum([row["qty_remain"], *(m["qty"] for m in changes)])
            if table == "cost_layers":
                value = None
                if len(before[0]) == 6:
                    value = money_sum(row["cost_amount"], *(m["cost_amount"] for m in changes))
                c.execute("UPDATE cost_layers SET qty_remain=?,cost_amount=? WHERE id=?", (restored, value, record))
            else:
                c.execute("UPDATE inv_batches SET qty_remain=? WHERE id=?", (restored, record))
        c.execute(f"DELETE FROM {moves} WHERE billnum=?", (num,))
        c.execute(f"DELETE FROM {table} WHERE billnum=? AND wid=?", (num, dst))
    for pid, wid, qty, price, cost, *amount in before:
        c.execute("UPDATE stock SET qty=?,price=?,cost=?,cost_amount=? WHERE pid=? AND wid=?",
                  (qty, price, cost, amount[0] if amount else None, pid, wid))


def valuation_sql(method):
    # 聚合每一层的剩余金额，缺少成本层的旧库存部分与 cost_out 使用一致的兜底单价。
    if method == "fifo":
        join = (" LEFT JOIN (SELECT pid,wid,jxc_sum(qty_remain) AS qty,MIN(unit_cost) AS lo,MAX(unit_cost) AS hi,"
                "jxc_sum(COALESCE(cost_amount,jxc_mul(qty_remain,unit_cost))) AS amount "
                "FROM cost_layers WHERE qty_remain>0 GROUP BY pid,wid) l ON l.pid=s.pid AND l.wid=s.wid ")
        amount = ("jxc_add(COALESCE(l.amount,0),CASE WHEN s.qty>COALESCE(l.qty,0) "
                  "THEN jxc_mul(jxc_sub(s.qty,COALESCE(l.qty,0)),COALESCE(s.cost,0)) ELSE 0 END)")
    else:
        join, amount = "", "COALESCE(s.cost_amount,jxc_mul(s.qty,COALESCE(s.cost,0)))"
    return "(" + amount + ")", join


def unit_sql(method, amount):
    # 单价是原始数据时不从已截断的行金额倒推。混合成本层用账面金额算均价。
    if method == "moving":
        return "COALESCE(s.cost,0)"
    return ("CASE WHEN s.qty=l.qty AND l.lo=l.hi THEN l.lo "
            "WHEN l.qty IS NULL THEN COALESCE(s.cost,0) "
            f"ELSE COALESCE(jxc_div({amount},NULLIF(s.qty,0)),s.cost,0) END")


def total(c, method):
    amount, join = valuation_sql(method)
    return c.execute(f"SELECT COALESCE(jxc_sum({amount}),0) FROM stock s "
                     "JOIN products p ON p.id=s.pid JOIN warehouses w ON w.id=s.wid "
                     + join + " WHERE s.qty<>0").fetchone()[0]


def valuation(c, method):
    amount, join = valuation_sql(method)
    rows = [dict(r) for r in c.execute(
        f"SELECT p.code,p.name,w.name AS warehouse,s.qty,{amount} AS amount,{unit_sql(method, amount)} AS cost "
        "FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id "
        + join + " WHERE s.qty<>0 ORDER BY amount DESC")]
    return {"method": method, "rows": rows, "total": money_sum(*(r["amount"] for r in rows))}
