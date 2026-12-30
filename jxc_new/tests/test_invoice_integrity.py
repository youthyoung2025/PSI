"""Invoices describe a trade, but must never post another stock or money movement."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier

import openpyxl
import pytest
from fastapi import HTTPException

from test_finance_integrity import opening
from test_production_permissions import account
from test_workflows import DAY, MONTH, change_headers, delete_bill, edit_bill, line, order, post, scalar, trade


PATH = "/api/invoices"
CUSTOMER, SUPPLIER = "客户发票", "供应商发票"


def invoice(side="sale", **values):
    kind, partner = (CUSTOMER, "C") if side == "sale" else (SUPPLIER, "S")
    return dict(itype=kind, partner=partner, mdate=DAY, amount=5, invoicenum="FP-01", request_id="one") | values


def lookup(client, body, headers=None):
    return client.get(PATH + "/receipt", headers=headers,
                      params={key: body[key] for key in ("itype", "request_id")})


def race(first, second):
    gate = Barrier(2)

    def submit(job):
        gate.wait(timeout=15)
        return job()

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(submit, [first, second]))


def balances(server):
    return tuple(scalar(server, "SELECT " + sql) for sql in (
        "qty FROM stock WHERE pid=1 AND wid=1", "money FROM customers WHERE name='C'",
        "money FROM suppliers WHERE name='S'", "count(*) FROM stock_moves", "count(*) FROM bank_bills",
        "jxc_sum(balance) FROM bank_accounts"))


@pytest.mark.parametrize("invalid", [
    {"amount": 0}, {"amount": "-0.01"}, {"mdate": "2026-02-29"}, {"mdate": DAY + "x"},
    {"request_id": ""}, {"request_id": "two words"}, {"request_id": "a" * 129},
])
def test_invalid_invoice_rolls_back_even_the_request_and_number(trade, invalid):
    client, server = trade
    assert client.post(PATH, json=invoice(**invalid)).status_code in (400, 422)
    assert not scalar(server, "SELECT count(*) FROM invoices")
    assert not scalar(server, "SELECT count(*) FROM trade_requests")
    assert not scalar(server, "SELECT count(*) FROM production_sequences WHERE series LIKE 'KP%'")
    post(client, "invoices", **invoice())


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_only_invoice_this_month_is_in_summary_and_export(trade, side):
    client, server = trade
    opening(server)
    kind = "customer" if side == "sale" else "supplier"
    num = post(client, side, **order(side, mdate="2025-01-31", paid=10, pay_account="现金账户"))["num"]
    post(client, "month_close/2025-01")
    before = balances(server)
    post(client, "invoices", **invoice(side, billnum=num, mdate="2025-02-01", amount=10))
    params = dict(d1="2025-02-01", d2="2025-02-28")
    url = "/api/finance/summary2"
    row, = client.get(url, params=dict(kind=kind, **params)).json()
    assert (row["payable"], row["prev_owed"], row["owed"], row["invoiced"], row["uninvoiced"]) == (0, 0, 0, 10, -10)
    assert client.get(url, params=dict(kind=kind, d1="2025-02-02")).json() == []
    assert client.get(url, params=dict(kind=kind, d2="2025-01-31")).json()[0]["invoiced"] == 0
    export = client.get(f"/api/export/{kind}_summary", params=params)
    export.raise_for_status()
    header, data = list(openpyxl.load_workbook(BytesIO(export.content)).active.values)
    assert dict(zip(header, data, strict=True))["已开票金额"] == 10
    post(client, "month_close/2025-02")
    assert not scalar(server, "SELECT count(*) FROM vouchers WHERE period='2025-02'")
    assert balances(server) == before


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_desktop_and_phone_same_request_deleted_receipt_never_reposts(trade, side):
    client, server = trade
    _, web, phone = account(client, server, "clerk")
    num = post(client, side, **order(side))["num"]
    before = balances(server)
    body = invoice(side, amount="0.1234567891", billnum=num)
    first, second = race(lambda: client.post(PATH, headers=web, json=body),
                         lambda: client.post(PATH, headers=phone, json=body))
    assert first.json()["num"] == second.json()["num"]
    assert sum(bool(r.json().get("replayed")) for r in (first, second)) == 1
    saved = first.json()["num"]
    assert lookup(client, body).status_code == 404
    for headers in (web, phone):
        assert lookup(client, body, headers).json() == dict(request_id="one", num=saved, itype=body["itype"],
                                                           partner=body["partner"], invoicenum="FP-01", billnum=num,
                                                           amount=0.1234567891, mdate=DAY, replayed=True)
        for change in (dict(amount=1), dict(invoicenum="02"), dict(billnum=""), dict(memo="备注"),
                       dict(mdate="2020-01-01"), dict(partner="D")):
            assert client.post(PATH, headers=headers, json=body | change).status_code == 409
    assert lookup(client, invoice("purchase" if side == "sale" else "sale"), web).status_code == 409
    assert scalar(server, "SELECT count(*) FROM invoices") == 1
    client.delete(PATH + "/" + saved, headers=web).raise_for_status()
    assert lookup(client, body, phone).status_code == 409
    assert client.post(PATH, headers=web, json=body).status_code == 409
    assert not scalar(server, "SELECT count(*) FROM invoices")
    assert post(client, "invoices", **(body | dict(request_id="corrected")))["num"] != saved
    assert balances(server) == before


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_invoice_number_is_unique_per_partner_and_side_not_per_operator(trade, side):
    client, server = trade
    _, _, phone = account(client, server, "other")
    responses = race(lambda: client.post(PATH, json=invoice(side)),
                     lambda: client.post(PATH, headers=phone, json=invoice(side, invoicenum=" fp-01 ")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert scalar(server, "SELECT count(*) FROM trade_requests WHERE kind='invoice'") == 1
    post(client, "customers" if side == "sale" else "suppliers", name="D")
    post(client, "invoices", **invoice(side, partner="D", request_id="two"))
    post(client, "invoices", **invoice("purchase" if side == "sale" else "sale", request_id="three"))
    legacy = invoice(side, invoicenum="")
    del legacy["request_id"]
    for _ in range(2):
        post(client, "invoices", **legacy)
    assert client.post(PATH, json=legacy | dict(invoicenum="FP-01")).status_code == 409
    assert scalar(server, "SELECT count(*) FROM invoices") == 5


@pytest.mark.parametrize("side", ["sale", "purchase"])
@pytest.mark.parametrize("action", ["post", "delete"])
def test_closed_invoice_month_is_immutable_but_receipts_are_readable(trade, side, action):
    client, server = trade
    body = invoice(side)
    num = post(client, "invoices", **body)["num"]
    post(client, "month_close/" + MONTH)
    if action == "post":
        assert client.post(PATH, json=invoice(side, request_id="two", invoicenum="02")).status_code == 409
    else:
        assert client.delete(PATH + "/" + num).status_code == 409
    assert lookup(client, body).json()["num"] == num
    assert post(client, "invoices", **body)["replayed"]
    assert scalar(server, "SELECT count(*) FROM invoices") == 1
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1
    post(client, "period_reopen/" + MONTH)
    client.delete(PATH + "/" + num).raise_for_status()


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_wrong_origin_or_party_does_not_block_corrected_request(trade, side):
    client, server = trade
    other = "purchase" if side == "sale" else "sale"
    post(client, "customers" if side == "sale" else "suppliers", name="D")
    num = post(client, side, **order(side))["num"]
    wrong = post(client, other, **order(other))["num"]
    returned = post(client, other + "_return", partner=invoice(other)["partner"], mdate=DAY, wid=1, items=[line(1)])["num"]
    for change in (dict(billnum=wrong), dict(billnum=returned), dict(billnum="missing"),
                   dict(billnum=num, partner="D")):
        assert client.post(PATH, json=invoice(side, **change)).status_code in (400, 404, 409)
    assert not scalar(server, "SELECT count(*) FROM invoices")
    post(client, "invoices", **invoice(side, billnum=num))


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_partial_invoicing_uses_net_not_unpaid_and_cannot_exceed_it(trade, side):
    client, server = trade
    data = order(side, freight=1, misc_fee=2, discount=3.7, paid=9.3)
    num = post(client, side, **data)["num"]
    before = balances(server)
    post(client, "invoices", **invoice(side, billnum=num, amount=9.1))
    last = invoice(side, billnum=num, amount=0.2, request_id="two", invoicenum="FP-02")
    assert client.post(PATH, json=last | dict(amount="0.2000000001")).status_code == 409
    post(client, "invoices", **last)
    assert scalar(server, "SELECT jxc_sum(amount) FROM invoices") == 9.3
    assert balances(server) == before


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_two_operators_cannot_both_consume_remaining_amount(trade, side):
    client, server = trade
    _, _, phone = account(client, server, "other")
    num = post(client, side, **order(side))["num"]
    body = invoice(side, billnum=num, amount=6)
    results = race(lambda: client.post(PATH, json=body),
                   lambda: client.post(PATH, headers=phone, json=body | dict(invoicenum="02")))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert scalar(server, "SELECT jxc_sum(amount) FROM invoices") == 6


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_invoiced_trade_edit_and_delete_guard_for_both_clients(trade, side):
    client, server = trade
    sale = side == "sale"
    post(client, "customers" if sale else "suppliers", name="D")
    _, _, phone = account(client, server, "other")
    num = post(client, side, **order(side, request_id="source"))["num"]
    url = f"/api/{side}/{num}"
    saved = post(client, "invoices", **invoice(side, billnum=num))["num"]
    before = balances(server)
    assert delete_bill(client, url).status_code == 409
    assert delete_bill(client, f"/api/mobile/document/{side}/{num}", headers=phone).status_code == 409
    assert edit_bill(client, url, json=order(side, line(1, 4))).status_code == 409
    assert edit_bill(client, url, json=order(side) | {"customer" if sale else "supplier": "D"}).status_code == 409
    assert client.get("/api/trade-receipt/" + side + "?request_id=source").json()["num"] == num
    assert balances(server) == before
    edit_bill(client, url, json=order(side, line(1, 6), memo="更正")).raise_for_status()
    assert lookup(client, invoice(side)).json()["num"] == saved
    client.delete(PATH + "/" + saved).raise_for_status()
    delete_bill(client, url).raise_for_status()
    assert scalar(server, "SELECT qty FROM stock") == 10


def test_customer_access_applies_to_list_receipt_and_replay(trade):
    client, server = trade
    uid, web, phone = account(client, server, "clerk")
    body = invoice()
    saved = client.post(PATH, headers=phone, json=body).json()["num"]
    post(client, "customers", name="D")
    post(client, "custauth", username="clerk", customers=["D"])
    supplier = post(client, "invoices", **invoice("purchase"))["num"]
    assert [r["num"] for r in client.get(PATH, headers=web).json()] == [supplier]
    for headers in (web, phone):
        assert client.get(PATH, headers=headers, params=dict(itype=CUSTOMER, partner="C")).json() == []
        for r in (lookup(client, body, headers), client.post(PATH, headers=headers, json=body)):
            assert r.status_code == 403 and saved not in r.text
    assert client.delete(PATH + "/" + saved, headers=web).status_code == 403
    post(client, "custauth", username="clerk", customers=["C"])
    for menu in ("menu:c_inv", "menu:q_c_inv", "bank"):
        client.put(f"/api/users/{uid}/perms", json=dict(perms={menu: False})).raise_for_status()
        for headers in (web, phone):
            assert lookup(client, body, headers).status_code == 403
            assert client.post(PATH, headers=headers, json=body).status_code == 403


@pytest.mark.parametrize("side,menu", [("sale", "q_xs_out"), ("purchase", "q_cg_in")])
def test_link_needs_source_read_but_standalone_does_not(trade, side, menu):
    client, server = trade
    _, web, phone = account(client, server, "clerk", {"menu:" + menu: False})
    num = post(client, side, **order(side))["num"]
    for headers in (web, phone):
        assert client.post(PATH, headers=headers, json=invoice(side, billnum=num)).status_code == 403
    body = invoice(side)
    saved = client.post(PATH, headers=phone, json=body).json()["num"]
    assert lookup(client, body, web).json()["num"] == saved


def test_inconsistent_saved_invoice_cannot_be_confirmed_or_silently_deleted(trade):
    client, server = trade
    body = invoice()
    num = post(client, "invoices", **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE invoices SET amount=6 WHERE num=?", (num,))
        c.commit()
    assert lookup(client, body).status_code == 409
    assert client.post(PATH, json=body).status_code == 409
    assert client.delete(PATH + "/" + num).status_code == 409
    assert scalar(server, "SELECT count(*) FROM invoices") == 1


@pytest.mark.parametrize("side", ["sale", "purchase"])
def test_delete_and_invoice_concurrently_never_leave_a_dangling_link(trade, side):
    client, server = trade
    num = post(client, side, **order(side))["num"]
    headers = change_headers(client, f"/api/{side}/{num}", "delete")
    save, delete = race(lambda: client.post(PATH, json=invoice(side, billnum=num)),
                        lambda: client.delete(f"/api/{side}/{num}", headers=headers))
    assert (save.status_code, delete.status_code) in ((200, 409), (404, 200))
    count = scalar(server, "SELECT count(*) FROM invoices")
    assert count == scalar(server, f"SELECT count(*) FROM {side}_orders WHERE num=?", num)
    assert count == scalar(server, "SELECT count(*) FROM trade_requests WHERE kind='invoice'")


def test_cached_operator_cannot_keep_writing_after_revocation(trade, monkeypatch):
    client, server = trade
    uid, web, _ = account(client, server, "clerk")
    body = invoice()
    saved = client.post(PATH, headers=web, json=body).json()["num"]
    stale = server._web_account("clerk")
    client.put(f"/api/users/{uid}/perms", json=dict(perms={"bank": False})).raise_for_status()
    monkeypatch.setattr(server, "auth", lambda token: stale)
    for operation in (lambda: server.invoice_add(server.InvoiceReq(**invoice(request_id="two", invoicenum="two"))),
                      lambda: server.invoice_receipt(CUSTOMER, "one"), lambda: server.invoice_del(saved)):
        with pytest.raises(HTTPException) as err:
            operation()
        assert err.value.status_code == 403
    assert scalar(server, "SELECT count(*) FROM invoices") == 1


@pytest.mark.parametrize("committed", [False, True])
def test_interrupted_registration_never_splits_invoice_and_request(trade, tmp_path, committed):
    client, server = trade
    num = post(client, "sale", **order("sale"))["num"]
    body = invoice(billnum=num)
    before = balances(server)
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(tmp_path / "exports"), REDIS_URL="", JXC_SQLITE_REUSE="0",
               JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")
    code = """
import json, os, sys, dbcompat
dbcompat.SQLITE_PATH = os.environ["SQL_PATH"]
import server
commit = dbcompat.Conn.commit
def interrupt(c):
    row = c.execute("SELECT billnum FROM trade_requests WHERE kind='invoice' AND request_id='one'").fetchone()
    if not row:
        return commit(c)
    assert c.execute("SELECT amount FROM invoices WHERE num=?", (row[0],)).fetchone()[0] == 5
    if sys.argv[2] == 'after':
        commit(c)
    os._exit(88)
dbcompat.Conn.commit = interrupt
server.auth = lambda token: server._web_account("admin")
server.invoice_add(server.InvoiceReq(**json.loads(sys.argv[1])))
"""
    proc = subprocess.run([sys.executable, "-B", "-c", code, json.dumps(body), "after" if committed else "before"],
                          cwd=Path(server.__file__).parent, env=env, timeout=60)
    assert proc.returncode == 88
    assert lookup(client, body).status_code == (200 if committed else 404)
    assert scalar(server, "SELECT count(*) FROM invoices") == int(committed)
    assert scalar(server, "SELECT count(*) FROM trade_requests") == int(committed)
    assert post(client, "invoices", **body).get("replayed", False) is committed
    assert scalar(server, "SELECT count(*) FROM invoices") == 1
    assert balances(server) == before
