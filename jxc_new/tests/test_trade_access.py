"""Desktop and mobile must agree on trade queries and assigned approval steps."""
from contextlib import closing
from io import BytesIO
import sys
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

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


@pytest.fixture
def sales_scope(trade):
    client, server = trade
    uid, web, phone = account(client, server, "seller")
    post(client, "customers", name="D")
    sales = {}
    returns = {}
    for name in ("C", "D"):
        source = post(client, "porder/sale", partner=name, mdate=DAY, wid=1, items=[line(1)])
        data = dict(num=source["num"], mdate=DAY, request_id="sale-" + name)
        sales[name] = client.post("/api/porder/sale/tobill", headers=web, json=data).json()["billnum"]
        returns[name] = post(client, "sale_return", partner=name, mdate=DAY, wid=1, items=[line(1, 3)])["num"]
    post(client, "custauth", username="seller", customers=["D"])
    return client, server, uid, web, phone, sales, returns


@pytest.mark.parametrize("kind", ["sale", "sale_return"])
@pytest.mark.parametrize("mobile", [False, True])
def test_contact_scope_follows_converted_sales_and_returns(sales_scope, kind, mobile):
    client, server, _, web, phone, sales, returns = sales_scope
    headers = phone if mobile else web
    nums = sales if kind == "sale" else returns
    base = "/api/sale" if kind == "sale" else "/api/purchase"
    params = {} if kind == "sale" else {"numfilter": "XT"}
    key = "customer" if kind == "sale" else "supplier"
    for visible, hidden in (("D", "C"), ("C", "D")):
        if visible == "C":
            post(client, "custauth", username="seller", customers=["C"])
        rows = client.get(base, params=params, headers=headers).json()
        assert [(r["num"], r[key]) for r in rows] == [(nums[visible], visible)]
        for_bill = client.get(base, params=params | {"for_bill": 1}, headers=headers)
        assert for_bill.json() == [{"num": nums[visible]}]
        detail = client.get(base + "/" + nums[visible], headers=headers).json()
        assert detail["head"][key] == visible and len(detail["items"]) == 1
        assert client.get(base + "/" + nums[hidden], headers=headers).status_code == 404
        if not mobile:
            assert client.get(base, params=params | {"csv_export": 1}, headers=web).json() == rows
        if kind == "sale_return":
            assert client.get(base, params=params | {"kw": nums[hidden]}, headers=headers).json() == []
    post(client, "custauth", username="seller", customers=[])
    assert {r["num"] for r in client.get(base, params=params, headers=headers).json()} == set(nums.values())
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT jxc_sum(money) FROM customers") == 14


def test_sale_numbers_never_cross_accounts_or_stale_contact_lists(sales_scope, monkeypatch):
    client, server, _, web, _, sales, _ = sales_scope
    _, other, _ = account(client, server, "other")
    post(client, "custauth", username="other", customers=["C"])
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    url = "/api/sale?for_bill=1"
    try:
        for names in ("D", "C", "CD", ""):
            post(client, "custauth", username="seller", customers=list(names))
            for actor, allowed in ((None, "CD"), (web, names or "CD"), (other, "C"), (web, names or "CD"), (None, "CD")):
                rows = client.get(url, headers=actor).json()
                assert {r["num"] for r in rows} == {sales[n] for n in allowed}
    finally:
        if not server.dbcompat._PG:
            server.dbcompat.close_sqlite_pool()


def test_legacy_return_prefix_and_same_named_supplier(sales_scope):
    client, server, _, web, _, _, returns = sales_scope
    post(client, "suppliers", name="C")
    purchase = post(client, "purchase", **order("purchase", supplier="C"))["num"]
    ct = post(client, "purchase_return", partner="C", mdate=DAY, wid=1, items=[line(1)])["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE purchase_orders SET supplier='D' WHERE num=?", (returns["D"],))
        c.commit()
    for params, num, name in (({}, purchase, "C"), ({"numfilter": "CT"}, ct, "C"), ({"numfilter": "XT"}, returns["D"], "D")):
        rows = client.get("/api/purchase", headers=web, params=params).json()
        assert [(r["num"], r["supplier"]) for r in rows] == [(num, name)]
        assert client.get("/api/purchase/" + num, headers=web).json()["head"]["supplier"] == name


def test_sales_shared_queue_excludes_unavailable_customers(sales_scope):
    client, _, _, _, phone, sales, _ = sales_scope
    queue = "/api/mobile/queue"
    assert [r["count"] for r in client.get(queue, headers=phone).json() if r["key"] == "sale"] == [1]
    post(client, f"sale/{sales['D']}/audit", status="已审核")
    assert not [r for r in client.get(queue, headers=phone).json() if r["key"] == "sale"]
    post(client, "custauth", username="seller", customers=["C"])
    assert [r["count"] for r in client.get(queue, headers=phone).json() if r["key"] == "sale"] == [1]


@pytest.mark.parametrize("prefix", ["approvals", "approval/logs"])
def test_sales_approval_history_follows_customer_changes(sales_scope, prefix):
    client, _, _, web, phone, sales, _ = sales_scope
    post(client, "approval_flow/销售单", levels=[dict(level=1, approver="A")])
    post(client, f"sale/{sales['C']}/audit", status="已审核")
    path = f"/api/{prefix}/{sales['C']}"
    rows = client.get(path).json()
    assert rows
    for headers in (web, phone):
        assert client.get(path, headers=headers).json() == []
    post(client, "custauth", username="seller", customers=["C"])
    for headers in (web, phone):
        assert client.get(path, headers=headers).json() == rows
    post(client, f"sale/{sales['C']}/audit", status="待审核")
    client.delete("/api/sale/" + sales["C"]).raise_for_status()
    assert client.get(path, headers=web).json() == []
    if prefix == "approval/logs":
        assert client.get(path).json()


@pytest.mark.parametrize("denied", [None, "menu:q_xs_ret", "menu:q_xs_out", "sale"])
def test_dashboard_recent_documents_respect_query_rights_not_aggregate(sales_scope, denied):
    client, _, uid, web, _, sales, returns = sales_scope
    if denied:
        grant(client, uid, {denied: False})
    dashboard = client.get("/api/dashboard", headers=web).json()
    expected = set()
    if denied not in ("menu:q_xs_out", "sale"):
        expected.add(sales["D"])
    if denied not in ("menu:q_xs_ret", "sale"):
        expected.add(returns["D"])
    assert {r["num"] for r in dashboard["recent_bills"]} == expected
    assert dashboard["today_sale"] == client.get("/api/dashboard").json()["today_sale"] == 14


@pytest.mark.parametrize("path", ["sale", "sale_out"])
def test_sale_download_matches_visible_customer(sales_scope, path):
    client, _, _, web, _, sales, _ = sales_scope
    file = client.get("/api/export/" + path, headers=web)
    file.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(file.content), read_only=True)) as book:
        header, row = book.active.values
        assert row[header.index("num" if path == "sale" else "单号")] == sales["D"]
    report = client.get("/api/report2/sale_out", headers=web, params=dict(d1=DAY, d2=DAY)).json()
    assert [r["单号"] for r in report["rows"]] == [sales["D"]]


def test_sale_export_rechecks_contact_before_run_and_download(sales_scope, tmp_path, monkeypatch):
    client, server, _, web, _, sales, _ = sales_scope
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    body = dict(kind="report2:sale_out")
    result = client.post("/api/jobs/export", json=body, headers=web).json()
    link = "/api/jobs/" + result["job_id"] + "/download"
    assert client.get(link, headers=web).status_code == 200
    job = SimpleNamespace(id="test")

    def enqueue(func, *args, **kw):
        job.args = args
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    client.post("/api/jobs/export", json=body, headers=web).raise_for_status()
    rows = server._backup_tasks._collect(*job.args)[2]
    post(client, "custauth", username="seller", customers=["C"])
    assert client.get(link, headers=web).status_code == 404
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account("seller"), job)
    with pytest.raises(ValueError):
        server._backup_tasks._collect(*job.args)
    assert [r["单号"] for r in rows] == [sales["D"]]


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
