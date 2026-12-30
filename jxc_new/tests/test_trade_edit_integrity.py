"""An edit or deletion must apply to the exact trade the operator opened."""
from contextlib import closing

import pytest

from test_finance_integrity import opening
from test_invoice_integrity import invoice, race
from test_order_integrity import make
from test_production_permissions import account
from test_workflows import MONTH, delete_bill, edit_bill, line, order, parallel, post, review, scalar, trade


@pytest.fixture(params=["sale", "purchase"])
def opened(trade, request):
    client, server = trade
    kind = request.param
    _, maker, phone = account(client, server, "owner")
    body = order(kind, request_id="original")
    num = client.post("/api/" + kind, json=body, headers=maker).json()["num"]
    url = f"/api/{kind}/{num}"
    data = client.get(url, headers=phone).json()
    assert data == client.get(url, headers=maker).json()
    assert data["head"]["total"] == 10 and data["head"]["audit"] == "待审核"
    return client, server, kind, url, maker, phone, data


def snapshot(server):
    tables = ("sale_orders", "sale_items", "purchase_orders", "purchase_items", "stock", "stock_moves",
              "inv_batches", "batch_moves", "cost_moves", "customers", "suppliers", "bank_accounts", "bank_bills",
              "order_links", "sale_porders", "purchase_porders", "invoices", "trade_requests", "approval_logs",
              "bill_approvals", "vouchers")
    with closing(server.db()) as c:
        return {table: sorted(tuple(dict(row).values()) for row in c.execute(f"SELECT * FROM {table}"))
                for table in tables}


def confirm(headers, value):
    return {**headers, "X-JXC-Expected": value}


def mobile(url):
    return url.replace("/api/", "/api/mobile/document/")


def rejected(result):
    assert result.status_code == 409, result.text
    assert result.headers.get("X-JXC-Conflict") == "bill-version"


def check_ledger(server, kind, qty):
    party, name = ("customers", "C") if kind == "sale" else ("suppliers", "S")
    assert scalar(server, f"SELECT money FROM {party} WHERE name=?", name) == 10 * qty
    assert scalar(server, "SELECT qty FROM stock WHERE wid=1 AND pid=1") == 10 + (-qty if kind == "sale" else qty)
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == int(bool(qty))


@pytest.mark.parametrize("mode", ["overwrite", "delete", "after_reverse"])
def test_stale_window_does_not_replace_or_erase_new_quantity(opened, mode):
    client, server, kind, url, maker, phone, data = opened
    edit_bill(client, url, json=order(kind, line(3), memo="confirmed three")).raise_for_status()
    if mode == "after_reverse":
        review(client, url[5:])
        review(client, url[5:], "reverse")
    before = snapshot(server)
    if mode == "delete":
        result = client.delete(mobile(url), headers=confirm(phone, data["changes"]["delete"]))
    else:
        result = client.put(url, headers=confirm(maker, data["changes"]["edit"]), json=order(kind, memo="old page"))
    rejected(result)
    assert snapshot(server) == before
    assert client.get(url).json()["head"]["memo"] == "confirmed three"
    check_ledger(server, kind, 3)
    delete_bill(client, mobile(url), headers=phone).raise_for_status()
    check_ledger(server, kind, 0)


def test_missing_wrong_intent_account_and_bill_cannot_consume_receipt(opened):
    client, server, kind, url, maker, phone, data = opened
    other = post(client, kind, **order(kind))["num"]
    second = client.get(f"/api/{kind}/{other}", headers=maker).json()["changes"]
    admin = client.get(url).json()["changes"]
    values = data["changes"]
    before = snapshot(server)
    for action, other_action in (("edit", "delete"), ("delete", "edit")):
        for value in [None, "", "invalid", data["review"]["expected"], values[other_action], second[action], admin[action]]:
            headers = confirm(maker, value) if value is not None else maker
            if action == "edit":
                rejected(client.put(url, json=order(kind), headers=headers))
            else:
                rejected(client.delete(url, headers=headers))
        result = client.post(url + "/audit", headers=maker, json=data["review"] | {"expected": values[action]})
        assert result.status_code == 409
    rejected(client.delete(mobile(url), headers=phone))
    assert snapshot(server) == before
    receipt = client.get("/api/trade-receipt/" + kind + "?request_id=original", headers=phone).json()
    assert receipt["num"] == data["head"]["num"]


@pytest.mark.parametrize("change", ["same", "same_amount", "reverse", "recall", "period", "restore"])
def test_returning_to_pending_does_not_revalidate_old_detail(opened, change):
    client, server, kind, url, maker, phone, data = opened
    path = url[5:]
    if change in ("reverse", "recall"):
        if change == "recall":
            post(client, "approval_flow/" + ("销售单" if kind == "sale" else "采购单"),
                 levels=[dict(level=1, approver="A")])
        review(client, path)
        assert client.get(url, headers=maker).json()["changes"] is None
        review(client, path, change)
    elif change == "period":
        post(client, "month_close/" + MONTH)
        assert client.get(url, headers=phone).json()["changes"] is None
        post(client, "period_reopen/" + MONTH)
    elif change == "restore":
        with closing(server.db()) as c:
            c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            c.commit()
    else:
        body = order(kind) if change == "same" else order(kind, line(2, 5))
        edit_bill(client, url, json=body, headers=maker).raise_for_status()
    current = client.get(url, headers=maker).json()
    assert current["head"]["total"] == 10 and current["head"]["audit"] == "待审核"
    assert all(current["changes"][k] != data["changes"][k] for k in ("edit", "delete"))
    before = snapshot(server)
    rejected(client.put(url, json=order(kind, line(3)), headers=confirm(maker, data["changes"]["edit"])))
    rejected(client.delete(mobile(url), headers=confirm(phone, data["changes"]["delete"])))
    assert snapshot(server) == before
    edit_bill(client, url, json=order(kind, line(4)), headers=maker).raise_for_status()
    check_ledger(server, kind, 4)


@pytest.mark.parametrize("against", ["edit", "delete", "audit"])
def test_only_one_concurrent_change_is_posted(opened, against):
    client, server, kind, url, maker, phone, data = opened
    headers = confirm(maker, data["changes"]["edit"])
    other = client.get(url).json()

    def competing():
        if against == "delete":
            return client.delete(mobile(url), headers=confirm(phone, data["changes"]["delete"]))
        if against == "audit":
            return client.post(url + "/audit", json=other["review"])
        return client.put(url, headers=confirm({}, other["changes"]["edit"]), json=order(kind, line(2)))

    first, second = race(lambda: client.put(url, headers=headers, json=order(kind, line(3))), competing)
    if first.is_success:
        assert second.status_code == 409
        check_ledger(server, kind, 3)
    else:
        second.raise_for_status()
        assert first.status_code == (404 if against == "delete" else 409)
        check_ledger(server, kind, {"edit": 2, "delete": 0, "audit": 1}[against])
    assert scalar(server, "SELECT count(*) FROM approval_logs") == int(against == "audit" and second.is_success)


def test_same_confirmation_cannot_post_twice(opened):
    client, server, kind, url, maker, phone, data = opened
    version = confirm(maker, data["changes"]["edit"])
    assert parallel(lambda: client.put(url, json=order(kind, line(2)), headers=version)) == [200, 409]
    check_ledger(server, kind, 2)
    delete = confirm(phone, client.get(url, headers=phone).json()["changes"]["delete"])
    assert parallel(lambda: client.delete(mobile(url), headers=delete)) == [200, 404]
    check_ledger(server, kind, 0)


@pytest.mark.parametrize("intent", ["edit", "delete"])
def test_recheck_write_access_inside_transaction(opened, intent, monkeypatch):
    client, server, kind, url, maker, phone, data = opened
    original = server._lock_bill

    def revoke(c, btype, num):
        with closing(server.db()) as admin:
            admin.execute("UPDATE users SET perms=? WHERE username='owner'", ('{"menu:' + kind + '":false}',))
            admin.commit()
        return original(c, btype, num)

    before = snapshot(server)
    monkeypatch.setattr(server, "_lock_bill", revoke)
    if intent == "edit":
        result = client.put(url, json=order(kind), headers=confirm(maker, data["changes"][intent]))
    else:
        result = client.delete(mobile(url), headers=confirm(phone, data["changes"][intent]))
    assert result.status_code == 403
    assert client.get(url, headers=phone).json()["changes"] is None
    assert snapshot(server) == before


def test_old_customer_scope_and_new_partner_are_both_checked(trade):
    client, server = trade
    _, maker, phone = account(client, server, "sales")
    post(client, "customers", name="D")
    url = "/api/sale/" + post(client, "sale", **order("sale"))["num"]
    changes = client.get(url, headers=maker).json()["changes"]
    for allowed in ("C", "D"):
        post(client, "custauth", username="sales", customers=[allowed])
        result = client.put(url, json=order("sale", customer="D"), headers=confirm(maker, changes["edit"]))
        assert result.status_code == 403
    assert client.delete(mobile(url), headers=confirm(phone, changes["delete"])).status_code == 403
    check_ledger(server, "sale", 1)
    assert scalar(server, "SELECT money FROM customers WHERE name='D'") == 0


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_failed_change_preserves_paid_linked_trade_and_batches(trade, kind):
    client, server = trade
    opening(server)
    post(client, "cost_method", method="fifo")
    if kind == "sale":
        post(client, "purchase", **order("purchase", line(5, 4, pid=2, batchno="A")))
    route, request = make(client, kind, line(2, 10, pid=2))
    num = client.post(route, json=request).json()["billnum"]
    url = f"/api/{kind}/{num}"
    old = client.get(url).json()["changes"]
    paid = order(kind, line(2, 10, pid=2, batchno="A"), paid=5, pay_account="现金账户")
    edit_bill(client, url, json=paid).raise_for_status()
    post(client, "invoices", **invoice(kind, billnum=num))
    before = snapshot(server)
    assert before["invoices"] and before["bank_bills"] and before["order_links"] and before["inv_batches"]
    rejected(client.delete(url, headers=confirm({}, old["delete"])))
    rejected(client.put(url, headers=confirm({}, old["edit"]), json=paid | {"paid": 9}))
    latest = client.get(url).json()["changes"]
    bad = paid | {"pay_account": "unknown"}
    assert client.put(url, headers=confirm({}, latest["edit"]), json=bad).status_code == 400
    assert snapshot(server) == before
    assert client.get(url).json()["changes"] == latest
