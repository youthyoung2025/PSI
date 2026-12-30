"""An edit or deletion must apply to the exact trade the operator opened."""
from contextlib import closing

import pytest

from test_finance_integrity import balance, net_debit, opening
from test_invoice_integrity import invoice, race
from test_order_integrity import make
from test_production_permissions import account
from test_workflows import MONTH, delete_bill, edit_bill, identity, line, order, parallel, post, review, scalar, trade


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


def test_repeated_memo_edit_never_revives_confirmations_or_receipts(opened):
    client, server, kind, url, maker, phone, data = opened
    changed = order(kind, memo="note")
    first = confirm(maker, data["changes"]["edit"])
    assert parallel(lambda: client.put(url, json=changed, headers=first)) == [200, 409]
    assert edit_bill(client, url, headers=phone, json=order(kind)).status_code == 403
    edit_bill(client, url, headers=maker, json=order(kind)).raise_for_status()
    after = client.get(url, headers=maker).json()
    assert (after["items"], after["head"]) == (data["items"], data["head"])
    assert [(r["action"], r["username"]) for r in after["logs"]] == [("修改单据", "owner")] * 2
    assert client.post(url + "/audit", json=data["review"], headers=maker).status_code == 409
    rejected(client.put(url, json=changed, headers=first))
    rejected(client.delete(url, headers=confirm(maker, data["changes"]["delete"])))
    assert client.post("/api/" + kind, headers=maker, json=order(kind, request_id="original")).status_code == 409
    review(client, url[5:], headers=phone)
    check_ledger(server, kind, 1)


@pytest.mark.parametrize("kind,menu", [("sale", "shoukuan"), ("purchase", "fukuan")])
def test_paid_memo_edit_keeps_bank_invoice_and_checked_lines_together(trade, kind, menu):
    client, server = trade
    opening(server)
    _, restricted, _ = account(client, server, "limited", {"menu:" + menu: False})
    body = order(kind, line(1, 4), line(1, 6), paid=3, pay_account="现金账户", request_id="paid")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    post(client, "invoices", **invoice(kind, billnum=num))
    before = snapshot(server)
    doc = client.get(url).json()
    changed = body | {"memo": "note", "items": [dict(row, memo=str(i)) for i, row in enumerate(body["items"])]}
    assert edit_bill(client, url, headers=restricted, json=changed).status_code == 403
    assert edit_bill(client, url, json=changed | {"discount": 6}).status_code in (400, 409)
    assert edit_bill(client, url, json=changed | {"pay_account": "unknown"}).status_code == 400
    assert snapshot(server) == before
    assert post(client, kind, **body)["num"] == num
    edit_bill(client, url, json=changed).raise_for_status()
    after = snapshot(server)
    for table in ("stock", "stock_moves", "inv_batches", "batch_moves", "cost_moves", "bank_accounts",
                  "customers", "suppliers", "invoices"):
        assert before[table] == after[table], table
    assert scalar(server, "SELECT memo FROM bank_bills WHERE num=?", num) == "note"
    assert len(after["bank_bills"]) == 1
    updated = client.get(url).json()
    assert updated["items"] == [dict(row, memo=str(i)) for i, row in enumerate(doc["items"])]
    assert client.post("/api/" + kind, json=body).status_code == 409


@pytest.mark.parametrize("kind", ["purchase", "sale"])
@pytest.mark.parametrize("omitted", ["paytype", "pay_date", "both"])
def test_settlement_edit_preserves_omitted_method_and_date_but_accepts_explicit_changes(trade, kind, omitted):
    client, server = trade
    opening(server)
    body = order(kind, paid=2, pay_account="现金账户", paytype="银行转账", pay_date="2025-04-05")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    before = snapshot(server)
    edit = body | {"memo": "checked", "paytype": "支票", "pay_date": "2025-04-09"}
    for field in ("paytype", "pay_date"):
        if omitted in (field, "both"):
            del edit[field]

    def check(data, method, day):
        edit_bill(client, url, json=data).raise_for_status()
        head = client.get(url).json()["head"]
        assert (head["paytype"], head["pay_date"]) == (method, day)
        assert scalar(server, "SELECT way FROM bank_bills WHERE num=?", num) == method
        after = snapshot(server)
        assert len(after["bank_bills"]) == 1
        for table in ("stock", "stock_moves", "bank_accounts", "customers", "suppliers"):
            assert before[table] == after[table]

    check(edit, edit.get("paytype", body["paytype"]), edit.get("pay_date", body["pay_date"]))
    check(edit | {"paytype": "现金", "pay_date": ""}, "现金", "")
    check(edit | {"paytype": "", "pay_date": "2025-04-06"}, "", "2025-04-06")


@pytest.mark.parametrize("kind,party,menu,sign", [
    ("sale", "customer", "shoukuan", 1), ("purchase", "supplier", "fukuan", -1)])
def test_partial_payment_changes_need_confirmation_and_keep_all_ledgers(trade, kind, party, menu, sign):
    client, server = trade
    opening(server, 100, 20)
    _, restricted, _ = account(client, server, "limited", {"menu:" + menu: False})
    post(client, party + "s", name="D")
    body = order(kind, paid=3, pay_account="现金账户", request_id="settled")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    before = snapshot(server)
    old = client.get(url).json()["changes"]
    for change in ({"paid": 4}, {"pay_account": "银行账户"}, {"pay_account": ""},
                   {party: "D"}, {"paid": 3, party: "D"}, {"mdate": "2020-03-20"}):
        result = edit_bill(client, url, json=order(kind, **change))
        assert result.status_code == 409 and "同时提交" in result.text
    for change in ({}, {"paid": 0}, {"paid": 3, "pay_account": ""}):
        assert edit_bill(client, url, json=order(kind, **change), headers=restricted).status_code == 403
    assert snapshot(server) == before
    assert post(client, kind, **body)["num"] == num
    assert client.get(url).json()["changes"] == old
    edit_bill(client, url, json=order(kind, paid=3, pay_account="")).raise_for_status()
    assert balance(server) == 100 and client.get("/api/bankflow").json() == []
    assert scalar(server, f"SELECT money FROM {party}s WHERE name<>?", "D") == 7
    edit_bill(client, url, json=order(kind, paid=4, pay_account="银行账户")).raise_for_status()
    assert balance(server, "银行账户") == 20 + sign * 4
    assert scalar(server, f"SELECT money FROM {party}s WHERE name<>?", "D") == 6
    delete_bill(client, url).raise_for_status()
    assert balance(server, "银行账户") == 20


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_account_on_unpaid_bill_does_not_authorize_an_implicit_bank_entry(trade, kind):
    client, server = trade
    opening(server)
    num = post(client, kind, **order(kind, pay_account="现金账户"))["num"]
    url = f"/api/{kind}/{num}"
    edit_bill(client, url, json=order(kind, memo="check")).raise_for_status()
    assert client.get(url).json()["head"]["pay_account"] == "现金账户"
    assert edit_bill(client, url, json=order(kind, paid=3)).status_code == 409
    assert client.get("/api/bankflow").json() == [] and balance(server) == 100
    edit_bill(client, url, json=order(kind, paid=3, pay_account="")).raise_for_status()
    assert client.get("/api/bankflow").json() == [] and balance(server) == 100


@pytest.mark.parametrize("kind,label", [("sale", "销售单"), ("purchase", "采购单")])
@pytest.mark.parametrize("action", ["audit", "approve", "edit", "delete", "close"])
def test_inline_bank_mismatch_blocks_posting_without_rewriting_evidence(trade, kind, label, action):
    client, server = trade
    opening(server)
    body = order(kind, paid=3, pay_account="现金账户", paytype="银行转账", request_id="paid")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    if action == "approve":
        post(client, "approval_flow/" + label, levels=[dict(level=1, approver="A")])
        review(client, url[5:])
        actor = identity(client, "A")
        step, = client.get("/api/approvals/pending", headers=actor).json()

    def attempt():
        if action == "approve":
            return client.post("/api/approve/" + num, json=step, headers=actor)
        if action == "audit":
            return client.post(url + "/audit", json=client.get(url).json()["review"])
        if action == "edit":
            return edit_bill(client, url, json=order(kind, memo="checked"))
        if action == "delete":
            return delete_bill(client, url)
        return client.post("/api/month_close/" + MONTH)

    with closing(server.db()) as c:
        original = dict(c.execute("SELECT * FROM bank_bills WHERE num=?", (num,)).fetchone())
    for field, value in (("partner", "different"), ("way", "支票"), ("mdate", "2020-01-01"),
                         ("account_to", "银行账户"), ("account", ""), ("amount", 1), ("btype", "银行转账"),
                         ("paid", 0)):
        table = kind + "_orders" if field == "paid" else "bank_bills"
        with closing(server.db()) as c:
            c.execute(f"UPDATE {table} SET {field}=? WHERE num=?", (value, num))
            c.commit()
        before = snapshot(server)
        result = attempt()
        assert result.status_code == 409 and num in result.text, (field, result.text)
        assert snapshot(server) == before
        assert not scalar(server, "SELECT COUNT(*) FROM periods")
        with closing(server.db()) as c:
            c.execute(f"UPDATE {table} SET {field}=? WHERE num=?", (3 if field == "paid" else original[field], num))
            c.commit()
    assert post(client, kind, **body)["num"] == num
    attempt().raise_for_status()


@pytest.mark.parametrize("kind", ["sale", "purchase"])
def test_cross_month_inline_mismatch_is_not_treated_as_legacy(trade, kind):
    client, server = trade
    opening(server)
    body = order(kind, mdate="2025-01-31", paid=3, pay_account="现金账户")
    num = post(client, kind, **body)["num"]
    with closing(server.db()) as c:
        c.execute("UPDATE bank_bills SET mdate='2025-02-01' WHERE num=?", (num,))
        c.commit()
    before = snapshot(server)
    for month in ("2025-01", "2025-02"):
        result = client.post("/api/month_close/" + month)
        assert result.status_code == 409 and num in result.text
        assert snapshot(server) == before
        assert not scalar(server, "SELECT COUNT(*) FROM periods")
    post(client, "month_close/2025-03")


@pytest.mark.parametrize("kind", ["随单收款", "随单付款"])
@pytest.mark.parametrize("bank,amount", [("", 3), ("现金账户", 0)])
def test_orphan_inline_bank_entry_needs_a_matching_voucher(trade, kind, bank, amount):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("INSERT INTO bank_bills(num,btype,account,amount,mdate) VALUES('missing',?,?,?,'2025-02-01')",
                  (kind, bank, amount))
        c.commit()
    before = snapshot(server)
    result = client.post("/api/month_close/2025-02")
    assert result.status_code == 409 and "missing" in result.text
    assert snapshot(server) == before
    assert not scalar(server, "SELECT COUNT(*) FROM periods")


@pytest.mark.parametrize("kind,sign,party,account", [
    ("sale", 1, "customers", "应收账款"), ("purchase", -1, "suppliers", "应付账款")])
@pytest.mark.parametrize("omitted", [
    ("paid",), ("pay_account",), ("paid", "pay_account"), ("freight",), ("misc_fee",), ("discount",),
    ("paid", "pay_account", "freight", "misc_fee", "discount")])
def test_omitted_trade_amounts_do_not_reverse_cash_or_change_debt(trade, kind, sign, party, account, omitted):
    client, server = trade
    opening(server)
    terms = dict(paid=3, pay_account="现金账户", freight=2, misc_fee=1, discount=0.5000000001)
    body = order(kind, **terms)
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    before = snapshot(server)
    changed = {k: v for k, v in body.items() if k not in omitted}
    edit_bill(client, url, json=changed | {"memo": "checked"}).raise_for_status()
    head = client.get(url).json()["head"]
    assert (balance(server), scalar(server, f"SELECT money FROM {party}"),
            scalar(server, "SELECT COUNT(*) FROM bank_bills")) == (100 + sign * 3, 9.4999999999, 1)
    assert {k: head[k] for k in terms} == terms
    assert scalar(server, "SELECT memo FROM bank_bills WHERE num=?", num) == "checked"
    after = snapshot(server)
    for table in ("customers", "suppliers", "bank_accounts", "stock", "stock_moves", "inv_batches", "batch_moves"):
        assert after[table] == before[table]
    post(client, "month_close/" + MONTH)
    assert sign * net_debit(client, account) == 9.4999999999
    assert sign * net_debit(client, "银行存款") == 3
    post(client, "period_reopen/" + MONTH)
    edit_bill(client, url, json=order(kind, paid=0, freight=0, misc_fee=0, discount=0)).raise_for_status()
    assert scalar(server, f"SELECT money FROM {party}") == 10
    assert balance(server) == 100 and client.get("/api/bankflow").json() == []
    delete_bill(client, url).raise_for_status()
    assert scalar(server, f"SELECT money FROM {party}") == 0 and balance(server) == 100


@pytest.mark.parametrize("kind,sign", [("sale", 1), ("purchase", -1)])
@pytest.mark.parametrize("legacy", [False, True])
def test_omitted_unposted_settlement_neither_charges_nor_clears(trade, kind, sign, legacy):
    client, server = trade
    opening(server)
    num = post(client, kind, **order(kind, paid=3))["num"]
    url = f"/api/{kind}/{num}"
    if legacy:
        with closing(server.db()) as c:
            c.execute(f"UPDATE {kind}_orders SET pay_account='现金账户' WHERE num=?", (num,))
            c.commit()
    edit_bill(client, url, json=order(kind, memo="checked")).raise_for_status()
    head = client.get(url).json()["head"]
    assert (head["paid"], head["pay_account"]) == (3, "现金账户" if legacy else "")
    assert client.get("/api/bankflow").json() == [] and balance(server) == 100
    post(client, "month_close/" + MONTH)
    assert sign * net_debit(client, "随单收付待核") == 3
    post(client, "period_reopen/" + MONTH)
    delete_bill(client, url).raise_for_status()
    assert balance(server) == 100


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("price,discount,net", [(15, 100, 15), (12, 75, 9), (18, 75, 13.5)])
def test_sale_repricing_preserves_issued_lot_profit_and_month_end_cost(trade, method, price, discount, net):
    client, server = trade
    post(client, "cost_method", method=method)
    post(client, "purchase", **order("purchase", line(1, 5, pid=2, batchno="A")))
    first = post(client, "sale", **order("sale", line(1, 10, pid=2)))["num"]
    post(client, "purchase", **order("purchase", line(1, 9, pid=2, batchno="B")))
    original = order("sale", line(1, 12, pid=2), paid=2, pay_account="现金账户", request_id="repriced")
    num = post(client, "sale", **original)["num"]
    delete_bill(client, "/api/sale/" + first).raise_for_status()
    url = "/api/sale/" + num
    old = client.get(url).json()
    move = scalar(server, "SELECT id FROM stock_moves WHERE billnum=?", num)
    before = snapshot(server)
    item = line(1, price, pid=2, discont=discount, memo="agreed")
    result = edit_bill(client, url, json=order("sale", item, paid=2, pay_account="现金账户"))
    result.raise_for_status()
    current = client.get(url).json()
    row, = current["items"]
    assert (row["cost_amount"], current["batch_moves"][0]["batchno"]) == (9, "B")
    assert result.json()["total"] == net and current["head"]["total"] == net
    assert row == dict(old["items"][0], price=price, discont=discount, total=net, memo="agreed")
    assert scalar(server, "SELECT price FROM stock_moves WHERE id=? AND billnum=?", move, num) == price
    assert scalar(server, "SELECT money FROM customers") == net - 2
    assert client.post("/api/sale", json=original).status_code == 409
    assert client.post(url + "/audit", json=old["review"]).status_code == 409
    after = snapshot(server)
    for table in ("stock", "inv_batches", "cost_moves", "batch_moves", "bank_accounts", "bank_bills", "suppliers"):
        assert before[table] == after[table], table
    report, = client.get("/api/report/profit").json()
    assert (report["total"], report["cost"], report["profit"]) == (net, 9, net - 9)
    assert client.get("/api/dashboard2").json()["month_profit"] == net - 9
    post(client, "month_close/" + MONTH)
    assert scalar(server, "SELECT amount FROM vouchers WHERE srcnum=? AND source='成本'", num) == 9
    post(client, "period_reopen/" + MONTH)
    delete_bill(client, url).raise_for_status()
    assert scalar(server, "SELECT money FROM customers") == 0
    assert client.get("/api/cost/valuation").json()["total"] == 14


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_reprice_duplicate_lines_keeps_costs_and_checks_invoices_and_credit(trade, method):
    client, server = trade
    post(client, "cost_method", method=method)
    post(client, "purchase", **order("purchase", line(1, 4, pid=2), line(1, 8, pid=2)))
    original = order("sale", line(1, 10, pid=2), line(1, 14, pid=2), request_id="two")
    num = post(client, "sale", **original)["num"]
    url = "/api/sale/" + num
    post(client, "purchase", **order("purchase", line(2, 50, pid=2)))
    post(client, "invoices", **invoice("sale", billnum=num, amount=15))
    post(client, "credit_mode", mode="block")
    post(client, "customer_credit/1", credit_limit=25)
    first, second = client.get(url).json()["items"]

    def moves():
        with closing(server.db()) as c:
            return [(r[0], r[1]) for r in c.execute("SELECT id,price FROM stock_moves WHERE billnum=? ORDER BY id", (num,))]

    (a, _), (b, _) = moves()
    before = snapshot(server)
    for price in (4, 16):
        denied = order("sale", line(1, 10, pid=2), line(1, price, pid=2))
        assert edit_bill(client, url, json=denied).status_code in (400, 409)
        assert snapshot(server) == before
    assert post(client, "sale", **original)["num"] == num
    changed = order("sale", line(1, 10, pid=2), line(1, 18.0000000002, pid=2, discont=50))
    assert edit_bill(client, url, json=changed).json()["total"] == 19.0000000001
    assert moves() == [(a, 10), (b, 18.0000000002)]
    assert client.get(url).json()["items"] == [first, dict(second, price=18.0000000002, discont=50, total=9.0000000001)]
    assert scalar(server, "SELECT money FROM customers") == 19.0000000001
    assert client.get("/api/cost/valuation").json()["total"] == 100
    assert [row["cost"] for row in client.get("/api/report/profit").json()] == ([4, 8] if method == "fifo" else [6, 6])


@pytest.mark.parametrize("damage", ["missing", "price", "qty", "side", "amount", "header"])
def test_reprice_rejects_unmatched_posting_and_keeps_original_receipt(trade, damage):
    client, server = trade
    body = order("sale", line(1, 8), line(1, 12), request_id="posted")
    num = post(client, "sale", **body)["num"]
    with closing(server.db()) as c:
        if damage == "missing":
            c.execute("DELETE FROM stock_moves WHERE billnum=? AND price=12", (num,))
        elif damage == "header":
            c.execute("UPDATE sale_orders SET total=19 WHERE num=?", (num,))
        elif damage == "amount":
            c.execute("UPDATE sale_items SET total=10 WHERE num=?", (num,))
        else:
            field = {"price": "price=11", "qty": "qty=2", "side": "direction=1"}[damage]
            c.execute(f"UPDATE stock_moves SET {field} WHERE billnum=? AND price=12", (num,))
        c.commit()
    before = snapshot(server)
    url = "/api/sale/" + num
    edit = order("sale", line(1, 7), line(1, 13))
    assert edit_bill(client, url, json=edit).status_code == 409
    assert snapshot(server) == before
    assert post(client, "sale", **body)["num"] == num


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("missing", ["batchno", "discont", "memo", "all"])
def test_incomplete_sale_lines_keep_original_batch_discount_and_memo(trade, method, missing):
    client, server = trade
    post(client, "cost_method", method=method)
    post(client, "purchase", **order("purchase", line(1, 5, pid=2, batchno="A"), line(1, 9, pid=2, batchno="B")))
    item = line(1, 15, pid=2, batchno="B", discont=80, memo="reserved")
    num = post(client, "sale", **order("sale", item, paid=2, pay_account="现金账户"))["num"]
    url = "/api/sale/" + num
    old = client.get(url).json()
    before = snapshot(server)
    partial = {k: v for k, v in item.items() if k != missing} if missing != "all" else line(1, 15, pid=2)
    edit_bill(client, url, json=order("sale", partial, memo="checked")).raise_for_status()
    doc = client.get(url).json()
    assert (doc["batch_moves"][0]["batchno"], doc["head"]["total"], doc["items"][0]["memo"]) == ("B", 12, "reserved")
    assert doc["items"] == old["items"] and doc["batch_moves"] == old["batch_moves"]
    after = snapshot(server)
    for table in ("stock", "stock_moves", "inv_batches", "batch_moves", "cost_moves", "customers", "bank_accounts"):
        assert before[table] == after[table], table
    assert scalar(server, "SELECT money FROM customers") == 10
    edit_bill(client, url, json=order("sale", line(1, 20, pid=2))).raise_for_status()
    updated = client.get(url).json()
    assert updated["items"] == [dict(old["items"][0], price=20, total=16)]
    assert updated["batch_moves"] == old["batch_moves"]
    assert scalar(server, "SELECT money FROM customers") == 14
    edit_bill(client, url, json=order("sale", dict(item, discont=100, memo="", batchno=""))).raise_for_status()
    cleared = client.get(url).json()
    assert (cleared["batch_moves"][0]["batchno"], cleared["head"]["total"], cleared["items"][0]["memo"]) == ("A", 15, "")
    assert scalar(server, "SELECT money FROM customers") == 13
    delete_bill(client, url).raise_for_status()
    assert balance(server) == 0 and scalar(server, "SELECT money FROM customers") == 0


@pytest.mark.parametrize("method", ["moving", "fifo"])
def test_purchase_repricing_keeps_omitted_batch_and_memo_but_reposts_cost(trade, method):
    client, server = trade
    post(client, "cost_method", method=method)
    original = line(2, 5, pid=2, batchno="factory-01", memo="received")
    num = post(client, "purchase", **order("purchase", original))["num"]
    url = "/api/purchase/" + num
    edit_bill(client, url, json=order("purchase", line(2, 7, pid=2))).raise_for_status()
    row, = client.get(url).json()["items"]
    assert (row["price"], row["batchno"], row["memo"]) == (7, "factory-01", "received")
    assert scalar(server, "SELECT batchno FROM inv_batches WHERE billnum=?", num) == "factory-01"
    assert scalar(server, "SELECT money FROM suppliers") == 14
    assert client.get("/api/cost/valuation").json()["total"] == 14
    delete_bill(client, url).raise_for_status()
    assert client.get("/api/cost/valuation").json()["total"] == 0


def test_partial_edit_cannot_reuse_a_version_from_before_a_line_change(opened):
    client, server, kind, url, maker, _, data = opened
    first = line(1, 10, memo="latest", discont=0)
    edit_bill(client, url, headers=maker, json=order(kind, first)).raise_for_status()
    doc = client.get(url, headers=maker).json()
    before = snapshot(server)
    partial = order(kind, line(1, 12))
    rejected(client.put(url, headers=confirm(maker, data["changes"]["edit"]), json=partial))
    assert snapshot(server) == before
    edit_bill(client, url, headers=maker, json=partial).raise_for_status()
    row, = client.get(url, headers=maker).json()["items"]
    assert row["memo"] == doc["items"][0]["memo"] == "latest"
    assert row["total"] == (0 if kind == "sale" else 12)


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_ambiguous_same_product_repricing_requires_per_line_terms(trade, kind):
    client, server = trade
    sale = kind == "sale"
    if sale:
        post(client, "purchase", **order("purchase", line(1, pid=2, batchno="A"), line(1, pid=2, batchno="B")))
    a = line(1, 10, pid=2, memo="first", batchno="A", discont=0)
    b = line(1, 15, pid=2, memo="second", batchno="B", discont=80)
    body = order(kind, a, b, request_id="split")
    num = post(client, kind, **body)["num"]
    url = f"/api/{kind}/{num}"
    before = snapshot(server)
    changed = order(kind, line(1, 15, pid=2), line(1, 10, pid=2))
    assert edit_bill(client, url, json=changed).status_code == 409
    assert snapshot(server) == before and post(client, kind, **body)["num"] == num
    original = client.get(url).json()["items"]
    edit_bill(client, url, json=order(kind, line(1, 10, pid=2), line(1, 15, pid=2), memo="checked")).raise_for_status()
    assert client.get(url).json()["items"] == original
    edit_bill(client, url, json=order(kind, b, a)).raise_for_status()
    doc = client.get(url).json()
    assert doc["head"]["total"] == (12 if sale else 25)
    assert [row["batchno"] for row in doc["items"]] == ["B", "A"]


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_explicit_different_batch_is_not_a_memo_edit(trade, kind):
    client, server = trade
    if kind == "sale":
        post(client, "purchase", **order("purchase", line(1, pid=2, batchno="A"), line(1, pid=2, batchno="B")))
    item = line(1, pid=2, batchno="A")
    num = post(client, kind, **order(kind, item))["num"]
    url = f"/api/{kind}/{num}"
    first = client.get(url).json()["items"][0]
    for batch in ("B", ""):
        edit_bill(client, url, json=order(kind, dict(item, batchno=batch), memo="changed")).raise_for_status()
        detail = client.get(url).json()
        row, = detail["items"]
        assert row["id"] != first["id"]
        if kind == "purchase":
            assert row["batchno"] == "B" if batch else row["batchno"].startswith(num + "-")
            assert scalar(server, "SELECT batchno FROM inv_batches WHERE billnum=?", num) == row["batchno"]
        else:
            assert row["batchno"] == batch and detail["batch_moves"][0]["batchno"] == (batch or "A")
        first = row


@pytest.mark.parametrize("method", ["moving", "fifo"])
@pytest.mark.parametrize("damage", ["missing", "wrong", "partial"])
def test_memo_edit_rejects_consumed_receipt_and_missing_named_issue(trade, method, damage):
    client, server = trade
    post(client, "cost_method", method=method)
    item = line(1, pid=2, batchno="LOT")
    buy = post(client, "purchase", **order("purchase", item))["num"]
    sold = post(client, "sale", **order("sale", item, request_id="named"))["num"]
    before = snapshot(server)
    assert edit_bill(client, "/api/purchase/" + buy, json=order("purchase", item, memo="note")).status_code == 409
    assert before == snapshot(server)
    with closing(server.db()) as c:
        if damage == "missing":
            c.execute("DELETE FROM batch_moves WHERE billnum=?", (sold,))
        elif damage == "wrong":
            c.execute("UPDATE inv_batches SET batchno='OTHER' WHERE billnum=?", (buy,))
        else:
            c.execute("UPDATE batch_moves SET qty=0.5 WHERE billnum=?", (sold,))
        c.commit()
    before = snapshot(server)
    url = "/api/sale/" + sold
    assert edit_bill(client, url, json=order("sale", item, memo="note")).status_code == 409
    assert delete_bill(client, url).status_code == 409
    assert before == snapshot(server)
    assert post(client, "sale", **order("sale", item, request_id="named"))["num"] == sold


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
