"""Desktop and mobile inventory actions must agree even for sessions opened before revocation."""
from contextlib import closing

import pytest

from test_production_permissions import account


DAY = "2025-06-01"
BODY = dict(mdate=DAY, wid=1, items=[dict(pid=1, qty=2, price=7)])
APPROVE = dict(status="已审核")
REOPEN = dict(status="待审核")


@pytest.fixture
def clerk(app):
    client, server = app
    uid, web, phone = account(client, server, "stock-clerk")
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.commit()

    def deny(*keys):
        client.put(f"/api/users/{uid}/perms", json=dict(perms=dict.fromkeys(keys, False))).raise_for_status()

    return client, server, web, phone, deny


def snapshot(server):
    with closing(server.db()) as c:
        return {table: [dict(r) for r in c.execute("SELECT * FROM " + table + " ORDER BY 1,2")]
                for table in ("stock", "stock_moves", "inventory_reversals", "inv_batches", "cost_layers",
                              "misc_stock", "misc_stock_items", "purchase_orders", "purchase_items")}


@pytest.mark.parametrize("key,route", [
    ("misc_in", "misc/misc_in"), ("misc_out", "misc/misc_out"), ("check", "check"),
    ("transfer", "transfer"), ("baoyi", "misc/baoyi"), ("baosun", "misc/baosun"),
])
def test_no_entry_permission_means_no_stock_change(clerk, key, route):
    client, server, web, phone, deny = clerk
    data = dict(BODY, wid_from=1, wid_to=2)
    before = snapshot(server)
    for perm in ("menu:" + key, "products"):
        deny(perm)
        for headers in (phone, web):
            assert client.post("/api/" + route, json=data, headers=headers).status_code == 403
        assert snapshot(server) == before


@pytest.mark.parametrize("key,query,kind", [
    ("misc_out", "q_qt_out", "其它出库"), ("misc_in", "q_qt_in", "其它入库"),
    ("check", "r2_pandian", "盘点"), ("transfer", "r2_diaobo", "调拨"),
])
def test_write_only_cannot_read_audit_or_delete(clerk, key, query, kind):
    client, server, web, phone, deny = clerk
    deny("menu:" + query)
    route = "/api/" + ("misc/" + key if key.startswith("misc") else key)
    num = client.post(route, json=dict(BODY, wid_from=1, wid_to=2), headers=web).json()["num"]
    before = snapshot(server)
    mobile = f"/api/mobile/document/{key}/{num}"
    assert client.get(mobile, headers=phone).status_code == 403
    assert client.post(mobile + "/audit", headers=phone, json=APPROVE).status_code == 403
    assert client.delete(mobile, headers=phone).status_code == 403
    assert not any(row["key"] == key for row in client.get("/api/mobile/queue", headers=phone).json())
    assert client.get("/api/miscq", params=dict(bname=kind), headers=web).status_code == 403
    urls = ["/api/miscq/" + num]
    if key.startswith("misc"):
        assert client.get(route, headers=web).status_code == 403
        if key == "misc_in":
            assert client.get(route + "/items", headers=web).status_code == 403
        urls.append(route + "/" + num)
        assert client.put(urls[-1], json=BODY, headers=web).status_code == 403
    for url in urls:
        assert client.get(url, headers=web).status_code == 403
        assert client.post(url + "/audit", json=APPROVE, headers=web).status_code == 403
        assert client.delete(url, headers=web).status_code == 403
    assert snapshot(server) == before
    deny()
    assert any(row["key"] == key for row in client.get("/api/mobile/queue", headers=phone).json())
    client.post(mobile + "/audit", headers=phone, json=APPROVE).raise_for_status()
    applied = snapshot(server)
    deny("menu:" + key)
    client.get(mobile, headers=phone).raise_for_status()
    for url in urls:
        client.get(url, headers=web).raise_for_status()
        assert client.post(url + "/audit", json=REOPEN, headers=web).status_code == 403
    assert snapshot(server) == applied


def test_misc_detail_requires_correct_type_and_hides_reversal_snapshot(clerk):
    client, _, web, _, deny = clerk
    num = client.post("/api/transfer", json=dict(BODY, wid_from=1, wid_to=2)).json()["num"]
    assert client.get("/api/misc/misc_in/" + num, headers=web).status_code == 404
    assert "transfer_state" not in client.get("/api/miscq/" + num, headers=web).json()["head"]
    deny("menu:r2_diaobo")
    assert client.get("/api/miscq/" + num, headers=web).status_code == 403


@pytest.mark.parametrize("key,query", [("wailiao", "q_ww_ling"), ("watui", "q_ww_tui"), ("wairu", "q_ww_in")])
def test_outsourcing_obeys_entry_and_query_menu(clerk, key, query):
    client, server, web, _, deny = clerk
    path = "/api/misc/" + key
    deny("menu:" + key)
    before = snapshot(server)
    assert client.post(path, headers=web, json=BODY).status_code == 403
    assert snapshot(server) == before
    deny("menu:" + query)
    num = client.post(path, headers=web, json=BODY).json()["num"]
    for url in (path, path + "/" + num, "/api/miscq/" + num):
        assert client.get(url, headers=web).status_code == 403
    assert client.delete(path + "/" + num, headers=web).status_code == 403


def test_plan_lookup_does_not_grant_history_or_conversion(clerk):
    client, server, web, _, deny = clerk
    client.post("/api/bom", json=dict(pid=2, mid=1, qty=1)).raise_for_status()
    payload = dict(mdate=DAY, pid=2, wid=1, qty=2, memo="history")
    deny("menu:q_plan")
    num = client.post("/api/matplan", headers=web, json=payload).json()["num"]
    choices = client.get("/api/matplan/options", headers=web).json()
    assert choices[0]["num"] == num and "memo" not in choices[0] and "operator" not in choices[0]
    for path in ("/api/matplan", "/api/matplan/" + num):
        assert client.get(path, headers=web).status_code == 403
    assert client.delete("/api/matplan/" + num, headers=web).status_code == 403
    issue = dict(num=num, mdate=DAY, dept="3", receiver="C")
    assert client.post("/api/matplan/toling", headers=web, json=issue).status_code == 403
    with closing(server.db()) as c:
        assert not c.execute("SELECT 1 FROM productions").fetchone()
    deny("menu:matplan")
    assert client.get("/api/matplan/" + num, headers=web).json()["head"]["memo"] == "history"
    assert client.post("/api/matplan", headers=web, json=payload).status_code == 403
    assert client.delete("/api/matplan/" + num, headers=web).status_code == 403


@pytest.mark.parametrize("key", ["check", "transfer"])
def test_repeat_audit_preserves_first_auditor(clerk, key):
    client, server, web, _, _ = clerk
    num = client.post("/api/" + key, json=dict(BODY, wid_from=1, wid_to=2)).json()["num"]
    url = "/api/miscq/" + num + "/audit"
    client.post(url, json=APPROVE).raise_for_status()
    before = snapshot(server)
    client.post(url, json=APPROVE, headers=web).raise_for_status()
    assert snapshot(server) == before
