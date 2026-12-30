"""A bank request is one transaction, even when the response never reaches the operator."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event

import pytest
from fastapi import HTTPException

from test_finance_integrity import balance, net_debit, opening
from test_production_permissions import account
from test_workflows import DAY, MONTH, line, order, post, scalar, trade


CASH = "现金账户"
BANK = "银行账户"
BILL = "/api/bank/bill"
RECEIPT = "/api/bank/receipt"


def bank_body(kind="收款单", request_id="one", **extra):
    body = dict(mdate=DAY, amount=15, request_id=request_id, btype=kind, account=CASH)
    if kind in ("收款单", "付款单"):
        body["partner"] = "C" if kind == "收款单" else "S"
    if kind == "银行转账":
        body["account_to"] = BANK
    return body | extra


def lookup(client, body, headers=None):
    return client.get(RECEIPT, headers=headers, params={k: body[k] for k in ("request_id", "btype")})


def ledger(server):
    return (balance(server), balance(server, BANK), scalar(server, "SELECT money FROM customers WHERE name='C'"),
            scalar(server, "SELECT money FROM suppliers WHERE name='S'"), scalar(server, "SELECT count(*) FROM bank_bills"))


@pytest.mark.parametrize("kind,expected", [
    ("收款单", (115, 20, -15, 0, 1)), ("付款单", (85, 20, 0, -15, 1)),
    ("银行转账", (85, 35, 0, 0, 1)), ("银行存款", (115, 20, 0, 0, 1)), ("银行取款", (85, 20, 0, 0, 1)),
])
def test_retry_bank_once_then_reverse(trade, kind, expected):
    client, server = trade
    opening(server, 100, 20)
    body = bank_body(kind)
    saved = post(client, "bank/bill", **body)
    again = post(client, "bank/bill", **body)
    assert ledger(server) == expected
    assert again["num"] == saved["num"] and again["replayed"]
    assert lookup(client, body).json() == dict(num=saved["num"], btype=kind, amount=15, request_id="one", replayed=True)
    for changed in (dict(amount=16), dict(memo="different"), dict(account=BANK), dict(mdate="2020-02-01"),
                    dict(keyman="经手人"), dict(way="微信")):
        assert client.post(BILL, json=body | changed).status_code == 409
    assert ledger(server) == expected
    client.delete(BILL + "/" + saved["num"]).raise_for_status()
    assert client.post(BILL, json=body).status_code == 409
    assert lookup(client, body).status_code == 409
    assert ledger(server) == (100, 20, 0, 0, 0)
    second = post(client, "bank/bill", **(body | dict(request_id="next")))
    assert second["num"] != saved["num"]
    assert ledger(server) == expected


@pytest.mark.parametrize("route,kind,expected", [
    ("payment", "收款单", (100, 20, -15, 0, 1)), ("receipt", "付款单", (100, 20, 0, -15, 1)),
])
def test_partner_only_retry_never_posts_a_bank_movement(trade, route, kind, expected):
    client, server = trade
    opening(server, 100, 20)
    data = bank_body(kind)
    body = {k: data[k] for k in ("partner", "mdate", "amount", "request_id")}
    first = post(client, route, **body)
    retry = post(client, route, **body)
    assert ledger(server) == expected
    assert first["ok"] == retry["ok"] == 1 and first["num"] == retry["num"]
    assert lookup(client, data).json()["num"] == first["num"]
    assert not client.get("/api/bankflow").json()
    assert client.post(BILL, json=data).status_code == 409
    assert ledger(server) == expected


@pytest.mark.parametrize("kind,side,sign,partner", [
    ("收款单", "sale", 1, "应收账款"), ("付款单", "purchase", -1, "应付账款"),
])
def test_bank_race_between_desktop_and_mobile_before_close(trade, kind, side, sign, partner):
    client, server = trade
    _, web, phone = account(client, server, "cashier")
    opening(server)
    post(client, side, **order(side, line(1, 50)))
    body = bank_body(kind)
    ready = Barrier(2)

    def save(headers):
        ready.wait(timeout=15)
        r = client.post(BILL, headers=headers, json=body)
        r.raise_for_status()
        return r.json()

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, (web, phone)))
    assert balance(server) == 100 + sign * 15
    assert results[0]["num"] == results[1]["num"]
    assert sum(bool(r.get("replayed")) for r in results) == 1
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 1
    assert scalar(server, "SELECT money FROM " + ("customers" if sign > 0 else "suppliers")) == 35
    post(client, "month_close/" + MONTH)
    assert sign * net_debit(client, partner) == 35
    assert sign * net_debit(client, "银行存款") == 15
    for headers in (web, phone):
        assert lookup(client, body, headers).json()["num"] == results[0]["num"]
        assert client.post(BILL, headers=headers, json=body).json()["replayed"]
    assert client.post(BILL, json=body | dict(request_id="closed")).status_code == 409
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests WHERE kind='bank'") == 1
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 1


def test_bank_receipts_fail_closed_on_changed_permissions_or_partner(trade):
    client, server = trade
    uid, web, phone = account(client, server, "cashier")
    body = bank_body()
    assert lookup(client, body, phone).status_code == 404
    num = client.post(BILL, headers=phone, json=body).json()["num"]
    assert lookup(client, body).status_code == 404
    assert lookup(client, bank_body("付款单"), web).status_code == 409
    assert client.post(BILL, headers=web, json=bank_body("付款单")).status_code == 409
    post(client, "customers", name="D")
    post(client, "custauth", username="cashier", customers=["D"])
    for headers in (phone, web):
        for r in (lookup(client, body, headers), client.post(BILL, json=body, headers=headers)):
            assert r.status_code == 403 and num not in r.text
    post(client, "custauth", username="cashier", customers=["C"])
    for menu in ("menu:q_c_rec", "menu:shoukuan", "bank"):
        client.put(f"/api/users/{uid}/perms", json=dict(perms={menu: False})).raise_for_status()
        for headers in (phone, web):
            assert lookup(client, body, headers).status_code == 403
            assert client.post(BILL, headers=headers, json=body).status_code == 403
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 1


def test_distinct_cashiers_and_independent_identical_transactions(trade):
    client, server = trade
    uid, web, _ = account(client, server, "cashier", {"menu:q_c_rec": False})
    body = bank_body()
    paid = client.post(BILL, headers=web, json=body)
    assert paid.is_success
    assert client.post(BILL, headers=web, json=body).status_code == 403
    assert lookup(client, body, web).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    assert lookup(client, body, web).json()["num"] == paid.json()["num"]
    assert post(client, "bank/bill", **body)["num"] != paid.json()["num"]
    post(client, "bank/bill", **(body | dict(request_id="another")))
    del body["request_id"]
    for _ in range(2):
        post(client, "bank/bill", **body)
    assert balance(server) == 75
    assert scalar(server, "SELECT count(*) FROM bank_bills") == 5


def test_failed_payment_releases_key_and_invalid_keys_do_not_post(trade):
    client, server = trade
    body = bank_body("付款单")
    assert client.post(BILL, json=body).status_code == 400
    assert ledger(server) == (0, 0, 0, 0, 0)
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 0
    opening(server)
    for key in ("", " ", "a b", 1, "k" * 129, None):
        assert client.post(BILL, json=body | dict(request_id=key)).status_code == 422
    num = post(client, "bank/bill", **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET amount=16 WHERE num=?", (num,))
        c.commit()
    assert lookup(client, body).status_code == 409
    assert client.post(BILL, json=body).status_code == 409
    assert client.delete(BILL + "/" + num).status_code == 409
    assert ledger(server) == (85, 0, 0, -15, 1)


@pytest.mark.parametrize("kind,key,partner,sign", [
    ("预收款", "c_prepaid", "C", 1), ("预付款", "s_prepaid", "S", -1),
    ("收入", "income", "", 1), ("支出", "expense", "", -1),
])
def test_retry_auditable_funds_across_audit_close_and_delete(trade, kind, key, partner, sign):
    client, server = trade
    uid, web, phone = account(client, server, "cashier")
    opening(server)
    path = "/api/fundbill" if partner else "/api/income_expense"
    data = bank_body(kind, amount="0.1234567891", keyman="经手人", memo="一次")
    body = data | dict(partner=partner) if partner else data | dict(ietype=kind, category="运费")
    if not partner:
        del body["btype"]
    first = client.post(path, headers=web, json=body).json()
    retry = client.post(path, headers=phone, json=body).json()
    expected = 100.1234567891 if sign == 1 else 99.8765432109
    assert ledger(server) == (expected, 0, 0, 0, 1)
    assert retry["num"] == first["num"] and retry["replayed"]
    assert scalar(server, "SELECT count(*) FROM income_expense") == int(not partner)
    assert lookup(client, data, web).json() == dict(num=first["num"], btype=kind, request_id="one",
                                                  amount=0.1234567891, replayed=True)
    assert client.post(path, headers=web, json=body | dict(keyman="改")).status_code == 409
    assert client.post(BILL, headers=phone, json=bank_body()).status_code == 409
    audit = path + "/" + first["num"] + "/audit"
    client.post(audit, headers=web, json=dict(status="已审核")).raise_for_status()
    assert lookup(client, data, phone).json()["num"] == first["num"]
    assert client.delete(path + "/" + first["num"], headers=web).status_code == 409
    post(client, "month_close/" + MONTH)
    assert net_debit(client, "银行存款") == sign * 0.1234567891
    assert client.post(path, headers=phone, json=body).json()["replayed"]
    post(client, "period_reopen/" + MONTH)
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + key: False})).raise_for_status()
    for headers in (web, phone):
        assert lookup(client, data, headers).status_code == 403
        assert client.post(path, headers=headers, json=body).status_code == 403
    client.put(f"/api/users/{uid}/perms", json=dict(perms={})).raise_for_status()
    client.post(audit, headers=web, json=dict(status="待审核")).raise_for_status()
    client.delete(f"/api/mobile/document/{key}/" + first["num"], headers=phone).raise_for_status()
    assert client.post(path, headers=web, json=body).status_code == 409
    assert lookup(client, data, phone).status_code == 409
    assert ledger(server) == (100, 0, 0, 0, 0)
    assert scalar(server, "SELECT count(*) FROM income_expense") == 0
    assert scalar(server, "SELECT count(*) FROM trade_requests WHERE billnum IS NULL") == 1


def test_income_receipt_requires_original_and_matching_bank_entry(trade):
    client, server = trade
    data = bank_body("收入")
    body = dict(mdate=DAY, ietype="收入", account=CASH, amount=15, request_id="one", category="运费")
    num = post(client, "income_expense", **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE income_expense SET category='利息'")
        c.commit()
    assert lookup(client, data).status_code == 409
    assert client.post("/api/income_expense", json=body).status_code == 409
    path = "/api/income_expense/" + num
    assert client.post(path + "/audit", json=dict(status="已审核")).status_code == 409
    assert client.delete(path).status_code == 409
    assert client.post("/api/month_close/" + MONTH).status_code == 409
    assert scalar(server, "SELECT count(*) FROM vouchers") == 0
    assert ledger(server) == (15, 0, 0, 0, 1)


def test_failed_reversal_keeps_receipt_and_balances(trade):
    client, server = trade
    body = bank_body()
    num = post(client, "bank/bill", **body)["num"]
    out = post(client, "bank/bill", **bank_body("银行取款", "spend"))["num"]
    assert client.delete(BILL + "/" + num).status_code == 400
    assert post(client, "bank/bill", **body)["num"] == lookup(client, body).json()["num"] == num
    assert ledger(server) == (0, 0, -15, 0, 2)
    client.delete(BILL + "/" + out).raise_for_status()
    client.delete(BILL + "/" + num).raise_for_status()
    assert ledger(server) == (0, 0, 0, 0, 0)
    assert scalar(server, "SELECT count(*) FROM trade_requests WHERE billnum IS NULL") == 2


@pytest.mark.parametrize("replace", [False, True])
def test_bank_rechecks_account_while_waiting_for_period(trade, monkeypatch, replace):
    client, server = trade
    uid, web, _ = account(client, server, "cashier")
    body = bank_body()
    client.post(BILL, json=body, headers=web).raise_for_status()
    waiting, release = Event(), Event()
    original = server._period_lock

    def wait(c, period, **kwargs):
        waiting.set()
        assert release.wait(15)
        original(c, period, **kwargs)

    monkeypatch.setattr(server, "_period_lock", wait)
    # SQLite 的单进程 HTTP 写请求会排队，模拟另一进程已验权、尚未拿到期间锁的开单。
    request = server.BankBillReq(**bank_body(request_id="new"))
    actor = server._web_account("cashier")
    with ThreadPoolExecutor(max_workers=1) as pool:
        attempt = pool.submit(server._post_funds, request, actor, request.btype, server.BANK_PREFIX)
        try:
            assert waiting.wait(15)
            if replace:
                client.delete(f"/api/users/{uid}").raise_for_status()
                new_uid, web, _ = account(client, server, "cashier")
                assert uid != new_uid
            else:
                client.put(f"/api/users/{uid}/perms", json=dict(perms={"bank": False})).raise_for_status()
        finally:
            release.set()
        with pytest.raises(HTTPException) as denied:
            attempt.result(timeout=15)
        assert denied.value.status_code == 403
    assert lookup(client, body, web).status_code == (404 if replace else 403)
    assert ledger(server) == (15, 0, -15, 0, 1)
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 1


@pytest.mark.parametrize("committed", [False, True])
def test_payment_process_interrupted_at_commit(trade, tmp_path, committed):
    client, server = trade
    opening(server)
    body = bank_body("付款单")
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(tmp_path / "exports"), REDIS_URL="", JXC_SQLITE_REUSE="0",
               JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")
    code = """
import json, os, sys, dbcompat
dbcompat.SQLITE_PATH = os.environ["SQL_PATH"]
import server
commit = dbcompat.Conn.commit
def interrupt(c):
    row = c.execute("SELECT billnum FROM trade_requests WHERE kind='bank' AND request_id='one'").fetchone()
    if not row:
        return commit(c)
    assert c.execute("SELECT amount FROM bank_bills WHERE num=?", (row[0],)).fetchone()[0] == 15
    assert c.execute("SELECT money FROM suppliers WHERE name='S'").fetchone()[0] == -15
    if sys.argv[2] == 'after':
        commit(c)
    os._exit(88)
dbcompat.Conn.commit = interrupt
req = server.BankBillReq(**json.loads(sys.argv[1]))
server._post_funds(req, server._web_account("admin"), req.btype, server.BANK_PREFIX)
"""
    result = subprocess.run([sys.executable, "-B", "-c", code, json.dumps(body), "after" if committed else "before"],
                            cwd=Path(server.__file__).parent, env=env, timeout=60)
    assert result.returncode == 88
    assert lookup(client, body).status_code == (200 if committed else 404)
    saved = (85, 0, 0, -15, 1)
    assert ledger(server) == (saved if committed else (100, 0, 0, 0, 0))
    assert post(client, "bank/bill", **body).get("replayed", False) is committed
    assert ledger(server) == saved
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1


def test_bank_close_rejects_changed_transfer(trade):
    client, server = trade
    opening(server, 100, 20)
    body = bank_body("银行转账")
    num = post(client, "bank/bill", **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET account_to=account WHERE num=?", (num,))
        c.commit()
    assert client.post("/api/month_close/" + MONTH).status_code == 409
    assert scalar(server, "SELECT count(*) FROM periods") == 0
    assert ledger(server) == (85, 35, 0, 0, 1)
