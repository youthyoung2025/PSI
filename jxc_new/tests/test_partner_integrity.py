"""Partner edits must not erase balances or detach documents stored by name."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sys
from threading import Barrier
from types import SimpleNamespace

import pytest

from test_mobile_web import mobile
from test_production_permissions import account
from test_stock_access import _before_write
from test_workflows import DAY, delete_bill, edit_bill, line, order, post, scalar, trade


PARTIES = [("customers", "sale", "C"), ("suppliers", "purchase", "S")]
TERMS = [("custprice", "price", 6, 0), ("partno", "partno", "A", "B")]


def _change_access(server, monkeypatch, headers, uid, key, change):
    def invalidate(c):
        if change == "logout":
            token = server.credentials.token_key(headers["Authorization"].removeprefix("Bearer "))
            result = c.execute("DELETE FROM auth_tokens WHERE token=?", (token,))
        elif change == "restore":
            result = c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif change == "disabled":
            result = c.execute("UPDATE users SET stop=1 WHERE id=?", (uid,))
        elif change == "demoted":
            result = c.execute("UPDATE users SET is_admin=0 WHERE id=?", (uid,))
        else:
            perm = "menu:" + key if change == "menu" else ("suppliers" if key == "suppliers" else "customers")
            result = c.execute("UPDATE users SET perms=? WHERE id=?", (json.dumps({perm: False}), uid))
        assert result.rowcount == 1

    _before_write(server, monkeypatch, invalidate)


@pytest.mark.parametrize("table", ["customers", "suppliers"])
@pytest.mark.parametrize("action,change,code", [
    ("add", "menu", 403), ("mobile", "menu", 403), ("edit", "menu", 403), ("delete", "menu", 403),
    ("add", "disabled", 401), ("mobile", "logout", 401), ("edit", "logout", 401), ("delete", "module", 403),
    ("add", "restore", 409), ("mobile", "restore", 409), ("edit", "restore", 409), ("delete", "restore", 409),
])
def test_profile_rechecks_writer(trade, monkeypatch, table, action, change, code):
    client, server = trade
    uid, web, phone = account(client, server, "clerk")
    headers = phone if action == "mobile" else web
    url = "/api/" + table
    post(client, table, name="Opening", money=16)
    before = client.get(url).json()
    _change_access(server, monkeypatch, headers, uid, table, change)
    if action == "delete":
        result = client.delete(url + "/1", headers=headers)
    elif action == "edit":
        result = client.put(url + "/2", headers=headers, json=dict(phone="123", stop=1))
    else:
        result = client.post(url, headers=headers, json=dict(name="New", money=16))
    assert result.status_code == code
    assert client.get(url).json() == before
    if change == "logout":
        other = web if action == "mobile" else phone
        client.post(url, headers=other, json=dict(name="New", money=16)).raise_for_status()
        assert client.get(url).json()[-1]["money"] == 16


@pytest.mark.parametrize("key", ["custprice", "partno"])
@pytest.mark.parametrize("action,change,code", [
    ("add", "menu", 403), ("replace", "menu", 403), ("delete", "menu", 403), ("replace", "module", 403),
    ("replace", "logout", 401), ("delete", "disabled", 401), ("add", "restore", 409), ("delete", "restore", 409),
])
def test_customer_item_rechecks_writer(trade, monkeypatch, key, action, change, code):
    client, server = trade
    uid, web, _ = account(client, server, "clerk")
    url = "/api/" + key
    initial = dict(price=6) if key == "custprice" else dict(partno="old")
    updated = dict(price=0) if key == "custprice" else dict(partno="new")
    post(client, key, customer="C", pid=1, **initial)
    before = client.get(url).json()
    _change_access(server, monkeypatch, web, uid, key, change)
    if action == "delete":
        result = client.delete(url + "/1", headers=web)
    else:
        payload = dict(customer="C", pid=2 if action == "add" else 1, **updated)
        result = client.post(url, headers=web, json=payload)
    assert result.status_code == code
    assert client.get(url).json() == before


@pytest.mark.parametrize("key", ["customers", "custprice", "partno"])
@pytest.mark.parametrize("action", ["save", "delete"])
def test_demoted_writer_obeys_customer_scope(trade, monkeypatch, key, action):
    client, server = trade
    uid, web, _ = account(client, server, "clerk")
    post(client, "customers", name="D")
    post(client, "custauth", username="clerk", customers=["D"])
    url = "/api/" + key
    if key != "customers":
        post(client, key, customer="C", pid=1, **(dict(price=6) if key == "custprice" else dict(partno="old")))
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE id=?", (uid,))
        c.commit()
    before = client.get(url).json()
    assert client.get(url, headers=web).json() == before
    _change_access(server, monkeypatch, web, uid, key, "demoted")
    if action == "delete":
        assert client.delete(url + "/1", headers=web).status_code == 404
    elif key == "customers":
        assert client.put(url + "/1", headers=web, json=dict(phone="123")).status_code == 404
    else:
        data = dict(customer="C", pid=1, **(dict(price=0) if key == "custprice" else dict(partno="new")))
        assert client.post(url, headers=web, json=data).status_code == 403
    assert client.get(url).json() == before


@pytest.mark.parametrize("key,field,initial,updated", TERMS)
def test_customer_item_requires_exact_product_id(trade, key, field, initial, updated):
    client, _ = trade
    url = "/api/" + key
    post(client, key, customer="C", pid=1, **{field: initial})
    for pid in [True, False, "1", 1.0, 0, -1, 2**63]:
        body = {"customer": "C", "pid": pid, field: updated}
        assert client.post(url, json=body).status_code == 422
    assert client.get(url).json()[0][field] == initial
    post(client, key, customer="C", pid=1, **{field: updated})
    row, = client.get(url).json()
    assert row[field] == updated


def _term_review(client, key, headers=None, customer="C", pid=1):
    response = client.get("/api/" + key, params=dict(review=1, customer=customer, pid=pid), headers=headers)
    response.raise_for_status()
    row = response.json()
    assert row["customer"] == customer and row["pid"] == pid and len(row["expected"]) == 64
    assert "customer_id" not in row and "job_epoch" not in row
    return row


def _term_headers(row, headers=None):
    return {**(headers or {}), "X-JXC-Client": "desktop-web", "X-JXC-Expected": row["expected"]}


@pytest.mark.parametrize("key,field,initial,updated", TERMS)
def test_customer_item_review_is_specific_to_one_account_book_and_pair(trade, key, field, initial, updated):
    client, server = trade
    _, web, _ = account(client, server, "clerk")
    post(client, "customers", name="D")
    url = "/api/" + key
    empty = _term_review(client, key)
    assert empty["id"] is None and empty[field] is None
    other = "partno" if key == "custprice" else "custprice"
    data = dict(customer="C", pid=1, **{field: initial})
    for h in [{"X-JXC-Client": "desktop-web"}, {"X-JXC-Expected": ""}, _term_headers(empty, web),
              _term_headers(_term_review(client, other)), _term_headers(_term_review(client, key, pid=2)),
              _term_headers(_term_review(client, key, customer="D")), [("X-JXC-Expected", empty["expected"])] * 2]:
        assert client.post(url, headers=h, json=data).status_code == 409
    for invalid in [dict(data, expected=empty["expected"]), dict(customer="C", pid=1)]:
        assert client.post(url, headers=_term_headers(empty), json=invalid).status_code == 422
    for missing in ["", "   "]:
        assert client.post(url, json={**data, field: missing}).status_code == (422 if key == "custprice" else 400)
    assert client.get(url).json() == []
    post(client, key, **dict(data, customer="D"))
    post(client, key, **dict(data, pid=2))
    client.post(url, headers=_term_headers(empty), json=data).raise_for_status()
    assert client.post(url, headers=_term_headers(empty), json=data).status_code == 409
    row = _term_review(client, key)
    assert row in client.get(url + "?review=1&customer=C").json()
    assert all("expected" not in r for r in client.get(url).json())
    target = url + "/" + str(row["id"])
    assert client.delete(target, headers={"X-JXC-Client": "desktop-web"}).status_code == 409
    assert client.delete(target, headers=_term_headers(row, web)).status_code == 409
    for sql, params in [("UPDATE settings SET value='other' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,)),
                        ("UPDATE products SET name='renamed' WHERE id=1", ())]:
        old = _term_review(client, key)
        with closing(server.db()) as c:
            c.execute(sql, params)
            c.commit()
        assert client.delete(target, headers=_term_headers(old)).status_code == 409
        assert client.post(url, headers=_term_headers(old), json={**data, field: updated}).status_code == 409
        assert _term_review(client, key)[field] == initial
    client.post(url, headers=_term_headers(_term_review(client, key)), json={**data, field: updated}).raise_for_status()
    final = _term_review(client, key)
    assert final[field] == updated
    if key == "custprice":
        assert client.get(url + "/get?customer=C&pid=1").json() == {"price": 0}
    client.delete(target, headers=_term_headers(final)).raise_for_status()
    assert _term_review(client, key)["id"] is None
    if key == "custprice":
        assert client.get(url + "/get?customer=C&pid=1").json() == {"price": None}
    assert len(client.get(url).json()) == 2


@pytest.mark.parametrize("key,field,initial,updated", TERMS)
def test_customer_item_review_scope_and_stopped_history(trade, key, field, initial, updated):
    client, server = trade
    uid, web, _ = account(client, server, "clerk")
    post(client, "customers", name="D")
    post(client, key, customer="C", pid=1, **{field: initial})
    url = "/api/" + key
    details = url + "?review=1&customer=C&pid=1"
    saved = _term_review(client, key, web)
    post(client, "custauth", username="clerk", customers=["D"])
    assert client.get(details, headers=web).status_code == 403
    assert client.get(url + "?review=1", headers=web).json() == []
    assert client.delete(url + "/1", headers=_term_headers(saved, web)).status_code == 404
    assert client.post(url, headers=_term_headers(saved, web),
                       json=dict(customer="C", pid=1, **{field: updated})).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + key: False})).raise_for_status()
    assert client.get(url + "?review=1&customer=D&pid=1", headers=web).status_code == 403
    assert client.delete(url + "/" + str(2**63)).status_code == 422
    assert client.get(url + "?review=1&customer=C&pid=" + str(2**63)).status_code == 422
    with closing(server.db()) as c:
        c.execute("UPDATE products SET stop=1 WHERE id=1")
        c.commit()
    assert client.get(details).status_code == 409
    row, = client.get(url + "?review=1").json()
    assert row[field] == initial
    client.delete(url + "/1", headers=_term_headers(row)).raise_for_status()
    assert client.get(url).json() == []


@pytest.mark.parametrize("key,field,initial,updated", TERMS)
@pytest.mark.parametrize("action", ["create", "replace", "delete"])
def test_customer_item_concurrent_writers(trade, key, field, initial, updated, action):
    client, server = trade
    _, web, _ = account(client, server, "clerk")
    url = "/api/" + key
    if action != "create":
        post(client, key, customer="C", pid=1, **{field: initial})
    views = [_term_review(client, key, h) for h in [{}, web]]
    headers = [_term_headers(views[0]), _term_headers(views[1], web)]
    values = [updated, 9 if key == "custprice" else "X"]
    start = Barrier(2)

    def submit(i):
        start.wait(timeout=15)
        if i and action == "delete":
            return client.delete(url + "/" + str(views[i]["id"]), headers=headers[i]).status_code
        return client.post(url, headers=headers[i], json=dict(customer="C", pid=1, **{field: values[i]})).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0, 1]))
    assert sorted(results) == [200, 409]
    winner = results.index(200)
    expected = [] if action == "delete" and winner else [values[winner]]
    assert [r[field] for r in client.get(url).json()] == expected


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_profile_edit_preserves_unsent_fields_and_live_debt(app, table, kind, name):
    client, server = app
    post(client, table, name=name, money=9.0000000001, address="仓库路", memo2="记号")
    post(client, kind, **order(kind))
    url = "/api/" + table
    client.put(url + "/1", json=dict(name=name, phone="123", stop=1)).raise_for_status()
    client.put(url + "/1", json=dict(phone="456")).raise_for_status()
    row, = client.get(url).json()
    assert (row["money"], row["address"], row["memo2"], row["stop"], row["phone"]) == (
        19.0000000001, "仓库路", "记号", 1, "456")
    assert scalar(server, f"SELECT money FROM {table}") == 19.0000000001
    result = client.get(f"/api/finance/statement?kind={table[:-1]}&partner={name}").json()
    assert result["summary"]["prev_owed"] == 9.0000000001


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_stale_form_cannot_write_balance_back(trade, table, kind, name):
    client, server = trade
    url = "/api/" + table
    original, = client.get(url).json()
    post(client, kind, **order(kind))
    assert client.put(url + "/1", json=original | dict(phone="123")).status_code == 409
    row, = client.get(url).json()
    assert (row["money"], row["phone"]) == (10, "")
    client.put(url + "/1", json=row | dict(phone="456")).raise_for_status()
    assert scalar(server, f"SELECT money FROM {table}") == 10


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_nonzero_opening_cannot_be_discarded_or_replaced(app, table, kind, name):
    client, _ = app
    post(client, table, name=name, money=-0.0000000001)
    url = "/api/" + table + "/1"
    assert client.put(url, json=dict(name=name, money=0)).status_code == 409
    assert client.put(url, json=dict(name="new")).status_code == 409
    assert client.delete(url).status_code == 409


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_zero_balance_with_trade_history_is_not_unused(trade, table, kind, name):
    client, server = trade
    num = post(client, kind, **order(kind, paid=10))["num"]
    url = "/api/" + table + "/1"
    assert scalar(server, f"SELECT money FROM {table}") == 0
    assert client.put(url, json=dict(name="new")).status_code == 409
    assert client.delete(url).status_code == 409
    assert client.get(f"/api/{kind}/{num}").json()["head"][table[:-1]] == name
    delete_bill(client, f"/api/{kind}/{num}").raise_for_status()
    client.put(url, json=dict(name="new")).raise_for_status()
    client.delete(url).raise_for_status()
    assert client.delete(url).status_code == 404


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_stopped_partner_is_visible_only_for_history_and_reversal(trade, table, kind, name):
    client, server = trade
    phone = mobile(client)
    num = post(client, kind, **order(kind))["num"]
    source = post(client, "porder/" + kind, partner=name, wid=1, mdate=DAY, items=[line(1)])["num"]
    client.put(f"/api/{table}/1", json=dict(name=name, stop=1)).raise_for_status()
    assert [r["name"] for r in client.get("/api/" + table).json()] == [name]
    assert client.get(f"/api/{table}?for_bill=1").json() == []
    assert client.get("/api/mobile/options/" + kind, headers=phone).json()["partners"] == []
    for headers in ({}, phone):
        assert client.post("/api/" + kind, headers=headers, json=order(kind)).status_code == 400
        assert client.post(f"/api/porder/{kind}/tobill", headers=headers, json=dict(num=source, mdate=DAY)).status_code == 400
    assert edit_bill(client, f"/api/{kind}/{num}", json=order(kind, line(2))).status_code == 400
    assert scalar(server, f"SELECT money FROM {table}") == 10
    assert scalar(server, "SELECT count(*) FROM order_links") == 0
    delete_bill(client, f"/api/{kind}/{num}").raise_for_status()
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, f"SELECT money FROM {table}") == 0
    assert client.delete(f"/api/{table}/1").status_code == 409
    client.put(f"/api/{table}/1", json=dict(name=name, stop=0)).raise_for_status()
    post(client, f"porder/{kind}/tobill", num=source, mdate=DAY)


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_missing_bank_partner_does_not_change_account(app, table, kind, name):
    client, server = app
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=100")
        c.commit()
    data = dict(mdate=DAY, account="现金账户", amount=1, btype="收款单" if kind == "sale" else "付款单", partner=name)
    assert client.post("/api/bank/bill", json=data).status_code == 400
    assert scalar(server, "SELECT balance FROM bank_accounts WHERE name='现金账户'") == 100
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 0


def test_contact_scope_checked_when_submitting_or_changing_customer(trade):
    client, server = trade
    _, web, phone = account(client, server, "clerk")
    post(client, "customers", name="D")
    post(client, "custauth", username="clerk", customers=["D"])
    num = post(client, "sale", **order("sale"))["num"]
    source = post(client, "quote", **order("sale"))["num"]
    for headers in (web, phone):
        for path, data in [
            ("sale", order("sale")), ("sale", order("sale", customer="unlisted")),
            ("sale_return", dict(partner="C", mdate=DAY, wid=1, items=[line(1)])),
            ("porder/sale", dict(partner="C", mdate=DAY, wid=1, items=[line(1)])),
            ("quote", order("sale")), ("quote/tosale", dict(num=source, mdate=DAY)),
            ("bank/bill", dict(partner="C", mdate=DAY, btype="收款单", account="现金账户", amount=1)),
            ("fundbill", dict(partner="C", mdate=DAY, btype="预收款", account="现金账户", amount=1)),
            ("invoices", dict(partner="C", mdate=DAY, itype="客户发票", amount=1)),
        ]:
            assert client.post("/api/" + path, headers=headers, json=data).status_code == 403, path
    assert client.put("/api/sale/" + num, headers=web, json=order("sale", customer="D")).status_code == 403
    assert client.delete("/api/sale/" + num, headers=web).status_code == 403
    assert scalar(server, "SELECT money FROM customers WHERE name='C'") == 10
    assert scalar(server, "SELECT qty FROM stock") == 9
    assert scalar(server, "SELECT count(*) FROM bank_bills") == 0
    assert scalar(server, "SELECT count(*) FROM invoices") == 0
    assert scalar(server, "SELECT count(*) FROM order_links") == 0
    post(client, "custauth", username="clerk", customers=["C"])
    client.post("/api/quote/tosale", headers=phone, json=dict(num=source, mdate=DAY)).raise_for_status()


@pytest.mark.parametrize("path,fields", [("custprice", dict(price=5)), ("partno", dict(partno="P"))])
def test_contact_list_is_applied_to_customer_catalog(app, path, fields):
    client, server = app
    uid, web, _ = account(client, server, "clerk")
    for name in ["C", "D"]:
        post(client, "customers", name=name)
        post(client, path, customer=name, pid=1, **fields)
    post(client, "custauth", username="clerk", customers=["D"])
    url = "/api/" + path
    assert [r["customer"] for r in client.get(url, headers=web).json()] == ["D"]
    assert client.get(url + "?customer=C", headers=web).json() == []
    if path == "custprice":
        assert client.get(url + "/get?customer=C&pid=1", headers=web).json() == {"price": None}
    assert client.post(url, json=dict(customer="C", pid=1, **fields), headers=web).status_code == 403
    assert client.delete(url + "/1", headers=web).status_code == 404
    assert client.delete("/api/customers/1").status_code == 409
    client.delete(url + "/2", headers=web).raise_for_status()
    assert client.delete("/api/customers/2").status_code == 409
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + path: False})).raise_for_status()
    assert client.get(url, headers=web).status_code == 403
    assert client.post(url, json=dict(customer="D", pid=1, **fields), headers=web).status_code == 403


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_same_name_in_other_ledger_is_independent(app, table, kind, name):
    client, server = app
    other = "suppliers" if table == "customers" else "customers"
    post(client, table, name=name, money=10)
    post(client, other, name=name)
    num = post(client, kind + "_return", partner=name, mdate=DAY, wid=1, items=[line(1)])["num"]
    assert scalar(server, f"SELECT money FROM {table}") == 0
    assert client.delete(f"/api/{table}/1").status_code == 409
    client.delete(f"/api/{other}/1").raise_for_status()
    client.put(f"/api/{table}/1", json=dict(stop=1)).raise_for_status()
    client.delete("/api/purchase/" + num).raise_for_status()
    assert scalar(server, f"SELECT money FROM {table}") == 10


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_new_postings_recheck_selection_even_when_form_is_stale(trade, table, kind, name):
    client, server = trade
    sale = kind == "sale"
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=100")
        c.commit()
    body = dict(partner=name, mdate=DAY, wid=1, items=[line(1)])
    cash = dict(partner=name, mdate=DAY, account="现金账户", amount=1)
    forms = [
        (kind, order(kind)), ("porder/" + kind, body), (kind + "_return", body),
        ("bank/bill", cash | dict(btype="收款单" if sale else "付款单")),
        ("fundbill", cash | dict(btype="预收款" if sale else "预付款")),
        ("invoices", cash | dict(itype="客户发票" if sale else "供应商发票")),
    ]
    if sale:
        forms.append(("quote", order("sale")))
    for state in ("stop", "delete"):
        if state == "stop":
            client.put(f"/api/{table}/1", json=dict(stop=1)).raise_for_status()
            endpoint = "payment" if sale else "receipt"
            assert client.post("/api/" + endpoint, json=cash).status_code == 400
        else:
            client.delete(f"/api/{table}/1").raise_for_status()
        for headers in ({"X-JXC-Client": "desktop-web"}, mobile(client) | {"X-JXC-Client": "mobile-web"}):
            for path, data in forms:
                result = client.post("/api/" + path, headers=headers, json=data)
                assert result.status_code == 400, (path, result.text)
    assert scalar(server, "SELECT balance FROM bank_accounts WHERE name='现金账户'") == 100
    assert scalar(server, "SELECT qty FROM stock") == 10
    for target in ["bank_bills", "invoices", "sale_orders", "purchase_orders", "quote_orders",
                   "sale_porders", "purchase_porders", "stock_moves"]:
        assert scalar(server, "SELECT COUNT(*) FROM " + target) == 0


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_legacy_history_does_not_attach_to_new_master(app, table, kind, name):
    client, _ = app
    post(client, kind, **order(kind))
    post(client, table, name="unrelated")
    assert client.post("/api/" + table, json=dict(name=name)).status_code == 409
    assert client.put(f"/api/{table}/1", json=dict(name=name)).status_code == 409
    rows = [dict(name=s, money=999) for s in [name, " ", "未指定", "未选择", " new ", "new", "unrelated"]]
    assert post(client, "import", kind=table, rows=rows) == {"added": 1, "skipped": 6}
    assert [(r["name"], r["money"]) for r in client.get("/api/" + table).json()] == [("unrelated", 0), ("new", 0)]
    summary = client.get(f"/api/finance/statement?kind={table[:-1]}&partner={name}").json()["summary"]
    assert summary["total_owed"] == 10


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_first_bill_and_rename_serialize(trade, table, kind, name):
    client, server = trade
    barrier = Barrier(2)

    def submit(op):
        barrier.wait(timeout=10)
        if op == "bill":
            return client.post("/api/" + kind, json=order(kind), headers={"X-JXC-Client": "desktop-web"}).status_code
        return client.put(f"/api/{table}/1", json=dict(name="new")).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcome = list(pool.map(submit, ["bill", "rename"]))
    assert outcome in ([200, 409], [400, 200])
    saved = outcome[0] == 200
    row, = client.get("/api/" + table).json()
    assert (row["name"], row["money"]) == ((name, 10) if saved else ("new", 0))
    assert scalar(server, f"SELECT COUNT(*) FROM {kind}_orders") == int(saved)
    assert scalar(server, "SELECT qty FROM stock") == (10 if not saved else (9 if kind == "sale" else 11))


def test_assignments_cannot_be_cleared_by_an_outdated_form_or_inherited_by_rename(trade):
    client, server = trade
    uid, web, phone = account(client, server, "clerk")
    post(client, "customers", name="D")
    post(client, "custauth", username="clerk", customers=["C"], expected=[])
    post(client, "custauth", username="clerk", customers=["D"], expected=["C"])
    for changes in [dict(customers=[], expected=["C"]), dict(customers=["missing"])]:
        assert client.post("/api/custauth", json=dict(username="clerk", **changes)).status_code == 409
    assert client.put(f"/api/users/{uid}", json=dict(username="rename")).status_code == 409
    assert client.delete(f"/api/users/{uid}").status_code == 409
    assert client.delete("/api/customers/2").status_code == 409
    assert client.put("/api/customers/2", json=dict(name="E")).status_code == 409
    assert client.get("/api/current_user", headers=web).json()["restricted_customers"]
    assert not client.get("/api/mobile/workspace", headers=phone).json()["rights"]["customers"]["write"]
    for headers in (web, phone):
        assert client.post("/api/customers", json=dict(name="E"), headers=headers).status_code == 403
        assert [r["name"] for r in client.get("/api/customers", headers=headers).json()] == ["D"]
    assert client.post("/api/import", headers=web, json=dict(kind="customers", rows=[dict(name="E")])).status_code == 403
    post(client, "custauth", username="clerk", customers=[], expected=["D"])
    assert client.get("/api/mobile/workspace", headers=phone).json()["rights"]["customers"]["write"]
    assert len(client.get("/api/customers", headers=web).json()) == 2


def test_permission_checks_cover_masters_and_invoice_types(trade):
    client, server = trade
    uid, web, phone = account(client, server, "clerk", {"menu:customers": False, "menu:suppliers": False})
    for table, _, _ in PARTIES:
        for headers in (web, phone):
            assert client.get("/api/" + table, headers=headers).status_code == 403
            assert client.post("/api/" + table, headers=headers, json=dict(name="new")).status_code == 403
        assert client.delete(f"/api/{table}/1", headers=web).status_code == 403
        assert client.get("/api/export/" + table, headers=web).status_code == 403
        assert client.post("/api/import", headers=web, json=dict(kind=table, rows=[dict(name="E")])).status_code == 403
        assert set(client.get(f"/api/{table}?for_bill=1", headers=web).json()[0]) == {"name", "person", "mobile"}
        assert set(client.get(f"/api/{table}?for_query=1", headers=web).json()[0]) == {"name", "stop"}
    assert client.post("/api/migrate", headers=web, json={}).status_code == 403
    for key, table, name, itype in [("c_inv", "customers", "C", "客户发票"), ("s_inv", "suppliers", "S", "供应商发票")]:
        body = dict(itype=itype, partner=name, mdate=DAY, amount=7)
        num = post(client, "invoices", **body)["num"]
        assert client.delete(f"/api/{table}/1").status_code == 409
        for disabled in [f"menu:q_{key}", f"menu:{key}", "bank"]:
            client.put(f"/api/users/{uid}/perms", json=dict(perms={disabled: False})).raise_for_status()
            for headers in (phone, web):
                if disabled != "menu:" + key:
                    assert client.get("/api/invoices", headers=headers, params=dict(itype=itype)).status_code == 403
                if disabled != "menu:q_" + key:
                    assert client.post("/api/invoices", headers=headers, json=body).status_code == 403
            assert client.delete("/api/invoices/" + num, headers=web).status_code == 403
        client.delete("/api/invoices/" + num).raise_for_status()


def test_bulk_import_checks_history_by_chunk(trade, monkeypatch):
    client, server = trade
    post(client, "sale", **order("sale"))
    post(client, "quote", customer="legacy", wid=1, mdate=DAY, items=[line(1)])
    with closing(server.db()) as c:
        statements = []
        original = c.execute

        def execute(sql, args=()):
            statements.append(sql)
            return original(sql, args)

        monkeypatch.setattr(c, "execute", execute)
        names = [f"customer-{i}" for i in range(401)] + ["C", "customer-0", "legacy"]
        n = server.partners.import_rows(c, "customers", [(s, "", "", "", "", "", 0) for s in names])
        assert n == 401
        assert len([sql for sql in statements if "trade_sales" in sql]) == 2
        c.commit()
    assert len(client.get("/api/customers").json()) == 402


def test_migration_preserves_live_balances_and_skips_conflicts(trade, monkeypatch):
    client, server = trade
    post(client, "sale", **order("sale"))
    post(client, "purchase", **order("purchase"))
    post(client, "sale", **order("sale", customer="old"))
    rows = [(name, "", "", "", "", "", 17) for name in ("C", "S", "old", "NEW")]
    cursor = SimpleNamespace(execute=lambda sql: None, fetchall=lambda: rows)
    connection = SimpleNamespace(cursor=lambda: cursor, close=lambda: None)
    monkeypatch.setitem(sys.modules, "pymssql", SimpleNamespace(connect=lambda **kwargs: connection))
    result = post(client, "migrate", what=["customers", "suppliers"])
    assert result["stats"] == {"客户": 2, "供应商": 3}
    assert scalar(server, "SELECT money FROM customers WHERE name='C'") == 10
    assert scalar(server, "SELECT money FROM suppliers WHERE name='S'") == 10
    assert scalar(server, "SELECT money FROM customers WHERE name='NEW'") == 17
    assert scalar(server, "SELECT count(*) FROM customers WHERE name='old'") == 0


def test_default_supplier_only_blocks_its_own_master(trade):
    client, server = trade
    fields = dict(code="test", name="product", sort="sort", unit="kg", pym="p", supplier="S")
    pid = post(client, "products", **fields)["id"]
    assert client.delete("/api/suppliers/1").status_code == 409
    assert client.put("/api/suppliers/1", json=dict(name="other")).status_code == 409
    client.put("/api/suppliers/1", json=dict(stop=1)).raise_for_status()
    assert client.post("/api/products", json=fields | dict(code="other")).status_code == 400
    client.put(f"/api/products/{pid}", json=fields | dict(name="changed")).raise_for_status()
    assert scalar(server, "SELECT supplier FROM products WHERE id=?", pid) == "S"
    client.put(f"/api/products/{pid}", json=fields | dict(supplier="")).raise_for_status()
    client.delete("/api/suppliers/1").raise_for_status()


def test_profile_edit_cannot_bypass_credit_block(trade):
    client, server = trade
    post(client, "credit_mode", mode="block")
    post(client, "customer_credit/1", credit_limit=10)
    post(client, "sale", **order("sale"))
    client.put("/api/customers/1", json=dict(phone="123", credit=500, credit_limit=99999)).raise_for_status()
    assert client.post("/api/sale", json=order("sale")).status_code == 400
    assert scalar(server, "SELECT credit_limit FROM customers") == 10
    assert scalar(server, "SELECT money FROM customers") == 10
    assert scalar(server, "SELECT qty FROM stock") == 9


@pytest.mark.parametrize("table,kind,name", PARTIES)
def test_prepaid_and_payment_zero_balance_still_require_original_party(trade, table, kind, name):
    client, server = trade
    sale = kind == "sale"
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=100")
        c.execute(f"UPDATE {table} SET money=10")
        c.commit()
    cash = dict(partner=name, mdate=DAY, account="现金账户", amount=10)
    payment = post(client, "bank/bill", **cash, btype="收款单" if sale else "付款单")["num"]
    assert scalar(server, f"SELECT money FROM {table}") == 0
    assert client.delete(f"/api/{table}/1").status_code == 409
    client.delete("/api/bank/bill/" + payment).raise_for_status()
    assert scalar(server, f"SELECT money FROM {table}") == 10
    post(client, table, name="new")
    prepaid = post(client, "fundbill", **(cash | dict(partner="new")), btype="预收款" if sale else "预付款")["num"]
    assert client.delete(f"/api/{table}/2").status_code == 409
    client.put(f"/api/{table}/2", json=dict(stop=1)).raise_for_status()
    client.delete("/api/fundbill/" + prepaid).raise_for_status()
    client.delete(f"/api/{table}/2").raise_for_status()
    assert scalar(server, "SELECT balance FROM bank_accounts WHERE name='现金账户'") == 100


def test_blank_placeholder_and_padded_names_do_not_create_other_ledgers(trade):
    client, server = trade
    for name in ("", " ", "未选择", "未指定"):
        for path in ("customers", "suppliers"):
            assert client.post("/api/" + path, json=dict(name=name)).status_code == 400
            assert client.put("/api/" + path + "/1", json=dict(name=name)).status_code == 400
        assert client.post("/api/sale", json=order("sale", customer=name)).status_code == 400
    assert client.post("/api/customers", json=dict(name=" C ")).status_code == 400
    assert client.post("/api/sale", json=order("sale", customer=" C ")).status_code == 400
    assert scalar(server, "SELECT count(*) FROM sale_orders") == 0
