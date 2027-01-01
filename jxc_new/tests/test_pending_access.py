"""Work lists must apply the permissions in effect when the list is read."""
from contextlib import closing
import json

import pytest

from conftest import production_review
from test_production_permissions import account, body
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk
from test_trade_session import books
from test_workflows import order, post, review, trade


QUEUE = "/api/mobile/queue?include_created=1"
WORKSPACE = "/api/mobile/workspace"
PRODUCTION = "/api/production_pending"
APPROVALS = "/api/approvals/pending"
ALL_DEPTS = dict(scope="all", audit=True, self_audit=False)


def ledger(server):
    data = books(server)
    with closing(server.db()) as c:
        for table in ("productions", "production_audit_logs"):
            data[table] = [dict(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY id")]
    return data


def load(client, url, headers):
    result = client.get(url, headers=headers)
    result.raise_for_status()
    return result.json()


@pytest.fixture
def operator(trade):
    client, server = trade
    _, web, phone = account(client, server, "stock-clerk", {"production": {"prod_out": ALL_DEPTS}})
    return client, server, web, phone


def assigned_sale(client):
    post(client, "approval_flow/销售单", levels=[dict(level=1, approver="stock-clerk"), dict(level=2, approver="B")])
    num = post(client, "sale", **order("sale"))["num"]
    assert review(client, "sale/" + num)["status"] == "审批中"
    return num


def production_counts(rows):
    return {("mine" if r.get("mine") else "review"): r["count"] for r in rows if r["key"] == "prod_out"}


@pytest.mark.parametrize("url", [PRODUCTION, QUEUE, APPROVALS, WORKSPACE])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_pending_identity_and_book(operator, monkeypatch, url, case, code):
    client, server, web, phone = operator
    headers = phone if url in (QUEUE, WORKSPACE) else web
    if url in (PRODUCTION, QUEUE):
        num = post(client, "production/out_batch", **body("Other"))["num"]
        assert load(client, PRODUCTION, web)["prod_out"] == {"mine": 0, "review": 1}
        assert production_counts(load(client, QUEUE, phone)) == {"review": 1}
    else:
        num = assigned_sale(client)
        step, = load(client, APPROVALS, web)
        assert step["billnum"] == num
        assert load(client, WORKSPACE, phone)["tasks"] == [dict(step, key="sale", num=num)]
    before = ledger(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert ledger(server) == before
    # Approval readers already reject disabled accounts as forbidden.
    expected = 403 if case == "stopped" and url in (APPROVALS, WORKSPACE) else code
    assert result.status_code == expected and set(result.json()) == {"detail"}, result.text
    assert num not in result.text
    if case in ("expired", "logout"):
        if url == QUEUE:
            assert load(client, PRODUCTION, web)["prod_out"]["review"] == 1
        elif url == PRODUCTION:
            assert production_counts(load(client, QUEUE, phone)) == {"review": 1}
        elif url == WORKSPACE:
            assert load(client, APPROVALS, web) == [step]
        else:
            assert load(client, WORKSPACE, phone)["tasks"][0]["id"] == step["id"]


@pytest.mark.parametrize("url", [PRODUCTION, QUEUE, WORKSPACE])
@pytest.mark.parametrize("change,expected", [
    ("audit", {"mine": 1}), ("department", {"review": 1}), ("query", {}),
])
def test_pending_production_scope_and_returned_document(operator, monkeypatch, url, change, expected):
    client, server, web, phone = operator
    headers = web if url == PRODUCTION else phone
    create = "production/out_batch"
    own = dict(body("Mine", "3"), mdate="2024-11-30")
    num = client.post("/api/" + create, json=own, headers=web).json()["num"]
    production_review(client, num).raise_for_status()
    production_review(client, num, "待审核").raise_for_status()
    post(client, create, **body("Other", "2"))
    post(client, create, **body("Another", "3"))
    assert load(client, PRODUCTION, web)["prod_out"] == {"mine": 1, "review": 2}
    assert production_counts(load(client, QUEUE, phone)) == {"mine": 1, "review": 2}
    rule = dict(ALL_DEPTS)
    perms = {"production": {"prod_out": rule}}
    if change == "audit":
        rule["audit"] = False
    elif change == "department":
        rule.update(scope="department", department=2)
    else:
        perms["menu:q_prod_out"] = False
    before = ledger(server)
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps(perms),)))
    result = load(client, url, headers)
    assert ledger(server) == before
    assert result == load(client, url, headers)
    assert production_counts(load(client, QUEUE, phone)) == expected
    desktop = load(client, PRODUCTION, web).get("prod_out", {})
    assert {k: v for k, v in desktop.items() if v} == expected
    if url == WORKSPACE:
        policy = result["production"]["prod_out"]
        assert policy["audit"] == (change == "department")
        assert policy["read"] == (change != "query")
        assert ("prod_out" in result["delete_impact"]) == (change != "query")


@pytest.mark.parametrize("url", [QUEUE, WORKSPACE, APPROVALS])
@pytest.mark.parametrize("change", ["query", "create", "demote", "customer"])
def test_pending_shared_and_assigned_tasks_use_current_rights(operator, monkeypatch, url, change):
    client, server, web, phone = operator
    headers = web if url == APPROVALS else phone
    post(client, "customers", name="D")
    num = assigned_sale(client)
    for customer in ("C", "D"):
        post(client, "sale", **order("sale", customer=customer))
    if change == "demote":
        with closing(server.db()) as c:
            c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
            c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
            c.commit()

    def sales():
        return [r["count"] for r in load(client, QUEUE, phone) if r["key"] == "sale"]

    def change_scope(c):
        if change == "demote":
            c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'")
        elif change == "customer":
            c.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
        else:
            key = "menu:q_xs_out" if change == "query" else "menu:sale"
            c.execute("UPDATE users SET perms=? WHERE username='stock-clerk'", (json.dumps({key: False}),))

    assert sales() == [2]
    step, = load(client, APPROVALS, web)
    assert step["billnum"] == num and step["level"] == 1
    before = ledger(server)
    _before_write(server, monkeypatch, change_scope)
    result = load(client, url, headers)
    assert ledger(server) == before
    assert result == load(client, url, headers)
    assert sales() == ([1] if change in ("customer", "demote") else [])
    workspace = load(client, WORKSPACE, phone)
    assert not workspace["is_admin"]
    if change in ("customer", "demote"):
        assert not workspace["rights"]["customers"]["write"]
    # An assigned reviewer needs query permission but need not be able to create sales.
    assert load(client, APPROVALS, web) == ([step] if change == "create" else [])
    assert workspace["tasks"] == ([dict(step, key="sale", num=num)] if change == "create" else [])
    assert ledger(server) == before


def test_pending_workspace_one_snapshot(operator, monkeypatch):
    client, server, _, phone = operator
    post(client, "customers", name="D")
    num = assigned_sale(client)
    original = load(client, WORKSPACE, phone)
    assert original["rights"]["customers"]["write"]
    assert original["tasks"][0]["num"] == num
    assert original["warehouses"]["2"] == "Second"
    before = ledger(server)
    restricted = server.partners.restricted

    def change_after_customer_check(c, user):
        result = restricted(c, user)
        monkeypatch.setattr(server.partners, "restricted", restricted)
        with closing(server.db()) as other:
            other.execute("INSERT INTO customer_auth(username,customer) VALUES ('stock-clerk','D')")
            other.execute("UPDATE warehouses SET name='Renamed' WHERE id=2")
            other.commit()
        return result

    monkeypatch.setattr(server.partners, "restricted", change_after_customer_check)
    in_flight = load(client, WORKSPACE, phone)
    updated = load(client, WORKSPACE, phone)
    assert not updated["rights"]["customers"]["write"]
    assert updated["tasks"] == [] and updated["warehouses"]["2"] == "Renamed"
    assert ledger(server) == before
    assert in_flight == original
