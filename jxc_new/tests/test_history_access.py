"""Report reads, shared snapshots, workbook downloads and queued exports use one policy."""
from contextlib import closing
from io import BytesIO
import json
import sys
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from test_production_permissions import account


@pytest.fixture
def viewer(app, monkeypatch, tmp_path):
    client, server = app
    uid, web, _ = account(client, server, "history")
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")

    def deny(*keys):
        perms = dict.fromkeys(keys, False)
        client.put(f"/api/users/{uid}/perms", json=dict(perms=perms)).raise_for_status()

    yield client, server, web, deny
    if not server.dbcompat._PG:
        server.dbcompat.close_sqlite_pool()


@pytest.mark.parametrize("report,menu", [
    ("sales_summary", "r_sales"), ("product_rank", "r_rank"), ("profit", "r_profit"),
    ("customer_account", "r_customer"), ("inventory_summary", "r_inventory"),
])
def test_legacy_report_menu_and_module(viewer, report, menu):
    client, _, web, deny = viewer
    client.post("/api/sale", json=dict(wid=1, customer="C", mdate="2024-06-01",
                                       items=[dict(pid=1, qty=1, price=9)])).raise_for_status()
    data, file = "/api/report/" + report, "/api/export/" + report
    for permission in ("reports", "menu:" + menu):
        deny(permission)
        client.get(data).raise_for_status()
        assert client.get(file, headers=web).status_code == 403
        assert client.get(data, headers=web).status_code == 403
    deny()
    client.get(data, headers=web).raise_for_status()
    client.get(file, headers=web).raise_for_status()


def test_every_report_menu_before_cache_download_and_enqueue(viewer):
    client, server, web, deny = viewer
    reports = {*server.BILL_REPORTS, *server.MISC_REPORTS, "diaobo", "pandian",
               "inout_summary", "shoufacun", "jingying", "matplan"}
    deny(*("menu:r2_" + name for name in reports))
    leaked = []
    for name in sorted(reports):
        path = "/api/report2/" + name
        client.get(path).raise_for_status()
        statuses = (
            client.get(path, headers=web).status_code,
            client.get("/api/export/" + name, headers=web).status_code,
            client.post("/api/jobs/export", json={"kind": "report2:" + name}, headers=web).status_code,
        )
        if statuses != (403, 403, 403):
            leaked.append((name, statuses))
    assert not leaked, leaked
    deny()
    for name in reports:
        client.get("/api/report2/" + name, headers=web).raise_for_status()


def test_source_query_required_for_stock_documents(viewer):
    client, _, web, deny = viewer
    sources = dict(misc_in="q_qt_in", misc_out="q_qt_out", matplan="q_plan",
                   watui="q_ww_tui", wairu="q_ww_in", wailiao="q_ww_ling")
    for keys in (["menu:" + key for key in sources.values()], ["stock"]):
        deny(*keys)
        for name in sources:
            assert client.get("/api/report2/" + name, headers=web).status_code == 403
            assert client.get("/api/export/" + name, headers=web).status_code == 403
            assert client.post("/api/jobs/export", json={"kind": "report2:" + name}, headers=web).status_code == 403


def test_dashboard_permission_applies_before_shared_cache(viewer):
    client, _, web, deny = viewer
    for key in ("menu:dashboard", "reports"):
        deny(key)
        for path in ("/api/dashboard2", "/api/dashboard"):
            client.get(path).raise_for_status()
            assert client.get(path, headers=web).status_code == 403


def test_report_view_is_not_export_permission(viewer):
    client, _, web, deny = viewer
    for key in ("export", "menu:export_all"):
        deny(key)
        client.get("/api/report2/shoufacun", headers=web).raise_for_status()
        for name in ("shoufacun", "profit", "categories", "bank_accounts"):
            assert client.get("/api/export/" + name, headers=web).status_code == 403
        for name in ("report2:shoufacun", "customers_credit", "finance_summary"):
            assert client.post("/api/jobs/export", json=dict(kind=name), headers=web).status_code == 403
    for key in ("products", "menu:categories"):
        deny(key)
        assert client.get("/api/export/categories", headers=web).status_code == 403


def test_queued_report_rechecks_menu_after_submission(viewer, monkeypatch):
    client, server, web, deny = viewer
    job = SimpleNamespace(id="test")

    def enqueue(func, *args, **kw):
        job.args = args
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    client.post("/api/jobs/export", json=dict(kind="report2:jingying"), headers=web).raise_for_status()
    deny("menu:r2_jingying")
    with pytest.raises(HTTPException):
        server._backup_tasks._collect(*job.args)
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account("history"), job)


def test_misc_export_matches_report_columns_and_filtered_rows(viewer):
    client, _, web, _ = viewer
    for day in ("2024-06-01", "2025-06-01"):
        client.post("/api/misc/misc_in", json=dict(wid=1, mdate=day, reason="return",
                                                   items=[dict(pid=2, qty=1, price=8)])).raise_for_status()
    params = dict(d1="2024-06-01", d2="2024-06-30")
    report = client.get("/api/report2/misc_in", params=params, headers=web).json()
    assert len(report["rows"]) == 1
    file = client.get("/api/export/misc_in", params=params, headers=web)
    with closing(openpyxl.load_workbook(BytesIO(file.content), read_only=True)) as wb:
        header, row = wb.active.values
        assert list(header) == report["cols"]
        assert row == tuple(value if value != "" else None for value in report["rows"][0].values())


def test_csv_refresh_is_authorized_before_using_cached_data(viewer):
    client, _, web, deny = viewer
    for key in ("export", "menu:export_all"):
        deny(key)
        for path in ("report2/shoufacun", "sale", "products", "stock2"):
            url = "/api/" + path
            client.get(url, headers=web).raise_for_status()
            assert client.get(url, params=dict(csv_export=1), headers=web).status_code == 403
    deny()
    client.get("/api/report2/shoufacun?csv_export=1", headers=web).raise_for_status()


def test_inventory_query_export_filters_and_authorization(viewer):
    client, server, web, deny = viewer
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.commit()
    for day in ("2024-06-01", "2025-06-01", "2025-06-02"):
        num = client.post("/api/transfer", json=dict(mdate=day, wid_from=1, wid_to=2,
                                                    items=[dict(pid=1, qty=1)])).json()["num"]
    client.post(f"/api/miscq/{num}/audit", json=dict(status="已审核")).raise_for_status()
    params = dict(btype="调拨", wfrom=1, wto=2, d1="2025-01-01", audit="已审核")
    url = "/api/export/miscq"
    result = client.get(url, params=params, headers=web)
    result.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as wb:
        header, row = wb.active.values
        assert row[header.index("单据编号")] == num
        assert row[header.index("调入仓库")] == "Second"
        assert "transfer_state" not in header
    assert client.get(url, params=dict(params, wto=1), headers=web).status_code == 400
    for key in ("reports", "stock", "menu:r2_diaobo", "export"):
        deny(key)
        assert client.get(url, params=params, headers=web).status_code == 403


def test_legacy_flags_agree_for_login_web_mobile_and_worker(app):
    client, server = app
    stored = {"reports": 1, "menu:r2_shoufacun": 0, "menu:q_qt_out": 0, "export": 0, "bank": 0}
    uid, web, phone = account(client, server, "legacy", stored)
    assert client.get("/api/report2/shoufacun", headers=web).status_code == 403
    assert client.get("/api/export/products", headers=web).status_code == 403
    assert client.post("/api/jobs/month_close", headers=web, json={"period": "2025-03"}).status_code == 403
    for headers in (web, phone):
        assert client.get("/api/misc/misc_out", headers=headers).status_code == 403
    assert client.get("/api/mobile/workspace", headers=phone).json()["rights"]["misc_out"]["read"] is False
    login = client.post("/api/login", json=dict(username="legacy", password="admin")).json()
    current = client.get("/api/current_user", headers=web).json()
    admin_view = next(u for u in client.get("/api/users").json() if u["id"] == uid)
    for perms in (login["perms"], current["perms"], json.loads(admin_view["perms"]), server._web_account("legacy")["perms"]):
        assert perms["export"] is False and perms["reports"] is True
    with closing(server.db()) as c:
        assert c.execute("SELECT perms FROM users WHERE id=?", (uid,)).fetchone()[0] == json.dumps(stored)
        assert not c.execute("SELECT 1 FROM periods").fetchone()


def test_permission_edits_validate_flags_before_saving(app):
    client, server = app
    uid, web, _ = account(client, server, "flag-edit", {"production": {"prod_out": {"scope": "self"}}})
    path = f"/api/users/{uid}/perms"
    client.put(path, json={"perms": {"export": 0, "menu:r2_jingying": 1}}).raise_for_status()
    for value in (None, "false", "0", 2, -1, [], {}):
        assert client.put(path, json={"perms": {"menu:export_all": value}}).status_code == 400
    with closing(server.db()) as c:
        stored = json.loads(c.execute("SELECT perms FROM users WHERE id=?", (uid,)).fetchone()[0])
        assert stored["export"] is False and stored["menu:r2_jingying"] is True
        assert stored["production"]["prod_out"]["scope"] == "self"
    assert client.get("/api/export/products", headers=web).status_code == 403
    assert client.get("/api/report2/jingying", headers=web).status_code == 200


def test_bad_stored_flag_cannot_enable_export_or_other_restricted_menus(app):
    client, server = app
    uid, web, _ = account(client, server, "flag-read", {"export": "0", "menu:r2_jingying": None})
    assert client.get("/api/export/products", headers=web).status_code == 403
    assert client.get("/api/report2/jingying", headers=web).status_code == 403
    assert client.get("/api/report2/shoufacun", headers=web).status_code == 200
    with closing(server.db()) as c:
        assert json.loads(c.execute("SELECT perms FROM users WHERE id=?", (uid,)).fetchone()[0])["export"] == "0"
