"""资金、往来与总账必须能按本期发生额核对。"""
import json
import sys
from contextlib import closing
from io import BytesIO
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi import HTTPException

from amounts import money_sum
from test_mobile_web import mobile
from test_workflows import DAY, MONTH, delete_bill, edit_bill, identity, line, order, parallel, post, scalar, trade


def opening(server, cash=100, bank=0):
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=CASE WHEN name='现金账户' THEN ? ELSE ? END", (cash, bank))
        c.commit()


def balance(server, account="现金账户"):
    return scalar(server, "SELECT balance FROM bank_accounts WHERE name=?", account)


def net_debit(client, account):
    ledger = client.get("/api/ledger/" + MONTH).json()
    assert ledger["balanced"]
    row, = [r for r in ledger["rows"] if r["acct"] == account]
    return money_sum(row["debit"], -row["credit"])


@pytest.mark.parametrize("kind,party,name,payment,account,sign", [
    ("sale", "customer", "C", "收款单", "应收账款", 1),
    ("purchase", "supplier", "S", "付款单", "应付账款", -1),
])
def test_close_reconciles_adjustments_partial_payment_and_returns(trade, kind, party, name, payment, account, sign):
    client, server = trade
    opening(server)
    post(client, kind, **order(kind, line(1, 4), mdate="2020-01-01"))
    num = post(client, kind, **order(kind, line(1, 100), freight=10, misc_fee=2, discount=5, paid=20))["num"]
    post(client, "bank/bill", btype=payment, partner=name, mdate=DAY, account="现金账户", amount=40)
    post(client, kind + "_return", partner=name, mdate=DAY, wid=1, items=[line(1)])
    post(client, "fundbill", btype="预收款" if sign > 0 else "预付款", partner=name,
         mdate=DAY, account="现金账户", amount=5)
    summary = client.get(f"/api/finance/statement?kind={party}&partner={name}&d1={DAY}&d2={DAY}").json()["summary"]
    assert (summary["prev_owed"], summary["cur_owed"], summary["total_owed"]) == (4, 37, 41)
    assert scalar(server, f"SELECT money FROM {party}s") == 41
    first = post(client, "month_close/" + MONTH)
    assert sign * net_debit(client, account) == summary["cur_owed"]
    assert sign * net_debit(client, "银行存款") == 45
    assert scalar(server, "SELECT amount FROM vouchers WHERE srcnum=? AND source=?",
                  num, "销售" if sign > 0 else "采购") == 100
    assert client.post("/api/month_close/" + MONTH).status_code == 400
    post(client, "period_reopen/" + MONTH)
    assert post(client, "month_close/" + MONTH) == first
    assert sign * net_debit(client, account) == 37
    assert balance(server) == 100 + sign * 45


def test_close_keeps_ten_digits_and_skips_zero(trade):
    client, server = trade
    post(client, "sale", **order("sale", line(1, "2.6750000009"), freight="0.2", discount="0.1", paid="0.0000000001"))
    post(client, "month_close/" + MONTH)
    assert net_debit(client, "应收账款") == 2.7750000008
    assert scalar(server, "SELECT COUNT(*) FROM vouchers WHERE amount<=0") == 0
    assert scalar(server, "SELECT COUNT(*) FROM vouchers WHERE '银行存款' IN (debit_acct,credit_acct)") == 0


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_bad_adjustments_rejected_without_reposting(trade, kind):
    client, server = trade
    num = post(client, kind, **order(kind))["num"]
    for bad in [dict(freight=-1), dict(misc_fee=-1), dict(discount=-1), dict(paid=-1),
                dict(discount="12.0000000001", freight=2)]:
        body = order(kind, **bad)
        assert client.post("/api/" + kind, json=body).status_code == 400
        assert edit_bill(client, f"/api/{kind}/{num}", json=body).status_code == 400
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT qty FROM stock") == (9 if kind == "sale" else 11)
    assert scalar(server, "SELECT money FROM " + ("customers" if kind == "sale" else "suppliers")) == 10


def test_bank_flow_counts_actual_movements_once_and_carries_opening(trade):
    client, server = trade
    opening(server, 100, 20)
    cash = dict(account="现金账户", mdate=DAY)
    post(client, "bank/bill", **(cash | dict(mdate="2020-01-01")), btype="银行存款", amount=7)
    income = post(client, "income_expense", **cash, ietype="收入", amount="0.1234567891", category="利息")["num"]
    expense = post(client, "income_expense", **cash, ietype="支出", amount=1)["num"]
    transfer = post(client, "bank/bill", **cash, btype="银行转账", account_to="银行账户", amount=10)["num"]
    post(client, "bank/bill", **(cash | dict(mdate="2099-01-01")), btype="银行取款", amount=5)
    post(client, "payment", partner="C", mdate=DAY, amount=6)
    url = "/api/bankflow"
    window = {"d1": DAY, "d2": DAY}
    rows = client.get(url, params=window | {"account": "现金账户"}).json()
    assert {r["num"]: (r["inflow"], r["outflow"]) for r in rows} == {
        income: (0.1234567891, 0), expense: (0, 1), transfer: (0, 10)}
    assert len(rows) == 3 and rows[-1]["balance"] == 96.1234567891
    target, = client.get(url, params=window | {"account": "银行账户"}).json()
    assert (target["num"], target["inflow"], target["balance"]) == (transfer, 10, 30)
    all_rows = client.get(url).json()
    assert len(all_rows) == 6
    assert (all_rows[0]["inflow"], all_rows[0]["balance"]) == (7, 127)
    assert all_rows[-1]["balance"] == money_sum(balance(server), balance(server, "银行账户")) == 121.1234567891
    assert client.get(url, params=window).json()[-1]["balance"] == 126.1234567891
    post(client, "month_close/" + MONTH)
    assert net_debit(client, "银行存款") == -0.8765432109


@pytest.mark.parametrize("path,fields", [
    ("bank/bill", dict(btype="银行取款")), ("income_expense", dict(ietype="支出")),
    ("fundbill", dict(btype="预付款", partner="S")),
])
def test_postings_validate_accounts_amounts_and_concurrent_debits(trade, path, fields):
    client, server = trade
    opening(server, 10)
    post(client, "bank/accounts", name="停用账户", balance=10, stop=1)
    body = dict(mdate=DAY, account="现金账户", amount=6, **fields)
    url = "/api/" + path
    for change in [dict(amount=0), dict(amount=-1), dict(account=""), dict(account="未建档"),
                   dict(account="停用账户"), dict(amount=11)]:
        assert client.post(url, json=body | change).status_code == 400, change
    assert parallel(lambda: client.post(url, json=body)) == [200, 400]
    assert balance(server) == 4
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 1


def test_transfer_and_reversal_are_atomic(trade):
    client, server = trade
    cash = dict(mdate=DAY, account="现金账户", amount=10)
    num = post(client, "bank/bill", **cash, btype="收款单", partner="C")["num"]
    for target in ("现金账户", "未知", ""):
        assert client.post("/api/bank/bill", json=cash | dict(btype="银行转账", account_to=target)).status_code == 400
    tr = post(client, "bank/bill", **cash, btype="银行转账", account_to="银行账户")["num"]
    sp = post(client, "income_expense", **(cash | dict(account="银行账户")), ietype="支出")["num"]
    for ref in (num, tr):
        assert client.delete("/api/bank/bill/" + ref).status_code == 400
    assert balance(server) == balance(server, "银行账户") == 0
    assert scalar(server, "SELECT money FROM customers") == -10
    assert client.delete("/api/income_expense/" + sp).is_success
    for ref in (tr, num):
        assert client.delete("/api/bank/bill/" + ref).is_success
    assert scalar(server, "SELECT money FROM customers") == 0
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 0


@pytest.mark.parametrize("path,key,fields,table", [
    ("income_expense", "income", dict(ietype="收入"), "income_expense"),
    ("fundbill", "c_prepaid", dict(btype="预收款", partner="C"), "bank_bills"),
])
def test_audit_locked_to_real_user_period_type_and_pending_delete(trade, path, key, fields, table):
    client, server = trade
    phone = mobile(client)
    num = post(client, path, mdate=DAY, account="现金账户", amount=8, keyman="张三", **fields)["num"]
    url = f"/api/{path}/{num}"
    audit = url + "/audit"
    action = dict(status="已审核", auditor="假名")
    assert client.post(audit, json=dict(status="已作废")).status_code == 400
    assert client.post(url + "9/audit", json=action).status_code == 404
    assert client.post(audit, headers=identity(client, "A"), json=action).is_success
    mobile_url = f"/api/mobile/document/{key}/{num}"
    assert client.post(mobile_url + "/audit", headers=phone, json=action).is_success
    assert scalar(server, f"SELECT auditor FROM {table} WHERE num=?", num) == "Alice"
    assert scalar(server, f"SELECT keyman FROM {table} WHERE num=?", num) == "张三"
    assert client.delete(url).status_code == 409
    assert client.delete(mobile_url, headers=phone).status_code == 409
    post(client, "month_close/" + MONTH)
    assert client.post(audit, json=dict(status="待审核")).status_code == 409
    post(client, "period_reopen/" + MONTH)
    assert client.post(audit, json=dict(status="待审核")).is_success
    assert scalar(server, f"SELECT auditor FROM {table} WHERE num=?", num) == ""
    assert client.delete(mobile_url, headers=phone).is_success
    assert balance(server) == 0


def test_finance_scope_does_not_allow_other_document_types(trade):
    client, server = trade
    cash = dict(mdate=DAY, account="现金账户", amount=10)
    num = post(client, "bank/bill", **cash, btype="银行存款")["num"]
    assert client.post(f"/api/fundbill/{num}/audit", json=dict(status="已审核")).status_code == 404
    assert client.get("/api/fundbill?btype=银行存款").status_code == 400
    income = post(client, "income_expense", **cash, ietype="收入")["num"]
    pre = post(client, "fundbill", **cash, btype="预收款", partner="C")["num"]
    a = identity(client, "A")
    for perms in ({"bank": False}, {"menu:income": False, "menu:c_prepaid": False, "menu:bank_flow": False}):
        with closing(server.db()) as c:
            c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps(perms),))
            c.commit()
        for path in ("income_expense", "income_expense_q?ietype=收入", "fundbill?btype=预收款",
                     "bankflow", "export/bank_bills", "export/bankflow"):
            assert client.get("/api/" + path, headers=a).status_code == 403, path
        for path, ref, fields in [("income_expense", income, dict(ietype="收入")),
                                  ("fundbill", pre, dict(btype="预收款", partner="C"))]:
            url = "/api/" + path
            assert client.post(url, headers=a, json=cash | fields).status_code == 403
            assert client.post(url + "/" + ref + "/audit", headers=a, json=dict(status="已审核")).status_code == 403
            assert client.delete(url + "/" + ref, headers=a).status_code == 403
    assert balance(server) == 30


def exported(client, table, **params):
    response = client.get("/api/export/" + table, params=params)
    assert response.is_success, response.text
    book = openpyxl.load_workbook(BytesIO(response.content))
    header, *rows = book.active.values
    book.close()
    return [dict(zip(header, row)) for row in rows]


def test_filtered_exports_match_finance_pages(trade):
    client, server = trade
    opening(server, 100, 20)
    cash = dict(mdate=DAY, account="现金账户", amount=8)
    for kind, name in [("收入", "income"), ("支出", "expense")]:
        post(client, "income_expense", **cash, ietype=kind, category="其他")
        num = post(client, "income_expense", **cash, ietype=kind, category="运费")["num"]
        post(client, "income_expense/" + num + "/audit", status="已审核")
        post(client, "income_expense", **cash, ietype=kind, category="运费")
        row, = exported(client, name, category="运费", audit="已审核")
        assert (row["单据编号"], row["金额"]) == (num, 8)
    for kind, partner in [("预收款", "C"), ("预付款", "S")]:
        post(client, "fundbill", **cash, btype=kind, partner="其他")
        post(client, "fundbill", **(cash | dict(mdate="2020-01-01")), btype=kind, partner=partner)
        num = post(client, "fundbill", **cash, btype=kind, partner=partner)["num"]
        row, = exported(client, "fundbill", btype=kind, partner=partner, audit="待审核", d1=DAY, d2=DAY)
        assert (row["单据编号"], row["金额"]) == (num, 8)
    tr = post(client, "bank/bill", **cash, btype="银行转账", account_to="银行账户")["num"]
    row, = exported(client, "bankflow", account="银行账户", d1=DAY, d2=DAY)
    assert (row["单号"], row["收入(借方)"], row["余额"]) == (tr, 8, 28)


def test_account_edit_preserves_balance_and_linked_names(trade):
    client, server = trade
    opening(server)
    post(client, "bank/bill", mdate=DAY, account="现金账户", btype="银行转账", account_to="银行账户", amount=50)
    for account in client.get("/api/bank/accounts").json():
        url = "/api/bank/accounts/" + str(account["id"])
        name = account["name"]
        assert client.put(url, json=dict(name=name, person="张三")).is_success
        assert balance(server, name) == 50
        assert client.put(url, json=dict(name=name, balance=0)).status_code == 409
        assert client.put(url, json=dict(name="重命名")).status_code == 409
        assert balance(server, name) == 50


def test_mismatched_income_and_mirror_cannot_change_balance(trade):
    client, server = trade
    num = post(client, "income_expense", mdate=DAY, ietype="收入", amount=20, account="现金账户")["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET amount=10 WHERE num=?", (num,))
        c.commit()
    path = "/api/income_expense/" + num
    assert client.post(path + "/audit", json=dict(status="已审核")).status_code == 409
    assert client.delete(path).status_code == 409
    assert scalar(server, "SELECT audit FROM income_expense") == "待审核"
    assert balance(server) == 20
    result = client.post("/api/month_close/" + MONTH)
    assert result.status_code == 409 and num in result.text
    assert scalar(server, "SELECT COUNT(*) FROM vouchers") == 0
    assert scalar(server, "SELECT COUNT(*) FROM periods") == 0


def test_month_close_checks_each_bank_entry_not_just_net(trade):
    client, server = trade
    opening(server)
    post(client, "bank/bill", btype="银行存款", mdate=DAY, account="现金账户", amount=10)
    post(client, "bank/bill", btype="银行取款", mdate=DAY, account="现金账户", amount=3)
    terms = dict(paid=5, pay_account="现金账户")
    sale = post(client, "sale", **order("sale", **terms))["num"]
    purchase = post(client, "purchase", **order("purchase", **terms))["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET amount=4 WHERE num IN (?,?)", (sale, purchase))
        c.commit()
    result = client.post("/api/month_close/" + MONTH)
    assert result.status_code == 409 and (sale in result.text or purchase in result.text)
    assert scalar(server, "SELECT COUNT(*) FROM vouchers") == 0
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET amount=5 WHERE num IN (?,?)", (sale, purchase))
        c.commit()
    post(client, "month_close/" + MONTH)
    assert net_debit(client, "银行存款") == 7
    assert balance(server) == 107


def test_finance_permissions_cover_read_write_and_exports(trade):
    client, server = trade
    sale = post(client, "sale", **order("sale"))["num"]
    cash = dict(account="现金账户", mdate=DAY, partner="C", amount=5)
    num = post(client, "bank/bill", btype="收款单", **cash)["num"]
    a = identity(client, "A")
    for perms in [{"bank": False}, {f"menu:{k}": False for k in (
            "c_flow", "c_sum", "shoukuan", "q_c_rec", "bank_accounts", "income", "s_prepaid")}]:
        with closing(server.db()) as c:
            c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps(perms),))
            c.commit()
        for url in ("finance/bills?kind=customer", "finance/flow?kind=customer", "finance/bill/" + sale,
                    "finance/summary2?kind=customer", "finance/statement?kind=customer&partner=C",
                    "export/customer_summary", "export/customer_flow", "export/bank_accounts", "export/income",
                    "export/fundbill?btype=预付款", "bank/bills?btype=收款单"):
            assert client.get("/api/" + url, headers=a).status_code == 403, url
        assert client.post("/api/payment", headers=a, json=cash).status_code == 403
        assert client.post("/api/bank/bill", headers=a, json=cash | dict(btype="收款单")).status_code == 403
        assert client.delete("/api/bank/bill/" + num, headers=a).status_code == 403
    assert balance(server) == 5


def test_finance_export_rechecks_report_rights_and_kind(trade, monkeypatch, tmp_path):
    client, server = trade
    post(client, "sale", **order("sale"))
    a = identity(client, "A")
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    data = dict(kind="finance_summary", ftype="customer")
    url = "/api/jobs/export"
    result = client.post(url, headers=a, json=data).json()
    link = "/api/jobs/" + result["job_id"] + "/download"
    assert client.get(link, headers=a).is_success
    job = SimpleNamespace(id="test", get_status=lambda **kw: "queued")

    def enqueue(func, *args, **kw):
        job.args = args
        return job

    monkeypatch.setattr(server, "_rq_queue", lambda: SimpleNamespace(enqueue=enqueue))
    assert client.post(url, headers=a, json=data).is_success
    assert server._backup_tasks._collect(*job.args)[2][0]["owed"] == 10
    with pytest.raises(ValueError):
        server._backup_tasks._collect(job.args[0], job.args[1] | dict(ftype="supplier"))
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps({"menu:c_sum": False}),))
        c.commit()
    assert client.post(url, headers=a, json=data).status_code == 403
    with pytest.raises(HTTPException):
        server._backup_tasks._collect(*job.args)
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account("A"), job)
    assert client.get(link, headers=a).status_code == 404


@pytest.mark.parametrize("kind,sign,party,account", [
    ("sale", 1, "customers", "应收账款"), ("purchase", -1, "suppliers", "应付账款")])
def test_inline_paid_moves_bank_once_through_edit_reopen_and_delete(trade, kind, sign, party, account):
    client, server = trade
    opening(server, 100, 30)
    body = order(kind, line(1, 50), paid=10, pay_account="现金账户")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    assert balance(server) == 100 + sign * 10
    assert client.delete("/api/bank/bill/" + num).status_code == 409
    assert edit_bill(client, url, json=body | dict(paid=20)).is_success
    assert balance(server) == 100 + sign * 20
    assert edit_bill(client, url, json=body | dict(pay_account="未建档")).status_code == 400
    assert balance(server) == 100 + sign * 20
    assert scalar(server, "SELECT money FROM " + party) == 30
    assert edit_bill(client, url, json=body | dict(paid=15, pay_account="银行账户")).is_success
    assert balance(server) == 100
    assert balance(server, "银行账户") == 30 + sign * 15
    row, = client.get("/api/bankflow").json()
    assert row["num"] == num and row["balance"] == 130 + sign * 15
    assert scalar(server, "SELECT money FROM " + party) == 35
    post(client, "month_close/" + MONTH)
    assert sign * net_debit(client, "银行存款") == 15
    assert sign * net_debit(client, account) == 35
    assert client.delete(url).status_code == 409
    post(client, "period_reopen/" + MONTH)
    assert delete_bill(client, "/api/mobile/document/" + kind + "/" + num, headers=mobile(client)).is_success
    assert balance(server, "银行账户") == 30
    assert scalar(server, "SELECT COUNT(*) FROM bank_bills") == 0
    assert scalar(server, "SELECT money FROM " + party) == 0
    assert scalar(server, "SELECT qty FROM stock") == 10


def test_inline_insufficient_funds_and_failed_reversal_restore_all(trade):
    client, server = trade
    terms = dict(paid=10, pay_account="现金账户")
    assert client.post("/api/purchase", json=order("purchase", **terms)).status_code == 400
    num = post(client, "sale", **order("sale", **terms))["num"]
    post(client, "income_expense", ietype="支出", account="现金账户", amount=10, mdate=DAY)
    url = f"/api/sale/{num}"
    assert edit_bill(client, url, json=order("sale", memo="备注", **terms)).is_success
    assert edit_bill(client, url, json=order("sale", paid=9, pay_account="现金账户")).status_code == 400
    assert delete_bill(client, url).status_code == 400
    assert balance(server) == 0
    assert scalar(server, "SELECT qty FROM stock") == 9
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT COUNT(*) FROM purchase_orders") == 0
    assert scalar(server, "SELECT money FROM customers") == 0
    assert scalar(server, "SELECT amount FROM bank_bills WHERE num=?", num) == 10


def test_unposted_legacy_inline_amount_is_not_moved_on_edit_or_delete(trade):
    client, server = trade
    opening(server)
    body = order("sale", paid=4)
    num = post(client, "sale", **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE sale_orders SET pay_account='现金账户' WHERE num=?", (num,))
        c.commit()
    url = "/api/sale/" + num
    assert edit_bill(client, url, json=body | dict(pay_account="现金账户", memo="旧单")).is_success
    post(client, "month_close/" + MONTH)
    assert net_debit(client, "应收账款") == 6
    assert net_debit(client, "随单收付待核") == 4
    post(client, "period_reopen/" + MONTH)
    assert balance(server) == 100
    assert client.get("/api/bankflow").json() == []
    assert delete_bill(client, url).is_success
    assert balance(server) == 100


def test_inline_payment_requires_funds_access(trade):
    client, server = trade
    body = order("sale", paid=10, pay_account="现金账户")
    num = post(client, "sale", **body)["num"]
    a = identity(client, "A")
    with closing(server.db()) as c:
        c.execute("UPDATE users SET perms=? WHERE username='A'", (json.dumps({"menu:shoukuan": False}),))
        c.commit()
    assert client.post("/api/sale", headers=a, json=body).status_code == 403
    assert client.post("/api/sale", headers=a, json=body | {"pay_account": ""}).status_code == 403
    assert edit_bill(client, "/api/sale/" + num, headers=a, json=order("sale")).status_code == 403
    assert delete_bill(client, "/api/sale/" + num, headers=a).status_code == 403
    assert client.post("/api/sale", headers=a, json=order("sale")).is_success
    assert balance(server) == 10


def test_statement_batches_details_and_skips_payment_lookups(trade):
    _, server = trade
    with closing(server.db()) as c:
        numbers = [(f"XS{i:04d}",) for i in range(401)]
        c.executemany("INSERT INTO sale_orders(num,customer,mdate,total) VALUES (?,'C','2026-01-01',1)", numbers)
        c.executemany("INSERT INTO sale_items(num,pid,pname,qty,price,total) VALUES (?,1,'A',1,1,1)", numbers)
        c.execute("INSERT INTO bank_bills(num,btype,partner,mdate,amount) VALUES ('SK1','收款单','C','2026-01-02',50)")
        c.execute("UPDATE customers SET money=351 WHERE name='C'")
        statements = []

        class Count:
            def execute(self, sql, args=()):
                statements.append(sql)
                return c.execute(sql, args)

        result = server.trade_ledger.statement(Count(), "customer", "C", "", "")
        assert [r["num"] for r in result["rows"]] == [n[0] for n in numbers] + ["SK1"]
        assert result["rows"][-1]["total"] == -50
        assert result["summary"]["total_owed"] == sum(r["total"] for r in result["rows"]) == 351
        assert len(statements) == 4
