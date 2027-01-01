"""A shared SQLite result must match both the caller and the read transaction."""
from contextlib import closing

import pytest

from test_inventory_reads import data, reader
from test_production_reads import change_role
from test_stock_access import _before_write


PATHS = ["products?page=1", "products?for_bill=1", "products?for_bill=1&page=1",
         "stock", "stock?for_bill=1", "stock2?wid=1"]


@pytest.fixture
def inventory_cache(reader, monkeypatch):
    client, server, web, phone = reader
    if server.dbcompat._PG:
        pytest.skip("Local SQLite cache")
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    try:
        yield client, server, web, phone
    finally:
        server.dbcompat.close_sqlite_pool()


@pytest.mark.parametrize("path", PATHS)
def test_stock_cache_matches_open_snapshot(inventory_cache, monkeypatch, path):
    client, server, _, _ = inventory_cache
    url = "/api/" + path
    first = client.get(url)
    first.raise_for_status()
    assert client.get(url).content == first.content
    assert server._snapshots.snapshot()["hits_total"] == 1
    get = server._snapshots.get
    changed = []

    def update(*args, **kwargs):
        monkeypatch.setattr(server._snapshots, "get", get)
        with closing(server.db()) as c:
            c.execute("UPDATE products SET price_in=3.125 WHERE id=1")
            c.execute("UPDATE stock SET qty=6.125 WHERE pid=1 AND wid=1")
            c.commit()
        changed.append(True)
        return get(*args, **kwargs)

    monkeypatch.setattr(server._snapshots, "get", update)
    result = client.get(url)
    assert changed == [True]
    assert result.content == first.content
    new = client.get(url)
    new.raise_for_status()
    assert new.content != first.content and client.get(url).content == new.content
    assert server._snapshots.snapshot()["hits_total"] == 2


@pytest.mark.parametrize("path", PATHS)
def test_only_desktop_admin_reuses_inventory(inventory_cache, path):
    client, server, web, phone = inventory_cache
    url = "/api/" + path
    first = client.get(url)
    first.raise_for_status()
    assert client.get(url, headers=web).content == first.content
    if not path.startswith("stock2"):
        assert client.get(url, headers=phone).content == first.content
    assert server._snapshots.snapshot()["hits_total"] == 0
    assert client.get(url).content == first.content
    assert server._snapshots.snapshot()["hits_total"] == 1


@pytest.mark.parametrize("path", PATHS)
def test_inventory_access_checked_before_cache(inventory_cache, monkeypatch, path):
    client, server, web, _ = inventory_cache
    url = "/api/" + path
    client.get(url).raise_for_status()
    change_role(server, monkeypatch, **{"products" if path.startswith("products") else "menu:stock": False})
    response = client.get(url, headers=web)
    assert response.status_code == 403, response.status_code
    assert not server._snapshots.snapshot()["hits_total"]


def test_product_page_no_cross_role_reuse_after_demotion(inventory_cache, monkeypatch):
    client, server, web, _ = inventory_cache
    url = "/api/products?page=1"
    with closing(server.db()) as c:
        c.execute("""UPDATE users SET is_admin=1,perms='{"menu:products":false}' WHERE username='stock-clerk'""")
        c.commit()
    assert client.get(url, headers=web).json()["total"] == 2
    assert client.get(url).json()["rows"][0]["memo"] == "Internal"
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    limited = client.get(url, headers=web).json()
    assert limited["total"] == 1 and "memo" not in limited["rows"][0]
    assert client.get(url).json()["rows"][0]["memo"] == "Internal"
    assert client.get(url, headers=web).json() == limited
    assert server._snapshots.snapshot()["hits_total"] == 1


def test_private_inventory_responses_bypass_cache(inventory_cache):
    client, server, web, _ = inventory_cache
    urls = ("products?page=1", "stock", "stock2")
    normal = {url: data(client, url, {}) for url in urls}
    for _ in range(2):
        for url in urls:
            flag = "&" if "?" in url else "?"
            assert data(client, url + flag + "csv_export=1", {}) == normal[url]
        for name in ("stock", "products"):
            assert len(data(client, "export/" + name, {})) == 2
        path = "products?page=1&review=1"
        admin = data(client, path, {})[0]
        clerk = data(client, path, web)[0]
        assert admin["expected"] != clerk["expected"]
        assert "expected" not in normal["products?page=1"][0]
    assert server._snapshots.snapshot()["hits_total"] == 0
    assert all(data(client, url, {}) == normal[url] for url in urls)
    assert server._snapshots.snapshot()["hits_total"] == len(urls)
