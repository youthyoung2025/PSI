"""Desktop and mobile must agree on trade queries and assigned approval steps."""
from contextlib import closing

import pytest

from test_production_permissions import account
from test_workflows import DAY, line, order, post, scalar, trade


def grant(client, uid, perms):
    client.put(f"/api/users/{uid}/perms", json={"perms": perms}).raise_for_status()


@pytest.mark.parametrize("kind,query,prefix", [
    ("sale", "q_xs_out", ""),
    ("purchase", "q_cg_in", ""),
    ("sale_return", "q_xs_ret", "XT"),
    ("purchase_return", "q_cg_ret", "CT"),
])
def test_trade_queries_follow_menu_after_login(trade, kind, query, prefix):
    client, server = trade
    uid, web, phone = account(client, server, "clerk")
    if prefix:
        name = "C" if prefix == "XT" else "S"
        num = post(client, kind, partner=name, mdate=DAY, wid=1, items=[line(1)])["num"]
    else:
        num = post(client, kind, **order(kind))["num"]
    base = "/api/purchase" if prefix else "/api/" + kind
    params = {"numfilter": prefix} if prefix else {}
    detail = base + "/" + num
    for headers in (web, phone):
        assert client.get(base, headers=headers, params=params).json()[0]["num"] == num
        assert client.get(detail, headers=headers).json()["head"]["num"] == num
    grant(client, uid, {"menu:" + query: False})
    for headers in (web, phone):
        assert client.get(base, headers=headers, params=params).status_code == 403
        assert client.get(base, headers=headers, params=params | {"for_bill": 1}).status_code == 403
        assert client.get(detail, headers=headers).status_code == 403
    assert client.delete(detail, headers=web).status_code == 403
    if not prefix:
        assert client.get("/api/export/" + kind, headers=web).status_code == 403
    grant(client, uid, {"menu:" + kind: False})
    assert client.get(detail, headers=web).json()["head"]["num"] == num
    assert client.delete(detail, headers=web).status_code == 403


def test_sales_return_uses_sales_permissions_only(trade):
    client, server = trade
    _, sales, sales_phone = account(client, server, "sales", {"purchase": False})
    _, buyer, buyer_phone = account(client, server, "buyer", {"sale": False})
    num = post(client, "sale_return", partner="C", mdate=DAY, wid=1, items=[line(1)])["num"]
    ct = post(client, "purchase_return", partner="S", mdate=DAY, wid=1, items=[line(1)])["num"]
    detail = "/api/purchase/" + num
    for headers in (sales, sales_phone):
        rows = client.get("/api/purchase?numfilter=XT", headers=headers)
        assert rows.status_code == 200 and [r["num"] for r in rows.json()] == [num]
        assert client.get(detail, headers=headers).json()["head"]["supplier"] == "C"
        for suffix in ("", "?numfilter=main", "?numfilter=CT", "/" + ct):
            assert client.get("/api/purchase" + suffix, headers=headers).status_code == 403
    for headers in (buyer, buyer_phone):
        assert client.get("/api/purchase?numfilter=XT", headers=headers).status_code == 403
        assert client.get(detail, headers=headers).status_code == 403
        assert client.get("/api/purchase/" + ct, headers=headers).status_code == 200
    assert client.delete(detail, headers=buyer).status_code == 403
    assert client.delete(detail, headers=sales_phone).status_code == 403
    # The later purchase return changed this item's cost. Reverse it first.
    assert client.delete(detail, headers=sales).status_code == 409
    assert scalar(server, "SELECT money FROM customers") == -10
    assert scalar(server, "SELECT money FROM suppliers") == -10
    client.delete("/api/purchase/" + ct, headers=buyer).raise_for_status()
    client.delete(detail, headers=sales).raise_for_status()
    assert scalar(server, "SELECT money FROM customers") == 0
    assert scalar(server, "SELECT money FROM suppliers") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 0


def test_shared_sales_number_cache_still_requires_query_permission(trade, monkeypatch):
    client, server = trade
    _, web, _ = account(client, server, "entry", {"menu:q_xs_out": False})
    num = post(client, "sale", **order("sale"))["num"]
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    url = "/api/sale?for_bill=1"
    for _ in range(2):
        assert client.get(url).json() == [{"num": num}]
    if not server.dbcompat._PG:
        assert server._snapshots.snapshot()["hits_total"] > 0
    assert client.get(url, headers=web).status_code == 403


@pytest.mark.parametrize("kind,query,btype", [
    ("sale", "q_xs_out", "销售单"), ("purchase", "q_cg_in", "采购单"),
])
def test_write_only_can_create_but_cannot_review_or_recall(trade, kind, query, btype):
    client, server = trade
    _, web, phone = account(client, server, "writer", {"menu:" + query: False})
    for headers in (web, phone):
        num = client.post("/api/" + kind, headers=headers, json=order(kind)).json()["num"]
        url = f"/api/{kind}/{num}/audit"
        assert client.post(url, headers=headers, json={"status": "已审核"}).status_code == 403
        post(client, f"{kind}/{num}/audit", status="已审核")
        assert client.post(url, headers=headers, json={"status": "待审核"}).status_code == 403
        assert scalar(server, f"SELECT audit FROM {kind}_orders WHERE num=?", num) == "已审核"
        assert scalar(server, "SELECT COUNT(*) FROM approval_logs WHERE btype=? AND billnum=?", btype, num) == 1


@pytest.mark.parametrize("kind,query,btype", [
    ("sale", "q_xs_out", "销售单"), ("purchase", "q_cg_in", "采购单"),
])
def test_revoked_approver_cannot_use_stale_step(trade, kind, query, btype):
    client, server = trade
    uid, web, phone = account(client, server, "approver")
    post(client, "approval_flow/" + btype, levels=[dict(level=1, approver="approver")])
    num = post(client, kind, **order(kind))["num"]
    post(client, f"{kind}/{num}/audit", status="已审核")
    pending = "/api/approvals/pending"
    step, = client.get(pending, headers=web).json()
    approve = "/api/approve/" + num
    for disabled in (kind, "menu:" + query):
        grant(client, uid, {disabled: False})
        assert client.get(pending, headers=web).json() == []
        assert not client.get("/api/mobile/workspace", headers=phone).json()["tasks"]
        for headers in (web, phone):
            assert client.get("/api/approvals/" + num, headers=headers).status_code == 403
            assert client.get("/api/approval/logs/" + num, headers=headers).status_code == 403
            assert client.post(approve, headers=headers, json=step).status_code == 403
        assert scalar(server, f"SELECT audit FROM {kind}_orders") == "审批中"
        assert scalar(server, "SELECT status FROM bill_approvals") == "待审批"
        assert scalar(server, "SELECT COUNT(*) FROM approval_logs") == 1
    # An assigned reviewer needs read access, not permission to create a new bill.
    grant(client, uid, {"menu:" + kind: False})
    assert client.get(pending, headers=web).json() == [step]
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"][0]["id"] == step["id"]
    assert client.post(approve, headers=phone, json=step).json()["audit"] == "已审核"


def test_sales_approver_must_still_be_assigned_to_customer(trade):
    client, server = trade
    _, web, phone = account(client, server, "approver")
    post(client, "customers", name="D")
    post(client, "approval_flow/销售单", levels=[dict(level=1, approver="approver")])
    num = post(client, "sale", **order("sale"))["num"]
    post(client, f"sale/{num}/audit", status="已审核")
    pending = "/api/approvals/pending"
    step, = client.get(pending, headers=web).json()
    post(client, "custauth", username="approver", customers=["D"])
    assert client.get(pending, headers=web).json() == []
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"] == []
    for headers in (web, phone):
        assert client.post("/api/approve/" + num, headers=headers, json=step).status_code == 403
    assert scalar(server, "SELECT audit FROM sale_orders") == "审批中"
    post(client, "custauth", username="approver", customers=["C"])
    assert client.post("/api/approve/" + num, headers=web, json=step).json()["audit"] == "已审核"


@pytest.mark.parametrize("kind,query,btype", [
    ("sale", "q_xs_out", "销售单"), ("purchase", "q_cg_in", "采购单"),
])
def test_ineligible_later_reviewer_does_not_strand_new_submissions(trade, kind, query, btype):
    client, server = trade
    uid, web, _ = account(client, server, "reviewer", {"menu:" + query: False})
    url = "/api/approval_flow/" + btype
    first = dict(level=1, approver="admin")
    both = [first, dict(level=2, approver="reviewer")]
    client.post(url, json={"levels": [first]}).raise_for_status()
    assert client.get(url, headers=web).status_code == 403
    assert client.post(url, json={"levels": both}).status_code == 400
    assert client.get(url).json() == [first]
    grant(client, uid, {"menu:" + kind: False})
    client.post(url, json={"levels": both}).raise_for_status()
    num = post(client, kind, **order(kind))["num"]
    submit = f"/api/{kind}/{num}/audit"
    grant(client, uid, {kind: False})
    result = client.post(submit, json={"status": "已审核"})
    assert result.status_code == 409 and "2" in result.text
    grant(client, uid, {})
    if kind == "sale":
        post(client, "customers", name="D")
        post(client, "custauth", username="reviewer", customers=["D"])
        assert client.post(submit, json={"status": "已审核"}).status_code == 409
        post(client, "custauth", username="reviewer", customers=["C"])
    assert scalar(server, f"SELECT audit FROM {kind}_orders") == "待审核"
    assert scalar(server, "SELECT COUNT(*) FROM bill_approvals") == 0
    assert scalar(server, "SELECT COUNT(*) FROM approval_logs") == 0
    assert client.post(submit, json={"status": "已审核"}).json()["status"] == "审批中"
    assert scalar(server, "SELECT COUNT(*) FROM bill_approvals") == 2
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1


def test_stale_flow_editor_cannot_disable_review(trade):
    client, _ = trade
    url = "/api/approval_flow/销售单"
    first = [dict(level=1, approver="A")]
    second = first + [dict(level=2, approver="B")]
    client.post(url, json=dict(levels=first, expected=[])).raise_for_status()
    client.post(url, json=dict(levels=second, expected=first)).raise_for_status()
    assert client.post(url, json=dict(levels=[], expected=first)).status_code == 409
    assert client.get(url).json() == second
    num = post(client, "sale", **order("sale"))["num"]
    assert post(client, f"sale/{num}/audit", status="已审核")["levels"] == 2
    client.post(url, json=dict(levels=[], expected=second)).raise_for_status()
    assert client.get(url).json() == []
    assert len(client.get("/api/approvals/" + num).json()) == 2


def test_configured_and_pending_reviewer_names_cannot_be_reassigned(trade):
    client, server = trade
    uid, _, _ = account(client, server, "reviewer")
    path = f"/api/users/{uid}"
    flow = "approval_flow/采购单"
    post(client, flow, levels=[dict(level=1), dict(level=2, approver="reviewer")])
    assert client.put(path, json=dict(username="other")).status_code == 409
    assert client.delete(path).status_code == 409
    num = post(client, "purchase", **order("purchase"))["num"]
    audit = f"purchase/{num}/audit"
    post(client, audit, status="已审核")
    post(client, flow, levels=[])
    assert client.put(path, json=dict(username="other")).status_code == 409
    assert client.delete(path).status_code == 409
    client.put(path, json=dict(username="reviewer", stop=1)).raise_for_status()
    post(client, audit, status="待审核")
    client.delete(path).raise_for_status()


def test_orphaned_approval_cannot_be_inherited_by_new_user(trade):
    client, server = trade
    uid, _, _ = account(client, server, "other")
    with closing(server.db()) as c:
        c.execute("INSERT INTO approval_flows(btype,level,approver) VALUES('销售单',1,'old')")
        c.commit()
    assert client.post("/api/users", json=dict(username="old", password="test-pass-123")).status_code == 409
    assert client.put(f"/api/users/{uid}", json=dict(username="old")).status_code == 409
    assert scalar(server, "SELECT COUNT(*) FROM users WHERE username='old'") == 0
