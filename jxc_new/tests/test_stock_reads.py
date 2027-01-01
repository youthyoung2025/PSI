"""Warehouse documents must use the login and permissions in the data snapshot."""
from contextlib import closing
from io import BytesIO

import openpyxl
import pytest

from conftest import misc_headers
from test_stock_access import (
    APPROVE, IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke, _seed_stock, clerk as clerk, snapshot,
)


def route(view, key, num, desktop, title):
    if view == "items":
        return "/api/misc/misc_in/items"
    if view == "query":
        return "/api/miscq?bname=" + title
    if view == "export":
        return "/api/export/miscq?btype=" + title
    if view == "list":
        return "/api/misc/" + key
    if view == "alias":
        return "/api/miscq/" + num
    if view == "mobile":
        return f"/api/mobile/document/{key}/{num}"
    assert view == "detail"
    return desktop


def read(client, url, headers, num):
    response = client.get(url, headers=headers)
    response.raise_for_status()
    if url.startswith("/api/export/"):
        with closing(openpyxl.load_workbook(BytesIO(response.content), read_only=True)) as wb:
            header, row = wb.active.values
            assert row[header.index("单据编号")] == num
            assert "transfer_state" not in header
        return
    data = response.json()
    head = data["head"] if isinstance(data, dict) else data[0]
    assert head["num"] == num and not head.get("transfer_state")
    return data


@pytest.mark.parametrize("view,key", [
    ("list", "misc_out"), ("items", "misc_in"), ("query", "check"), ("export", "transfer"),
    ("detail", "misc_in"), ("mobile", "transfer"),
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_stock_read_identity(clerk, monkeypatch, view, key, case, code):
    client, server, web, phone, _ = clerk
    num, desktop = _seed_stock(client, key)
    url = route(view, key, num, desktop, server._WEB_MISC[key])
    headers = phone if view in ("query", "mobile") else web
    read(client, url, headers, num)
    before = snapshot(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert snapshot(server) == before
    assert result.status_code == code, result.status_code
    assert set(result.json()) == {"detail"} and num not in result.text
    if case in ("logout", "expired"):
        other = f"/api/mobile/document/{key}/{num}" if headers is web else desktop
        read(client, other, phone if headers is web else web, num)


@pytest.mark.parametrize("view,key,permission", [
    ("list", "misc_in", "menu:q_qt_in"), ("items", "misc_in", "menu:q_qt_in"),
    ("detail", "misc_out", "stock"), ("alias", "misc_out", "menu:q_qt_out"),
    ("query", "transfer", "menu:r2_diaobo"), ("query", "check", "reports"),
    ("list", "wailiao", "menu:q_ww_ling"), ("detail", "watui", "menu:q_ww_tui"),
    ("alias", "wairu", "menu:q_ww_in"), ("list", "baoyi", "reports"),
    ("mobile", "check", "menu:r2_pandian"), ("mobile", "transfer", "stock"),
    ("mobile", "scrt", "menu:q_sc_ret"), ("mobile", "baoyi", "reports"),
    ("mobile", "baosun", "menu:r2_baosun"), ("mobile", "misc_in", "menu:q_qt_in"),
    ("mobile", "misc_out", "stock"), ("export", "check", "reports"),
    ("export", "baoyi", "menu:r2_baoyi"), ("export", "baosun", "stock"),
    ("export", "transfer", "export"), ("export", "check", "menu:export_all"),
])
def test_stock_read_revoked(clerk, monkeypatch, view, key, permission):
    client, server, web, phone, _ = clerk
    num, desktop = _seed_stock(client, key)
    title = server._WEB_MISC[key]
    url = route(view, key, num, desktop, title)
    headers = phone if view == "mobile" or (view, key) in {("query", "check"), ("list", "baoyi")} else web
    read(client, url, headers, num)
    before = snapshot(server)
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.get(url, headers=headers)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"} and num not in result.text
    assert client.get(url, headers=headers).status_code == 403
    if permission in ("export", "menu:export_all"):
        read(client, "/api/miscq?bname=" + title, web, num)
    assert snapshot(server) == before


@pytest.mark.parametrize("url,key", [
    ("/api/misc/misc_out", "misc_out"), ("/api/misc/misc_in/items", "misc_in"),
    ("/api/miscq?bname=调拨", "transfer"),
])
def test_stock_csv_needs_export_but_normal_query_does_not(clerk, monkeypatch, url, key):
    client, server, web, _, _ = clerk
    num, _ = _seed_stock(client, key)
    csv = url + ("&" if "?" in url else "?") + "csv_export=1"
    before = snapshot(server)
    original = read(client, csv, web, num)
    _before_write(server, monkeypatch, _revoke("export"))
    result = client.get(csv, headers=web)
    assert result.status_code == 403, result.status_code
    assert read(client, url, web, num) == original
    assert snapshot(server) == before


@pytest.mark.parametrize("key", ["misc_in", "misc_out", "transfer", "check"])
def test_stock_entry_revoked_hides_pending_but_not_history(clerk, monkeypatch, key):
    client, server, web, phone, _ = clerk
    num, desktop = _seed_stock(client, key)
    historical = desktop.rsplit("/", 1)[0]
    if key in ("check", "transfer"):
        historical += "?bname=" + server._WEB_MISC[key]
    pending = historical + ("&" if "?" in historical else "?") + "pending=1"
    before = snapshot(server)
    original = read(client, pending, phone, num)
    _before_write(server, monkeypatch, _revoke("menu:" + key))
    result = client.get(pending, headers=phone)
    assert result.status_code == 200 and result.json() == []
    assert client.get(pending, headers=web).json() == []
    assert read(client, historical, phone, num) == original
    assert not any(r["key"] == key for r in client.get("/api/mobile/queue", headers=phone).json())
    assert snapshot(server) == before


@pytest.mark.parametrize("view", ["detail", "alias", "mobile"])
@pytest.mark.parametrize("key,approved", [("misc_in", False), ("misc_out", True)])
def test_stock_entry_revoked_removes_actions_and_confirmation(clerk, monkeypatch, view, key, approved):
    client, server, web, phone, _ = clerk
    num, desktop = _seed_stock(client, key)
    if approved:
        client.post(desktop + "/audit", headers=misc_headers(client, desktop), json=APPROVE).raise_for_status()
    url = route(view, key, num, desktop, server._WEB_MISC[key])
    headers = phone if view == "mobile" else web
    before = snapshot(server)
    original = read(client, url, headers, num)
    assert original["head"]["actions"] == (["reverse"] if approved else ["edit", "audit", "delete"])
    assert original["head"].pop("expected")
    original["head"]["actions"] = []
    _before_write(server, monkeypatch, _revoke("products"))
    result = read(client, url, headers, num)
    assert result == original == read(client, desktop, web, num)
    assert snapshot(server) == before
