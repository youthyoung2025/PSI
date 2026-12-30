"""Report reads, shared snapshots, workbook downloads and queued exports use one policy."""
from contextlib import closing
from io import BytesIO
import json
import sys
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException
from conftest import production_review

from test_production_permissions import account, body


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


@pytest.mark.parametrize("reuse", ["0", "1"])
def test_stock_menu_checked_before_lists_hints_and_shared_snapshots(viewer, monkeypatch, reuse):
    client, server, web, deny = viewer
    monkeypatch.setenv("JXC_SNAPSHOT_REUSE", reuse)
    urls = ("/api/stock", "/api/stock?wid=1&for_bill=1", "/api/stock2?kw=Material",
            "/api/stock_history", "/api/stock_history?date=2025-01-01&wid=1")
    for key in ("menu:stock", "stock"):
        deny(key)
        for url in urls:
            client.get(url).raise_for_status()
        hits = server._snapshots.snapshot()["hits_total"]
        statuses = {url: client.get(url, headers=web).status_code for url in urls}
        assert client.get("/api/export/stock", headers=web).status_code == 403
        assert client.get("/api/stock2?csv_export=1", headers=web).status_code == 403
        assert set(statuses.values()) == {403}, statuses
        assert server._snapshots.snapshot()["hits_total"] == hits
    deny("menu:moves", "menu:export_all")
    for url in urls:
        client.get(url, headers=web).raise_for_status()
    assert client.get(urls[1], headers=web).json() == [{"pid": 1, "wid": 1, "qty": 10}]
    assert client.get("/api/export/stock", headers=web).status_code == 403
    deny("menu:stock")
    assert all(client.get(url, headers=web).status_code == 403 for url in urls)


def test_issue_without_stock_menu_still_checks_stock_and_can_be_saved(app):
    client, server = app
    _, web, phone = account(client, server, "maker", {"menu:stock": False})
    for headers, name in ((phone, "mobile"), (web, "desktop")):
        assert client.get("/api/stock", headers=headers).status_code == 403
        req = body(name)
        req["items"][0]["qty"] = 11
        assert client.post("/api/production/out_batch", headers=headers, json=req).status_code == 400
        client.post("/api/production/out_batch", headers=headers, json=body(name)).raise_for_status()
    options = client.get("/api/mobile/options/prod_out/products?wid=1", headers=phone).json()
    assert options and all(p["available"] is None for p in options)
    assert client.get("/api/products?for_bill=1", headers=web).json()
    assert client.get("/api/stock?wid=1").json()[0]["qty"] == 10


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


def movement_numbers(client, web, params):
    result = client.get("/api/export/moves", params=params, headers=web)
    result.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as wb:
        header, *rows = wb.active.values
        assert header == ("mdate", "billnum", "btype", "code", "name", "warehouse",
                          "qty", "price", "direction", "operator")
        return [row[1] for row in rows]


@pytest.mark.parametrize("params,expected", [
    ({}, ["A3", "B2", "A1"]),
    (dict(d1="2026-12-01"), ["A3", "B2"]),
    (dict(d2="2026-11-30"), ["A1"]),
    (dict(wid=1), ["A3", "A1"]),
    (dict(direction=-1), ["B2"]),
    (dict(pcode="B"), ["A3"]),
    (dict(pname="ater"), ["B2", "A1"]),
    (dict(billnum="A"), ["A3", "A1"]),
    (dict(btype="采购入库"), ["A1"]),
    (dict(kw="B2"), ["B2"]),
    (dict(kw="sku-1"), ["B2", "A1"]),
    (dict(d1="2026-12-01", d2="2026-12-01", wid=1, kw="A"), ["A3"]),
])
def test_movements_match_filtered_workbook(viewer, params, expected):
    client, server, web, _ = viewer
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("UPDATE products SET barcode='sku-1' WHERE id=1")
        c.executemany("INSERT INTO stock_moves(billnum,mdate,wid,pid,direction,btype,qty,price) "
                      "VALUES(?,?,?,?,?,?,1,9)", [
                          ("A1", "2026-11-30 23:59:59", 1, 1, 1, "采购入库"),
                          ("B2", "2026-12-01", 2, 1, -1, "销售出库"),
                          ("A3", "2026-12-01", 1, 2, 1, "其他入库"),
                      ])
        c.commit()
    rows = client.get("/api/moves", headers=web, params=params).json()
    assert [r["billnum"] for r in rows] == expected
    assert movement_numbers(client, web, params) == expected
    assert client.get("/api/moves", headers=web, params=dict(params, preview=1)).json() == {
        "rows": rows, "has_more": False}


def test_movements_live_menu_export_and_production_scope(app):
    client, server = app
    uid, web, phone = account(client, server, "watcher")
    doc = client.post("/api/production/out_batch", json=body("A")).json()["num"]
    production_review(client, doc).raise_for_status()
    other = client.post("/api/misc/misc_in", json=dict(wid=1, mdate="2026-11-30", reason="return",
                                                       items=[dict(pid=2, qty=1, price=8)])).json()["num"]
    assert client.get("/api/moves", params={"billnum": other}).json() == []
    from conftest import misc_headers
    url = f"/api/misc/misc_in/{other}/audit"
    client.post(url, json=dict(status="已审核"), headers=misc_headers(client, url)).raise_for_status()
    assert client.get("/api/moves", params={"billnum": other}).json()[0]["auditor"]
    for key in ("menu:moves", "stock", "export", "menu:export_all", ""):
        perms = {"production": {"prod_out": {"scope": "self"}}}
        if key:
            perms[key] = False
        client.put(f"/api/users/{uid}/perms", json=dict(perms=perms)).raise_for_status()
        for headers in (web, phone):
            data = client.get("/api/moves", headers=headers)
            if key in ("menu:moves", "stock"):
                assert data.status_code == 403
            else:
                assert [r["billnum"] for r in data.json()] == [other]
        if key:
            assert client.get("/api/export/moves", headers=web).status_code == 403
        else:
            assert movement_numbers(client, web, {}) == [other]
            assert not client.get("/api/moves", headers=web, params={"kw": doc}).json()
            assert client.get("/api/export/moves", headers=web, params={"kw": doc}).status_code == 400
    assert set(movement_numbers(client, {}, {})) == {doc, other}


def test_movements_preview_does_not_truncate_excel(viewer):
    client, server, web, _ = viewer
    with closing(server.db()) as c:
        c.executemany("INSERT INTO stock_moves(billnum,mdate,wid,pid,qty,direction) VALUES(?,?,1,1,1,1)",
                      [(f"X{i}", "2026-11-30" if i == 0 else "2026-12-01") for i in range(1001)])
        c.commit()
    for day, more in [("2026-11-30", True), ("2026-12-01", False)]:
        params = dict(d1=day)
        expected = [f"X{i}" for i in range(1000, 0, -1)]
        rows = client.get("/api/moves", headers=web, params=params).json()
        assert [r["billnum"] for r in rows] == expected
        assert client.get("/api/moves", headers=web, params=dict(params, preview=1)).json() == {
            "rows": rows, "has_more": more}
        assert movement_numbers(client, web, params) == expected + (["X0"] if more else [])


@pytest.mark.parametrize("params", [dict(d1="2026-02-29"), dict(d2="20261201"),
                                    dict(d1="2026-12-01", d2="2026-11-30")])
def test_movements_reject_invalid_periods(viewer, params):
    client, _, web, _ = viewer
    for path in ("/api/moves", "/api/export/moves"):
        response = client.get(path, headers=web, params=params)
        assert response.status_code == 400 and "日期" in response.json()["detail"]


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
