"""The desktop cache can never authorize a request or hide a committed stock change."""
from contextlib import closing
import sqlite3

import pytest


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
