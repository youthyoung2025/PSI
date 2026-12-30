"""盘点、调整和购销退货共用进销存过账逻辑。调用者持有期间锁并统一提交。"""
import hashlib
import json
from collections import defaultdict

from fastapi import HTTPException

import catalog_guard as catalog
from amounts import check, line, money_sum, ratio
from quantities import qadd, qsum

SYNC_DDL = [
    "CREATE TABLE IF NOT EXISTS inventory_reversals(billnum TEXT PRIMARY KEY, state TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_inventory_layers_stock ON cost_layers(pid,wid)",
]


def _conflict():
    raise HTTPException(409, "库存、批次或成本记录不符，请先核对原单及后续业务")


def verify_cost_change(c, target):
    """调用方持有计价方法的独占锁。无实物批号的期初也可能含有独立成本。"""
    if c.execute('SELECT 1 FROM inv_batches WHERE qty_remain>0 LIMIT 1').fetchone():
        raise HTTPException(409, '存在未耗尽的入库批次，直接切换会使库存估值与成本层不符，请先核对和结清批次')
    if c.execute("""
        SELECT 1 FROM cost_layers WHERE qty_remain IS NULL OR qty_remain<0 OR cost_amount<0
        OR (qty_remain=0 AND cost_amount>0)
        OR (qty_remain>0 AND (?='moving' OR COALESCE(billnum,'')<>'' OR unit_cost IS NULL OR unit_cost<0))
        LIMIT 1""", (target,)).fetchone():
        raise HTTPException(409, '存在未结清或异常的成本层，请先核对库存成本')
    if target != 'fifo':
        return
    if c.execute('SELECT 1 FROM stock WHERE cost_amount IS NOT NULL AND (qty<>0 OR cost_amount<>0) LIMIT 1').fetchone():
        raise HTTPException(409, '存在未结清的移动平均成本，请先核对库存金额')
    # 兼容旧账预录的 FIFO 期初层，不能让不同商品或仓库的差额相互抵销。
    if c.execute("""
        SELECT 1 FROM (
            SELECT pid,wid,jxc_sum(qty_remain) AS qty,
                   jxc_sum(COALESCE(cost_amount,jxc_mul(qty_remain,unit_cost))) AS amount
            FROM cost_layers WHERE qty_remain>0 GROUP BY pid,wid
        ) l LEFT JOIN stock s ON s.pid=l.pid AND s.wid=l.wid
        WHERE s.qty IS NULL OR s.qty<>l.qty OR jxc_mul(s.qty,COALESCE(s.cost,0))<>l.amount LIMIT 1""").fetchone():
        raise HTTPException(409, '期初成本层与库存数量或金额不一致，请核对后再切换')


def _stock(c, pid, wid):
    row = c.execute("SELECT qty,price,cost,cost_amount FROM stock WHERE pid=? AND wid=?" +
                    (" FOR UPDATE" if c._is_pg else ""), (pid, wid)).fetchone()
    if not row or row["qty"] is None or row["qty"] < 0 or (row["cost"] or 0) < 0 or (row["cost_amount"] or 0) < 0:
        _conflict()
    return dict(row)


def verify_balance(c, pid, wid, row, method):
    """无批次期初库存允许按原成本处理，但已登记的批次/成本层不得超过实存。"""
    value = row["cost_amount"]
    # 移动平均售罄后保留金额 0。切到 FIFO 时该空行仍可正常入库，无须改写旧回冲快照。
    if value is not None and ((method != "moving" and row["qty"]) or (not row["qty"] and value)
                              or (row["qty"] and ratio(value, row["qty"]) != row["cost"]
                                  and line(row["qty"], row["cost"]) != value)):
        _conflict()
    totals = []
    for table in ("inv_batches", "cost_layers"):
        invalid = "qty_remain IS NULL OR qty_remain<0"
        if table == "inv_batches":
            invalid += " OR qty_in IS NULL OR qty_remain>qty_in"
        else:
            invalid += " OR unit_cost IS NULL OR unit_cost<0 OR cost_amount<0 OR (qty_remain=0 AND cost_amount>0)"
        if c.execute(f"SELECT 1 FROM {table} WHERE pid=? AND wid=? AND ({invalid}) LIMIT 1", (pid, wid)).fetchone():
            _conflict()
        totals.append(qsum(r[0] for r in c.execute(
            f"SELECT qty_remain FROM {table} WHERE pid=? AND wid=? AND qty_remain>0", (pid, wid))))
    batches, layers = totals
    if batches > row["qty"] or layers > row["qty"] or (method != "fifo" and layers):
        _conflict()
    if method == "fifo" and layers != batches:
        # 历史期初可只有成本层，没有来源单号或供应商批号。
        opening_layers = qsum(r[0] for r in c.execute(
            "SELECT qty_remain FROM cost_layers WHERE pid=? AND wid=? AND qty_remain>0 "
            "AND COALESCE(billnum,'')=''", (pid, wid)))
        if not opening_layers or qadd(layers, -opening_layers) != batches:
            _conflict()
    if batches < row["qty"]:
        # 没有完整流水的旧期初允许保留差额。已有流水却缺少对应明细时不以新成本填补。
        recorded = qsum(r["qty"] * r["direction"] for r in c.execute(
            "SELECT qty,direction FROM stock_moves WHERE pid=? AND wid=?", (pid, wid)))
        if recorded > batches:
            # 升级时标识的旧期初可以没有批号。后续入库仍必须有来源批次。
            opening = c.execute(
                "SELECT qty,price FROM stock_moves WHERE pid=? AND wid=? AND legacy_opening=1 "
                "AND btype='期初库存' AND direction=1 AND billnum=?", (pid, wid, 'QC' + str(pid))).fetchone()
            if not opening:
                # 仅在离线对账通过的 2.9.0 数量账中，标记 2 的旧流水净额构成无批次余额上限。
                legacy = qsum(r[0] * r[1] for r in c.execute(
                    "SELECT qty,direction FROM stock_moves WHERE pid=? AND wid=? AND legacy_opening=2",
                    (pid, wid)))
                limit = legacy
            else:
                limit = opening["qty"]
            if (recorded != row["qty"] or qadd(recorded, -batches) > limit
                    or c.execute("SELECT 1 FROM stock_moves m WHERE m.pid=? AND m.wid=? AND m.direction=1 "
                                 "AND m.legacy_opening=0 AND NOT EXISTS (SELECT 1 FROM inv_batches b "
                                 "WHERE b.billnum=m.billnum AND b.pid=m.pid AND b.wid=m.wid) LIMIT 1",
                                 (pid, wid)).fetchone()):
                _conflict()
            if opening and opening["price"] and not row["cost"]:
                raise HTTPException(409, f"商品 {pid} 旧期初有单价但账面成本为零，请先核对并确认库存成本")
        return qadd(row["qty"], -recorded)
    return 0


class Inventory:
    def __init__(self, c, num, wid, day, operator, pids, method, stock_add, cost_in, cost_out, batch_in, batch_out):
        self.c, self.num, self.wid, self.day, self.operator = c, num, wid, day, operator
        self.method, self.stock_add = method, stock_add
        self.cost_in, self.cost_out = cost_in, cost_out
        self.batch_in, self.batch_out = batch_in, batch_out
        self.before, self.opening, self.changed, self.sequence = {}, {}, set(), 0
        self.materials = []
        catalog.warehouses(c, wid)
        products = catalog.products(c, pids, active=False)
        for pid in sorted(products):
            c.execute("INSERT INTO stock(pid,wid,qty,price,cost) VALUES(?,?,0,0,0) "
                      "ON CONFLICT(pid,wid) DO NOTHING", (pid, wid))
            row = _stock(c, pid, wid)
            self.opening[pid] = verify_balance(c, pid, wid, row, method)
            self.before[pid] = row

    def move(self, pid, delta, kind, trade_price=None, *, unit_cost=None, return_amount=None):
        c, wid, num, cur = self.c, self.wid, self.num, self.c.cursor()
        before = self.before[pid]
        qty = check(abs(delta))
        self.changed.add(pid)
        self.sequence += 1
        batch = ""
        if delta > 0:
            # 没有关联原销售单时沿用仓库成本，零库存且无成本时按商品档案进价。
            unit = unit_cost if unit_cost is not None else before["cost"] or 0
            if unit_cost is None and not before["qty"] and not unit:
                unit = c.execute("SELECT price_in FROM products WHERE id=?", (pid,)).fetchone()[0] or 0
            unit = check(unit)
            if unit < 0:
                _conflict()
            amount = line(qty, unit) if return_amount is None else check(return_amount)
            if return_amount is not None and (kind != '生产退料' or amount < 0 or unit != ratio(amount, qty)):
                _conflict()
            self.stock_add(c, pid, wid, qty, before["price"], 1, tracked=True)
            self.cost_in(cur, c, pid, wid, qty, unit, num, self.day, exact_amount=return_amount)
            batch = self.batch_in(cur, c, pid, wid, qty, unit, num, self.day, f"{num}-{self.sequence}")
        else:
            unit, amount = self.cost_out(cur, c, pid, wid, qty, num, self.day, with_amount=True)
            self.batch_out(cur, c, pid, wid, qty, num)
            self.stock_add(c, pid, wid, qty, before["price"], -1, tracked=True)
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) "
                  "VALUES(?,?,?,?,?,?,?,?,?)", (num, kind, pid, wid, qty, unit if trade_price is None else trade_price,
                                                1 if delta > 0 else -1, self.operator, self.day))
        if kind in ('生产领料', '生产退料'):
            self.materials.append([pid, delta, unit, amount])
        return unit, amount, batch

    def save(self):
        rows = [[pid, self.before[pid], _stock(self.c, pid, self.wid), self.opening[pid]]
                for pid in sorted(self.changed)]
        state = dict(rows=rows, signature=_signature(self.c, self.num, rows, self.method))
        if self.materials:
            # 批次余量会被后续单据改变。另存每行原始结转额，退料不依赖当前余量或截断后的均价。
            state['materials'] = self.materials
            state['material_proof'] = _material_proof(self.num, self.wid, state)
        self.c.execute("INSERT INTO inventory_reversals(billnum,state) VALUES(?,?)",
                       (self.num, json.dumps(state, allow_nan=False)))


def _material_proof(num, wid, state):
    fields = [num, wid, state['signature'], state['rows'], state['materials']]
    return hashlib.sha256(json.dumps(fields, sort_keys=True, allow_nan=False).encode()).hexdigest()


def material_lines(num, wid, state):
    if 'materials' not in state and 'material_proof' not in state:
        return None
    if state['material_proof'] != _material_proof(num, wid, state):
        raise ValueError
    return state['materials']


def _signature(c, num, rows, method):
    # 包括被扣减的原批次、原成本层及余额，防止后续补货掩盖被挪用的数量。
    digest = hashlib.sha256(json.dumps([rows, method], sort_keys=True).encode())
    table, partner = ("sale", "customer") if num.startswith("CT") else ("purchase", "supplier")
    for sql in (
        f"SELECT num,wid,mdate,total,{partner} FROM {table}_orders WHERE num=?",
        f"SELECT id,pid,qty,price,total,cost_amount,batchno FROM {table}_items WHERE num=? ORDER BY id",
        "SELECT id,btype,pid,wid,qty,price,direction,mdate FROM stock_moves WHERE billnum=? ORDER BY id",
        "SELECT * FROM inv_batches WHERE billnum=? ORDER BY id",
        "SELECT * FROM cost_layers WHERE billnum=? ORDER BY id",
        "SELECT m.id AS mid,m.pid AS mpid,m.batch_id,m.qty,b.* FROM batch_moves m LEFT JOIN inv_batches b "
        "ON b.id=m.batch_id WHERE m.billnum=? ORDER BY m.id",
        "SELECT m.layer_id,m.pid AS mpid,m.wid AS mwid,m.qty,m.cost_amount AS amount,l.* "
        "FROM cost_moves m LEFT JOIN cost_layers l ON l.id=m.layer_id WHERE m.billnum=? "
        "ORDER BY m.layer_id,m.qty,m.cost_amount",
    ):
        digest.update(b"|")
        for row in c.execute(sql, (num,)):
            digest.update(json.dumps(dict(row), sort_keys=True).encode())
    return digest.hexdigest()


def _restore_layers(c, num, wid):
    for table, moves, key in (("inv_batches", "batch_moves", "batch_id"), ("cost_layers", "cost_moves", "layer_id")):
        grouped = defaultdict(list)
        for move in c.execute(f"SELECT * FROM {moves} WHERE billnum=?", (num,)):
            grouped[move[key]].append(move)
        for record, parts in sorted(grouped.items()):
            row = c.execute(f"SELECT * FROM {table} WHERE id=? AND wid=?" +
                            (" FOR UPDATE" if c._is_pg else ""), (record, wid)).fetchone()
            if not row:
                _conflict()
            qty = qsum([row["qty_remain"], *(p["qty"] for p in parts)])
            if table == "inv_batches":
                if qty > row["qty_in"]:
                    _conflict()
                c.execute("UPDATE inv_batches SET qty_remain=? WHERE id=?", (qty, record))
            else:
                amount = row["cost_amount"]
                if amount is None:
                    amount = line(row["qty_remain"], row["unit_cost"])
                total = money_sum(amount, *(p["cost_amount"] for p in parts))
                c.execute("UPDATE cost_layers SET qty_remain=?,cost_amount=? WHERE id=?", (qty, total, record))
        c.execute(f"DELETE FROM {moves} WHERE billnum=?", (num,))
        c.execute(f"DELETE FROM {table} WHERE billnum=? AND wid=?", (num, wid))


def reverse(c, head, method):
    if (head["audit"] or "待审核") != "待审核":
        raise HTTPException(409, "请先反审或撤回审批")
    reverse_posting(c, head["num"], head["wid"], method)


def reverse_posting(c, num, wid, method):
    """调用方已锁定原单并校验本次反审或撤销操作。"""
    stored = c.execute("SELECT state FROM inventory_reversals WHERE billnum=?", (num,)).fetchone()
    if not stored:
        raise HTTPException(409, "旧单据缺少批次和成本回冲记录，请先核对库存")
    try:
        state = json.loads(stored[0])
        rows, signature = state["rows"], state["signature"]
        if not isinstance(rows, list) or any(len(r) != 4 or type(r[0]) is not int for r in rows):
            _conflict()
        material_lines(num, wid, state)
    except (ValueError, TypeError, KeyError):
        _conflict()
    balances = {pid: _stock(c, pid, wid) for pid, *_ in rows}
    if signature != _signature(c, num, rows, method):
        _conflict()
    for pid, before, after, opening in rows:
        current = balances[pid]
        current_opening = verify_balance(c, pid, wid, current, method)
        if num.startswith("PD"):
            last = c.execute("SELECT billnum FROM stock_moves WHERE pid=? AND wid=? ORDER BY id DESC LIMIT 1",
                             (pid, wid)).fetchone()
            if not last or last[0] != num or current != after:
                _conflict()
        if current != after:
            # 相同单价的独立退货可以交错撤销。成本有变化时必须先撤销后续单据。
            if (current_opening != opening or current["price"] != after["price"] or
                    not current["cost"] == after["cost"] == before["cost"]):
                _conflict()
            qty = qsum([current["qty"], before["qty"], -after["qty"]])
            if qty < 0:
                _conflict()
            if method == "moving":
                old = before["cost_amount"]
                if old is None:
                    old = line(before["qty"], before["cost"])
                if current["cost_amount"] is None or after["cost_amount"] is None:
                    _conflict()
                amount = money_sum(current["cost_amount"], old, -after["cost_amount"])
                if amount < 0 or (not qty and amount) or (qty and ratio(amount, qty) != current["cost"]):
                    _conflict()
                before["cost_amount"] = amount
            before["qty"] = qty
        c.execute("UPDATE stock SET qty=?,price=?,cost=?,cost_amount=? WHERE pid=? AND wid=?",
                  (before["qty"], before["price"], before["cost"], before["cost_amount"], pid, wid))
    _restore_layers(c, num, wid)
    c.execute("DELETE FROM stock_moves WHERE billnum=?", (num,))
    for pid, before, _, opening in rows:
        if verify_balance(c, pid, wid, before, method) != opening:
            _conflict()
    c.execute("DELETE FROM inventory_reversals WHERE billnum=?", (num,))
