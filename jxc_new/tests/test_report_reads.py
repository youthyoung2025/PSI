"""Report rows, cached responses and exports must match the live account and ledger."""
from contextlib import closing
from io import BytesIO
import json
import sys
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from test_production_commit import business_state
from test_production_permissions import account
from test_production_reads import RULE, TITLES, change_role, create
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_trade_session import books
from test_workflows import DAY, line, order, post, trade


ALL = dict.fromkeys(TITLES, RULE)


@pytest.fixture
def viewer(trade):
    client, server = trade
    _, web, phone = account(client, server, "stock-clerk", {"production": ALL})
    post(client, "customers", name="D")
    post(client, "sale", **order("sale", line(1, 11)))
    post(client, "sale", **order("sale", line(2, 7), customer="D"))
    return client, server, web, phone


def read(client, path, headers):
    result = client.get("/api/" + path, headers=headers)
    result.raise_for_status()
    if path.startswith("export/"):
        with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as workbook:
            header, *rows = workbook.active.values
            assert header and rows
            return [dict(zip(header, row, strict=True)) for row in rows]
    data = result.json()
    if isinstance(data, dict) and "rows" in data:
        data = data["rows"]
    assert data
    return data


def rejected(client, path, headers, code=403):
    response = client.get("/api/" + path, headers=headers)
    assert response.status_code == code, response.status_code
    assert set(response.json()) == {"detail"}
    assert "content-disposition" not in response.headers


@pytest.mark.parametrize("path", [
    "report2/production_out", "report2/shoufacun", "report/profit", "export/sale_out",
    "dashboard", "dashboard2", "customers_credit",
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_report_login(viewer, monkeypatch, path, case, code):
    client, server, web, _ = viewer
    if "production" in path:
        create(client)
    read(client, path, web)
    before = books(server) | business_state(server)
    _interrupt_clerk(server, monkeypatch, web, case)
    rejected(client, path, web, code)
    assert books(server) | business_state(server) == before


@pytest.mark.parametrize("path,permission", [
    ("report2/production_out", "menu:q_prod_out"), ("export/production_in", "menu:r2_production_in"),
    ("report2/production_in", "stock"), ("export/sale_out", "menu:q_xs_out"),
    ("report2/sale_out", "menu:r2_sale_out"), ("report2/sale_order", "sale"),
    ("export/sale_quote", "menu:q_xs_quote"), ("report2/purchase_in", "menu:q_cg_in"),
    ("report2/purchase_order", "purchase"), ("report2/misc_in", "menu:q_qt_in"),
    ("report2/matplan", "menu:q_plan"), ("report2/wailiao", "menu:q_ww_ling"),
    ("report2/diaobo", "stock"), ("report2/pandian", "menu:r2_pandian"),
    ("report2/inout_summary", "stock"), ("export/shoufacun", "reports"),
    ("report2/jingying", "menu:r2_jingying"), ("report/sales_summary", "menu:r_sales"),
    ("report/product_rank", "menu:r_rank"), ("export/profit", "menu:r_profit"),
    ("report/inventory_summary", "menu:r_inventory"), ("report/customer_account", "menu:r_customer"),
    ("export/customer_account", "menu:c_flow"), ("dashboard", "menu:dashboard"),
    ("dashboard2", "reports"), ("customers_credit", "menu:bizcenter"),
])
def test_report_revoked(viewer, monkeypatch, path, permission):
    client, server, web, _ = viewer
    if path.startswith("export/production"):
        create(client, "prod_in")
    if path == "export/sale_quote":
        post(client, "quote", wid=1, mdate=DAY, customer="C", items=[line(1)])
    if path.startswith("export/"):
        read(client, path, web)
    else:
        client.get("/api/" + path, headers=web).raise_for_status()
    before = books(server) | business_state(server)
    change_role(server, monkeypatch, production=ALL, **{permission: False})
    rejected(client, path, web)
    rejected(client, path, web)
    assert books(server) | business_state(server) == before


@pytest.mark.parametrize("key", TITLES)
@pytest.mark.parametrize("mobile", [False, True])
@pytest.mark.parametrize("permission", ["export", "menu:export_all"])
def test_production_csv(viewer, monkeypatch, key, mobile, permission):
    client, server, web, phone = viewer
    headers = phone if mobile else web
    num = create(client, key)
    path = "productions?ptype=" + TITLES[key]
    csv = path + "&csv_export=1"
    rows = read(client, path, headers)
    assert rows[0]["num"] == num and read(client, csv, headers) == rows
    before = business_state(server)
    change_role(server, monkeypatch, production=ALL, **{permission: False})
    rejected(client, csv, headers)
    assert read(client, path, headers) == rows
    assert business_state(server) == before


@pytest.mark.parametrize("path", [
    "report2/production_in", "report2/production_out", "report2/shoufacun", "report2/sale_out",
    "report2/inout_summary", "report/sales_summary", "report/product_rank", "report/customer_account",
    "report/inventory_summary", "report/profit",
])
@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_only_export_revoked(viewer, monkeypatch, path, fmt):
    client, server, web, _ = viewer
    if "production" in path:
        create(client, "prod_" + path.rsplit("_", 1)[1])
    export = path + "?csv_export=1" if fmt == "csv" else "export/" + path.split("/")[1]
    rows = read(client, path, web)
    read(client, export, web)
    change_role(server, monkeypatch, production=ALL, **{"menu:export_all" if fmt == "csv" else "export": False})
    rejected(client, export, web)
    assert read(client, path, web) == rows


@pytest.mark.parametrize("key", TITLES)
@pytest.mark.parametrize("fmt", ["json", "csv", "xlsx"])
def test_production_report_changes_department(viewer, monkeypatch, key, fmt):
    client, server, web, _ = viewer
    allowed = create(client, key, dept="2")
    hidden = create(client, key, dept="3")
    path = ("export/" if fmt == "xlsx" else "report2/") + key.replace("prod_", "production_")
    if fmt == "csv":
        path += "?csv_export=1"
    assert {r["单号"] for r in read(client, path, web)} == {allowed, hidden}
    before = business_state(server)
    change_role(server, monkeypatch, production={key: dict(RULE, scope="department", department=2)})
    rows = read(client, path, web)
    assert [r["单号"] for r in rows] == [allowed]
    assert rows == read(client, path, web)
    assert business_state(server) == before


@pytest.mark.parametrize("path", [
    "report2/sale_quote", "report2/sale_order", "report2/sale_out", "report2/sale_out?csv_export=1",
    "export/sale_out", "dashboard", "customers_credit",
])
def test_report_demotion_restricts_only_customer_details(viewer, monkeypatch, path):
    client, server, web, _ = viewer
    for customer in ("C", "D"):
        data = dict(mdate=DAY, wid=1, items=[line(1)])
        post(client, "porder/sale", **data, partner=customer)
        post(client, "quote", **data, customer=customer)
    post(client, "custauth", username="stock-clerk", customers=["D"])
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.commit()

    def customers():
        data = read(client, path, web)
        if path == "dashboard":
            assert data["today_sale"] == 25
            return {r["customer"] for r in data["recent_bills"]}
        return {r["name" if path == "customers_credit" else "客户"] for r in data}

    assert customers() == {"C", "D"}
    before = books(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    assert customers() == {"D"}
    assert customers() == {"D"}
    assert read(client, "report2/jingying", web)[0]["amount"] == 25
    assert read(client, "report/sales_summary", web)[0]["amount"] == 25
    assert read(client, "dashboard2", web)["today_sale"] == 25
    assert books(server) == before


@pytest.mark.parametrize("kind,change", [
    ("report2:production_out", "department"), ("report2:production_in", "menu:q_prod_in"),
    ("report2:shoufacun", "export"), ("report2:inout_summary", "stock"),
    ("report2:sale_out", "contacts"), ("report2:jingying", "menu:r2_jingying"),
    ("customers_credit", "contacts"), ("customers_credit", "customers"),
])
def test_job_scope_must_match_during_collection(viewer, monkeypatch, tmp_path, kind, change):
    client, server, _, _ = viewer
    if "production" in kind:
        create(client, "prod_" + kind.rsplit("_", 1)[1])
    post(client, "custauth", username="stock-clerk", customers=["C"])
    monkeypatch.setitem(sys.modules, "server", server)
    tasks = server._backup_tasks
    monkeypatch.setattr(tasks, "EXPORT_DIR", str(tmp_path / "reports"))
    user = server._web_account("stock-clerk")
    params = dict(requested_by=user["username"], user_id=user["id"], epoch=user["job_epoch"],
                  scope=server._export_scope(user, kind))
    assert tasks._collect(kind, params)[2]
    before = books(server) | business_state(server)
    collect = tasks._collect_rows

    def overlap(*args):
        # Both the initial and final permission checks would see the original role.
        with closing(server.db()) as c:
            if change == "contacts":
                c.execute("UPDATE customer_auth SET customer='D' WHERE username='stock-clerk'")
            elif change == "department":
                rule = {"production": {"prod_out": dict(RULE, scope="department", department=2)}}
                c.execute("UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps(rule),))
            else:
                _revoke(change)(c)
            c.commit()
        try:
            return collect(*args)
        finally:
            with closing(server.db()) as c:
                c.execute("UPDATE customer_auth SET customer='C' WHERE username='stock-clerk'")
                c.execute("UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps(user["perms"]),))
                c.commit()

    monkeypatch.setattr(tasks, "_collect_rows", overlap)
    with pytest.raises(HTTPException) as error:
        tasks.export_excel(kind, params)
    assert error.value.status_code == 403
    assert not list((tmp_path / "reports").glob("*"))
    assert books(server) | business_state(server) == before


@pytest.mark.parametrize("case", ["logout", "wrong_owner"])
def test_sync_export_uses_its_own_login(viewer, monkeypatch, tmp_path, case):
    client, server, web, _ = viewer
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    tasks = server._backup_tasks
    monkeypatch.setattr(tasks, "EXPORT_DIR", str(tmp_path / "reports"))
    collect = tasks._collect_rows

    def overlap(*args):
        if case == "logout":
            server._token_del(web["Authorization"].removeprefix("Bearer "))
        else:
            other = server._web_account("admin")
            server._ctx_user.set(dict(other, file_export=True, job_scope=server._export_scope(other, args[1])))
        return collect(*args)

    monkeypatch.setattr(tasks, "_collect_rows", overlap)
    response = client.post("/api/jobs/export", headers=web, json=dict(kind="report2:sale_out"))
    assert response.status_code == 401
    assert not list((tmp_path / "reports").glob("*"))


@pytest.mark.parametrize("key", TITLES)
def test_production_job_demotion_rejects_mixed_documents(viewer, key):
    client, server, web, _ = viewer
    kind = "report2:" + key.replace("prod_", "production_")
    path = kind.replace(":", "/")
    rule = dict(scope="all", create=True, edit="scope", delete="scope", audit=True, reverse=True, self_audit=True)
    valid = create(client, key)
    num = post(client, "production/" + key[5:] + "_batch", wid=1, mdate=DAY, dept="3",
               receiver="Worker", items=[line(1), line(2)])["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET dept='2' WHERE num=? AND qty=2", (num,))
        c.execute("UPDATE users SET is_admin=1,perms=? WHERE username='stock-clerk'",
                  (json.dumps({"production": {key: rule}}),))
        c.commit()
    owner = server._job_reader(server._web_account("stock-clerk"))
    params = dict(requested_by=owner["username"], user_id=owner["id"], epoch=owner["job_epoch"],
                  scope=server._export_scope(owner, kind))
    job = SimpleNamespace(args=(kind, params))
    server._check_export_job(owner, job)
    assert {r["单号"] for r in read(client, path, web)} == {valid, num}
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'")
        c.commit()
    current = server._job_reader(server._web_account("stock-clerk"))
    assert owner["production"][key] == current["production"][key]
    assert {r["单号"] for r in read(client, path, web)} == {valid}
    with pytest.raises(HTTPException) as error:
        server._check_export_job(current, job)
    assert error.value.status_code == 403
