"""The same account should have the same order permissions on both clients."""
from contextlib import closing
from datetime import date
from io import BytesIO
import sys
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from test_production_permissions import account


@pytest.mark.parametrize("path,key,query,target", [
    ("quote", "quote", "q_xs_quote", "sale"),
    ("porder/sale", "sale_order", "q_xs_order", "sale"),
    ("porder/purchase", "purchase_order", "q_cg_order", "purchase"),
])
def test_order_permissions_refresh_on_both_clients(app, path, key, query, target):
    client, server = app
    uid, web, phone = account(client, server, "clerk", {target: False})
    url = "/api/" + path
    conversion = url + ("/tosale" if key == "quote" else "/tobill")
    day = date.today().isoformat()
    data = dict(wid=1, mdate=day, items=[dict(pid=1, qty=1, price=10)])
    data["customer" if key == "quote" else "partner"] = "C"
    num = client.post(url, json=data).json()["num"]
    source = url + "/" + num
    convert = dict(num=num, mdate=day)
    report = "sale_quote" if key == "quote" else key

    def grant(perms):
        client.put(f"/api/users/{uid}/perms", json={"perms": perms}).raise_for_status()

    for headers in (phone, web):
        assert client.get(url, headers=headers).status_code == 403
        assert client.get(source, headers=headers).status_code == 403
        assert client.post(url, headers=headers, json=data).status_code == 403
        assert client.post(conversion, headers=headers, json=convert).status_code == 403
    assert client.get("/api/report2/" + report, headers=web).status_code == 403
    assert client.get("/api/export/" + report, headers=web).status_code == 403
    assert client.post("/api/jobs/export", headers=web, json=dict(kind="report2:" + report)).status_code == 403
    grant({"menu:" + key: False})
    for headers in (phone, web):
        assert client.get(source, headers=headers).json()["head"]["num"] == num
        assert client.post(url, headers=headers, json=data).status_code == 403
        assert client.post(conversion, headers=headers, json=convert).status_code == 403
    assert client.delete(source, headers=web).status_code == 403
    grant({"menu:r2_" + report: False})
    assert client.get(source, headers=web).status_code == 200
    assert client.get("/api/report2/" + report, headers=web).status_code == 403
    grant({"menu:" + query: False})
    assert client.get("/api/report2/" + report, headers=web).status_code == 403
    for headers in (phone, web):
        assert client.get(url, headers=headers).status_code == 403
        assert client.get(source, headers=headers).status_code == 403
        assert client.post(conversion, headers=headers, json=convert).status_code == 403
        client.post(url, headers=headers, json=data).raise_for_status()
    assert client.delete(source, headers=web).status_code == 403
    grant({"menu:" + target: False})
    for headers in (phone, web):
        assert client.post(conversion, headers=headers, json=convert).status_code == 403
    assert client.get("/api/" + target).json() == []
    grant({})
    assert len(client.get(url, headers=web).json()) == 3
    assert len(client.get("/api/report2/" + report, headers=web).json()["rows"]) == 3
    client.post(conversion, headers=web, json=convert).raise_for_status()
    assert len(client.get("/api/" + target).json()) == 1


def test_customer_authorization_replaces_list_for_live_sessions(app):
    client, server = app
    _, web, phone = account(client, server, "clerk")
    for name in ("A", "B"):
        client.post("/api/customers", json=dict(name=name)).raise_for_status()
    for selected, expected in [(["A", "A"], ["A"]), (["B"], ["B"]), ([], ["A", "B"])]:
        req = dict(username="clerk", customers=selected)
        assert client.post("/api/custauth", headers=web, json=req).status_code == 403
        client.post("/api/custauth", json=req).raise_for_status()
        assert len(client.get("/api/custauth?username=clerk").json()) == len(set(selected))
        assert len(client.get("/api/customers").json()) == 2
        for headers in (phone, web):
            rows = client.get("/api/customers", headers=headers).json()
            assert [r["name"] for r in rows] == expected
        options = client.get("/api/mobile/options/sale", headers=phone).json()
        assert [r["name"] for r in options["partners"]] == expected


def restricted(client, server):
    uid, web, _ = account(client, server, "clerk")
    for name in ("A", "B"):
        client.post("/api/customers", json=dict(name=name)).raise_for_status()
    client.post("/api/custauth", json=dict(username="clerk", customers=["A"])).raise_for_status()
    return uid, web


def test_customer_master_and_credit_follow_contact_list(app):
    client, server = app
    uid, web = restricted(client, server)
    export = client.get("/api/export/customers", headers=web)
    export.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(export.content), read_only=True)) as book:
        header, *rows = book.active.values
        assert [r[header.index("name")] for r in rows] == ["A"]
    assert [r["name"] for r in client.get("/api/customers_credit", headers=web).json()] == ["A"]
    assert client.put("/api/customers/2", headers=web, json=dict(name="B", phone="1")).status_code == 404
    assert client.delete("/api/customers/2", headers=web).status_code == 404
    assert client.post("/api/customer_credit/2", headers=web, json=dict(credit_limit=50)).status_code == 404
    client.post("/api/customer_credit/1", headers=web, json=dict(credit_limit=50)).raise_for_status()
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"customers": False})).raise_for_status()
    assert client.get("/api/export/customers", headers=web).status_code == 403
    assert client.post("/api/customer_credit/1", headers=web, json=dict(credit_limit=0)).status_code == 403
    assert [row["credit_limit"] for row in client.get("/api/customers").json()] == [50, 0]


def test_credit_exports_recheck_scope_after_authorization_changed(app, monkeypatch, tmp_path):
    client, server = app
    _, web = restricted(client, server)
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    data = dict(kind="customers_credit")
    result = client.post("/api/jobs/export", json=data, headers=web).json()
    assert result["result"]["rows"] == 1
    link = "/api/jobs/" + result["job_id"] + "/download"
    assert client.get(link, headers=web).status_code == 200
    job = SimpleNamespace(id="test", get_status=lambda **kw: "queued")

    def enqueue(func, *args, **kw):
        job.args = args
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    client.post("/api/jobs/export", json=data, headers=web).raise_for_status()
    rows = server._backup_tasks._collect(*job.args)[2]
    assert [row["name"] for row in rows] == ["A"]
    client.post("/api/custauth", json=dict(username="clerk", customers=["B"])).raise_for_status()
    assert client.get(link, headers=web).status_code == 404
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account("clerk"), job)
    with pytest.raises((HTTPException, ValueError)):
        server._backup_tasks._collect(*job.args)


def test_credit_guard_cannot_be_disabled_by_invalid_values(app):
    client, _ = app
    client.post("/api/customers", json=dict(name="A")).raise_for_status()
    client.post("/api/credit_mode", json=dict(mode="block")).raise_for_status()
    client.post("/api/customer_credit/1", json=dict(credit_limit=10)).raise_for_status()
    assert client.post("/api/credit_mode", json=dict(mode="unknown")).status_code == 400
    assert client.post("/api/customer_credit/1", json=dict(credit_limit=-1)).status_code == 400
    assert client.post("/api/customer_credit/99", json=dict(credit_limit=0)).status_code == 404
    assert client.post("/api/sysconfig", json=dict(kv={"credit_mode": "off"})).status_code == 409
    assert client.get("/api/credit_mode").json() == {"mode": "block"}
    assert client.get("/api/customers_credit").json()[0]["credit_limit"] == 10


@pytest.mark.parametrize("denied", ["bank", "menu:bizcenter"])
def test_period_operations_require_finance_and_business_menu(app, denied, monkeypatch):
    client, server = app
    uid, web, _ = account(client, server, "clerk", {denied: False})
    month = date.today().isoformat()[:7]
    close = "/api/month_close/" + month
    reopen = "/api/period_reopen/" + month
    job = "/api/jobs/month_close"
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    assert client.post(close, headers=web).status_code == 403
    assert client.post(job, json=dict(period=month), headers=web).status_code == 403
    client.post(close).raise_for_status()
    assert client.post(reopen, headers=web).status_code == 403
    assert client.get("/api/periods").json()[0]["status"] == "已结账"
    for path in ("/api/ledger/" + month, "/api/vouchers", "/api/periods"):
        assert client.get(path, headers=web).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    client.post(reopen, headers=web).raise_for_status()
    client.post(job, headers=web, json=dict(period=month)).raise_for_status()


def test_queued_month_close_rechecks_role_at_execution(app, monkeypatch):
    client, server = app
    uid, web, _ = account(client, server, "clerk")
    monkeypatch.setitem(sys.modules, "server", server)
    job = SimpleNamespace(id="test", get_status=lambda **kw: "queued")

    def enqueue(func, *args, **kw):
        job.args = args
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    client.post("/api/jobs/month_close", json=dict(period="2025-01"), headers=web).raise_for_status()
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"bank": False})).raise_for_status()
    with pytest.raises(HTTPException) as exc:
        server._backup_tasks.month_close_job(*job.args)
    assert exc.value.status_code == 403
    assert client.get("/api/periods").json() == []
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    assert server._backup_tasks.month_close_job(*job.args)["ok"] == 1
