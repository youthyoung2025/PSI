"""验证调拨过账、回冲与估值。沿用项目隔离库，每例商品 2 期初为空。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest
from test_workflows import delete_bill, edit_bill

DAY = date.today().isoformat()


def post(client, path, **payload):
    response = client.post("/api/" + path, json=payload)
    assert response.is_success, response.text
    return response.json()


@pytest.fixture
def books(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("INSERT INTO customers(name) VALUES ('C')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.commit()
    return client, server


def buy(client, wid, qty, price, lot):
    return post(client, "purchase", mdate=DAY, supplier="S", wid=wid,
                items=[dict(pid=2, qty=qty, price=price, batchno=lot)])["num"]


def move(*quantities, pid=2):
    return dict(mdate=DAY, wid_from=1, wid_to=2, items=[dict(pid=pid, qty=q) for q in quantities])


def values(client):
    resp = client.get("/api/cost/valuation")
    assert resp.status_code == 200
    return {r["warehouse"]: r["amount"] for r in resp.json()["rows"] if r["code"] == "B"}


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_existing_warehouse_and_reverse(books, method):
    client, server = books
    post(client, "cost_method", method=method)
    buy(client, 1, 4, 10, "A")
    buy(client, 1, 6, 20, "B")
    buy(client, 2, 2, 40, "C")
    before = values(client)
    assert before == {"总仓库": 160, "Second": 80}
    num = post(client, "transfer", **move(3, 2))["num"]
    url = "/api/miscq/" + num
    change = 60 if method == "fifo" else 80
    assert values(client) == {"总仓库": 160 - change, "Second": 80 + change}
    with closing(server.db()) as c:
        batches = c.execute("SELECT batchno,SUM(qty_remain) AS remain FROM inv_batches WHERE wid=2 GROUP BY batchno")
        assert {r[0]: r[1] for r in batches} == {"A": 4, "B": 1, "C": 2}
        assert server.transfer_cost.total(c, method) == 240
    post(client, f"miscq/{num}/audit", status="已审核")
    assert client.delete(url).status_code == 409
    post(client, f"miscq/{num}/audit", status="待审核")
    assert client.delete(url).is_success
    assert values(client) == before
    with closing(server.db()) as c:
        for table in ("inv_batches", "cost_layers", "batch_moves", "cost_moves", "stock_moves"):
            assert c.execute(f"SELECT COUNT(*) FROM {table} WHERE billnum=?", (num,)).fetchone()[0] == 0
        assert c.execute("SELECT SUM(qty_remain) FROM inv_batches WHERE wid=1").fetchone()[0] == 10
    assert client.delete(url).status_code == 404


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_new_warehouse_sale_blocks_reversal(books, method):
    client, server = books
    post(client, "cost_method", method=method)
    buy(client, 1, 10, 12, "A")
    num = post(client, "transfer", **move(4))["num"]
    assert values(client) == {"总仓库": 72, "Second": 48}
    post(client, "sale", mdate=DAY, customer="C", wid=2, items=[dict(pid=2, qty=1, price=15)])
    with closing(server.db()) as c:
        assert c.execute("SELECT cost FROM sale_items").fetchone()[0] == 12
    buy(client, 2, 1, 12, "D")
    assert client.delete("/api/miscq/" + num).status_code == 409
    assert values(client) == {"总仓库": 72, "Second": 48}


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("undo", ["delete", "change_warehouse"])
def test_undone_sale_no_longer_blocks_transfer_reversal(books, method, undo):
    client, _ = books
    post(client, "cost_method", method=method)
    buy(client, 1, 10, 12, "A")
    tid = post(client, "transfer", **move(4))["num"]
    route = "/api/miscq/" + tid
    sale = post(client, "sale", mdate=DAY, customer="C", wid=2, items=[dict(pid=2, qty=2, price=15)])
    assert client.delete(route).status_code == 409
    assert values(client) == {"总仓库": 72, "Second": 24}
    url = "/api/sale/" + sale["num"]
    if undo == "change_warehouse":
        # Move the sale to an unrelated warehouse without consuming either side of the transfer.
        post(client, "warehouses", name="Third")
        buy(client, 3, 2, 7, "B")
        edit_bill(client, url, json=dict(mdate=DAY, customer="C", wid=3,
                                         items=[dict(pid=2, qty=1, price=18)])).raise_for_status()
    else:
        delete_bill(client, url).raise_for_status()
    assert values(client)["Second"] == 48
    result = client.delete(route)
    assert result.is_success, result.text
    assert values(client)["总仓库"] == 120 and values(client).get("Second", 0) == 0
    if undo == "change_warehouse":
        assert values(client)["Third"] == 7


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("undo", ["delete", "change_warehouse"])
def test_transfer_survives_later_purchase_reversal(books, method, undo):
    client, _ = books
    post(client, "cost_method", method=method)
    buy(client, 1, 10, 12, "A")
    tid = post(client, "transfer", **move(4))["num"]
    route = "/api/miscq/" + tid
    url = "/api/purchase/" + buy(client, 2, 2, 15, "B")
    assert client.delete(route).status_code == 409
    assert values(client) == {"总仓库": 72, "Second": 78}
    if undo == "change_warehouse":
        post(client, "warehouses", name="Third")
        edit_bill(client, url, json=dict(mdate=DAY, supplier="S", wid=3,
                                         items=[dict(pid=2, qty=1, price=18)])).raise_for_status()
    else:
        delete_bill(client, url).raise_for_status()
    assert values(client)["Second"] == 48
    client.delete(route).raise_for_status()
    assert values(client)["总仓库"] == 120 and values(client).get("Second", 0) == 0
    if undo == "change_warehouse":
        assert values(client)["Third"] == 18


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_older_purchase_cannot_overwrite_newer_transfer_price(books, method):
    client, server = books
    post(client, "cost_method", method=method)
    buy(client, 1, 10, 12, "A")
    earlier = buy(client, 2, 2, 15, "B")
    post(client, "transfer", **move(4))
    delete_bill(client, "/api/purchase/" + earlier).raise_for_status()
    assert values(client) == {"总仓库": 72, "Second": 48}
    with closing(server.db()) as c:
        assert c.execute("SELECT price FROM stock WHERE pid=2 AND wid=2").fetchone()[0] == 12


def test_fifo_purchase_undo_preserves_transfer_fallback_unit(books):
    client, server = books
    post(client, "cost_method", method="fifo")
    buy(client, 1, 3, 12, "A")
    buy(client, 2, 2, 7, "B")
    transfer = post(client, "transfer", **move(2))["num"]
    purchase = buy(client, 2, 1, 21, "C")
    delete_bill(client, "/api/purchase/" + purchase).raise_for_status()
    with closing(server.db()) as c:
        row = c.execute("SELECT price,cost FROM stock WHERE pid=2 AND wid=2").fetchone()
        assert (row["price"], row["cost"]) == (12, 7)
    client.delete("/api/miscq/" + transfer).raise_for_status()
    assert values(client) == {"总仓库": 36, "Second": 14}


def test_fifo_unlayered_opening_and_incomplete_history(books):
    client, server = books
    post(client, "cost_method", method="fifo")
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET cost=7 WHERE pid=1")
        c.commit()
    num = post(client, "transfer", **move(4, pid=1))["num"]
    assert client.get("/api/cost/valuation").json()["total"] == 70
    with closing(server.db()) as c:
        assert c.execute("SELECT qty_remain*unit_cost FROM cost_layers WHERE wid=2").fetchone()[0] == 28
        c.execute("UPDATE misc_stock SET transfer_state=NULL")
        c.commit()
    assert client.delete("/api/miscq/" + num).status_code == 409
    assert client.get("/api/cost/valuation").json()["total"] == 70


def test_closed_month_and_concurrent_overdraw(books):
    client, server = books
    buy(client, 1, 10, 10, "X")
    start = Barrier(2)

    def submit(_):
        start.wait(timeout=15)
        return client.post("/api/transfer", json=move(4, 2)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 400]
    assert values(client) == {"总仓库": 40, "Second": 60}
    with closing(server.db()) as c:
        num = c.execute("SELECT num FROM misc_stock WHERE btype='调拨'").fetchone()[0]
    post(client, "month_close/" + DAY[:7])
    assert client.delete("/api/miscq/" + num).status_code == 409
    assert client.post("/api/transfer", json=move(1)).status_code == 409


def test_incomplete_outgoing_layer_history_prevents_reversal(books):
    client, server = books
    post(client, "cost_method", method="fifo")
    buy(client, 1, 10, 5, "A")
    num = post(client, "transfer", **move(4))["num"]
    url = "/api/miscq/" + num
    assert "transfer_state" not in client.get(url).json()["head"]
    with closing(server.db()) as c:
        c.execute("DELETE FROM cost_moves WHERE billnum=?", (num,))
        c.commit()
    assert client.delete(url).status_code == 409
    assert values(client) == {"总仓库": 30, "Second": 20}
