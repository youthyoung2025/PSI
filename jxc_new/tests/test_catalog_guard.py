"""Catalog checks for production, prices and serialized inventory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest

DAY = date.today().isoformat()


@pytest.mark.parametrize("path", ["bom", "bom_item"])
def test_bom_validates_both_products_and_quantities(app, path):
    client, server = app
    good = dict(pid=2, mid=1, qty=2)
    client.post("/api/bom_item", json=dict(good, version="V2", scrap=1)).raise_for_status()
    for change in (dict(pid=900), dict(mid=900), dict(mid=2), dict(qty=0), dict(qty=-2)):
        assert client.post("/api/" + path, json=good | change).status_code == 400
    assert client.post("/api/bom_item", json=dict(good, scrap=-1)).status_code == 400
    client.post("/api/bom", json=dict(good, qty=3)).raise_for_status()
    with closing(server.db()) as c:
        row, = c.execute("SELECT qty,version,scrap FROM boms")
        assert (row["qty"], row["version"], row["scrap"]) == (3, "V2", 1)
        c.execute("UPDATE products SET stop=1 WHERE id=1")
        c.commit()
    assert client.post("/api/" + path, json=good).status_code == 400
    plan = dict(pid=2, wid=1, mdate=DAY, qty=1)
    assert client.post("/api/matplan", json=plan).status_code == 400
    assert client.get("/api/matplan").json() == []


def test_bom_import_does_not_overwrite_valid_quantity_with_zero(app):
    client, _ = app
    rows = [dict(pcode="B", mcode="A", qty=q) for q in (2, 0, -1, "0")]
    result = client.post("/api/import", json=dict(kind="bom", rows=rows))
    assert result.json() == dict(added=1, skipped=3)
    assert client.get("/api/bom/2").json()[0]["qty"] == 2


def test_reject_phantom_goods_in_auxiliary_records(app):
    client, server = app
    for path, data in [
        ("price_tiers", dict(pid=999, min_qty=1, price=9)),
        ("price_tiers", dict(pid=1, min_qty=0, price=9)),
        ("price_tiers", dict(pid=1, min_qty=1, price=-1)),
        ("custprice", dict(pid=999, customer="C", price=9)),
        ("custprice", dict(pid=1, customer="C", price=-1)),
        ("partno", dict(pid=999, customer="C", partno="A")),
        ("product_img/999", dict(img="x")),
        ("serials/in", dict(pid=999, wid=1, sns=["ABC"])),
        ("serials/in", dict(pid=1, wid=999, sns=["DEF"])),
        ("mrp/run", dict(pid=999, qty=1)),
    ]:
        assert client.post("/api/" + path, json=data).status_code == 400, path
    with closing(server.db()) as c:
        for table in ("price_tiers", "customer_prices", "customer_partno", "product_images", "serials", "mrp_runs"):
            assert not c.execute("SELECT 1 FROM " + table).fetchone(), table


def test_serials_count_only_one_concurrent_transition(app):
    client, _ = app

    def both(action):
        sync = Barrier(2)

        def submit(i):
            req = dict(pid=1, wid=1, sns=["B", "A"] if i else ["A", "B"], billnum=str(i))
            sync.wait(timeout=15)
            res = client.post("/api/serials/" + action, json=req)
            res.raise_for_status()
            return res.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(submit, (0, 1)))

    for action, skipped in (("in", "dup"), ("out", "not_in_stock")):
        result = both(action)
        assert sum(r["ok"] for r in result) == sum(r[skipped] for r in result) == 2
    assert client.post("/api/serials/out", json=dict(sns=["A", "missing"])).json() == dict(
        ok=0, miss=1, not_in_stock=1)


def test_production_catalog_queries_are_batched(app, monkeypatch):
    client, server = app
    with closing(server.db()) as c:
        c.executemany("INSERT INTO products(code,name,price_in) VALUES(?,?,?)",
                      [(str(i), "part", 2) for i in range(20)])
        c.commit()
        conn = type(c)
    execute = conn.execute
    reads = []

    def count(c, sql, params=()):
        if "FROM products " in sql or "FROM boms " in sql:
            reads.append(sql)
        return execute(c, sql, params)

    monkeypatch.setattr(conn, "execute", count)
    body = dict(wid=1, mdate=DAY, dept="3", items=[dict(pid=i, qty=2) for i in range(3, 23)])
    res = client.post("/api/production/in_batch", json=body)
    res.raise_for_status()
    assert res.json()["total"] == 80
    assert 1 <= len(reads) <= 2
    reads.clear()
    body.update(receiver="worker", items=[dict(pid=1, qty=0.1)] * 20)
    client.post("/api/production/out_batch", json=body).raise_for_status()
    assert len(reads) == 1
