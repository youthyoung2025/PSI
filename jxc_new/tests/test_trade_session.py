"""A queued posting or receipt lookup must still belong to the same login, account and books."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
import json
from threading import Barrier, Event

import pytest
from fastapi import HTTPException

from test_bank_retry import bank_body
from test_finance_integrity import opening
from test_invoice_integrity import invoice
from test_order_integrity import make
from test_production_permissions import account
from test_return_retry import request as return_body
from test_stock_access import _before_write
from test_trade_edit_integrity import snapshot
from test_workflows import DAY, identity, line, order, post, review, scalar, trade


RECEIPT_ACTIONS = ("bank/bill", "invoices", "sale", "purchase", "sale_return", "purchase_return")
SESSION_CHANGES = [("logout", 401), ("expire", 401), ("restore", 409)]


def books(server):
    data = snapshot(server)
    with closing(server.db()) as c:
        for table in ("production_sequences", "income_expense", "approval_flows", "inventory_reversals",
                      "quote_orders", "quote_order_items", "sale_porder_items", "purchase_porder_items"):
            data[table] = [dict(row) for row in c.execute(f"SELECT * FROM {table} ORDER BY 1")]
    return data


def interrupt(server, monkeypatch, headers, case):
    def change(c):
        key = server.credentials.token_key(headers["Authorization"].removeprefix("Bearer "))
        if case == "restore":
            changed = c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif case == "expire":
            changed = c.execute("UPDATE auth_tokens SET expires_at='2001-01-01 00:00:00' WHERE token=?", (key,))
        else:
            changed = c.execute("DELETE FROM auth_tokens WHERE token=?", (key,))
        assert changed.rowcount == 1

    _before_write(server, monkeypatch, change)


def posted_receipt(client, server, action, headers):
    opening(server, 100, 20)
    if action in ("bank/bill", "invoices"):
        source = post(client, "sale", **order("sale", line(2)))["num"]
        if action == "bank/bill":
            body = bank_body()
            route, params = "/api/bank/receipt", {"btype": body["btype"]}
        else:
            body = invoice(billnum=source)
            route, params = "/api/invoices/receipt", {"itype": body["itype"]}
    else:
        body = (return_body(action) if action.endswith("_return") else
                order(action, line(2), request_id="one", paid=5, pay_account="现金账户"))
        route, params = "/api/trade-receipt/" + action, {}
    saved = client.post("/api/" + action, json=body, headers=headers)
    saved.raise_for_status()
    params["request_id"] = body["request_id"]
    return body, route, params, saved.json()["num"]


@pytest.mark.parametrize("action", RECEIPT_ACTIONS)
@pytest.mark.parametrize("case,code", SESSION_CHANGES)
def test_receipt_rechecks_login_and_books_after_authentication(trade, monkeypatch, action, case, code):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    body, route, params, num = posted_receipt(client, server, action, web)
    interrupted, other = (web, phone) if case == "expire" else (phone, web)
    before = books(server)
    original = client.get(route, params=params, headers=interrupted).json()
    assert original["num"] == num and original["replayed"] is True
    interrupt(server, monkeypatch, interrupted, case)
    result = client.get(route, params=params, headers=interrupted)
    assert books(server) == before
    assert result.status_code == code, result.text
    assert set(result.json()) == {"detail"} and num not in result.text
    if case != "restore":
        # Removing one login must not revoke a second login of the same operator.
        assert client.get(route, params=params, headers=other).json() == original
        replay = client.post("/api/" + action, json=body, headers=other).json()
        assert replay["num"] == num and replay["replayed"] is True
        assert books(server) == before


@pytest.mark.parametrize("action", RECEIPT_ACTIONS)
@pytest.mark.parametrize("case,code", SESSION_CHANGES)
def test_interrupted_replay_cannot_return_a_posted_receipt(trade, monkeypatch, action, case, code):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    body, _, _, num = posted_receipt(client, server, action, web)
    before = books(server)
    interrupt(server, monkeypatch, phone, case)
    result = client.post("/api/" + action, json=body, headers=phone)
    assert result.status_code == code and num not in result.text, result.text
    assert books(server) == before


@pytest.mark.parametrize("action", ["bank/bill", "invoices", "sale", "sale_return"])
def test_receipt_drops_admin_bypass_when_customer_access_is_restricted(trade, monkeypatch, action):
    client, server = trade
    uid, web, phone = account(client, server, "maker")
    post(client, "customers", name="D")
    _, route, params, num = posted_receipt(client, server, action, web)
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE id=?", (uid,))
        c.execute("INSERT INTO customer_auth(username,customer) VALUES('maker','D')")
        c.commit()
    before = books(server)
    assert client.get(route, params=params, headers=phone).json()["num"] == num
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE id=?", (uid,)))
    result = client.get(route, params=params, headers=phone)
    assert result.status_code == 403 and num not in result.text, result.text
    assert books(server) == before


@pytest.mark.parametrize("action,menu", [
    ("bank/bill", "q_c_rec"), ("invoices", "q_xs_out"),
    ("sale", "q_xs_out"), ("purchase", "q_cg_in"),
    ("sale", "shoukuan"), ("purchase", "fukuan"),
    ("sale_return", "q_xs_ret"), ("purchase_return", "q_cg_ret"),
])
def test_receipt_rechecks_revoked_menu_before_reading(trade, monkeypatch, action, menu):
    client, server = trade
    uid, web, phone = account(client, server, "maker")
    _, route, params, num = posted_receipt(client, server, action, phone)
    before = books(server)
    assert client.get(route, params=params, headers=web).json()["num"] == num

    def revoke(c):
        c.execute("UPDATE users SET perms=? WHERE id=?", (json.dumps({"menu:" + menu: False}), uid))

    _before_write(server, monkeypatch, revoke)
    result = client.get(route, params=params, headers=web)
    assert books(server) == before
    assert result.status_code == 403 and num not in result.text, result.text


@pytest.mark.parametrize("case,code", [("logout", 401), ("restore", 409)])
@pytest.mark.parametrize("action", ["sale", "purchase", "sale-key", "purchase-key", "purchase_return",
                                    "sale_return", "bank/bill", "invoices", "convert", "review",
                                    "porder/purchase", "quote", "fundbill", "income_expense", "payment", "receipt"])
def test_stale_post_does_not_consume_number_receipt_or_balance(trade, monkeypatch, action, case, code):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    headers = phone
    url = "/api/" + action
    if action == "convert":
        url, body = make(client, "quote")
    elif action == "bank/bill":
        opening(server, 100, 20)
        body = bank_body()
    elif action == "invoices":
        body = invoice()
    elif action == "review":
        headers = web
        num = client.post("/api/sale", headers=web, json=order("sale")).json()["num"]
        url = "/api/sale/" + num
        body = client.get(url, headers=web).json()["review"]
        url += "/audit"
    elif action.endswith("_return"):
        body = return_body(action)
    elif action in ("porder/purchase", "quote"):
        body = dict(wid=1, mdate=DAY, items=[line(1)])
        body.update(dict(customer="C") if action == "quote" else dict(partner="S"))
    elif action == "fundbill":
        body = bank_body("预收款", partner="C")
    elif action == "income_expense":
        body = dict(ietype="收入", mdate=DAY, amount=15, account="现金账户", request_id="one")
    elif action in ("payment", "receipt"):
        headers = web
        body = dict(partner="C" if action == "payment" else "S", mdate=DAY, amount=15, request_id="one")
    else:
        kind = action.split("-")[0]
        url = "/api/" + kind
        body = order(kind, request_id="one") if "-" in action else order(kind)
    before = books(server)
    interrupt(server, monkeypatch, headers, case)
    result = client.post(url, headers=headers, json=body)
    assert result.status_code == code, result.text
    assert books(server) == before
    if case == "logout":
        # The same operator's other login is independent. Use the same request id.
        other = web if headers is phone else phone
        if action in ("payment", "receipt"):
            other = {"Authorization": "Bearer " + post(client, "login", username="maker", password="admin")["token"]}
        saved = client.post(url, headers=other, json=body)
        assert saved.status_code == 200 and not saved.json().get("replayed"), saved.text
        assert books(server) != before


@pytest.mark.parametrize("kind", ["purchase", "sale"])
@pytest.mark.parametrize("case,code", [("stop", 401), ("menu", 403), ("replace", 403), ("expire", 401)])
def test_legacy_request_without_id_rechecks_writer(trade, monkeypatch, kind, case, code):
    client, server = trade
    uid, web, _ = account(client, server, "maker")
    before = books(server)

    def change(c):
        if case == "menu":
            c.execute("UPDATE users SET perms=? WHERE id=?", (json.dumps({"menu:" + kind: False}), uid))
        elif case == "stop":
            c.execute("UPDATE users SET stop=1 WHERE id=?", (uid,))
        else:
            c.execute("DELETE FROM users WHERE id=?", (uid,))
            c.execute("INSERT INTO users(username) VALUES ('maker')")

    if case == "expire":
        interrupt(server, monkeypatch, web, case)
    else:
        _before_write(server, monkeypatch, change)
    result = client.post("/api/" + kind, headers=web, json=order(kind))
    assert result.status_code == code, result.text
    assert books(server) == before


@pytest.mark.parametrize("action", ["edit", "delete", "approve", "prepaid_audit", "income_delete", "bank_delete",
                                    "invoice_delete", "order_delete", "return_delete", "config"])
def test_logout_while_waiting_for_existing_document(trade, monkeypatch, action):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    headers, method, body = web, "DELETE", None
    if action in ("edit", "delete", "approve"):
        if action == "approve":
            post(client, "approval_flow/销售单", levels=[dict(level=1, approver="A")])
        num = post(client, "sale", **order("sale", request_id="original"))["num"]
        url = "/api/sale/" + num
        if action == "approve":
            review(client, "sale/" + num)
            headers, method = identity(client, "A"), "POST"
            body, = client.get("/api/approvals/pending", headers=headers).json()
            url = "/api/approve/" + num
        else:
            stamp = client.get(url, headers=web).json()["changes"][action]
            if action == "delete":
                headers, url = phone, "/api/mobile/document/sale/" + num
            else:
                method, body = "PUT", order("sale", line(2))
            headers = dict(headers, **{"X-JXC-Expected": stamp})
    elif action == "prepaid_audit":
        num = post(client, "fundbill", **bank_body("预收款", partner="C"))["num"]
        url, headers = f"/api/mobile/document/c_prepaid/{num}/audit", phone
        method, body = "POST", dict(status="已审核")
    elif action == "income_delete":
        num = post(client, "income_expense", ietype="收入", mdate=DAY, amount=15, account="现金账户")["num"]
        url, headers = "/api/mobile/document/income/" + num, phone
    elif action == "bank_delete":
        url = "/api/bank/bill/" + post(client, "bank/bill", **bank_body())["num"]
    elif action == "invoice_delete":
        url = "/api/invoices/" + post(client, "invoices", **invoice())["num"]
    elif action == "order_delete":
        url = "/api/porder/sale/" + make(client, "sale")[1]["num"]
    elif action == "return_delete":
        url = "/api/sale_return/" + post(client, "sale_return", **return_body("sale_return"))["num"]
    else:
        url, method, headers = "/api/approval_flow/销售单", "POST", client.headers
        body = dict(levels=[dict(level=1, approver="A")])
    before = books(server)
    interrupt(server, monkeypatch, headers, "logout")
    result = client.request(method, url, headers=headers, json=body)
    assert result.status_code == 401, result.text
    assert books(server) == before


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_bank_account_change_rechecks_menu_and_login(trade, monkeypatch, method):
    client, server = trade
    uid, web, _ = account(client, server, "cashier")
    url = "/api/bank/accounts"
    if method == "PUT":
        url += "/" + str(scalar(server, "SELECT min(id) FROM bank_accounts"))
    before = books(server)
    body = dict(name="New account", balance=200)
    _before_write(server, monkeypatch, lambda c: c.execute(
        "UPDATE users SET perms=? WHERE id=?", (json.dumps({"menu:bank_accounts": False}), uid)))
    assert client.request(method, url, headers=web, json=body).status_code == 403
    assert books(server) == before
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    interrupt(server, monkeypatch, web, "logout")
    assert client.request(method, url, headers=web, json=body).status_code == 401
    assert books(server) == before
    client.request(method, url, json=body).raise_for_status()


def test_actual_logout_before_write_does_not_affect_second_session(trade, monkeypatch):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    before = books(server)
    started, resume = Event(), Event()
    acquire = server._period_lock

    def wait(c, period, **kwargs):
        started.set()
        assert resume.wait(20)
        acquire(c, period, **kwargs)

    monkeypatch.setattr(server, "_period_lock", wait)
    body = order("sale", request_id="waiting")
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(client.post, "/api/sale", json=body, headers=phone)
        try:
            assert started.wait(20)
            if server.dbcompat._PG:
                client.post("/api/logout", headers=phone).raise_for_status()
            else:
                # SQLite admits one HTTP writer at a time; use the same logout handler independently.
                server.api_logout(phone["Authorization"].removeprefix("Bearer "))
        finally:
            resume.set()
        assert future.result(timeout=20).status_code == 401
    assert books(server) == before
    client.post("/api/sale", json=body, headers=web).raise_for_status()
    assert scalar(server, "SELECT qty FROM stock") == 9
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1


def test_simultaneous_logins_keep_independent_sessions_in_one_batch(trade, monkeypatch):
    from bill_writer import Writer

    client, server = trade
    _, web, phone = account(client, server, "maker")
    writer = None if server.dbcompat._PG else Writer(batch_size=2, wait_ms=5000)
    monkeypatch.setattr(server, "_posting", replace(server._posting, writer=writer))
    ready, release = Barrier(3), Event()

    def submit(headers, qty):
        token = headers["Authorization"].removeprefix("Bearer ")
        user = server._token_get(token)
        token_ctx = server._ctx_token.set(token)
        user_ctx = server._ctx_user.set(user)
        try:
            ready.wait(15)
            assert release.wait(15)
            body = order("sale", line(qty), request_id="one")
            return server.sale_add(server.SaleReq(**body))
        except HTTPException as exc:
            return exc.status_code
        finally:
            server._ctx_user.reset(user_ctx)
            server._ctx_token.reset(token_ctx)

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.submit(submit, phone, 3), pool.submit(submit, web, 2)
        try:
            ready.wait(15)
            client.post("/api/logout", headers=phone).raise_for_status()
        finally:
            release.set()
        assert first.result(timeout=20) == 401
        assert second.result(timeout=20)["total"] == 20
    if writer:
        assert writer.snapshot()["mixed_batches_total"] == 1
    assert scalar(server, "SELECT qty FROM stock") == 8
    assert scalar(server, "SELECT count(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1
    assert scalar(server, "SELECT last_seq FROM production_sequences") == 1


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_unauthorized_replay_never_returns_existing_receipt(trade, monkeypatch, kind):
    client, server = trade
    _, web, phone = account(client, server, "maker")
    url = "/api/" + kind
    body = order(kind, request_id="original")
    num = client.post(url, json=body, headers=web).json()["num"]
    before = books(server)
    interrupt(server, monkeypatch, phone, "logout")
    result = client.post(url, json=body, headers=phone)
    assert result.status_code == 401 and num not in result.text
    assert client.post(url, json=body, headers=web).json()["num"] == num
    assert books(server) == before
