"""Plan choices, history, linked documents and saved receipts follow the current login."""
from contextlib import closing

import pytest
from conftest import count_body
from test_inventory_reads import denied
from test_matplan_retry import BODY, LOOKUP, PATH
from test_production_commit import business_state
from test_production_permissions import account
from test_production_plan import convert, returned
from test_production_reads import change_role, read
from test_production_reversal import audit, post, receipt
from test_stock_access import BODY as STOCK
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk


HISTORY = ("matplan", "matplan?review=1", "matplan/{num}")
VIEWS = (*HISTORY, "matplan/options")
ALL = dict.fromkeys(("prod_out", "prod_in"), {"scope": "all"})


@pytest.fixture
def plan(app):
    client, server = app
    _, web, phone = account(client, server, "stock-clerk", {"production": ALL})
    post(client, "bom", pid=2, mid=1, qty=2)
    saved = client.post(PATH, headers=web, json=BODY)
    saved.raise_for_status()
    return client, server, web, phone, saved.json()["num"]


def state(server):
    result = business_state(server)
    with closing(server.db()) as c:
        for name in ("trade_requests", "misc_stock", "misc_stock_items"):
            result[name] = [dict(r) for r in c.execute("SELECT * FROM " + name + " ORDER BY 1,2")]
    return result


@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_plan_read_identity(plan, monkeypatch, view, case, code):
    client, server, web, _, num = plan
    path = view.format(num=num)
    assert read(client, "/api/" + path, web)
    before = state(server)
    _interrupt_clerk(server, monkeypatch, web, case)
    denied(client, path, web, code)
    assert state(server) == before


@pytest.mark.parametrize("view,permission", [
    *((path, "stock") for path in VIEWS),
    *((path, "menu:q_plan") for path in HISTORY),
    ("matplan/options", "products"),
    *((path, perm) for path in (*VIEWS, LOOKUP[5:]) for perm in ("export", "menu:export_all")),
])
def test_plan_read_permission(plan, monkeypatch, view, permission):
    client, server, web, _, num = plan
    path = view.format(num=num)
    exporting = "export" in permission
    query = path + (("&" if "?" in path else "?") + "csv_export=1" if exporting else "")
    original = read(client, "/api/" + query, web)
    assert original
    before = state(server)
    change_role(server, monkeypatch, **{permission: False})
    denied(client, query, web)
    denied(client, query, web)
    if exporting:
        assert read(client, "/api/" + path, web) == original
    assert state(server) == before


@pytest.mark.parametrize("permission", ["products", "menu:matplan"])
def test_plan_read_remove_delete(plan, monkeypatch, permission):
    client, server, web, _, num = plan
    url = PATH + "?review=1"
    row, = read(client, url, web)
    assert row.pop("expected") and row["num"] == num
    before = state(server)
    change_role(server, monkeypatch, **{permission: False})
    assert read(client, url, web) == [row]
    assert read(client, PATH, web) == [row]
    assert state(server) == before


def linked(client, num):
    issue = convert(client, num)
    audit(client, issue)
    ret = post(client, "misc/scrt", **returned(num, 0.75))["num"]
    received = receipt(client, plan=num)
    audit(client, received)
    return issue, ret, received


@pytest.mark.parametrize("change", ["stock", "returns", "department", "owner", "entry", "combined"])
def test_plan_read_scope(plan, monkeypatch, change):
    client, server, web, _, num = plan
    issue, ret, received = linked(client, num)
    url = PATH + "/" + num
    original = read(client, url, web)
    item, = original["items"]
    assert (item["issued"], item["returned"], item["net"], original["received"]) == (3, 0.75, 2.25, 1)
    assert {r["num"] for r in original["documents"]} == {issue, ret, received}
    assert item["stock_qty"] == 10
    before = state(server)
    rights = {"production": ALL.copy()}
    hidden = set()
    if change in ("stock", "combined"):
        rights["menu:stock"] = False
        item["stock_qty"] = None
    if change in ("returns", "combined"):
        rights["menu:q_sc_ret"] = False
        hidden.add(ret)
    if change in ("department", "combined"):
        rights["production"]["prod_out"] = {"scope": "department", "department": 2}
        hidden.add(issue)
    if change == "owner":
        rights["production"]["prod_out"] = {"scope": "self"}
        hidden.add(issue)
    if change in ("entry", "combined"):
        rights["menu:q_prod_in"] = False
        hidden.add(received)
    original["documents"] = [r for r in original["documents"] if r["num"] not in hidden]
    change_role(server, monkeypatch, **rights)
    assert read(client, url, web) == original
    assert read(client, url, web) == original
    assert state(server) == before


@pytest.mark.parametrize("kind", ["check", "transfer", "misc/misc_in"])
def test_stock_receipt_export_changed(plan, monkeypatch, kind):
    client, server, web, _, _ = plan
    data = dict(STOCK, request_id="stock-1")
    if kind == "check":
        data = count_body(client, data, web)
    if kind == "transfer":
        with closing(server.db()) as c:
            c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
            c.commit()
        data.update(wid_from=1, wid_to=2)
    client.post("/api/" + kind, headers=web, json=data).raise_for_status()
    path = kind + "/receipt?request_id=stock-1"
    original = read(client, "/api/" + path, web)
    assert original["num"]
    before = state(server)
    change_role(server, monkeypatch, export=False)
    denied(client, path + "&csv_export=1", web)
    assert read(client, "/api/" + path, web) == original
    assert state(server) == before


@pytest.mark.parametrize("mode", ["none", "edit", "returns"])
def test_plan_options_independent_of_history(plan, monkeypatch, mode):
    client, server, web, phone, num = plan
    before = state(server)
    perms = dict.fromkeys(("menu:q_plan", "menu:prod_in", "menu:prod_out", "menu:scrt"), False)
    if mode == "edit":
        perms["production"] = {"prod_out": {"edit": "scope"}}
    if mode == "returns":
        perms["menu:scrt"] = True
    change_role(server, monkeypatch, **perms)
    if mode == "none":
        denied(client, "matplan/options", web)
    else:
        choices = read(client, PATH + "/options", web)
        assert choices[0]["num"] == num and not {"memo", "operator", "expected"} & choices[0].keys()
        key = "prod_out" if mode == "edit" else "scrt"
        assert read(client, "/api/mobile/options/" + key, phone)["plans"] == choices
    for view in VIEWS:
        path = view.format(num=num)
        denied(client, path, phone)
        if view in HISTORY:
            denied(client, path, web)
    assert state(server) == before


@pytest.mark.parametrize("retry", [True, False])
@pytest.mark.parametrize("permission", ["menu:q_plan", "menu:prod_out", "products"])
def test_conversion_current_rights(plan, monkeypatch, retry, permission):
    client, server, web, _, num = plan
    path = PATH + "/toling"
    payload = dict(num=num, dept="3", receiver="R", mdate=BODY["mdate"], request_id="convert-1")
    if retry:
        client.post(path, json=payload, headers=web).raise_for_status()
    before = state(server)
    change_role(server, monkeypatch, **{permission: False})
    response = client.post(path, headers=web, json=payload)
    assert response.status_code == 403 and set(response.json()) == {"detail"}
    assert state(server) == before


def test_plan_detail_uses_one_snapshot(plan, monkeypatch):
    client, server, web, _, num = plan
    issue, _, _ = linked(client, num)
    url = PATH + "/" + num
    original = read(client, url, web)
    summary = server.plans.summary

    def change_after_summary(c, head):
        data = summary(c, head)
        monkeypatch.setattr(server.plans, "summary", summary)
        with closing(server.db()) as other:
            other.execute("UPDATE users SET perms='{}' WHERE username='stock-clerk'")
            other.commit()
        return data

    before = state(server)
    monkeypatch.setattr(server.plans, "summary", change_after_summary)
    assert read(client, url, web) == original
    assert issue not in {r["num"] for r in read(client, url, web)["documents"]}
    assert state(server) == before


def test_link_permission_is_current(plan, monkeypatch):
    client, server, web, _, num = plan
    url = PATH + "/" + num
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.commit()
    before = state(server)
    assert read(client, url, web)["can_link"] is True
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    assert read(client, url, web)["can_link"] is False
    assert client.post(url + "/link", headers=web, json={"issue_num": "X"}).status_code == 403
    assert state(server) == before


@pytest.mark.parametrize("workspace", ["entry", "query"])
@pytest.mark.parametrize("removed,flag", [
    ("menu:matplan", "can_create"), ("menu:prod_out", "can_convert"),
    ("reports", "can_export"), ("export", "can_export"), ("menu:r2_matplan", "can_export"),
])
def test_plan_workspace_permissions(plan, monkeypatch, workspace, removed, flag):
    client, server, web, phone, num = plan
    path = "matplan?review=1&workspace=" + workspace
    rows = read(client, PATH + "?review=1", web)
    assert rows[0]["num"] == num and rows[0]["expected"]
    current = dict(rows=rows, can_create=True, can_read=True, can_convert=True, can_export=True)
    assert read(client, "/api/" + path, web) == current
    before = state(server)
    change_role(server, monkeypatch, **{removed: False})
    current[flag] = False
    if flag == "can_create":
        rows[0].pop("expected")
    assert read(client, "/api/" + path, web) == current
    denied(client, path, phone)
    assert state(server) == before


def test_plan_entry_no_history(plan, monkeypatch):
    client, server, web, _, _ = plan
    before = state(server)
    entry = "matplan?review=1&workspace=entry"
    change_role(server, monkeypatch, **{"menu:q_plan": False})
    assert read(client, "/api/" + entry, web) == dict(
        rows=[], can_create=True, can_read=False, can_convert=False, can_export=False)
    for path in (entry + "&csv_export=1", "matplan?workspace=query", "matplan", "matplan?review=1"):
        denied(client, path, web)
    change_role(server, monkeypatch, **{"menu:q_plan": False, "menu:matplan": False})
    denied(client, entry, web)
    assert state(server) == before


def test_mixed_department_lines_hide_entire_number(plan):
    client, server, web, _, num = plan
    issue = post(client, "production/out_batch", plan_num=num, mdate=BODY["mdate"], wid=1, dept="3",
                 receiver="R", items=[dict(pid=1, qty=1), dict(pid=1, qty=2)])["num"]
    url = PATH + "/" + num
    original = read(client, url, web)
    assert original["documents"][0]["num"] == issue
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET dept='2' WHERE id=(SELECT MIN(id) FROM productions WHERE num=?)", (issue,))
        c.commit()
    before = state(server)
    assert read(client, url, web) == dict(original, documents=[])
    assert state(server) == before


@pytest.mark.parametrize("conflict", ["operator", "department", "none"])
def test_plan_duplicate_visibility(plan, conflict):
    client, server, web, _, num = plan
    fields = dict(dept="3", receiver="R", mdate=BODY["mdate"])
    issue = post(client, "production/out_batch", wid=1, **fields, items=[dict(pid=1, qty=1), dict(pid=1, qty=2)])["num"]
    if conflict != "none":
        with closing(server.db()) as c:
            column, value = ("operator", "other") if conflict == "operator" else ("dept", "仓库部")
            c.execute(f"UPDATE productions SET {column}=? WHERE id=(SELECT MIN(id) FROM productions WHERE num=?)",
                      (value, issue))
            c.commit()
    detail = client.get("/api/production/" + issue, headers=web)
    assert detail.status_code == (200 if conflict == "none" else 404)
    before = state(server)
    payload = dict(fields, num=num, request_id="repeat-check")
    warning = client.post(PATH + "/toling", headers=web, json=payload)
    assert warning.status_code == 409 and warning.headers["X-JXC-Duplicate"]
    message = warning.json()["detail"]
    assert (issue in message) == (conflict == "none")
    assert ("待审核" in message) == (conflict == "none")
    with closing(server.db()) as c:
        made = c.execute("SELECT makedate FROM productions WHERE num=?", (issue,)).fetchone()[0]
    assert (made in message) == (conflict == "none")
    assert state(server) == before
    confirmed = dict(payload, duplicate_confirmation=warning.headers["X-JXC-Duplicate"])
    result = client.post(PATH + "/toling", headers=web, json=confirmed)
    result.raise_for_status()
    assert result.json()["num"] != issue and result.json()["audit"] == "待审核"


def test_plan_conversion_receipt(plan):
    client, server, web, _, num = plan
    payload = dict(num=" " + num + " ", dept="3", receiver="R", mdate=BODY["mdate"], request_id="convert-1")
    path = PATH + "/toling"
    saved = client.post(path, headers=web, json=payload).json()
    assert saved["num"].startswith("SCL") and saved["materials"] == 1
    assert saved["request_id"] == payload["request_id"] and saved["plan_num"] == num
    audit(client, saved["num"])
    before = state(server)
    assert client.post(path, headers=web, json=payload).json() == dict(saved, audit="已审核", replayed=True)
    assert client.post(path, headers=web, json=dict(payload, receiver="Other")).status_code == 409
    assert state(server) == before
