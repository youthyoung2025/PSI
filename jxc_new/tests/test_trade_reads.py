"""Trade history, document details and list reads must use the same current access rules."""
from contextlib import closing
from io import BytesIO

import openpyxl
import pytest

from test_production_permissions import account
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_trade_session import books
from test_workflows import DAY, line, order, post, review, trade


TITLES = {"sale": "销售单", "purchase": "采购单"}
QUERY = {"sale": "q_xs_out", "purchase": "q_cg_in", "sale_return": "q_xs_ret", "purchase_return": "q_cg_ret"}
RETURNS = {"sale_return": ("XT", "C"), "purchase_return": ("CT", "S")}


@pytest.fixture
def reader(trade):
    client, server = trade
    _, web, phone = account(client, server, "stock-clerk")
    return client, server, web, phone


def create(client, kind, *, submit=True):
    if kind in RETURNS:
        return post(client, kind, partner=RETURNS[kind][1], mdate=DAY, wid=1, items=[line(1)])["num"]
    num = post(client, kind, **order(kind, line(1), line(2)))["num"]
    if submit:
        post(client, "approval_flow/" + TITLES[kind],
             levels=[dict(level=1, approver="stock-clerk"), dict(level=2, approver="B")])
        assert review(client, f"{kind}/{num}")["status"] == "审批中"
    return num


def path(view, kind, num):
    if view == "steps":
        return "/api/approvals/" + num
    if view == "logs":
        return "/api/approval/logs/" + num
    if view == "excel":
        return "/api/export/" + kind
    root = "/api/purchase" if kind in RETURNS else "/api/" + kind
    if view == "detail":
        return root + "/" + num
    filters = ["numfilter=" + RETURNS[kind][0]] if kind in RETURNS else []
    if view != "list":
        filters.append({"numbers": "for_bill=1", "pending": "pending=1", "csv": "csv_export=1"}[view])
    return root + ("?" + "&".join(filters) if filters else "")


def visible(client, url, headers, num):
    result = client.get(url, headers=headers)
    result.raise_for_status()
    if url.startswith("/api/export/"):
        with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as wb:
            header, row = wb.active.values
            assert row[header.index("num")] == num and "period_closed" not in header
        return
    data = result.json()
    if isinstance(data, list):
        assert data and all(r.get("billnum", r.get("num")) == num for r in data)
    else:
        assert data["head"]["num"] == num and data["items"]
    return data


@pytest.mark.parametrize("view,kind,mobile", [
    ("steps", "sale", False), ("logs", "purchase", True), ("detail", "sale", True),
    ("detail", "purchase", False), ("list", "sale", False), ("numbers", "purchase", True),
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_trade_read_login(reader, monkeypatch, view, kind, mobile, case, code):
    client, server, web, phone = reader
    num = create(client, kind)
    url = path(view, kind, num)
    headers = phone if mobile else web
    original = visible(client, url, headers, num)
    before = books(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert books(server) == before
    # Like assigned tasks, a reviewer who has just been disabled is forbidden.
    assert result.status_code == (403 if case == "stopped" else code), result.status_code
    assert set(result.json()) == {"detail"} and num not in result.text
    if case in ("expired", "logout"):
        assert visible(client, url, web if mobile else phone, num) == original


@pytest.mark.parametrize("kind", TITLES)
@pytest.mark.parametrize("view,mobile", [
    ("steps", True), ("logs", False), ("detail", False), ("detail", True),
    ("list", True), ("numbers", False), ("excel", False),
])
def test_trade_query_revoked(reader, monkeypatch, kind, view, mobile):
    client, server, web, phone = reader
    num = create(client, kind)
    headers = phone if mobile else web
    url = path(view, kind, num)
    visible(client, url, headers, num)
    before = books(server)
    _before_write(server, monkeypatch, _revoke("menu:" + QUERY[kind]))
    result = client.get(url, headers=headers)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"} and num not in result.text
    assert client.get(url, headers=headers).status_code == 403
    assert client.get("/api/approvals/pending", headers=web).json() == []
    assert client.get("/api/mobile/workspace", headers=phone).json()["tasks"] == []
    assert books(server) == before


@pytest.mark.parametrize("kind", RETURNS)
@pytest.mark.parametrize("view", ["list", "numbers", "detail"])
def test_trade_return_requires_own_query(reader, monkeypatch, kind, view):
    client, server, web, phone = reader
    num = create(client, kind)
    url = path(view, kind, num)
    headers = web if view == "numbers" else phone
    visible(client, url, headers, num)
    before = books(server)
    _before_write(server, monkeypatch, _revoke("menu:" + QUERY[kind]))
    result = client.get(url, headers=headers)
    assert result.status_code == 403, result.status_code
    assert num not in result.text
    assert client.get("/api/purchase", headers=headers).json() == []
    assert books(server) == before


@pytest.mark.parametrize("kind", TITLES)
@pytest.mark.parametrize("view,permission", [("excel", "export"), ("csv", "menu:export_all")])
def test_trade_export_revoked(reader, monkeypatch, kind, view, permission):
    client, server, web, _ = reader
    num = create(client, kind)
    url = path(view, kind, num)
    visible(client, url, web, num)
    before = books(server)
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.get(url, headers=web)
    assert result.status_code == 403, result.status_code
    visible(client, path("list", kind, num), web, num)
    assert books(server) == before


@pytest.mark.parametrize("kind", TITLES)
@pytest.mark.parametrize("state", ["pending", "audit", "reverse", "recall"])
def test_trade_write_revoked_keeps_read_access(reader, monkeypatch, kind, state):
    client, server, web, phone = reader
    num = create(client, kind, submit=state == "recall")
    if state == "reverse":
        review(client, f"{kind}/{num}")
    if state == "recall":
        with closing(server.db()) as c:
            c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
            c.commit()
    url = path("pending" if state == "pending" else "detail", kind, num)
    original = visible(client, url, phone, num)
    if state != "pending":
        assert original["review"]["action"] == state
        if state == "audit":
            assert set(original["changes"]) == {"edit", "delete"}
    before = books(server)
    if state == "recall":
        _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    else:
        _before_write(server, monkeypatch, _revoke("menu:" + kind))
    result = client.get(url, headers=phone)
    assert result.status_code == 200
    if state == "pending":
        assert result.json() == []
        assert visible(client, path("list", kind, num), web, num) == original
    else:
        assert result.json() == dict(original, review=None, changes=None)
    assert result.json() == client.get(url, headers=web).json()
    assert books(server) == before


@pytest.mark.parametrize("view,kind", [
    ("steps", "sale"), ("logs", "sale"), ("detail", "sale"), ("list", "sale"), ("numbers", "sale"),
    ("detail", "sale_return"), ("list", "sale_return"),
])
def test_customer_scope_applies_after_demotion(reader, monkeypatch, view, kind):
    client, server, web, phone = reader
    num = create(client, kind)
    post(client, "customers", name="D")
    with closing(server.db()) as c:
        c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.commit()
    url = path(view, kind, num)
    headers = web if view in ("steps", "numbers", "list") else phone
    if view == "numbers":
        monkeypatch.setenv("JXC_SQLITE_REUSE", "1")
        monkeypatch.setenv("JXC_SNAPSHOT_REUSE", "1")
    try:
        original = visible(client, url, headers, num)
        before = books(server)
        _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
        result = client.get(url, headers=headers)
        assert num not in result.text
        if view == "detail":
            assert result.status_code == 404
        else:
            assert result.status_code == 200 and result.json() == []
        assert result.json() == client.get(url, headers=headers).json()
        if view == "numbers":
            assert client.get(url).json() == original
            assert client.get(url).json() == original
            if not server.dbcompat._PG:
                assert server._snapshots.snapshot()["hits_total"] > 0
        assert books(server) == before
    finally:
        if view == "numbers" and not server.dbcompat._PG:
            server.dbcompat.close_sqlite_pool()
