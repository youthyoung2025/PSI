"""Compare inventory value and supplier settlement across mobile returns and desktop closing."""
from contextlib import closing

import pytest

from amounts import money_sum
from test_inventory_sync import balances, bill, item, post, DAY
from test_mobile_web import mobile


MONTH = DAY[:7]


@pytest.mark.parametrize("method,cost", [("moving", 16), ("fifo", 10)])
@pytest.mark.parametrize("price", [0, 2, 9, 8.1234567891, None])
def test_purchase_return_reconciles_stock_payable_and_reclose(app, method, cost, price):
    client, server = app
    post(client, "cost_method", method=method)
    client.post("/api/suppliers", json=dict(name="S")).raise_for_status()
    bill(client, "purchase", item(4, 5))
    bill(client, "purchase", item(6, 10))
    assert balances(app)[:2] == (10, 80)
    price = price if price is not None else cost / 2
    refund = money_sum(price, price)
    payload = dict(wid=1, partner="S", mdate=DAY, items=[item(1, price), item(1, price)])
    num = client.post("/api/purchase_return", json=payload, headers=mobile(client)).json()["num"]
    assert balances(app)[:2] == (8, 80 - cost)
    with closing(server.db()) as c:
        assert c.execute("SELECT money FROM suppliers WHERE name='S'").fetchone()[0] == money_sum(80, -refund)
    for _ in range(2):
        post(client, "month_close/" + MONTH)
        ledger = client.get("/api/ledger/" + MONTH).json()
        assert ledger["balanced"]
        net = {r["acct"]: money_sum(r["debit"], -r["credit"]) for r in ledger["rows"]}
        assert net["应付账款"] == money_sum(refund, -80)
        assert net["库存商品"] == 80 - cost
        assert net.get("采购退货价差", 0) == money_sum(cost, -refund)
        with closing(server.db()) as c:
            assert not c.execute("SELECT 1 FROM vouchers WHERE amount<=0").fetchone()
        assert client.delete("/api/purchase_return/" + num).status_code == 409
        post(client, "period_reopen/" + MONTH)
    client.delete("/api/purchase_return/" + num).raise_for_status()
    assert balances(app)[:2] == (10, 80)
    with closing(server.db()) as c:
        assert c.execute("SELECT money FROM suppliers WHERE name='S'").fetchone()[0] == 80
        assert not c.execute("SELECT 1 FROM vouchers").fetchone()


@pytest.mark.parametrize("kind,table", [("purchase_return", "sale_items"), ("sale_return", "purchase_items")])
@pytest.mark.parametrize("missing", ["partial", "all", "negative", "settlement"])
def test_damaged_tracked_return_cannot_close(app, kind, table, missing):
    client, server = app
    bill(client, "purchase", item(4, 5))
    num = bill(client, kind, item(1, 7), item(1, 6))
    with closing(server.db()) as c:
        sql = f"UPDATE {table} SET cost_amount=? WHERE num=?"
        if missing == "partial":
            sql += f" AND id=(SELECT MIN(id) FROM {table} WHERE num=?)"
            c.execute(sql, (None, num, num))
        elif missing == "settlement":
            c.execute(f"UPDATE {table} SET total=0 WHERE num=?", (num,))
        else:
            c.execute(sql, (-1 if missing == "negative" else None, num))
        c.commit()
    assert client.post("/api/month_close/" + MONTH).status_code == 409
    with closing(server.db()) as c:
        assert not c.execute("SELECT 1 FROM vouchers").fetchone()
        assert not c.execute("SELECT 1 FROM periods").fetchone()


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_close_uses_original_return_cost_after_later_movements(app, method):
    client, server = app
    post(client, "cost_method", method=method)
    bill(client, "purchase", item(4, 5))
    num = bill(client, "sale_return", item(1, 0), item(1, 0))
    bill(client, "sale", item(6, 9))
    assert balances(app)[:2] == (0, 0)
    post(client, "month_close/" + MONTH)
    with closing(server.db()) as c:
        assert c.execute("SELECT amount FROM vouchers WHERE srcnum=? AND source='退货成本'", (num,)).fetchone()[0] == 10
    net = {r["acct"]: money_sum(r["debit"], -r["credit"]) for r in client.get("/api/ledger/" + MONTH).json()["rows"]}
    assert net["库存商品"] == 0
    assert net["主营业务成本"] == 20


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_close_does_not_multiply_a_truncated_return_cost(app, method):
    client, _ = app
    post(client, "cost_method", method=method)
    bill(client, "purchase", item(1, 0), item(2, 0.5))
    bill(client, "purchase_return", item(3, 0))
    assert balances(app)[:2] == (0, 0)
    post(client, "month_close/" + MONTH)
    net = {r["acct"]: money_sum(r["debit"], -r["credit"]) for r in client.get("/api/ledger/" + MONTH).json()["rows"]}
    assert net["库存商品"] == 0
    assert net["采购退货价差"] == 1


def test_legacy_return_without_a_cost_snapshot_keeps_old_basis(app):
    client, server = app
    bill(client, "purchase", item(4, 5))
    num = bill(client, "purchase_return", item(1, 7))
    with closing(server.db()) as c:
        c.execute("UPDATE sale_items SET cost_amount=NULL WHERE num=?", (num,))
        c.execute("DELETE FROM inventory_reversals WHERE billnum=?", (num,))
        c.commit()
    post(client, "month_close/" + MONTH)
    with closing(server.db()) as c:
        rows = [(r[0], r[1], r[2]) for r in c.execute("SELECT debit_acct,credit_acct,amount FROM vouchers WHERE srcnum=?", (num,))]
        assert rows == [("应付账款", "库存商品", 7)]


@pytest.mark.parametrize("kind,table", [("purchase_return", "sale"), ("sale_return", "purchase")])
@pytest.mark.parametrize("damage", ["zero_line", "null_line", "negative_total", "wrong_cost", "missing_move", "wrong_move"])
def test_return_with_matching_total_but_inconsistent_posting(app, kind, table, damage):
    client, server = app
    bill(client, "purchase", item(4, 5))
    num = bill(client, kind, item(1, 7), item(1, 0))
    with closing(server.db()) as c:
        if damage == "zero_line":
            c.execute(f"DELETE FROM {table}_items WHERE num=? AND price=0", (num,))
        elif damage == "null_line":
            c.execute(f"UPDATE {table}_items SET total=NULL WHERE num=? AND price=0", (num,))
        elif damage == "negative_total":
            c.execute(f"UPDATE {table}_orders SET total=-total WHERE num=?", (num,))
            c.execute(f"UPDATE {table}_items SET total=-total WHERE num=?", (num,))
        elif damage == "wrong_cost":
            c.execute(f"UPDATE {table}_items SET cost_amount=1 WHERE num=? AND price=0", (num,))
        elif damage == "missing_move":
            c.execute("DELETE FROM stock_moves WHERE billnum=? AND price=0", (num,))
        else:
            c.execute("UPDATE stock_moves SET direction=-direction WHERE billnum=? AND price=0", (num,))
        c.commit()
    response = client.post("/api/month_close/" + MONTH)
    assert response.status_code == 409 and num in response.json()["detail"]
    with closing(server.db()) as c:
        assert not c.execute("SELECT 1 FROM vouchers").fetchone()
        assert not c.execute("SELECT 1 FROM periods").fetchone()
