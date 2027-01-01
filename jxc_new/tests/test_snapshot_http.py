"""The desktop cache can never authorize a request or hide a committed stock change."""
from contextlib import closing
import sqlite3

import pytest

from test_workflows import MONTH, order, post, trade


def test_sale_number_cache_cannot_replace_an_open_read_snapshot(trade, monkeypatch):
    client, server = trade
    if server.dbcompat._PG:
        pytest.skip("SQLite only")
    num = post(client, "sale", **order("sale"))["num"]
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    url = "/api/sale?for_bill=1&pending=1"
    get = server._snapshots.get

    def close_before_lookup(*args, **kwargs):
        monkeypatch.setattr(server._snapshots, "get", get)
        with closing(sqlite3.connect(server.dbcompat.SQLITE_PATH)) as other:
            other.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (MONTH,))
            other.commit()
        return get(*args, **kwargs)

    try:
        assert client.get(url).json() == [{"num": num}]
        monkeypatch.setattr(server._snapshots, "get", close_before_lookup)
        assert client.get(url).json() == [{"num": num}]
        assert client.get(url).json() == []
        assert client.get(url).json() == []
        assert server._snapshots.snapshot()["hits_total"] > 0
        assert client.get("/api/sale?for_bill=1").json() == [{"num": num}]
    finally:
        server.dbcompat.close_sqlite_pool()


def test_catalog_and_stock_cache_see_external_commits_and_revocation(app, monkeypatch):
    cl, server = app
    if server.dbcompat._PG:
        pytest.skip("SQLite only")
    monkeypatch.setenv('JXC_SQLITE_REUSE', '1')
    monkeypatch.setenv('JXC_SNAPSHOT_REUSE', '1')
    urls = ['/api/products?page=1', '/api/stock2?kw=Material', '/api/report2/shoufacun']
    original = [cl.get(u).content for u in urls]
    assert all(cl.get(u).content == before for u, before in zip(urls, original))
    assert server._snapshots.snapshot()['hits_total'] == 3
    assert cl.get('/api/stock2?kw=bad').json() == []
    assert all(cl.get(u, headers={'Authorization': ''}).status_code == 401 for u in urls)
    with closing(sqlite3.connect(server.dbcompat.SQLITE_PATH)) as db:
        db.execute("UPDATE products SET price_sale=2 WHERE id=1")
        db.execute("UPDATE stock SET qty=3.0000000001 WHERE pid=1")
        db.commit()
        assert all(cl.get(u).content != before for u, before in zip(urls, original))
        assert cl.get(urls[1]).json()[0]['qty'] == 3.0000000001
        db.execute('UPDATE users SET is_admin=0,perms=?', ('{"products":false,"stock":false,"reports":false}',))
        db.commit()
        assert all(cl.get(u).status_code == 403 for u in urls)
