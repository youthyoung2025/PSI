"""Cache hits must not replace a report's authorized database snapshot."""
from contextlib import closing

import pytest

from test_job_worker import redis_url
from test_production_permissions import account
from test_stock_access import _before_write, _revoke
from test_workflows import order, post, trade


@pytest.fixture
def cached(trade, monkeypatch):
    client, server = trade
    _, web, _ = account(client, server, "stock-clerk")
    post(client, "sale", **order("sale"))
    if server.dbcompat._PG:
        storage = {}
        monkeypatch.setattr(server.RX, "cache_generation", lambda: "unchanged")
        monkeypatch.setattr(server.RX, "cache_get", storage.get)
        monkeypatch.setattr(server.RX, "cache_set", lambda key, data, ttl: storage.update({key: data}))
    else:
        monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
        monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
        monkeypatch.setenv("JXC_DASHBOARD_REUSE", "1")
    try:
        yield client, server, web
    finally:
        if not server.dbcompat._PG:
            server.dbcompat.close_sqlite_pool()


@pytest.mark.parametrize("permission", ["reports", "menu:dashboard", "logout", "restore"])
def test_dashboard_rechecks_after_wait(cached, monkeypatch, permission):
    client, server, web = cached
    path = "/api/dashboard2"
    assert client.get(path, headers=web).json()["today_sale"] == 10
    waited = []

    def change():
        waited.append(True)
        with closing(server.db()) as c:
            if permission == "logout":
                key = server.credentials.token_key(web["Authorization"].removeprefix("Bearer "))
                assert c.execute("DELETE FROM auth_tokens WHERE token=?", (key,)).rowcount == 1
            elif permission == "restore":
                key = server._backup_tasks.JOB_EPOCH_KEY
                assert c.execute("UPDATE settings SET value='restored' WHERE key=?", (key,)).rowcount == 1
            else:
                _revoke(permission)(c)
            c.commit()

    if server.dbcompat._PG:
        lookup = server.RX.cache_get

        def delayed(key):
            result = lookup(key)
            assert result["today_sale"] == 10
            change()
            return result

        monkeypatch.setattr(server.RX, "cache_get", delayed)
    else:
        class DelayedLock:
            def __enter__(self):
                change()

            def __exit__(self, *args):
                pass

        monkeypatch.setattr(server, "_dashboard_lock", DelayedLock())
    response = client.get(path, headers=web)
    assert waited == [True]
    expected = {"logout": 401, "restore": 409}.get(permission, 403)
    assert response.status_code == expected, response.status_code
    assert set(response.json()) == {"detail"}


def test_pg_only_dashboard_cache_separates_books(cached):
    client, server, web = cached
    if not server.dbcompat._PG:
        pytest.skip("PostgreSQL dashboard uses the shared cache")
    path = "/api/dashboard2"
    before = client.get(path, headers=web).json()
    assert before["goal_sale"] == 0
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='new-book' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        c.execute("INSERT INTO settings(key,value) VALUES('dash_goal_sale','25') ON CONFLICT(key) DO UPDATE SET value='25'")
        c.commit()
    assert client.get(path, headers=web).json()["goal_sale"] == 25
    assert client.get(path, headers=web).json()["goal_sale"] == 25


def test_pg_only_real_redis_dashboard(trade, monkeypatch, redis_url):
    import redis
    client, server = trade
    if not server.dbcompat._PG:
        pytest.skip("PostgreSQL dashboard uses the shared cache")
    _, web, _ = account(client, server, "stock-clerk")
    post(client, "sale", **order("sale"))
    with redis.Redis.from_url(redis_url, decode_responses=True) as connection:
        monkeypatch.setattr(server.RX, "_r", connection)
        path = "/api/dashboard2"
        assert client.get(path, headers=web).json()["today_sale"] == 10
        keys = list(connection.scan_iter(match=server.RX.CACHE_PREFIX + "dashboard2:*"))
        assert len(keys) == 1 and connection.ttl(keys[0]) > 0
        lookup = server.RX.cache_get

        def revoke_after_hit(key):
            data = lookup(key)
            assert data["today_sale"] == 10
            with closing(server.db()) as c:
                _revoke("menu:dashboard")(c)
                c.commit()
            return data

        monkeypatch.setattr(server.RX, "cache_get", revoke_after_hit)
        response = client.get(path, headers=web)
        assert response.status_code == 403
        assert set(response.json()) == {"detail"}


@pytest.mark.parametrize("path", [
    "report2/shoufacun", "report2/inout_summary", "report/sales_summary",
    "report/product_rank", "report/inventory_summary", "report/profit",
])
def test_sqlite_only_report_cache_keeps_the_open_snapshot(cached, monkeypatch, path):
    client, server, _ = cached
    if server.dbcompat._PG:
        pytest.skip("SQLite report cache")
    url = "/api/" + path
    first = client.get(url)
    first.raise_for_status()
    assert client.get(url).content == first.content
    hits = server._snapshots.snapshot()["hits_total"]
    assert hits == 1
    get = server._snapshots.get
    sales = []

    def post_before_lookup(*args, **kwargs):
        monkeypatch.setattr(server._snapshots, "get", get)
        sales.append(post(client, "sale", **order("sale"))["num"])
        return get(*args, **kwargs)

    monkeypatch.setattr(server._snapshots, "get", post_before_lookup)
    current = client.get(url)
    current.raise_for_status()
    assert len(sales) == 1
    assert current.content == first.content
    updated = client.get(url)
    updated.raise_for_status()
    assert updated.content != first.content
    assert client.get(url).content == updated.content
    assert server._snapshots.snapshot()["hits_total"] == hits + 1


@pytest.mark.parametrize("path", ["report2/inout_summary", "report2/shoufacun", "report/profit"])
def test_sqlite_only_report_permission_before_cache(cached, monkeypatch, path):
    client, server, web = cached
    if server.dbcompat._PG:
        pytest.skip("SQLite report cache")
    url = "/api/" + path
    client.get(url).raise_for_status()
    _before_write(server, monkeypatch, _revoke("reports"))
    result = client.get(url, headers=web)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"}
    assert not server._snapshots.snapshot()["hits_total"]
