"""A return must affect stock, cost and the partner balance exactly once per submission."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier, Event

import pytest
from fastapi import HTTPException

from test_inventory_sync import balances, bill, item
from test_production_permissions import account
from test_workflows import DAY, MONTH, line, post, scalar, trade


KINDS = ("purchase_return", "sale_return")


def request(kind, *items, **extra):
    return dict(mdate=DAY, wid=1, partner="S" if kind == "purchase_return" else "C",
                items=list(items) or [line(2, 9)], request_id="one") | extra


def lookup(client, kind, headers=None):
    return client.get("/api/trade-receipt/" + kind, params={"request_id": "one"}, headers=headers)


def state(server):
    return (scalar(server, "SELECT qty FROM stock WHERE pid=1 AND wid=1"),
            scalar(server, "SELECT money FROM suppliers WHERE name='S'"),
            scalar(server, "SELECT money FROM customers WHERE name='C'"),
            scalar(server, "SELECT count(*) FROM stock_moves"),
            scalar(server, "SELECT count(*) FROM inventory_reversals"))


@pytest.mark.parametrize("kind,expected", [("purchase_return", (8, -18, 0, 1, 1)), ("sale_return", (12, 0, -18, 1, 1))])
@pytest.mark.parametrize("delete_via", ["purchase", "direct"])
def test_return_retry_and_delete(trade, kind, expected, delete_via):
    client, server = trade
    body = request(kind)
    saved = post(client, kind, **body)
    again = post(client, kind, **request(kind, line("2.00", "9.00", memo="")))
    assert state(server) == expected
    assert again["num"] == saved["num"] and again["replayed"] and again["total"] == 18
    assert lookup(client, kind).json() == dict(again, request_id="one")
    for change in (dict(memo="改"), dict(keyman="改"), dict(partner="其他"), dict(wid=2), dict(mdate="2020-01-01"),
                   dict(items=[line(1, 18)]), dict(items=[line(2, 9, memo="改")])):
        assert client.post("/api/" + kind, json=body | change).status_code == 409
    assert state(server) == expected
    path = kind if delete_via == "direct" else delete_via
    client.delete(f"/api/{path}/" + saved["num"]).raise_for_status()
    assert state(server) == (10, 0, 0, 0, 0)
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests WHERE billnum IS NULL") == 1
    assert lookup(client, kind).status_code == 409
    assert client.post("/api/" + kind, json=body).status_code == 409
    assert post(client, kind, **request(kind, request_id="two"))["num"] != saved["num"]
    assert state(server) == expected


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("method", ["fifo", "moving"])
def test_return_race_across_clients_then_close(trade, kind, method):
    client, server = trade
    _, web, phone = account(client, server, "clerk")
    post(client, "cost_method", method=method)
    bill(client, "purchase", item(4, 5))
    bill(client, "purchase", item(6, 10))
    body = request(kind, item(1, 9), item(1, 9))
    ready = Barrier(2)

    def save(headers):
        ready.wait(timeout=15)
        result = client.post("/api/" + kind, headers=headers, json=body)
        result.raise_for_status()
        return result.json()

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(save, (web, phone))
    buying = kind == "purchase_return"
    qty = 8 if buying else 12
    # 无关联原销售单的退货按仓库当前成本入库；FIFO 此处为最后入库单价 10。
    cost = (10 if method == "fifo" else 16) if buying else (-20 if method == "fifo" else -16)
    assert balances(trade) == (qty, 80 - cost, qty, qty if method == "fifo" else 0)
    assert first["num"] == second["num"]
    assert sum(bool(r.get("replayed")) for r in (first, second)) == 1
    assert state(server)[1:3] == ((62, 0) if buying else (80, -18))
    post(client, "month_close/" + MONTH)
    ledger = client.get("/api/ledger/" + MONTH).json()
    assert ledger["balanced"]
    net = {r["acct"]: r["debit"] - r["credit"] for r in ledger["rows"]}
    assert net["库存商品"] == 80 - cost
    assert net["应付账款"] == (-62 if buying else -80)
    assert net.get("应收账款", 0) == (0 if buying else -18)
    if buying:
        assert net["采购退货价差"] == cost - 18
    for headers in (web, phone):
        assert lookup(client, kind, headers).json()["num"] == first["num"]
        assert client.post("/api/" + kind, headers=headers, json=body).json()["replayed"]
    assert client.post("/api/" + kind, json=body).status_code == 409
    assert client.delete("/api/" + kind + "/" + first["num"]).status_code == 409
    post(client, "period_reopen/" + MONTH)
    client.delete("/api/purchase/" + first["num"]).raise_for_status()
    assert balances(trade) == (10, 80, 10, 10 if method == "fifo" else 0)
    assert state(server)[1:3] == (80, 0)


@pytest.mark.parametrize("kind", KINDS)
def test_return_receipt_survives_later_consumption_and_failed_reversal(trade, kind):
    client, server = trade
    post(client, "cost_method", method="fifo")
    bill(client, "purchase", item(4, 5))
    body = request(kind, item(2, 0))
    num = post(client, kind, **body)["num"]
    bill(client, "sale", item(2 if kind == "purchase_return" else 6, 10))
    assert balances(trade) == (0, 0, 0, 0)
    assert client.delete("/api/" + kind + "/" + num).status_code == 409
    assert lookup(client, kind).json()["num"] == num
    assert post(client, kind, **body)["replayed"]
    assert balances(trade) == (0, 0, 0, 0)
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests WHERE billnum=?", num) == 1


@pytest.mark.parametrize("kind,table", [("purchase_return", "sale"), ("sale_return", "purchase")])
@pytest.mark.parametrize("damage", ["header", "line", "move", "snapshot"])
def test_receipt_rejects_inconsistent_return(trade, kind, table, damage):
    client, server = trade
    body = request(kind)
    num = post(client, kind, **body)["num"]
    original = state(server)
    with closing(server.db()) as c:
        sql = {"header": f"UPDATE {table}_orders SET memo='changed' WHERE num=?",
               "line": f"UPDATE {table}_items SET cost_amount=8 WHERE num=?",
               "move": "UPDATE stock_moves SET direction=-direction WHERE billnum=?",
               "snapshot": "UPDATE inventory_reversals SET state='{}' WHERE billnum=?"}[damage]
        c.execute(sql, (num,))
        c.commit()
    assert lookup(client, kind).status_code == 409
    assert client.post("/api/" + kind, json=body).status_code == 409
    assert client.delete("/api/purchase/" + num).status_code == 409
    assert state(server) == original


@pytest.mark.parametrize("kind,query,other", [("purchase_return", "q_cg_ret", "sale"), ("sale_return", "q_xs_ret", "purchase")])
def test_return_receipts_are_personal_and_follow_real_business_permissions(trade, kind, query, other):
    client, server = trade
    uid, web, phone = account(client, server, "clerk", {other: False})
    body = request(kind)
    assert lookup(client, kind, phone).status_code == 404
    num = client.post("/api/" + kind, headers=phone, json=body).json()["num"]
    assert lookup(client, kind).status_code == 404
    assert lookup(client, kind, web).json()["num"] == num
    assert client.post("/api/" + kind, headers=web, json=body).json()["replayed"]

    def denied():
        for headers in (web, phone):
            for response in (lookup(client, kind, headers), client.post("/api/" + kind, headers=headers, json=body)):
                assert response.status_code == 403 and num not in response.text

    if kind == "sale_return":
        post(client, "customers", name="D")
        post(client, "custauth", username="clerk", customers=["D"])
        denied()
        post(client, "custauth", username="clerk", customers=["C"])
    for key in ("menu:" + query, "menu:" + kind, kind.split("_")[0]):
        client.put(f"/api/users/{uid}/perms", json=dict(perms={key: False})).raise_for_status()
        denied()
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1


def test_return_key_is_per_operator_and_kind_and_legacy_still_posts(trade):
    client, server = trade
    _, web, _ = account(client, server, "clerk")
    for kind in KINDS:
        body = request(kind)
        path = "/api/" + kind
        for key in ("", 1, " ", "a b", None, "k" * 129):
            assert client.post(path, json=body | dict(request_id=key)).status_code == 422
        first = client.post(path, json=body, headers=web).json()["num"]
        second = post(client, kind, **body)["num"]
        assert first != second
        assert lookup(client, kind).json()["num"] == second
        del body["request_id"]
        assert post(client, kind, **body)["num"] != post(client, kind, **body)["num"]
    assert state(server) == (10, -72, -72, 8, 8)
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 4


def test_failed_return_does_not_consume_request(trade):
    client, server = trade
    kind = "purchase_return"
    assert client.post("/api/" + kind, json=request(kind, line(11))).status_code == 400
    assert state(server) == (10, 0, 0, 0, 0)
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 0
    assert lookup(client, kind).status_code == 404
    post(client, kind, **request(kind))
    assert state(server) == (8, -18, 0, 1, 1)


@pytest.mark.parametrize("kind", KINDS)
def test_same_key_different_prices_cannot_both_post(trade, kind):
    client, server = trade
    _, web, phone = account(client, server, "clerk")
    ready = Barrier(2)

    def save(headers, price):
        body = request(kind, line(1, price, memo="明细"), keyman="经手人", memo="整单")
        ready.wait(timeout=15)
        return client.post("/api/" + kind, headers=headers, json=body)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, (web, phone), (9, 9.1234567891)))
    assert sorted(r.status_code for r in results) == [200, 409]
    expected = 9 if results[0].is_success else 9.1234567891
    receipt = lookup(client, kind, phone).json()
    assert receipt["kind"] == kind and receipt["total"] == expected
    doc = client.get("/api/purchase/" + receipt["num"], headers=web).json()
    assert doc["head"]["keyman"] == "经手人" and doc["head"]["operator"] == "clerk"
    assert doc["head"]["memo"] == "整单" and doc["items"][0]["memo"] == "明细"
    assert state(server) == ((9, -expected, 0, 1, 1) if kind == "purchase_return" else (11, 0, -expected, 1, 1))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("deleting", [False, True])
def test_return_rechecks_access_after_waiting_for_period(trade, kind, monkeypatch, deleting):
    client, server = trade
    uid, web, _ = account(client, server, "clerk")
    number = client.post("/api/" + kind, headers=web, json=request(kind)).json()["num"] if deleting else None
    before = state(server)
    waiting, release = Event(), Event()
    lock = "_locked_row" if deleting else "_period_lock"
    original = getattr(server, lock)

    def wait(*args, **kwargs):
        waiting.set()
        assert release.wait(15)
        return original(*args, **kwargs)

    monkeypatch.setattr(server, lock, wait)
    actor = server._web_account("clerk")
    monkeypatch.setattr(server, "auth", lambda token: actor)
    with ThreadPoolExecutor(max_workers=1) as pool:
        if deleting:
            attempt = pool.submit(getattr(server, kind + "_del"), number)
        else:
            attempt = pool.submit(getattr(server, kind), server.ReturnReq(**request(kind)))
        try:
            assert waiting.wait(15)
            with closing(server.db()) as c:
                c.execute("UPDATE users SET perms=? WHERE id=?", ('{"menu:' + kind + '":false}', uid))
                c.commit()
        finally:
            release.set()
        with pytest.raises(HTTPException) as denied:
            attempt.result(timeout=15)
        assert denied.value.status_code == 403
    assert state(server) == before
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests WHERE billnum IS NOT NULL") == int(deleting)
