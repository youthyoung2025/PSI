"""Financial documents and reports must use the permissions in their own read snapshot."""
from contextlib import closing
from io import BytesIO
import sys

import openpyxl
import pytest
from fastapi import HTTPException

from test_bank_retry import CASH
from test_finance_integrity import opening
from test_invoice_integrity import invoice
from test_production_permissions import account
from test_stock_access import IDENTITY_CHANGES, _before_write, _interrupt_clerk, _revoke
from test_trade_session import books
from test_workflows import DAY, order, post, trade


@pytest.fixture
def cashier(trade):
    client, server = trade
    _, web, phone = account(client, server, "stock-clerk")
    opening(server, 100)
    sale = post(client, "sale", **order("sale", paid=2, pay_account=CASH))["num"]
    purchase = post(client, "purchase", **order("purchase"))["num"]
    post(client, "invoices", **invoice(billnum=sale))
    post(client, "invoices", **invoice("purchase", request_id="two", billnum=purchase))
    cash = dict(mdate=DAY, account=CASH, amount=3)
    for kind, partner in (("收款单", "C"), ("付款单", "S"), ("预收款", "C"), ("预付款", "S")):
        post(client, "fundbill" if kind.startswith("预") else "bank/bill", **cash, partner=partner, btype=kind)
    for kind in ("收入", "支出"):
        post(client, "income_expense", **cash, ietype=kind, category="C")
    return client, server, web, phone, sale, purchase


def read(client, url, headers):
    result = client.get(url, headers=headers)
    result.raise_for_status()
    if url.startswith("/api/export/"):
        with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as wb:
            header, *rows = wb.active.values
            assert header and rows
            return [dict(zip(header, row, strict=True)) for row in rows]
    data = result.json()
    assert data.get("rows", data.get("items")) if isinstance(data, dict) else data
    return data


@pytest.mark.parametrize("path,mobile", [
    ("bank/bills?btype=收款单", True), ("invoices?itype=客户发票", True), ("income_expense_q?ietype=支出", False),
    ("export/fundbill?btype=预收款", False), ("finance/summary2?kind=supplier", True), ("bankflow", False),
])
@pytest.mark.parametrize("case,code", IDENTITY_CHANGES)
def test_finance_login(cashier, monkeypatch, path, mobile, case, code):
    client, server, web, phone, *_ = cashier
    headers = phone if mobile else web
    url = "/api/" + path
    original = read(client, url, headers)
    before = books(server)
    _interrupt_clerk(server, monkeypatch, headers, case)
    result = client.get(url, headers=headers)
    assert books(server) == before
    assert result.status_code == code, result.status_code
    assert set(result.json()) == {"detail"}
    if case in ("expired", "logout"):
        other = web if mobile else phone
        if mobile:
            assert read(client, url, other) == original
        else:
            read(client, "/api/bank/bills?btype=收款单", other)


@pytest.mark.parametrize("path,permission,mobile", [
    ("bank/accounts", "bank", False),
    ("bank/bills?btype=收款单", "menu:q_c_rec", True),
    ("bank/bills?btype=付款单", "menu:q_s_pay", False),
    ("bank/bills?btype=预收款", "menu:c_prepaid", False),
    ("bank/bills?btype=预付款", "menu:bank_flow", False),
    ("bank/bills?btype=随单收款", "menu:bank_flow", False),
    ("bank/bills", "menu:bank_flow", False),
    ("bankflow", "menu:bank_flow", False),
    ("fundbill?btype=预收款&pending=1", "menu:c_prepaid", True),
    ("fundbill?btype=预付款", "menu:s_prepaid", False),
    ("income_expense?ietype=收入&pending=1", "menu:income", True),
    ("income_expense?ietype=支出", "menu:expense", True),
    ("income_expense_q?ietype=支出", "menu:expense", False),
    ("income_expense_q", "menu:income", False),
    ("invoices?itype=客户发票", "menu:q_c_inv", True),
    ("invoices?itype=供应商发票", "menu:q_s_inv", True),
    ("invoices", "menu:q_s_inv", False),
    ("finance/bills?kind=customer", "menu:c_flow", False),
    ("finance/bill/{sale}", "menu:c_flow", False),
    ("finance/bill/{purchase}", "menu:s_flow", False),
    ("finance/flow?kind=supplier", "menu:s_flow", False),
    ("finance/summary?kind=customer", "menu:c_sum", False),
    ("finance/summary2?kind=customer", "menu:c_sum", True),
    ("finance/statement?kind=customer&partner=C", "menu:c_flow", False),
    ("finance/statement?kind=supplier&partner=S", "menu:s_doc", True),
    ("finance/statement?kind=customer&partner=C", "menu:c_sum", True),
    ("finance/statement?kind=supplier&partner=S", "menu:s_sum", True),
    ("export/bank_accounts", "menu:bank_accounts", False),
    ("export/bank_bills", "menu:bank_flow", False),
    ("export/bankflow", "bank", False),
    ("export/income", "menu:income", False),
    ("export/expense", "menu:expense", False),
    ("export/fundbill?btype=预付款", "menu:s_prepaid", False),
    ("export/customer_summary", "menu:c_sum", False),
    ("export/supplier_flow", "menu:s_flow", False),
])
def test_finance_menu(cashier, monkeypatch, path, permission, mobile):
    client, server, web, phone, sale, purchase = cashier
    headers = phone if mobile else web
    url = "/api/" + path.format(sale=sale, purchase=purchase)
    original = read(client, url, headers)
    before = books(server)
    _before_write(server, monkeypatch, _revoke(permission))
    result = client.get(url, headers=headers)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"}
    assert client.get(url, headers=headers).status_code == 403
    if path.startswith("finance/statement") and permission.endswith("_sum"):
        # Only the phone enters the statement through the summary page.
        assert read(client, url, web) == original
    assert books(server) == before


@pytest.mark.parametrize("table,source", [
    ("bank_accounts", "bank/accounts"), ("bank_bills", "bank/bills"), ("bankflow", "bankflow"),
    ("income", "income_expense_q?ietype=收入"), ("expense", "income_expense_q?ietype=支出"),
    ("fundbill?btype=预收款", "fundbill?btype=预收款"), ("customer_flow", "finance/bills?kind=customer"),
    ("supplier_flow", "finance/bills?kind=supplier"), ("customer_summary", "finance/summary2?kind=customer"),
    ("supplier_summary", "finance/summary2?kind=supplier"),
    ("", "bank/bills?btype=收款单"), ("", "invoices?itype=客户发票"), ("", "fundbill?btype=预收款"),
    ("", "income_expense?ietype=支出"), ("", "bank/accounts"), ("", "finance/summary2?kind=customer"),
])
def test_finance_export_only(cashier, monkeypatch, table, source):
    client, server, web, *_ = cashier
    path = "/api/" + source
    url = "/api/export/" + table if table else path + ("&" if "?" in source else "?") + "csv_export=1"
    original = read(client, path, web)
    read(client, url, web)
    before = books(server)
    _before_write(server, monkeypatch, _revoke("export" if table else "menu:export_all"))
    result = client.get(url, headers=web)
    assert result.status_code == 403, result.status_code
    assert set(result.json()) == {"detail"}
    assert read(client, path, web) == original
    assert books(server) == before


def test_account_menu_revocation_keeps_only_picker_fields(cashier, monkeypatch):
    client, server, web, *_ = cashier
    url = "/api/bank/accounts"
    original = read(client, url, web)
    assert all("accountno" in row and "balance" in row for row in original)
    before = books(server)
    _before_write(server, monkeypatch, _revoke("menu:bank_accounts"))
    rows = read(client, url, web)
    assert rows == [dict(name=r["name"], stop=r["stop"]) for r in original]
    assert rows == read(client, url, web)
    assert client.get("/api/export/bank_accounts", headers=web).status_code == 403
    assert client.get(url + "?csv_export=1", headers=web).status_code == 403
    assert books(server) == before


@pytest.mark.parametrize("path,mobile", [
    ("bank/bills?btype=收款单", True), ("bank/bills?btype=随单收款", False),
    ("bank/bills?btype=预收款", False), ("invoices?itype=客户发票", True),
    ("fundbill?btype=预收款&pending=1", True), ("fundbill?btype=预收款&csv_export=1", False),
    ("export/fundbill?btype=预收款", False), ("bank/bills", False), ("export/bank_bills", False),
])
def test_finance_customer_scope_after_demotion(cashier, monkeypatch, path, mobile):
    client, server, web, phone, *_ = cashier
    post(client, "customers", name="D")
    post(client, "suppliers", name="C")
    post(client, "fundbill", mdate=DAY, btype="预付款", partner="C", account=CASH, amount=2)
    post(client, "custauth", username="stock-clerk", customers=["D"])
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=1 WHERE username='stock-clerk'")
        c.commit()
    headers = phone if mobile else web
    url = "/api/" + path
    read(client, url, headers)
    before = books(server)
    _before_write(server, monkeypatch, lambda c: c.execute("UPDATE users SET is_admin=0 WHERE username='stock-clerk'"))
    result = client.get(url, headers=headers)
    if path in ("bank/bills", "export/bank_bills"):
        assert result.status_code == 403, result.status_code
    elif path.startswith("export/"):
        # An empty workbook is rejected by the existing Excel endpoint.
        assert result.status_code == 400, result.status_code
    else:
        assert result.status_code == 200 and result.json() == []
    assert client.get(url, headers=headers).json() == result.json()
    # A namesake supplier, expense category and the company-wide ledger are not customer documents.
    assert {r["partner"] for r in read(client, "/api/fundbill?btype=预付款", phone)} == {"C", "S"}
    assert read(client, "/api/income_expense?ietype=支出", phone)[0]["category"] == "C"
    assert read(client, "/api/bankflow", web)[-1]["balance"] == 100
    assert read(client, "/api/finance/summary2?kind=customer", phone)[0]["owed"] == 5
    assert books(server) == before


@pytest.mark.parametrize("permission", ["menu:c_sum", "export"])
def test_finance_job_rechecks_before_collecting_rows(cashier, monkeypatch, permission):
    client, server, web, *_ = cashier
    monkeypatch.setitem(sys.modules, "server", server)
    tasks = server._backup_tasks
    user = server._web_account("stock-clerk")
    kind = "finance_summary"
    params = dict(requested_by=user["username"], user_id=user["id"], epoch=user["job_epoch"],
                  ftype="customer", scope=server._export_scope(user, kind, "customer"))
    assert tasks._collect(kind, params)[2] == read(client, "/api/finance/summary2?kind=customer", web)
    before = books(server)
    original = tasks._export_account

    def after_check(*args):
        actor = original(*args)
        with closing(server.db()) as c:
            _revoke(permission)(c)
            c.commit()
        return actor

    monkeypatch.setattr(tasks, "_export_account", after_check)
    with pytest.raises(HTTPException) as error:
        tasks._collect(kind, params)
    assert error.value.status_code == 403
    assert books(server) == before
