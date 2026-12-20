"""PSI 2.7.3-local. Pagination, read projections, stock history and overload behavior."""
import asyncio
from contextlib import closing
from pathlib import Path


def test_pages_match_full_list_and_filters(app):
    client, server = app
    with closing(server.db()) as c:
        for i in range(101):
            c.execute("INSERT INTO products(code,name,sort,sortcode,barcode) VALUES(?,?,?,?,?)",
                      (f"T{i:03}", "测试商品", "食品", str(i) if i % 3 else "A-1", f"TaB{i:03}"))
        c.commit()
    url = "/api/products"
    full = client.get(url).json()
    assert len(full) == 103
    sections = [client.get(url, params={"page": p}).json() for p in (1, 2, 3)]
    assert all(part["total"] == 103 for part in sections)
    assert sum([part["rows"] for part in sections], []) == full
    assert client.get(url, params={"page": 500}).json() == sections[-1]
    data = client.get(url, params={"page": 1, "page_size": 2, "order_by": "code", "descending": 1,
                                   "category": "食品", "kw": "taB0"}).json()
    assert data["total"] == 100
    assert [item["code"] for item in data["rows"]] == ["T099", "T098"]
    assert client.get(url, params={"page": 2, "kw": "absent"}).json() == {"rows": [], "total": 0, "page": 1}
    for params in ({"page": -1}, {"page": 1, "page_size": 501}, {"order_by": "price"}):
        assert client.get(url, params=params).status_code == 400


def test_bill_projection_preserves_prices_and_barcode(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=8.998877,price_sale=12.345678,barcode='001234',memo='TEST' WHERE id=1")
        c.commit()
    assert client.get("/api/products").json()[0]["memo"] == "TEST"
    item = client.get("/api/products?for_bill=1").json()[0]
    assert (item["price_in"], item["price_sale"], item["barcode"]) == (8.998877, 12.345678, "001234")
    assert "memo" not in item
    assert client.get("/api/products?for_bill=1", headers={"Authorization": ""}).status_code == 401


def test_stock_history_per_product_and_warehouse(app):
    client, server = app
    with closing(server.db()) as c:
        for n, (kind, direction, day, wid) in enumerate([
                ("销售出库", -1, 8, 1), ("库存盘点", 1, 12, 1), ("盘点", -1, 14, 1),
                ("销售出库", 1, 18, 1), ("销售出库", -1, 19, 2), ("销售出库", -1, 1, 1)]):
            c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) "
                      "VALUES (?,?,1,?,1,1,?,'admin',?)", (f"TEST{n}", kind, wid, direction, f"2026-04-{day:02} 13:00:00"))
        c.commit()
    row = client.get("/api/stock2?wid=1&kw=Material").json()[0]
    assert row["last_check"] == "2026-04-14"
    assert row["last_sale"] == "2026-04-08"
    assert row["qty"] == 10


def test_admission_overflow_and_cancellation(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from admission import Admission
    monkeypatch.setenv("JXC_ACTIVE_REQUESTS", "1")
    monkeypatch.setenv("JXC_WAITING_REQUESTS", "1")

    async def run():
        received, responses = [], []
        done = asyncio.Event()

        async def handler(scope, receive, send):
            received.append(scope["path"])
            if scope["path"] == "/api/sale":
                await done.wait()

        async def send(message):
            responses.append(message)

        gate = Admission(handler)

        async def request(path):
            await gate({"type": "http", "path": path, "method": "POST"}, None, send)

        first = asyncio.create_task(request("/api/sale"))
        await asyncio.sleep(0)
        waiting = asyncio.create_task(request("/api/sale"))
        await asyncio.sleep(0)
        await request("/api/sale")
        assert responses[0]["status"] == 503
        assert dict(responses[0]["headers"])[b"retry-after"] == b"3"
        await request("/api/health")
        assert received == ["/api/sale", "/api/health"]
        waiting.cancel()
        await asyncio.gather(waiting, return_exceptions=True)
        assert gate.pending == 1
        done.set()
        await first
        await request("/api/sale")
        assert received.count("/api/sale") == 2
        assert gate.pending == 0
        numbers = gate.snapshot()
        assert numbers["active"] == numbers["waiting"] == numbers["queue_timeout_total"] == 0
        assert numbers["started_total"] == 2
        assert numbers["peak_active"] == numbers["peak_waiting"] == numbers["queue_full_total"] == 1

    asyncio.run(run())
