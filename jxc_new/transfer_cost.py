"""调拨与撤销共用调用方的事务。批次与 FIFO 成本层独立分摊，按原记录回冲。"""
import hashlib
import json
import math
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException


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
            row = c.execute("SELECT qty,price,cost FROM stock WHERE pid=? AND wid=?" +
                            (" FOR UPDATE" if c._is_pg else ""), (pid, wid)).fetchone()
            if not row or row["qty"] < 0:
                raise HTTPException(400 if create else 409, f"库存不足或记录缺失 (商品ID {pid})")
            stock[pid, wid] = dict(row)
    return stock


def _take(c, table, pid, wid, qty):
    """只扣有记录的部分。无批次期初库存不虚构批号。"""
    last = 0
    while qty > 0:
        rows = c.execute(f"SELECT * FROM {table} WHERE pid=? AND wid=? AND qty_remain>0 AND id>? "
                         "ORDER BY id LIMIT 128", (pid, wid, last)).fetchall()
        if not rows:
            break
        for row in rows:
            if qty <= 0:
                return
            last = row["id"]
            taken = min(row["qty_remain"], qty)
            updated = c.execute(f"UPDATE {table} SET qty_remain=qty_remain-? WHERE id=? AND qty_remain>=?",
                                (taken, last, taken))
            if updated.rowcount != 1:
                raise HTTPException(409, "库存明细已变化，请刷新后重试")
            qty -= taken
            yield row, taken
        if len(rows) < 128:
            break


def _move(c, num, req, item, stock, method, operator):
    pid, qty, src, dst = item.pid, item.qty, req.wid_from, req.wid_to
    a, b = stock[pid, src], stock[pid, dst]
    price = a["cost"] or 0
    if method == "fifo":
        left, values = qty, []
        for layer, part in _take(c, "cost_layers", pid, src, qty):
            c.execute("INSERT INTO cost_moves(billnum,layer_id,pid,wid,qty) VALUES(?,?,?,?,?)",
                      (num, layer["id"], pid, src, part))
            values.append((part, layer["unit_cost"] or 0))
            left -= part
        # 与销售出库同口径，期初缺层部分以来源仓原成本补足，避免与目标仓成本混合。
        if left > 0:
            values.append((left, price))
        for part, unit in values:
            c.execute("INSERT INTO cost_layers(pid,wid,mdate,billnum,qty_remain,unit_cost) VALUES(?,?,?,?,?,?)",
                      (pid, dst, req.mdate, num, part, unit))
        price = math.fsum(part * unit for part, unit in values) / qty
        # 保持目标仓原有未分层数量的兜底成本。
        if not b["qty"]:
            b["cost"] = values[-1][1]
    else:
        b["cost"] = (b["qty"] * (b["cost"] or 0) + qty * price) / (b["qty"] + qty)
    for batch, part in _take(c, "inv_batches", pid, src, qty):
        c.execute("INSERT INTO batch_moves(billnum,batch_id,pid,qty,ts) VALUES(?,?,?,?,?)",
                  (num, batch["id"], pid, part, datetime.now().isoformat(" ", timespec="seconds")))
        c.execute("INSERT INTO inv_batches(pid,wid,batchno,mdate,qty_in,qty_remain,price,billnum) "
                  "VALUES(?,?,?,?,?,?,?,?)", (pid, dst, batch["batchno"], req.mdate, part, part, batch["price"], num))
    a["qty"] = max(0, a["qty"] - qty)
    b["qty"] += qty
    b["price"] = price
    for wid, direction in ((src, -1), (dst, 1)):
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) "
                  "VALUES(?,'库存调拨',?,?,?,?,?,?,?)", (num, pid, wid, qty, price, direction, operator, req.mdate))
    total = round(qty * price, 2)
    line = c.execute("INSERT INTO misc_stock_items(num,pid,pcode,pname,qty,price,total,memo) "
                     "SELECT ?,?,p.code,p.name,?,?,?,? FROM products p WHERE p.id=?",
                     (num, pid, qty, price, total, item.memo, pid))
    if line.rowcount != 1:
        raise HTTPException(400, "调拨商品不存在")
    return total


def _signature(c, num, before, method):
    # 只允许原明细和当前余额均吻合的末笔调拨撤销，不能拿后来补入的库存抵账。
    digest = hashlib.sha256(json.dumps([before, method], sort_keys=True).encode())
    for sql in (
        "SELECT num,mdate,wid_from,wid_to,total FROM misc_stock WHERE num=?",
        "SELECT id,pid,qty,price,total FROM misc_stock_items WHERE num=? ORDER BY id",
        "SELECT m.id,m.pid,m.wid,m.qty,m.price,m.direction,m.btype,m.mdate,s.qty AS balance,s.cost,s.price AS last_price,"
        "(SELECT MAX(id) FROM stock_moves WHERE pid=m.pid AND wid=m.wid) AS latest "
        "FROM stock_moves m JOIN stock s ON s.pid=m.pid AND s.wid=m.wid WHERE m.billnum=? ORDER BY m.id",
        "SELECT b.*,m.qty FROM batch_moves m JOIN inv_batches b ON b.id=m.batch_id WHERE m.billnum=? ORDER BY m.id",
        "SELECT l.*,m.qty FROM cost_moves m JOIN cost_layers l ON l.id=m.layer_id WHERE m.billnum=? ORDER BY l.id,m.qty",
        "SELECT * FROM inv_batches WHERE billnum=? ORDER BY id",
        "SELECT * FROM cost_layers WHERE billnum=? ORDER BY id",
    ):
        digest.update(json.dumps([dict(r) for r in c.execute(sql, (num,))], sort_keys=True).encode())
    return digest.hexdigest()


def post(c, num, req, method, operator):
    src, dst = req.wid_from, req.wid_to
    if c.execute("SELECT COUNT(*) FROM warehouses WHERE id IN (?,?) AND COALESCE(stop,0)=0",
                 (src, dst)).fetchone()[0] != 2:
        raise HTTPException(400, "仓库不存在或已停用")
    required = defaultdict(list)
    for item in req.items:
        if not math.isfinite(item.qty) or item.qty <= 0:
            raise HTTPException(400, "调拨数量必须大于零")
        required[item.pid].append(item.qty)
    stock = _lock(c, required, src, dst, True)
    for pid, amounts in required.items():
        if math.fsum(amounts) > stock[pid, src]["qty"]:
            raise HTTPException(400, f"调出仓库库存不足 (商品ID {pid})")
    before = [[pid, wid, s["qty"], s["price"], s["cost"]] for (pid, wid), s in stock.items()]
    total = math.fsum(_move(c, num, req, i, stock, method, operator) for i in req.items)
    for (pid, wid), s in stock.items():
        c.execute("UPDATE stock SET qty=?,price=?,cost=? WHERE pid=? AND wid=?",
                  (s["qty"], s["price"], s["cost"], pid, wid))
    c.execute("INSERT INTO misc_stock(num,mdate,btype,wid,wid_from,wid_to,reason,total,operator,audit) "
              "VALUES(?,?,'调拨',?,?,?,?,?,?,'待审核')", (num, req.mdate, src, src, dst, req.memo, round(total, 2), operator))
    state = dict(before=before, signature=_signature(c, num, before, method))
    c.execute("UPDATE misc_stock SET transfer_state=? WHERE num=?", (json.dumps(state), num))


def reverse(c, head, method):
    num, src, dst = head["num"], head["wid_from"], head["wid_to"]
    if head["btype"] != "调拨" or not num.startswith("DB") or (head["audit"] or "待审核") != "待审核":
        raise HTTPException(409, "请检查调拨单类型并先反审")
    if not head["transfer_state"]:
        raise HTTPException(409, "旧调拨单无成本回冲记录，请先核对库存")
    try:
        state = json.loads(head["transfer_state"])
        before, expected = state["before"], state["signature"]
        pids = {row[0] for row in before}
        if not pids or len(before) != len(pids) * 2 or any(len(row) != 5 for row in before):
            raise ValueError
    except (ValueError, KeyError, TypeError, IndexError):
        raise HTTPException(409, "调拨回冲记录损坏，请先核对库存") from None
    _lock(c, pids, src, dst, False)
    if _signature(c, num, before, method) != expected:
        raise HTTPException(409, "调拨后有其他业务或原记录不符，请先核对并撤销后续业务")
    for table, moves, key in (("inv_batches", "batch_moves", "batch_id"), ("cost_layers", "cost_moves", "layer_id")):
        for m in c.execute(f"SELECT {key},SUM(qty) AS qty FROM {moves} WHERE billnum=? GROUP BY {key}", (num,)):
            c.execute(f"UPDATE {table} SET qty_remain=qty_remain+? WHERE id=? AND wid=?", (m["qty"], m[key], src))
        c.execute(f"DELETE FROM {moves} WHERE billnum=?", (num,))
        c.execute(f"DELETE FROM {table} WHERE billnum=? AND wid=?", (num, dst))
    for pid, wid, qty, price, cost in before:
        c.execute("UPDATE stock SET qty=?,price=?,cost=? WHERE pid=? AND wid=?", (qty, price, cost, pid, wid))


def valuation_sql(method):
    # 聚合每一层的剩余金额，缺少成本层的旧库存部分与 cost_out 使用一致的兜底单价。
    if method == "fifo":
        join = (" LEFT JOIN (SELECT pid,wid,SUM(qty_remain) AS qty,SUM(qty_remain*unit_cost) AS amount "
                "FROM cost_layers WHERE qty_remain>0 GROUP BY pid,wid) l ON l.pid=s.pid AND l.wid=s.wid ")
        amount = ("COALESCE(l.amount,0) + CASE WHEN s.qty>COALESCE(l.qty,0) "
                  "THEN (s.qty-COALESCE(l.qty,0))*COALESCE(s.cost,0) ELSE 0 END")
    else:
        join, amount = "", "s.qty*COALESCE(s.cost,0)"
    return "(" + amount + ")", join


def total(c, method):
    amount, join = valuation_sql(method)
    return round(c.execute(f"SELECT COALESCE(SUM({amount}),0) FROM stock s "
                           "JOIN products p ON p.id=s.pid JOIN warehouses w ON w.id=s.wid "
                           + join + " WHERE s.qty<>0").fetchone()[0], 2)


def valuation(c, method):
    amount, join = valuation_sql(method)
    rows = [dict(r) for r in c.execute(
        f"SELECT p.code,p.name,w.name AS warehouse,s.qty,{amount} AS amount "
        "FROM stock s JOIN products p ON s.pid=p.id JOIN warehouses w ON s.wid=w.id "
        + join + " WHERE s.qty<>0 ORDER BY amount DESC")]
    for row in rows:
        row["cost"] = row["amount"] / row["qty"]
    return {"method": method, "rows": rows, "total": round(math.fsum(r["amount"] for r in rows), 2)}
