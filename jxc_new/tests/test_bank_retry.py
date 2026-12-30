"""A bank request is one transaction, even when the response never reaches the operator."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event

import openpyxl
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


@pytest.fixture
def collection_scope(trade):
    client, server = trade
    uid, web, phone = account(client, server, "cashier")
    post(client, "customers", name="D")
    post(client, "suppliers", name="C")
    for name in ("C", "D"):
        for path, kind in (("bank/bill", "收款单"), ("fundbill", "预收款")):
            body = bank_body(kind, path.rsplit("/", 1)[-1] + name, partner=name)
            client.post("/api/" + path, json=body, headers=web).raise_for_status()
        post(client, "sale", **order("sale", customer=name, paid=2, pay_account=CASH))
    post(client, "custauth", username="cashier", customers=["D"])
    return client, server, uid, web, phone


@pytest.mark.parametrize("path,kind", [
    ("bank/bills", "收款单"), ("fundbill", "预收款"), ("bank/bills", "预收款"), ("bank/bills", "随单收款"),
])
def test_collection_list_uses_current_contacts_even_for_own_bills(collection_scope, path, kind):
    client, server, _, web, phone = collection_scope
    url = "/api/" + path

    def names(headers, **extra):
        r = client.get(url, headers=headers, params=dict(btype=kind, **extra))
        r.raise_for_status()
        return sorted(row["partner"] for row in r.json())

    assert names(None) == ["C", "D"]
    clients = (web, phone) if path == "fundbill" or kind == "收款单" else (web,)
    for headers in clients:
        assert names(headers) == ["D"]
    assert names(web, csv_export=1) == ["D"]
    if path == "fundbill":
        assert names(web, partner="C", audit="待审核", d1=DAY, d2=DAY) == []
    for allowed in (["C"], []):
        post(client, "custauth", username="cashier", customers=allowed)
        for headers in clients:
            assert names(headers) == (allowed or ["C", "D"])
    assert ledger(server) == (64, 0, -7, 0, 6)


def test_prepaid_queue_matches_reviewable_customers_and_keeps_same_named_supplier(collection_scope):
    client, server, _, web, phone = collection_scope
    post(client, "fundbill", **bank_body("预付款", "supplier", partner="C"))
    post(client, "bank/bill", **bank_body("付款单", "pay", partner="C"))

    def queue():
        rows = client.get("/api/mobile/queue?include_created=1", headers=phone).json()
        return {r["key"]: r["count"] for r in rows if r["key"].endswith("_prepaid")}

    assert queue() == {"s_prepaid": 1, "c_prepaid": 1}
    for headers in (web, phone):
        for path in ("bank/bills?btype=付款单", "fundbill?btype=预付款"):
            assert [r["partner"] for r in client.get("/api/" + path, headers=headers).json()] == ["C"]
    refs = {r["partner"]: r["num"] for r in client.get("/api/fundbill?btype=预收款").json()}
    for headers, base in ((phone, "/api/mobile/document/c_prepaid/"), (web, "/api/fundbill/")):
        url = base + refs["C"]
        assert client.post(url + "/audit", headers=headers, json=dict(status="已审核")).status_code == 403
        assert client.delete(url, headers=headers).status_code == 403
    audit = "/api/mobile/document/c_prepaid/" + refs["D"] + "/audit"
    client.post(audit, headers=phone, json=dict(status="已审核")).raise_for_status()
    assert queue() == {"s_prepaid": 1}
    post(client, "custauth", username="cashier", customers=["C"])
    assert queue() == {"s_prepaid": 1, "c_prepaid": 1}
    assert ledger(server) == (34, 0, -7, 0, 8)


def test_prepaid_download_matches_visible_bills(collection_scope):
    client, _, _, web, _ = collection_scope
    url = "/api/export/fundbill"
    params = dict(btype="预收款", d1=DAY, d2=DAY, audit="待审核")
    file = client.get(url, headers=web, params=params)
    file.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(file.content), read_only=True)) as book:
        header, row = book.active.values
        assert row[header.index("客户")] == "D" and row[header.index("金额")] == 15
    assert client.get(url, headers=web, params=params | dict(partner="C")).status_code == 400


@pytest.mark.parametrize("path", ["bank/bills", "export/bank_bills"])
def test_restricted_cashier_cannot_use_mixed_raw_dump_as_statement(collection_scope, path):
    client, server, uid, web, _ = collection_scope
    url = "/api/" + path
    client.get(url).raise_for_status()
    assert client.get(url, headers=web).status_code == 403
    rows = client.get("/api/bankflow", headers=web).json()
    assert len(rows) == 6 and rows[-1]["balance"] == balance(server) == 64
    post(client, "custauth", username="cashier", customers=[])
    client.get(url, headers=web).raise_for_status()
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:bank_flow": False})).raise_for_status()
    for endpoint in (url, "/api/bankflow", "/api/export/bankflow"):
        assert client.get(endpoint, headers=web).status_code == 403
    assert len(client.get("/api/bank/bills?btype=收款单", headers=web).json()) == 2


@pytest.mark.parametrize("kind,key", [("预收款", "c_prepaid"), ("预付款", "s_prepaid")])
def test_legacy_prepaid_query_requires_prepaid_menu(collection_scope, kind, key):
    client, _, uid, web, _ = collection_scope
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + key: False})).raise_for_status()
    for path in ("bank/bills", "fundbill", "export/fundbill"):
        assert client.get("/api/" + path, headers=web, params=dict(btype=kind)).status_code == 403


@pytest.mark.parametrize("action", ["collection_delete", "prepaid_audit", "prepaid_reverse", "prepaid_delete",
                                    "income_audit", "income_delete"])
@pytest.mark.parametrize("replace", [False, True])
def test_fund_action_rechecks_account_after_request_authentication(trade, action, replace):
    client, server = trade
    uid, _, _ = account(client, server, "cashier")
    kind, verb = action.split("_")
    if kind == "collection":
        num = post(client, "bank/bill", **bank_body())["num"]
    elif kind == "income":
        num = post(client, "income_expense", mdate=DAY, ietype="收入", amount=15, account=CASH, request_id="one")["num"]
    else:
        num = post(client, "fundbill", **bank_body("预收款", partner="C"))["num"]
    if verb == "reverse":
        post(client, f"fundbill/{num}/audit", status="已审核")
    before = ledger(server)
    # The middleware authenticated this request before the administrator changed the account.
    actor = server._web_account("cashier")
    if replace:
        client.delete(f"/api/users/{uid}").raise_for_status()
        assert account(client, server, "cashier")[0] != uid
    else:
        menu = {"collection": "shoukuan", "prepaid": "c_prepaid", "income": "income"}[kind]
        client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + menu: False})).raise_for_status()
    context = server._ctx_user.set(actor)
    try:
        with pytest.raises(HTTPException) as denied:
            if kind == "collection":
                server.bank_bill_del(num)
            elif verb == "delete":
                (server.fundbill_del if kind == "prepaid" else server.ie_del)(num)
            else:
                status = "待审核" if verb == "reverse" else "已审核"
                (server.fundbill_audit if kind == "prepaid" else server.ie_audit)(num, server.AuditReq(status=status))
        assert denied.value.status_code == 403
    finally:
        server._ctx_user.reset(context)
    assert ledger(server) == before
    assert scalar(server, "SELECT billnum FROM trade_requests WHERE kind='bank'") == num
    expected = "已审核" if verb == "reverse" else "待审核"
    assert scalar(server, "SELECT audit FROM bank_bills WHERE num=?", num) == expected
    if kind == "income":
        assert scalar(server, "SELECT audit FROM income_expense WHERE num=?", num) == expected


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
