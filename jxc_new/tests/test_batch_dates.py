"""Named sale batches and business-date posting on isolated SQLite / PostgreSQL databases."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from conftest import count_body, misc_headers
from test_trade_session import books
from test_workflows import change_headers, delete_bill, edit_bill, trade


def item(qty, batch="", pid=2):
    return dict(pid=pid, qty=qty, batchno=batch, price=10)


def body(*lines, day="2025-01-01", **fields):
    return dict(mdate=day, wid=1, items=list(lines), **fields)


def submit(client, path, data, method="POST"):
    url = "/api/" + path
    if method == "PUT" and path.startswith(("sale/", "purchase/")):
        response = edit_bill(client, url, json=data)
    else:
        response = client.request(method, url, json=data)
    assert response.status_code == 200, response.text
    return response.json()


def batches(server):
    with closing(server.db()) as c:
        return [(r[0], r[1]) for r in c.execute(
            "SELECT batchno,qty_remain FROM inv_batches WHERE wid=1 AND pid=2 ORDER BY id")]


def stock_documents(server):
    state = books(server)
    with closing(server.db()) as c:
        for table in ("misc_stock", "misc_stock_items", "cost_layers", "products"):
            state[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY 1")]
    return state


@pytest.mark.parametrize("path", [
    "purchase", "sale", "purchase_return", "sale_return", "transfer", "porder/purchase", "porder/sale", "quote",
    "misc/misc_in", "misc/misc_out", "misc/baoyi", "misc/baosun", "misc/scrt", "misc/wailiao", "misc/watui", "misc/wairu",
])
def test_document_identity_and_calendar_day_before_posting(trade, path):
    client, server = trade
    endpoint = "/api/" + path
    doc = body(item(1, pid=1), day="2028-02-29", partner="S" if "purchase" in path else "C", customer="C", supplier="S")
    if path == "transfer":
        doc["wid_from"] = doc.pop("wid")
        doc["wid_to"] = 2
    if path in ("sale", "purchase", "purchase_return", "sale_return"):
        doc["request_id"] = "stock-identity"
    before = stock_documents(server)
    for invalid in (True, "1", 1.0, 1.25, -1, 0, 2**63):
        for key in (("wid_from", "wid_to") if path == "transfer" else ("wid",)):
            assert client.post(endpoint, json=doc | {key: invalid}).status_code == 422
        lines = [*doc["items"], item(1, pid=invalid)]
        assert client.post(endpoint, json=doc | {"items": lines}).status_code == 422
    for invalid in ("2027-02-29", "2028-02-29T00:00", "2028-02-29 ", "2028-2-29"):
        assert client.post(endpoint, json=doc | {"mdate": invalid}).status_code == 400
    assert stock_documents(server) == before
    saved = submit(client, path, doc)
    assert saved["num"]
    if "request_id" in doc:
        assert submit(client, path, doc)["num"] == saved["num"]
    with closing(server.db()) as c:
        for row in c.execute("SELECT pid,wid,mdate FROM stock_moves WHERE billnum=?", (saved["num"],)):
            assert row["pid"] == 1 and row["wid"] in (1, 2) and row["mdate"] == doc["mdate"]


@pytest.mark.parametrize("path", ["sale", "purchase", "misc/misc_in", "misc/misc_out", "misc/baosun"])
def test_document_edit_rejects_wrong_identity_before_reversal(trade, path):
    client, server = trade
    doc = body(item(1, pid=1), customer="C", supplier="S")
    url = f"/api/{path}/" + submit(client, path, doc)["num"]
    headers = misc_headers(client, url) if path.startswith("misc/") else change_headers(client, url, "edit")
    before = stock_documents(server)
    for change, code in [({"mdate": "2025-01-01 00:00"}, 400), ({"wid": True}, 422),
                         ({"items": [item(2, pid=True)]}, 422)]:
        assert client.put(url, json=doc | change, headers=headers).status_code == code
    assert stock_documents(server) == before
    client.put(url, json=doc | {"items": [item(2, pid=1)]}, headers=headers).raise_for_status()


def test_named_batch_rejects_cross_batch_and_rolls_back_edits(app):
    client, server = app
    submit(client, "cost_method", {"method": "fifo"})
    submit(client, "purchase", body(item(2, "A"), item(8, "B"), supplier="S"))
    for lines in ([item(5, "A")], [item(1, "missing")], [item(1, "A"), item(2, "A")]):
        response = client.post("/api/sale", json=body(*lines, customer="C"))
        assert response.status_code == 400 and "批号" in response.json()["detail"]
    assert batches(server) == [("A", 2), ("B", 8)]
    with closing(server.db()) as c:
        for table in ("sale_orders", "sale_items", "batch_moves", "cost_moves"):
            assert c.execute("SELECT COUNT(*) FROM " + table).fetchone()[0] == 0
        assert c.execute("SELECT qty FROM stock WHERE pid=2").fetchone()[0] == 10
    num = submit(client, "sale", body(item(2, "A"), customer="C"))["num"]
    response = edit_bill(client, "/api/sale/" + num, json=body(item(5, "A"), customer="C"))
    assert response.status_code == 400
    assert batches(server) == [("A", 0), ("B", 8)]
    assert client.get("/api/sale/" + num).json()["items"][0]["qty"] == 2
    assert delete_bill(client, "/api/sale/" + num).is_success
    assert batches(server) == [("A", 2), ("B", 8)]


def test_named_batches_precede_auto_and_span_multiple_receipts(app):
    client, server = app
    submit(client, "purchase", body(item(2, "A"), item(8, "B"), supplier="S"))
    submit(client, "purchase", body(item(3, "A"), supplier="S"))
    num = submit(client, "sale", body(item(4), item(2, "A"), item(3, "A"), customer="C"))["num"]
    assert batches(server) == [("A", 0), ("B", 4), ("A", 0)]
    actual = client.get("/api/sale/" + num).json()["batch_moves"]
    assert [(m["pcode"], m["batchno"], m["qty"]) for m in actual] == [("B", "A", 5), ("B", "B", 4)]
    assert delete_bill(client, "/api/sale/" + num).is_success
    assert batches(server) == [("A", 2), ("B", 8), ("A", 3)]


def test_two_sales_cannot_consume_the_same_named_batch(app):
    client, server = app
    submit(client, "purchase", body(item(2, "A"), item(8, "B"), supplier="S"))
    start = Barrier(2)

    def sell(_):
        start.wait(timeout=15)
        return client.post("/api/sale", json=body(item(2, "A"), customer="C")).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(sell, range(2))) == [200, 400]
    assert batches(server) == [("A", 0), ("B", 8)]


def test_backdated_trades_updates_returns_and_counts(app):
    client, _ = app

    def balance(day):
        rows = client.get("/api/stock_history", params={"date": day, "wid": 1}).json()
        return sum(r["qty"] for r in rows if r["code"] == "B")

    buy = submit(client, "purchase", body(item(10), supplier="S"))["num"]
    assert balance("2025-01-01") == 10
    submit(client, "purchase/" + buy, body(item(10), day="2025-01-02", supplier="S"), "PUT")
    sale = submit(client, "sale", body(item(4), day="2025-01-03", customer="C"))["num"]
    assert balance("2025-01-03") == 6
    submit(client, "sale/" + sale, body(item(4), day="2025-01-04", customer="C"), "PUT")
    submit(client, "sale_return", body(item(1), day="2025-01-05", partner="C"))
    submit(client, "purchase_return", body(item(2), day="2025-01-06", partner="S"))
    submit(client, "check", count_body(client, body(item(3), day="2025-01-07")))
    assert [balance(f"2025-01-{i:02d}") for i in range(1, 8)] == [0, 10, 10, 6, 7, 5, 3]


@pytest.mark.parametrize("path", ["misc/misc_in", "misc/misc_out", "production/out_batch", "production/in_batch",
                                  "misc/baoyi", "misc/baosun", "misc/scrt"])
def test_inventory_and_production_dates(app, path):
    client, server = app
    data = body(item(1, pid=1), dept="3", receiver="Worker")
    num = submit(client, path, data)["num"]
    if path.startswith("production/"):
        from conftest import production_review
        production_review(client, num).raise_for_status()
    elif path.startswith("misc/misc_"):
        from conftest import misc_headers
        url = f"/api/{path}/{num}/audit"
        client.post(url, json={"status": "已审核"}, headers=misc_headers(client, url)).raise_for_status()
    else:
        data["mdate"] = "2025-02-01"
        submit(client, f"{path}/{num}", data, "PUT")
    with closing(server.db()) as c:
        assert [r[0] for r in c.execute("SELECT mdate FROM stock_moves WHERE billnum=?", (num,))] == [data["mdate"]]
