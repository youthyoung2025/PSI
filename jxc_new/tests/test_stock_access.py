"""Desktop and mobile inventory actions must agree even for sessions opened before revocation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier, Event

import pytest

from conftest import adjustment_headers, count_body, misc_headers
from test_inventory_sync import bill, item
from test_production_permissions import account


DAY = "2025-06-01"
BODY = dict(mdate=DAY, wid=1, items=[dict(pid=1, qty=2, price=7)])
APPROVE = dict(status="已审核")
REOPEN = dict(status="待审核")
OUTSOURCED = ("wailiao", "watui", "wairu")
DIRECT_STOCK = ("scrt", "baoyi", "baosun", *OUTSOURCED)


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
                              "misc_stock", "misc_stock_items", "purchase_orders", "purchase_items",
                              "batch_moves", "cost_moves", "production_sequences", "material_plans",
                              "material_plan_items", "approval_logs")}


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
    data = count_body(client, BODY, web) if key == "check" else dict(BODY, wid_from=1, wid_to=2)
    num = client.post(route, json=data, headers=web).json()["num"]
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
    client.post(mobile + "/audit", headers=misc_headers(client, mobile, phone), json=APPROVE).raise_for_status()
    applied = snapshot(server)
    deny("menu:" + key)
    client.get(mobile, headers=phone).raise_for_status()
    for url in urls:
        client.get(url, headers=web).raise_for_status()
        assert client.post(url + "/audit", json=REOPEN, headers=web).status_code == 403
    assert snapshot(server) == applied


@pytest.mark.parametrize("key,kind", [
    ("check", "盘点"), ("transfer", "调拨"), ("baoyi", "报溢"), ("baosun", "报损"),
])
def test_reports_off_keeps_stock_entry_but_hides_documents_and_receipts(clerk, key, kind):
    client, server, web, phone, deny = clerk
    deny("reports")
    uses_miscq = key in ("check", "transfer")
    path = "/api/" + (key if uses_miscq else "misc/" + key)
    data = dict(BODY, request_id="maker-01")
    if key == "check":
        data = count_body(client, data, web)
    if key == "transfer":
        data.update(wid_from=1, wid_to=2)
    client.get(f"/api/mobile/options/{key}", headers=phone).raise_for_status()
    saved = client.post(path, json=data, headers=phone)
    saved.raise_for_status()
    num = saved.json()["num"]
    before = snapshot(server)
    common = "/api/miscq/" + num
    detail = f"/api/mobile/document/{key}/{num}"
    listing = "/api/miscq?bname=" + kind
    reads = [client.get(url, headers=web) for url in (listing, common)]
    reads.extend(client.get(url, headers=phone) for url in (listing if uses_miscq else path, detail))
    if not uses_miscq:
        reads.extend(client.get(url, headers=web) for url in (path, path + "/" + num))
    receipt = path + "/receipt?request_id=maker-01"
    for headers in (web, phone):
        reads.append(client.get(receipt, headers=headers))
        reads.append(client.post(path, json=data, headers=headers))
    assert all(r.status_code == 403 and num not in r.text for r in reads), [r.status_code for r in reads]
    workspace = client.get("/api/mobile/workspace", headers=phone).json()
    assert workspace["stock_report_scope_applied"] is True
    assert workspace["rights"][key] == dict(read=False, write=True)
    assert key not in workspace["delete_impact"]
    assert not any(r["key"] == key for r in client.get("/api/mobile/queue", headers=phone).json())
    assert snapshot(server) == before
    deny()
    restored = client.get("/api/mobile/workspace", headers=phone).json()
    assert restored["stock_report_scope_applied"] is True
    assert restored["rights"][key] == dict(read=True, write=True)
    assert client.get(detail, headers=phone).json()["head"]["num"] == num
    assert client.get(common, headers=web).json()["head"]["num"] == num
    assert client.get(receipt, headers=phone).json() == dict(saved.json(), replayed=True)
    assert snapshot(server) == before


def test_reports_switch_only_restricts_report_queries(clerk):
    client, server, _, phone, deny = clerk
    original = client.get("/api/mobile/workspace", headers=phone).json()["rights"]
    keys = {"check", "transfer", "baoyi", "baosun"}
    deny("reports")
    current = client.get("/api/mobile/workspace", headers=phone).json()["rights"]
    assert current == {**original, **{key: dict(read=False, write=True) for key in keys}}
    deny("reports", "products")
    assert keys.isdisjoint(client.get("/api/mobile/workspace", headers=phone).json()["rights"])
    deny("menu:r2_baoyi")
    rights = client.get("/api/mobile/workspace", headers=phone).json()["rights"]
    assert rights == {**original, "baoyi": dict(read=False, write=True)}
    assert server.mobile_access.rights(1, {"reports": False}) == server.mobile_access.rights(1, {})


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
    data = count_body(client, BODY) if key == "check" else dict(BODY, wid_from=1, wid_to=2)
    num = client.post("/api/" + key, json=data).json()["num"]
    url = "/api/miscq/" + num + "/audit"
    client.post(url, json=APPROVE).raise_for_status()
    before = snapshot(server)
    client.post(url, json=APPROVE, headers=web).raise_for_status()
    assert snapshot(server) == before


def _before_write(server, monkeypatch, change, *, document=False):
    """Commit a change after authentication, before the handler or at the document lock."""
    name = "_locked_row" if document else "_token_get"
    original = getattr(server, name)

    def delayed(*args, **kwargs):
        if document and "FROM misc_stock WHERE num=" not in args[1]:
            return original(*args, **kwargs)
        monkeypatch.setattr(server, name, original)
        if not document:
            user = original(*args, **kwargs)
        with closing(server.db()) as c:
            change(c)
            c.commit()
        return original(*args, **kwargs) if document else user

    monkeypatch.setattr(server, name, delayed)


def _revoke(key):
    def change(c):
        c.execute("UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps({key: False}),))
    return change


def _seed_stock(client, key):
    path = "/api/" + (key if key in ("check", "transfer") else "misc/" + key)
    data = count_body(client, BODY) if key == "check" else dict(BODY, wid_from=1, wid_to=2)
    num = client.post(path, json=data).json()["num"]
    return num, ("/api/miscq" if key in ("check", "transfer") else path) + "/" + num


@pytest.mark.parametrize("key", DIRECT_STOCK)
@pytest.mark.parametrize("action", ["edit", "delete"])
def test_direct_stock_stale_after_another_operator_reposts(clerk, key, action):
    client, server, web, _, _ = clerk
    num, path = _seed_stock(client, key)
    desktop = {**web, "X-JXC-Client": "desktop-web"}
    original = client.get(path, headers=desktop).raise_for_status().json()["head"]
    old = {**desktop, "X-JXC-Expected": original["expected"]}
    other = dict(BODY, reason="复核后更正", partner="厂乙", items=[dict(pid=1, qty=3, price=8)])
    client.put(path, json=other, headers=misc_headers(client, path)).raise_for_status()
    before = snapshot(server)
    result = (client.put(path, headers=old, json=BODY) if action == "edit" else
              client.delete(path, headers=old))
    assert result.status_code == 409 and result.headers.get("X-JXC-Conflict") == "misc-version", result.text
    assert snapshot(server) == before
    head = client.get("/api/miscq/" + num, headers=desktop).json()["head"]
    assert head["num"] == num and head["reason"] == other["reason"]
    assert head["partner"] == "厂乙" and head["operator"] == "admin"
    assert head["expected"] != original["expected"] and head["actions"] == ["edit", "delete"]
    fresh = misc_headers(client, path, desktop)
    assert fresh["X-JXC-Expected"] == head["expected"]
    if action == "edit":
        edited = client.put(path, headers=fresh, json=BODY).raise_for_status().json()
        updated = misc_headers(client, path, desktop)
        assert edited["num"] == num and edited["expected"] == updated["X-JXC-Expected"] != head["expected"]
        assert client.delete(path, headers=fresh).status_code == 409
        fresh = updated
    assert client.delete(path, headers=fresh).raise_for_status().json() == {"ok": 1, "num": num}
    state = snapshot(server)
    assert state["stock"][0]["qty"] == 10 and not state["misc_stock"] and not state["misc_stock_items"]
    assert not state["stock_moves"] and not state["approval_logs"]


@pytest.mark.parametrize("key", DIRECT_STOCK)
@pytest.mark.parametrize("other", ["edit", "delete"])
def test_direct_stock_competing_changes_post_once(clerk, key, other):
    client, server, web, _, _ = clerk
    num, path = _seed_stock(client, key)
    first, second = misc_headers(client, path), misc_headers(client, path, web)
    ready = Barrier(2)

    def change(action, headers, qty):
        ready.wait(timeout=20)
        if action == "delete":
            return client.delete(path, headers=headers)
        return client.put(path, headers=headers, json=dict(BODY, items=[dict(pid=1, qty=qty, price=7)]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        left = pool.submit(change, "edit", first, 3)
        right = pool.submit(change, other, second, 4)
        one, two = left.result(), right.result()
    assert one.is_success != two.is_success
    assert (two if one.is_success else one).status_code in (404, 409)
    qty = 3 if one.is_success else (4 if other == "edit" else 0)
    state = snapshot(server)
    assert state["stock"][0]["qty"] == 10 + qty * (-1 if key in ("baosun", "wailiao") else 1)
    assert len(state["stock_moves"]) == len(state["misc_stock"]) == len(state["misc_stock_items"]) == int(bool(qty))
    if qty:
        move, = state["stock_moves"]
        assert move["billnum"] == num and move["qty"] == qty
        assert state["misc_stock_items"][0]["qty"] == qty
    assert not state["approval_logs"]


@pytest.mark.parametrize("key", DIRECT_STOCK)
@pytest.mark.parametrize("case", ["period", "operator", "unchanged_content", "missing", "unposted"])
def test_direct_stock_checks_account_period_and_original_posting(clerk, key, case):
    client, server, web, phone, deny = clerk
    num, path = _seed_stock(client, key)
    mobile = f"/api/mobile/document/{key}/{num}"
    desktop = {**web, "X-JXC-Client": "desktop-web"}
    old = misc_headers(client, path, desktop)
    assert old["X-JXC-Expected"]
    response = client.get(mobile, headers=phone)
    if key in OUTSOURCED:
        assert response.status_code == 403
        assert client.get(path, headers=phone).status_code == 403
    else:
        head = response.raise_for_status().json()["head"]
        assert not head.get("actions") and "expected" not in head
    assert client.delete(mobile, headers=phone).status_code == 403
    assert client.put(mobile, headers=phone, json=BODY).status_code == 403
    checks = [old]
    if case == "period":
        client.post("/api/month_close/" + DAY[:7]).raise_for_status()
        assert "expected" not in client.get(path, headers=desktop).json()["head"]
        client.post("/api/period_reopen/" + DAY[:7]).raise_for_status()
    elif case == "operator":
        checks = [{**desktop, "X-JXC-Expected": misc_headers(client, path)["X-JXC-Expected"]}]
    elif case == "unchanged_content":
        client.put(path, headers=old, json=BODY).raise_for_status()
    elif case == "missing":
        checks = [desktop, {**web, "X-JXC-Expected": ""}, {**web, "X-JXC-Expected": "invalid"},
                  [*old.items(), ("X-JXC-Expected", old["X-JXC-Expected"])]]
    else:
        with closing(server.db()) as c:
            c.execute("UPDATE misc_stock SET stock_applied=0 WHERE num=?", (num,))
            c.commit()
        assert "expected" not in client.get(path, headers=desktop).json()["head"]
    before = snapshot(server)
    for headers in checks:
        assert client.put(path, headers=headers, json=BODY).status_code == 409
        assert client.delete(path, headers=headers).status_code == 409
        assert snapshot(server) == before
    deny("menu:" + key)
    current = client.get(path, headers=desktop).json()["head"]
    assert current["actions"] == [] and "expected" not in current
    assert client.delete(path, headers=old).status_code == 403
    if case == "missing":
        client.delete(path).raise_for_status()  # An older non-web integration omits both headers.


@pytest.mark.parametrize("key", ["transfer", "check"])
@pytest.mark.parametrize("action", ["delete", "audit"])
def test_posted_stock_stale_mobile_confirmation_after_review_cycle(clerk, key, action):
    client, server, _, phone, _ = clerk
    num, desktop = _seed_stock(client, key)
    path = f"/api/mobile/document/{key}/{num}"
    old = client.get(path, headers=phone).json()["head"]
    stale = {**phone, "X-JXC-Expected": old["expected"]}
    posted = snapshot(server)
    for status in (APPROVE, REOPEN):
        client.post(desktop + "/audit", headers=misc_headers(client, desktop), json=status).raise_for_status()
    before = snapshot(server)
    assert before["stock"] == posted["stock"] and before["stock_moves"] == posted["stock_moves"]
    result = (client.delete(path, headers=stale) if action == "delete" else
              client.post(path + "/audit", json=APPROVE, headers=stale))
    assert result.status_code == 409 and result.headers.get("X-JXC-Conflict") == "misc-version", result.text
    assert before == snapshot(server)
    current = client.get(path, headers=phone).json()
    assert current["head"]["expected"] != old["expected"]
    assert [r["action"] for r in current["logs"]] == ["审核", "反审核"]
    assert current["head"]["actions"] == ["audit", "delete"]
    fresh = misc_headers(client, path, phone)
    if action == "delete":
        client.delete(path, headers=fresh).raise_for_status()
        assert client.get(path, headers=phone).status_code == 404
        assert snapshot(server)["stock"][0]["qty"] == 10
    else:
        result = client.post(path + "/audit", json=APPROVE, headers=fresh).json()
        approved = client.get(path, headers=phone).json()["head"]
        assert approved["expected"] == result["expected"] != current["head"]["expected"]
        assert approved["actions"] == ["reverse"]
        after = snapshot(server)
        assert client.post(path + "/audit", json=APPROVE, headers=fresh).json()["unchanged"]
        assert after == snapshot(server) and after["stock"] == posted["stock"]


@pytest.mark.parametrize("key", ["transfer", "check"])
@pytest.mark.parametrize("case", ["missing", "other_user", "cycle", "period", "unposted"])
def test_posted_stock_confirmation_bound_to_operator_period_and_round(clerk, key, case):
    client, server, web, phone, deny = clerk
    num, desktop = _seed_stock(client, key)
    path = f"/api/mobile/document/{key}/{num}"

    def cycle():
        for status in (APPROVE, REOPEN):
            client.post(desktop + "/audit", json=status).raise_for_status()

    if case == "cycle":
        cycle()
    old = misc_headers(client, desktop, web)["X-JXC-Expected"]
    assert old == client.get(path, headers=phone).json()["head"]["expected"]
    if case == "missing":
        old = ""
    elif case == "other_user":
        old = misc_headers(client, desktop)["X-JXC-Expected"]
    elif case == "cycle":
        cycle()  # Same status and same final reviewer as before.
    elif case == "period":
        client.post("/api/month_close/" + DAY[:7]).raise_for_status()
        assert "expected" not in client.get(path, headers=phone).json()["head"]
        client.post("/api/period_reopen/" + DAY[:7]).raise_for_status()
    else:
        with closing(server.db()) as c:
            c.execute("UPDATE misc_stock SET stock_applied=0 WHERE num=?", (num,))
            c.commit()
        assert client.get(path, headers=phone).json()["head"]["actions"] == []
    before = snapshot(server)
    for url, headers in [(path, phone)] + ([(desktop, web)] if old else []):
        confirmation = {**headers, "X-JXC-Expected": old} if old else headers
        assert client.post(url + "/audit", json=APPROVE, headers=confirmation).status_code == 409
        assert client.delete(url, headers=confirmation).status_code == 409
        assert snapshot(server) == before
    deny("menu:" + key)
    head = client.get(path, headers=phone).json()["head"]
    assert not head["actions"] and "expected" not in head


def test_count_without_differences_can_be_reviewed_and_removed(clerk):
    client, server, web, phone, _ = clerk
    body = count_body(client, dict(BODY, items=[dict(pid=1, qty=10)]))
    num = client.post("/api/check", json=body).json()["num"]
    path, desktop = "/api/mobile/document/check/" + num, "/api/miscq/" + num
    assert client.get(path, headers=phone).json()["items"] == []
    client.post(path + "/audit", json=APPROVE, headers=misc_headers(client, path, phone)).raise_for_status()
    client.post(desktop + "/audit", json=REOPEN, headers=misc_headers(client, desktop, web)).raise_for_status()
    assert client.delete(path, headers=misc_headers(client, path, phone)).json()["num"] == num
    state = snapshot(server)
    assert state["stock"][0]["qty"] == 10 and not state["stock_moves"] and not state["misc_stock"]


@pytest.mark.parametrize("key", ["check", "transfer"])
def test_stock_desktop_requires_version_and_legacy_only_accepts_omitted_header(clerk, key):
    client, server, web, _, _ = clerk
    num, url = _seed_stock(client, key)
    before = snapshot(server)
    expected = misc_headers(client, url, web)["X-JXC-Expected"]
    for extra in ({"X-JXC-Client": "desktop-web"}, {"X-JXC-Expected": ""}, {"X-JXC-Expected": "invalid"}):
        for response in (client.post(url + "/audit", json=APPROVE, headers={**web, **extra}),
                         client.delete(url, headers={**web, **extra})):
            assert response.status_code == 409 and response.headers["X-JXC-Conflict"] == "misc-version"
            assert snapshot(server) == before
    headers = {**web, "X-JXC-Client": "desktop-web", "X-JXC-Expected": expected}
    reviewed = client.post(url + "/audit", json=APPROVE, headers=headers).raise_for_status().json()
    assert reviewed["num"] == num and reviewed["audit"] == "已审核"
    assert client.post(url + "/audit", json=REOPEN, headers=headers).status_code == 409
    headers["X-JXC-Expected"] = reviewed["expected"]
    client.post(url + "/audit", json=REOPEN, headers=headers).raise_for_status()
    assert client.delete(url, headers=headers).status_code == 409
    assert client.delete(url, headers=web).raise_for_status().json()["num"] == num


@pytest.mark.parametrize("key,action", [
    ("check", "audit"), ("transfer", "audit"), ("check", "reverse"), ("transfer", "reverse"),
    ("check", "delete"), ("transfer", "delete"), ("baoyi", "edit"), ("baosun", "delete"),
])
def test_reports_revoked_while_waiting_for_stock_document(clerk, monkeypatch, key, action):
    client, server, web, phone, _ = clerk
    num, route = _seed_stock(client, key)
    if action == "reverse":
        client.post(route + "/audit", headers=web, json=APPROVE).raise_for_status()
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke("reports"), document=True)
    if action == "audit":
        result = client.post(f"/api/mobile/document/{key}/{num}/audit", headers=phone, json=APPROVE)
    elif action == "reverse":
        result = client.post(route + "/audit", headers=web, json=REOPEN)
    elif action == "edit":
        result = client.put(route, headers=web, json=dict(BODY, items=[dict(pid=1, qty=3, price=8)]))
    else:
        result = client.delete(route, headers=web)
    assert result.status_code == 403, result.text
    assert snapshot(server) == before


@pytest.mark.parametrize("key", ["misc_in", "misc_out", "transfer", "check"])
@pytest.mark.parametrize("mobile", [False, True])
@pytest.mark.parametrize("action", ["audit", "delete"])
def test_inventory_action_rechecks_entry_at_document_lock(clerk, monkeypatch, key, mobile, action):
    client, server, web, phone, deny = clerk
    num, route = _seed_stock(client, key)
    if mobile:
        route = f"/api/mobile/document/{key}/{num}"
    headers = misc_headers(client, route, phone if mobile else web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke("menu:" + key), document=True)
    if action == "audit":
        result = client.post(route + "/audit", headers=headers, json=APPROVE)
    else:
        result = client.delete(route, headers=headers)
    assert result.status_code == 403, result.text
    assert snapshot(server) == before
    deny()
    client.post(route + "/audit", headers=headers, json=APPROVE).raise_for_status()


@pytest.mark.parametrize("key,permission", [
    ("misc_in", "products"), ("misc_out", "stock"), ("baoyi", "menu:baoyi"),
    ("baosun", "products"), ("wailiao", "menu:wailiao"), ("watui", "menu:watui"),
    ("wairu", "menu:wairu"), ("scrt", "menu:scrt"), ("check", "products"),
    ("transfer", "menu:transfer"), ("matplan", "menu:matplan"),
])
def test_inventory_creation_rechecks_entry_before_numbering(clerk, monkeypatch, key, permission):
    client, server, web, phone, _ = clerk
    path = "/api/" + (key if key in ("transfer", "check", "matplan") else "misc/" + key)
    if key == "matplan":
        client.post("/api/bom", json=dict(pid=2, mid=1, qty=1)).raise_for_status()
    headers = phone if key in ("misc_in", "check", "transfer", "baosun", "scrt") else web
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.post(path, headers=headers, json=dict(BODY, wid_from=1, wid_to=2, pid=2, qty=2))
    assert result.status_code == 403, result.text
    assert snapshot(server) == before


@pytest.mark.parametrize("key,query", [
    ("misc_in", "q_qt_in"), ("misc_out", "q_qt_out"), ("baoyi", "r2_baoyi"),
    ("baosun", "r2_baosun"), ("wailiao", "q_ww_ling"), ("watui", "q_ww_tui"),
    ("wairu", "q_ww_in"), ("scrt", "q_sc_ret"),
])
def test_inventory_edit_rechecks_query_before_undo(clerk, monkeypatch, key, query):
    client, server, web, _, _ = clerk
    _, route = _seed_stock(client, key)
    web = misc_headers(client, route, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke("menu:" + query), document=True)
    result = client.put(route, headers=web, json=dict(BODY, items=[dict(pid=1, qty=3, price=8)]))
    assert result.status_code == 403, result.text
    assert snapshot(server) == before


@pytest.mark.parametrize("key,query", [("misc_out", "q_qt_out"), ("misc_in", "q_qt_in"),
                                       ("check", "r2_pandian"), ("transfer", "r2_diaobo")])
def test_inventory_alias_reverse_rechecks_query(clerk, monkeypatch, key, query):
    client, server, web, _, _ = clerk
    num, route = _seed_stock(client, key)
    client.post(route + "/audit", json=APPROVE, headers=misc_headers(client, route)).raise_for_status()
    web = misc_headers(client, route, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke("menu:" + query), document=True)
    result = client.post(f"/api/miscq/{num}/audit", headers=web, json=REOPEN)
    assert result.status_code == 403, result.text
    assert snapshot(server) == before


IDENTITY_CHANGES = [("stopped", 401), ("replaced", 403), ("expired", 401), ("logout", 401), ("restore", 409)]
STOCK_PREVIEWS = {
    "desktop": "/api/check/options?wid=1",
    "mobile": "/api/mobile/options/check/products?wid=1",
    "adjust": "/api/stock/adjust?pid=2&wid=1",
}


def _interrupt_clerk(server, monkeypatch, headers, case, *, document=False):
    def change(c):
        if case == "stopped":
            c.execute("UPDATE users SET stop=1 WHERE username='stock-clerk'")
        elif case == "replaced":
            c.execute("DELETE FROM users WHERE username='stock-clerk'")
            c.execute("INSERT INTO users(username) VALUES ('stock-clerk')")
        elif case in ("expired", "logout"):
            token = server.credentials.token_key(headers["Authorization"].removeprefix("Bearer "))
            sql = ("UPDATE auth_tokens SET expires_at='2001-01-01 00:00:00' WHERE token=?"
                   if case == "expired" else "DELETE FROM auth_tokens WHERE token=?")
            assert c.execute(sql, (token,)).rowcount == 1
        else:
            assert c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,)).rowcount == 1

    _before_write(server, monkeypatch, change, document=document)


@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_waiting_inventory_request_cannot_change_identity_or_book(clerk, monkeypatch, case, code):
    client, server, _, phone, _ = clerk
    num, _ = _seed_stock(client, "misc_out")
    phone = misc_headers(client, f"/api/mobile/document/misc_out/{num}", phone)
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, phone, case, document=True)
    result = client.post(f"/api/mobile/document/misc_out/{num}/audit", headers=phone, json=APPROVE)
    assert result.status_code == code, result.text
    assert snapshot(server) == before


@pytest.mark.parametrize("target", STOCK_PREVIEWS)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_stock_preview_rechecks_identity_and_book(clerk, monkeypatch, target, case, code):
    client, server, web, phone, _ = clerk
    bill(client, "purchase", item(8))
    url = STOCK_PREVIEWS[target]
    headers = phone if target == "mobile" else web
    before = snapshot(server)
    original = client.get(url, headers=headers).json()
    if target == "adjust":
        assert (original["qty"], original["cost"], original["amount"]) == (8, 5, 40)
        assert original["expected"]
    else:
        assert {r["id"]: r["available"] for r in original} == {1: 10, 2: 8}
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert snapshot(server) == before
    assert result.status_code == code, result.text
    assert set(result.json()) == {"detail"}
    if case in ("logout", "expired"):
        # A second session can still count, but the phone can never adjust stock directly.
        other = client.get(STOCK_PREVIEWS["desktop" if target == "mobile" else "mobile"],
                           headers=web if target == "mobile" else phone)
        assert {r["id"]: r["available"] for r in other.json()} == {1: 10, 2: 8}
        if target == "adjust":
            assert client.get(url, headers=phone).status_code == 403


@pytest.mark.parametrize("target,permission", [
    ("desktop", "menu:check"), ("mobile", "menu:check"), ("desktop", "products"), ("mobile", "products"),
    ("desktop", "stock"), ("mobile", "stock"), ("adjust", "stock"), ("adjust", "menu:stock"),
])
def test_stock_preview_rechecks_permission_before_reading(clerk, monkeypatch, target, permission):
    client, server, web, phone, _ = clerk
    bill(client, "purchase", item(8))
    url = STOCK_PREVIEWS[target]
    headers = phone if target == "mobile" else web
    before = snapshot(server)
    client.get(url, headers=headers).raise_for_status()
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.get(url, headers=headers)
    assert snapshot(server) == before
    assert result.status_code == 403 and set(result.json()) == {"detail"}, result.text


@pytest.mark.parametrize("target", ["desktop", "mobile"])
def test_stock_preview_switches_to_blind_count_when_only_stock_read_is_revoked(clerk, monkeypatch, target):
    client, server, web, phone, deny = clerk
    headers = phone if target == "mobile" else web
    url = STOCK_PREVIEWS[target]
    old = count_body(client, BODY, web)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke("menu:stock"))
    rows = client.get(url, headers=headers).json()
    assert snapshot(server) == before
    assert {r["id"]: r["available"] for r in rows} == {1: None, 2: None}
    assert rows == client.get(url, headers=headers).json()
    assert all("last_move" not in r and r["price"] == 0 for r in rows)
    new_version = next(r["count_version"] for r in rows if r["id"] == 1)
    assert new_version != old["items"][0]["count_version"]
    stale = client.post("/api/check", headers=headers, json=old)
    assert stale.status_code == 409 and stale.headers["X-JXC-Conflict"] == "count-version"
    assert snapshot(server) == before
    current = dict(BODY, items=[dict(pid=1, qty=7, count_version=new_version)], request_id="blind")
    saved = client.post("/api/check", headers=headers, json=current).json()
    assert saved["items"] == [dict(pid=1, qty=7)]
    assert snapshot(server)["stock"][0]["qty"] == 7
    deny()
    assert {r["id"]: r["available"] for r in client.get(url, headers=headers).json()}[1] == 7


@pytest.mark.parametrize("key", ["misc_in", "transfer"])
def test_inventory_approval_uses_current_name_and_keeps_owner(clerk, monkeypatch, key):
    client, server, web, _, _ = clerk
    _, route = _seed_stock(client, key)
    web = misc_headers(client, route, web)
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE users SET realname='New' WHERE username='stock-clerk'"), document=True)
    client.post(route + "/audit", headers=web, json=APPROVE).raise_for_status()
    head = client.get(route).json()["head"]
    assert head["auditor"] == "New" and head["operator"] == "admin"


def test_material_plan_delete_checks_current_query_and_entry(clerk, monkeypatch):
    client, server, web, _, deny = clerk
    client.post("/api/bom", json=dict(pid=2, mid=1, qty=1)).raise_for_status()
    num = client.post("/api/matplan", headers=web, json=dict(mdate=DAY, pid=2, wid=1, qty=2)).json()["num"]
    url = "/api/matplan/" + num
    row, = client.get("/api/matplan?review=1", headers=web).json()
    assert row["operator"] == "stock-clerk"
    web = {**web, "X-JXC-Client": "desktop-web", "X-JXC-Expected": row["expected"]}
    before = snapshot(server)
    for perm in ("menu:q_plan", "menu:matplan"):
        _before_write(server, monkeypatch, _revoke(perm))
        assert client.delete(url, headers=web).status_code == 403
        assert snapshot(server) == before
        deny()
    client.delete(url, headers=web).raise_for_status()
    after = snapshot(server)
    assert not after["material_plans"] and not after["material_plan_items"]
    assert after == dict(before, material_plans=[], material_plan_items=[])


@pytest.mark.parametrize("action", ["adjust", "adjcost", "adjpos"])
def test_direct_adjustment_requires_current_desktop_stock_menu(clerk, monkeypatch, action):
    client, server, web, phone, deny = clerk
    url = "/api/stock/" + action
    data = dict(wid=1, pid=1, value=1, cost=2, pos="Rack")
    before = snapshot(server)
    assert client.get("/api/stock/adjust?pid=1&wid=1", headers=phone).status_code == 403
    assert client.post(url, headers=phone, json=data).status_code == 403
    reviewed = adjustment_headers(client, data, web)
    _before_write(server, monkeypatch, _revoke("menu:stock"))
    for _ in range(2):
        result = client.post(url, headers=reviewed, json=data)
        assert result.status_code == 403, result.text
        assert snapshot(server) == before
    assert client.get("/api/stock/adjust?pid=1&wid=1", headers=web).status_code == 403
    deny()
    client.post(url, headers=adjustment_headers(client, data, web), json=data).raise_for_status()
    assert snapshot(server) != before


def test_mobile_approval_checks_document_type_under_lock(clerk, monkeypatch):
    client, server, _, phone, _ = clerk
    num, _ = _seed_stock(client, "check")
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE misc_stock SET btype='调拨' WHERE num=?", (num,)), document=True)
    result = client.post(f"/api/mobile/document/check/{num}/audit", headers=phone, json=APPROVE)
    assert result.status_code == 404, result.text
    head, = snapshot(server)["misc_stock"]
    assert head["btype"] == "调拨" and head["audit"] == "待审核"


def test_real_revocation_during_inventory_approval(clerk, monkeypatch):
    client, server, _, phone, deny = clerk
    num, _ = _seed_stock(client, "misc_out")
    path = f"/api/mobile/document/misc_out/{num}/audit"
    phone = misc_headers(client, path, phone)
    before = snapshot(server)
    started, resume = Event(), Event()
    original = server._locked_row

    def pause(c, sql, args):
        if "FROM misc_stock WHERE num=" in sql:
            started.set()
            assert resume.wait(20)
        return original(c, sql, args)

    monkeypatch.setattr(server, "_locked_row", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.post, path, json=APPROVE, headers=phone)
        try:
            assert started.wait(20)
            if server.dbcompat._PG:
                deny("menu:q_qt_out")
            else:
                # SQLite only admits one HTTP writer per app. Run the admin handler on another connection.
                with closing(server.db()) as c:
                    uid = c.execute("SELECT id FROM users WHERE username='stock-clerk'").fetchone()[0]
                token = client.headers["Authorization"].removeprefix("Bearer ")
                update = server.PermsReq(perms={"menu:q_qt_out": False})
                assert server.users_perms(uid, update, token) == {"ok": 1}
        finally:
            resume.set()
        assert future.result(timeout=20).status_code == 403
    assert snapshot(server) == before
    deny()
    client.post(path, json=APPROVE, headers=phone).raise_for_status()
    assert snapshot(server)["stock"][0]["qty"] == 8


@pytest.mark.parametrize("key", ["misc_in", "misc_out"])
@pytest.mark.parametrize("channel,action", [
    ("web", "audit"), ("alias", "audit"), ("phone", "audit"), ("web", "edit"),
    ("web", "delete"), ("phone", "delete"), ("web", "reverse"), ("alias", "reverse"),
])
def test_stale_misc_document_never_acts_on_replacement(clerk, key, channel, action):
    client, server, web, phone, _ = clerk
    num, path = _seed_stock(client, key)
    alias = "/api/miscq/" + num
    route = {"web": path, "alias": alias, "phone": f"/api/mobile/document/{key}/{num}"}[channel]
    headers = phone if channel == "phone" else web

    def review(body):
        result = client.post(path + "/audit", json=body, headers=misc_headers(client, path)).json()
        assert result["expected"] == client.get(alias).json()["head"]["expected"]

    if action == "reverse":
        review(APPROVE)
    seen = client.get(route, headers=headers).json()
    assert seen["items"][0]["qty"] == 2
    old = {**headers, "X-JXC-Expected": seen["head"]["expected"]}
    if action == "reverse":
        review(REOPEN)
    changed = dict(BODY, items=[dict(pid=1, qty=4, price=7)])
    updated = client.put(path, json=changed, headers=misc_headers(client, path)).json()
    assert updated["expected"] == client.get(path).json()["head"]["expected"]
    if action == "reverse":
        review(APPROVE)
    before = snapshot(server)
    if action == "delete":
        result = client.delete(route, headers=old)
    elif action == "edit":
        result = client.put(route, json=BODY, headers=old)
    else:
        result = client.post(route + "/audit", headers=old, json=REOPEN if action == "reverse" else APPROVE)
    assert result.status_code == 409 and result.headers.get("X-JXC-Conflict") == "misc-version", result.text
    assert snapshot(server) == before
    assert client.get(route, headers=headers).json()["items"][0]["qty"] == 4
    if action == "audit":
        current = misc_headers(client, route, headers)
        client.post(route + "/audit", headers=current, json=APPROVE).raise_for_status()
        assert snapshot(server)["stock"][0]["qty"] == (6 if key == "misc_out" else 14)


@pytest.mark.parametrize("case", ["cycle", "missing", "other_user", "other_doc", "period", "restore", "last_line"])
def test_misc_confirmation_checks_review_round_account_book_and_all_lines(clerk, case):
    client, server, web, _, _ = clerk
    body = dict(BODY, items=[dict(pid=1, qty=1), dict(pid=1, qty=2)])
    base = "/api/misc/misc_out"
    created = client.post(base, json=body).json()
    url = base + "/" + created["num"]
    old = misc_headers(client, url)
    assert created["expected"] == old["X-JXC-Expected"]
    if case == "cycle":
        for _ in range(2):
            for status in (APPROVE, REOPEN):
                h = misc_headers(client, url)
                client.post(url + "/audit", headers=h, json=status).raise_for_status()
                before = snapshot(server)
                retry = client.post(url + "/audit", headers=h, json=status)
                assert retry.json()["unchanged"] and snapshot(server) == before
            if len(snapshot(server)["approval_logs"]) == 2:
                old = misc_headers(client, url)
        assert [r["action"] for r in client.get(url).json()["logs"]] == ["审核", "反审核"] * 2
    elif case == "missing":
        old = {}
    elif case == "other_user":
        old.update(web)
    elif case == "other_doc":
        old = {"X-JXC-Expected": client.post(base, json=body).json()["expected"]}
    elif case == "period":
        client.post("/api/month_close/" + DAY[:7]).raise_for_status()
        client.post("/api/period_reopen/" + DAY[:7]).raise_for_status()
    else:
        with closing(server.db()) as c:
            if case == "restore":
                c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            else:
                c.execute("UPDATE misc_stock_items SET memo='changed' WHERE id=(SELECT max(id) FROM misc_stock_items)")
            c.commit()
    before = snapshot(server)
    for result in (client.put(url, headers=old, json=body), client.delete(url, headers=old),
                   client.post(url + "/audit", headers=old, json=APPROVE)):
        assert result.status_code == 409 and result.headers.get("X-JXC-Conflict") == "misc-version", result.text
    assert before == snapshot(server)


@pytest.mark.parametrize("other", ["edit", "audit", "delete"])
def test_misc_concurrent_edit_and_second_operator(clerk, other):
    client, server, web, _, _ = clerk
    num, path = _seed_stock(client, "misc_out")
    first = misc_headers(client, path)
    second = misc_headers(client, path, web)
    start = Barrier(2)

    def change(action, headers, qty):
        start.wait(20)
        if action == "audit":
            return client.post(f"/api/miscq/{num}/audit", headers=headers, json=APPROVE)
        if action == "delete":
            return client.delete(path, headers=headers)
        return client.put(path, headers=headers, json=dict(BODY, items=[dict(pid=1, qty=qty, price=7)]))

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.submit(change, "edit", first, 3), pool.submit(change, other, second, 4)
        one, two = left.result(), right.result()
    assert one.is_success != two.is_success
    assert (two if one.is_success else one).status_code in (404, 409)
    audited = two.is_success and other == "audit"
    state = snapshot(server)
    assert state["stock"][0]["qty"] == (8 if audited else 10)
    assert len(state["approval_logs"]) == len(state["stock_moves"]) == int(audited)
    if two.is_success and other == "delete":
        assert client.get(path).status_code == 404 and not state["misc_stock_items"]
    else:
        assert client.get(path).json()["items"][0]["qty"] == (3 if one.is_success else 2 if audited else 4)
