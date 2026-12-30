"""Isolated API regressions for stock, trading and approval workflows."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from io import BytesIO
from threading import Barrier

import openpyxl
import pytest
from conftest import adjustment_headers, count_body, production_headers, production_review

DAY = date.today().isoformat()
MONTH = DAY[:7]


def post(client, path, **body):
    if path == "check":
        body = count_body(client, body)
    headers = adjustment_headers(client, body) if path.startswith("stock/adj") else {}
    response = client.post("/api/" + path, json=body, headers=headers)
    assert response.is_success, response.text
    return response.json()


def review(client, path, action="audit", headers=None):
    response = client.get("/api/" + path, headers=headers)
    response.raise_for_status()
    body = response.json()["review"]
    assert body["action"] == action
    assert body["status"] == ("已审核" if action == "audit" else "待审核")
    result = client.post("/api/" + path + "/audit", json=body, headers=headers)
    assert result.is_success, result.text
    return result.json()


def change_headers(client, url, intent, headers=None):
    detail = client.get(url.replace("/api/mobile/document/", "/api/"), headers=headers)
    detail.raise_for_status()
    return {**(headers or {}), "X-JXC-Expected": detail.json()["changes"][intent]}


def edit_bill(client, url, *, json, headers=None):
    return client.put(url, json=json, headers=change_headers(client, url, "edit", headers))


def delete_bill(client, url, *, headers=None):
    return client.delete(url, headers=change_headers(client, url, "delete", headers))


def scalar(server, sql, *args):
    with closing(server.db()) as c:
        return c.execute(sql, args).fetchone()[0]


def line(qty, price=10, pid=1, **extra):
    return dict(pid=pid, qty=qty, price=price, **extra)


def order(kind, *items, **extra):
    partner = {"customer": "C"} if kind == "sale" else {"supplier": "S"}
    return dict(wid=1, mdate=DAY, items=list(items) or [line(1)], **partner) | extra


def parallel(call):
    start = Barrier(2)

    def submit(_):
        start.wait(timeout=15)
        return call().status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        return sorted(pool.map(submit, range(2)))


@pytest.fixture
def trade(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name) VALUES ('C')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("INSERT INTO users(username,realname,password) VALUES ('A','Alice','test'),('B','Bob','test')")
        c.commit()
    return client, server


def identity(client, name):
    token = post(client, "login", username=name, password="test")["token"]
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize(("kind", "label"), [("sale", "销售单"), ("purchase", "采购单")])
def test_approval_sequence_and_recall(trade, kind, label):
    client, server = trade
    a, b = identity(client, "A"), identity(client, "B")
    flow = f"approval_flow/{label}"
    assert client.post("/api/" + flow, headers=b, json={"levels": []}).status_code == 403
    post(client, flow, levels=[dict(level=1, approver="A"), dict(level=2, approver="B")])
    num = post(client, kind, **order(kind))["num"]
    path = f"{kind}/{num}"
    url = f"/api/approve/{num}"
    pending = "/api/approvals/pending"
    assert review(client, path)["status"] == "审批中"
    assert not client.get(pending, headers=b).json()
    step = client.get(pending, headers=a).json()[0]
    assert step["level"] == 1 and step["id"]
    assert client.post(url, headers=b, json=step).status_code == 403
    assert client.post(url, json=step).status_code == 403
    assert client.post(url, headers=a, json={}).status_code in (409, 422)
    assert client.post(url, headers=a, json=step | {"level": 2}).status_code == 409
    assert client.post(url, headers=a, json=step).json()["remain"] == 1
    second = client.get(pending, headers=b).json()[0]
    assert second["level"] == 2
    assert client.post(url, headers=a, json=step).status_code == 409
    assert client.put("/api/" + path, json=order(kind, line(5))).status_code == 409
    review(client, path, "recall")
    assert not client.get(pending, headers=b).json()
    assert client.post(url, headers=b, json=second).status_code == 409
    assert edit_bill(client, "/api/" + path, json=order(kind, line(2))).is_success
    review(client, path)
    fresh = client.get(pending, headers=a).json()[0]
    assert fresh["id"] != step["id"]
    assert client.post(url, headers=a, json=step).status_code == 409
    assert client.post(url, headers=a, json=fresh).is_success
    assert client.post(url, headers=b, json=second).status_code == 409
    last = client.get(pending, headers=b).json()[0]
    assert client.post(url, headers=b, json=last).json()["audit"] == "已审核"
    assert client.put("/api/" + path, json=order(kind, line(5))).status_code == 409
    assert client.delete("/api/" + path).status_code == 409
    head = client.get("/api/" + path).json()["head"]
    assert (head["audit"], head["auditor"], head["total"]) == ("已审核", "Bob", 20)
    assert scalar(server, "SELECT level FROM approval_logs WHERE username='B'") == 2


def test_blank_approver_admin_only_and_double_click(trade):
    client, _ = trade
    a = identity(client, "A")
    post(client, "approval_flow/销售单", levels=[dict(level=1), dict(level=2)])
    num = post(client, "sale", **order("sale"))["num"]
    review(client, f"sale/{num}")
    pending = "/api/approvals/pending"
    assert not client.get(pending, headers=a).json()
    step, = client.get(pending).json()
    assert client.post(f"/api/approve/{num}", headers=a, json=step).status_code == 403
    assert parallel(lambda: client.post(f"/api/approve/{num}", json=step)) == [200, 409]
    assert client.get(pending).json()[0]["level"] == 2
    assert client.get(f"/api/sale/{num}").json()["head"]["audit"] == "审批中"


def test_return_classification_and_vouchers(trade):
    client, server = trade
    assert scalar(server, "SELECT cost FROM stock WHERE pid=1 AND wid=1") == 0
    ct = post(client, "purchase_return", partner="S", mdate=DAY, wid=1, items=[line(1)])["num"]
    assert client.get("/api/sale").json() == []
    assert client.get("/api/report/sales_summary").json() == []
    assert client.get("/api/report2/sale_out").json()["rows"] == []
    assert client.get("/api/dashboard").json()["today_sale"] == 0
    assert client.get("/api/dashboard2").json()["purchase_total"] == -10
    assert client.get(f"/api/purchase/{ct}").json()["items"][0]["qty"] == 1
    xt = post(client, "sale_return", partner="C", mdate=DAY, wid=1, items=[line(2)])["num"]
    inv = client.get("/api/report/inventory_summary").json()[0]
    assert (inv["bought"], inv["sold"]) == (-1, -2)
    for prefix, partner, num, amount in (("CT", "S", ct, 10), ("XT", "C", xt, 20)):
        result, = client.get("/api/purchase?numfilter=" + prefix).json()
        assert (result["supplier"], result["num"], result["total"]) == (partner, num, amount)
    assert not client.get("/api/purchase?numfilter=main").json()
    post(client, "month_close/" + MONTH)
    with closing(server.db()) as c:
        # Zero-cost opening: the supplier refund cannot reduce inventory below its book value.
        rows = [(r[0], r[1], r[2], r[3]) for r in c.execute("SELECT srcnum,debit_acct,credit_acct,amount FROM vouchers ORDER BY srcnum")]
        assert rows == [(ct, "应付账款", "采购退货价差", 10), (xt, "主营业务收入", "应收账款", 20)]
    assert scalar(server, "SELECT cost_amount FROM stock WHERE pid=1 AND wid=1") == 0
    assert scalar(server, "SELECT money FROM suppliers") == -10
    assert scalar(server, "SELECT money FROM customers") == -20
    post(client, "period_reopen/" + MONTH)
    for num in (ct, xt):
        assert client.delete("/api/purchase/" + num).is_success
    assert scalar(server, "SELECT money FROM suppliers") == scalar(server, "SELECT money FROM customers") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10


@pytest.mark.parametrize(("kind", "party", "name", "payment"), [
    ("sale", "customer", "C", "收款单"), ("purchase", "supplier", "S", "付款单")])
def test_ledger_matches_partner_and_statement(trade, kind, party, name, payment):
    client, server = trade
    table = "customers" if kind == "sale" else "suppliers"
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=100")
        c.commit()
    post(client, kind, **order(kind, line(10), freight=10, discount=5))
    post(client, "bank/bill", btype=payment, partner=name, mdate=DAY, account="现金账户", amount=40)
    base = f"/api/finance/statement?kind={party}&partner={name}"
    summary = "/api/finance/summary2?kind=" + party
    assert scalar(server, "SELECT money FROM " + table) == 65
    assert client.get(summary).json()[0]["owed"] == 65
    assert client.get(base).json()["summary"]["total_owed"] == 65
    assert client.get("/api/finance/flow?kind=" + party).json()["final_balance"] == 65
    post(client, kind + "_return", partner=name, mdate=DAY, wid=1, items=[line(1)])
    post(client, kind, **order(kind, line(1), mdate="2020-01-01", misc_fee=2, paid=3))
    period = f"&d1={DAY}&d2={DAY}"
    s = client.get(base + period).json()
    assert sum(r["total"] for r in s["rows"]) == 55
    assert (s["summary"]["prev_owed"], s["summary"]["total_owed"]) == (9, 64)
    assert client.get(summary + period).json()[0]["owed"] == scalar(server, "SELECT money FROM " + table) == 64
    for report, column, expected in [("summary", "期末欠款", 64), ("flow", "欠款变动", 55)]:
        r = client.get(f"/api/export/{party}_{report}?partner={name}" + period)
        assert r.is_success, r.text
        book = openpyxl.load_workbook(BytesIO(r.content))
        header, *rows = book.active.values
        assert sum(x[header.index(column)] for x in rows) == expected
        book.close()


def test_period_locks_both_dates_and_reopen(trade):
    client, server = trade
    num = post(client, "sale", **order("sale"))["num"]
    outside = order("purchase", mdate="2020-01-01")
    other = post(client, "purchase", **outside)["num"]
    post(client, "month_close/" + MONTH)
    for path, body in [("sale", order("sale")), ("purchase", order("purchase")),
                       ("sale_return", dict(partner="C", mdate=DAY, wid=1, items=[line(1)])),
                       ("bank/bill", dict(mdate=DAY, account="现金账户", partner="C", btype="收款单", amount=1))]:
        result = client.post("/api/" + path, json=body)
        assert result.status_code == 409 and "已结账" in result.text
    assert client.delete(f"/api/sale/{num}").status_code == 409
    assert client.put(f"/api/sale/{num}", json=order("sale", mdate="2020-01-01")).status_code == 409
    assert edit_bill(client, f"/api/purchase/{other}", json=order("purchase")).status_code == 409
    assert scalar(server, "SELECT COUNT(*) FROM sale_orders") == 1
    assert scalar(server, "SELECT COUNT(*) FROM vouchers WHERE srcnum=?", num) == 1
    post(client, "period_reopen/" + MONTH)
    assert scalar(server, "SELECT COUNT(*) FROM vouchers") == 0
    assert delete_bill(client, f"/api/sale/{num}").is_success


def test_outgoing_quantities_and_issue_edit(trade):
    client, server = trade
    issue = dict(wid=1, mdate=DAY, dept="3", receiver="A")
    num = post(client, "production/out_batch", **issue, items=[line(3)])["num"]
    path = "/api/production/" + num
    for items in ([line(6), line(6)], [line(11)], [line(-3)], [line(0)]):
        assert client.post("/api/sale", json=order("sale", *items)).status_code == 400
        assert client.post("/api/production/out_batch", json=dict(**issue, items=items)).status_code == 400
        assert client.put(path, headers=production_headers(client, path), json=dict(**issue, items=items)).status_code == 400
    assert client.get(path).json()["items"][0]["qty"] == 3
    assert scalar(server, "SELECT qty FROM stock") == 10
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET qty=-3")
        c.commit()
    assert production_review(client, num).status_code == 400


def test_issue_edit_then_audit(trade):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=6.25 WHERE id=1")
        c.execute("UPDATE stock SET cost=4,cost_amount=40 WHERE pid=1 AND wid=1")
        c.commit()
    data = dict(wid=1,mdate=DAY,dept="3",receiver="A",items=[line(3)],memo="head")
    num = post(client, "production/out_batch", **data)["num"]
    path = "production/" + num
    assert client.get("/api/" + path).json()["items"][0]["price"] == 6.25
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_in=8 WHERE id=1")
        c.commit()
    res = client.put("/api/" + path, headers=production_headers(client, "/api/" + path),
                     json={**data, "items": [line(2, 9, memo="line")]})
    assert res.is_success, res.text
    edited = client.get("/api/" + path).json()
    assert edited["head"]["audit"] == "待审核"
    item, = edited["items"]
    assert (item["qty"], item["price"], item["memo"]) == (2, 6.25, "line")
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT cost_amount FROM stock") == 40
    production_review(client, num).raise_for_status()
    assert scalar(server, "SELECT qty FROM stock") == 8
    assert scalar(server, "SELECT cost_amount FROM stock") == 32
    assert scalar(server, "SELECT price FROM stock_moves WHERE billnum=?", num) == 4


def test_period_close_race_and_income(trade):
    client, server = trade
    income = dict(ietype="收入", account="现金账户", amount=20, mdate=DAY)
    num = post(client, "income_expense", **income)["num"]
    calls = [("sale", order("sale")), ("month_close/" + MONTH, {})]

    def send():
        path, body = calls.pop()
        return client.post("/api/" + path, json=body)

    result = parallel(send)
    assert result in ([200, 200], [200, 409])
    assert scalar(server, "SELECT COUNT(*) FROM vouchers WHERE srcnum=?", num) == 1
    assert scalar(server, "SELECT COUNT(*) FROM sale_orders") == scalar(
        server, "SELECT COUNT(*) FROM vouchers WHERE source='销售'") == int(result == [200, 200])
    assert client.post("/api/income_expense", json=income).status_code == 409
    assert client.delete("/api/income_expense/" + num).status_code == 409


def test_competing_issue_audits(trade):
    client, server = trade
    paths = []
    for receiver in ('A', 'B'):
        num = post(client, "production/out_batch", wid=1, mdate=DAY, dept="3", receiver=receiver, items=[line(6)])["num"]
        paths.append(num)
    assert parallel(lambda: production_review(client, paths.pop())) == [200, 400]
    assert scalar(server, "SELECT qty FROM stock") == 4
    assert scalar(server, "SELECT COUNT(*) FROM productions WHERE audit='已审核'") == 1
    assert scalar(server, "SELECT COUNT(*) FROM productions WHERE audit='待审核'") == 1


@pytest.mark.parametrize("method", ["fifo", "moving"])
def test_edit_restore_cost_and_batches(trade, method):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("DELETE FROM stock")
        c.commit()
    post(client, "cost_method", method=method)
    purchase = post(client, "purchase", **order("purchase", line(10, 5, batchno="A")))["num"]
    sale = post(client, "sale", **order("sale", line(3)))["num"]
    assert delete_bill(client, "/api/purchase/" + purchase).status_code == 409
    assert edit_bill(client, "/api/sale/" + sale, json=order("sale", line(4))).is_success
    assert scalar(server, "SELECT cost FROM sale_items") == 5
    for expected in (6, 10):
        if expected == 10:
            assert delete_bill(client, "/api/sale/" + sale).is_success
        assert scalar(server, "SELECT qty FROM stock") == expected
        assert scalar(server, "SELECT qty_remain FROM inv_batches") == expected
        if method == "fifo":
            assert scalar(server, "SELECT qty_remain FROM cost_layers") == expected
    assert edit_bill(client, "/api/purchase/" + purchase, json=order("purchase", line(5, 7))).is_success
    assert scalar(server, "SELECT qty_remain FROM inv_batches") == 5
    assert scalar(server, "SELECT cost FROM stock") == 7
    assert delete_bill(client, "/api/purchase/" + purchase).is_success
    for table in ("inv_batches", "cost_layers", "batch_moves", "cost_moves"):
        assert not scalar(server, "SELECT COUNT(*) FROM " + table)
    assert scalar(server, "SELECT qty FROM stock") == 0


def test_daily_numbers_and_concurrency(trade):
    client, server = trade
    for path, body in [
        ("sale_return", dict(partner="C", mdate=DAY, wid=1, items=[line(1)])),
        ("purchase_return", dict(partner="S", mdate=DAY, wid=1, items=[line(1)])),
        ("transfer", dict(wid_from=1, wid_to=2, mdate=DAY, items=[line(1)])),
        ("bank/bill", dict(btype="收款单", account="现金账户", amount=1, partner="C", mdate=DAY)),
    ]:
        assert post(client, path, **body)["num"].endswith("001")
        assert post(client, path, **body)["num"].endswith("002")
    assert parallel(lambda: client.post("/api/bank/bill", json=body)) == [200, 200]
    highest = scalar(server, "SELECT MAX(num) FROM bank_bills")
    assert highest.endswith("004")
    assert client.delete("/api/bank/bill/" + highest).is_success
    assert post(client, "bank/bill", **body)["num"].endswith("005")


def test_mobile_posted_link_is_protected(trade):
    client, server = trade
    body = dict(wid=1, mdate=DAY, dept="3", receiver="A", items=[line(2)])
    num = post(client, "production/out_batch", **body)["num"]
    production_review(client, num).raise_for_status()
    with closing(server.db()) as c:
        c.execute("INSERT INTO material_requisitions(num,status,production_num) VALUES ('OLD','已过账',?)", (num,))
        c.commit()
    url = "/api/production/" + num
    assert client.get(url).json()["head"]["mobile_posted"]
    assert client.get("/api/productions").json()[0]["mobile_posted"]
    assert client.post(url + "/audit", json={"status": "待审核"}).status_code == 409
    assert client.put(url, json=body).status_code == 409
    assert client.delete(url).status_code == 409
    assert scalar(server, "SELECT production_num FROM material_requisitions WHERE num='OLD'") == num
    assert scalar(server, "SELECT qty FROM stock") == 8
    assert scalar(server, "SELECT qty FROM stock_moves") == 2


@pytest.mark.parametrize(("kind", "name", "pending", "done"), [
    ("purchase", "S", "待入库", "已入库"), ("sale", "C", "待出库", "已出库")])
def test_order_conversion_and_restore(trade, kind, name, pending, done):
    client, server = trade
    path = "porder/" + kind
    num = post(client, path, partner=name, mdate=DAY, wid=1, items=[line(2)])["num"]
    body = dict(num=num, mdate=DAY)
    url = "/api/" + path + "/tobill"
    status = f"SELECT status FROM {kind}_porders"
    post(client, "month_close/" + MONTH)
    assert client.post(url, json=body).status_code == 409
    assert scalar(server, status) == pending
    assert scalar(server, "SELECT COUNT(*) FROM order_links") == 0
    post(client, "period_reopen/" + MONTH)
    assert parallel(lambda: client.post(url, json=body)) == [200, 409]
    assert scalar(server, status) == done
    assert scalar(server, f"SELECT COUNT(*) FROM {kind}_orders") == 1
    assert client.delete("/api/" + path + "/" + num).status_code == 409
    bill = scalar(server, "SELECT bill_num FROM order_links WHERE order_num=?", num)
    target = "/api/" + kind + "/" + bill
    assert edit_bill(client, target, json=order(kind, line(3), memo="edited")).is_success
    assert delete_bill(client, target).is_success
    assert scalar(server, status) == pending
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT COUNT(*) FROM order_links") == 0
    assert post(client, path + "/tobill", **body)["billnum"] != bill


@pytest.mark.parametrize("qty", [8, 10, 12])
def test_check_reversal_and_cleanup(trade, qty):
    client, server = trade
    num = post(client, "check", **order("purchase", line(qty)))["num"]
    assert scalar(server, "SELECT qty FROM stock") == qty
    assert client.delete("/api/misc/baoyi/" + num).status_code == 404
    assert client.delete("/api/purchase/" + num).status_code == 400
    post(client, "month_close/" + MONTH)
    url = "/api/miscq/" + num
    assert client.delete(url).status_code == 409
    post(client, "period_reopen/" + MONTH)
    assert parallel(lambda: client.delete(url)) == [200, 404]
    assert scalar(server, "SELECT qty FROM stock") == 10
    for table in ("purchase_orders", "purchase_items", "misc_stock", "misc_stock_items", "stock_moves"):
        assert scalar(server, "SELECT COUNT(*) FROM " + table) == 0


def test_check_blocks_incomplete_or_spent_stock(trade):
    client, server = trade
    num = post(client, "check", **order("purchase", line(12)))["num"]
    bill = post(client, "sale", **order("sale", line(11)))["num"]
    assert client.delete("/api/miscq/" + num).status_code == 409
    assert scalar(server, "SELECT qty FROM stock") == 1
    assert delete_bill(client, "/api/sale/" + bill).is_success
    with closing(server.db()) as c:
        c.execute("DELETE FROM stock_moves WHERE billnum=?", (num,))
        c.commit()
    assert client.delete("/api/miscq/" + num).status_code == 409
    assert scalar(server, "SELECT qty FROM stock") == 12
    assert scalar(server, "SELECT COUNT(*) FROM purchase_orders") == 1


def test_sale_edit_checks_net_credit_and_rolls_back(trade):
    client, server = trade
    post(client, "credit_mode", mode="block")
    post(client, "customer_credit/1", credit_limit=20)
    num = post(client, "sale", **order("sale"))["num"]
    url = "/api/sale/" + num
    exact = order("sale", line(2), freight=3, misc_fee=2, discount=1, paid=4)
    assert edit_bill(client, url, json=exact).is_success
    assert scalar(server, "SELECT money FROM customers") == 20
    over = exact | {"paid": 3.9999999999}
    result = edit_bill(client, url, json=over)
    assert result.status_code == 400 and "信用超额" in result.text
    assert client.get(url).json()["head"]["paid"] == 4
    assert scalar(server, "SELECT money FROM customers") == 20
    assert scalar(server, "SELECT qty FROM stock") == 8
    assert scalar(server, "SELECT qty FROM stock_moves WHERE billnum=?", num) == 2
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name,money,credit_limit) VALUES('D',5,10)")
        c.commit()
    replacement = order("sale", customer="D", paid=0, pay_account="", freight=0, misc_fee=0, discount=0)
    assert edit_bill(client, url, json=order("sale", customer="D")).status_code == 409
    assert edit_bill(client, url, json=replacement).status_code == 400
    assert scalar(server, "SELECT money FROM customers WHERE name='C'") == 20
    assert scalar(server, "SELECT money FROM customers WHERE name='D'") == 5
    post(client, "credit_mode", mode="warn")
    assert edit_bill(client, url, json=replacement).is_success
    assert scalar(server, "SELECT money FROM customers WHERE name='C'") == 0
    assert scalar(server, "SELECT money FROM customers WHERE name='D'") == 15


def test_sale_edit_uses_same_tier_price_as_creation(trade):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("INSERT INTO price_tiers(pid,min_qty,price) VALUES (1,2,9),(1,3,8)")
        c.commit()
    bill = post(client, "sale", **order("sale", line(2, 0)))
    assert bill["total"] == 18
    url = "/api/sale/" + bill["num"]
    result = edit_bill(client, url, json=order("sale", line(3, 0, discont=75)))
    assert result.is_success and result.json()["total"] == 18
    assert client.get(url).json()["items"][0]["price"] == 8
    assert scalar(server, "SELECT money FROM customers") == 18


def test_quote_link_survives_edit_and_reopens_on_mobile_delete(trade):
    from test_mobile_web import mobile
    client, server = trade
    phone = mobile(client)
    quote = post(client, "quote", **order("sale", line(2)))["num"]
    url = "/api/quote/" + quote
    bill = post(client, "quote/tosale", num=quote, mdate=DAY)["billnum"]
    assert client.delete(url).status_code == 409
    assert edit_bill(client, "/api/sale/" + bill, json=order("sale", line(3), memo="edited")).is_success
    review(client, f"sale/{bill}")
    target = "/api/mobile/document/sale/" + bill
    assert client.delete(target, headers=phone).status_code == 409
    assert client.get(url).json()["head"]["status"] == "已下单"
    review(client, f"sale/{bill}", "reverse")
    assert delete_bill(client, target, headers=phone).is_success
    assert client.get(url).json()["head"]["status"] == "待下单"
    assert scalar(server, "SELECT COUNT(*) FROM order_links") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT money FROM customers") == 0
    assert post(client, "quote/tosale", num=quote, mdate=DAY)["billnum"] != bill


def test_quote_cannot_drop_invalid_lines_or_change_status_from_memo(trade):
    client, server = trade
    for lines in ([], [line(0)], [line(1, -1)], [line(1), line(2, pid=999)]):
        result = client.post("/api/quote", json=order("sale", items=lines))
        assert result.status_code == 400
    assert scalar(server, "SELECT COUNT(*) FROM quote_orders") == 0
    assert scalar(server, "SELECT COUNT(*) FROM quote_order_items") == 0
    quote = post(client, "quote", **order("sale"))["num"]
    bill = post(client, "quote/tosale", num=quote, mdate=DAY)["billnum"]
    other = post(client, "sale", **order("sale", memo=f"由报价单 {quote} 转入"))["num"]
    assert delete_bill(client, "/api/sale/" + other).is_success
    assert scalar(server, "SELECT status FROM quote_orders") == "已下单"
    assert delete_bill(client, "/api/sale/" + bill).is_success
    assert client.delete("/api/quote/" + quote).is_success


@pytest.mark.parametrize("path,action", [("quote", "tosale"), ("porder/sale", "tobill")])
def test_order_conversion_preserves_agreed_zero_price(trade, path, action):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_sale=99 WHERE id=1")
        c.commit()
    doc = post(client, path, **order("sale", line(1, 0), line(2, 5), partner="C"))
    assert doc["total"] == 10
    bill = post(client, path + "/" + action, num=doc["num"], mdate=DAY)
    assert bill["total"] == 10
    invoice = "/api/sale/" + bill["billnum"]
    edit = order("sale", line(1, 0), line(2, 5), memo="changed memo")
    assert edit_bill(client, invoice, json=edit).json()["total"] == 10
    assert scalar(server, "SELECT money FROM customers") == 10
    assert scalar(server, "SELECT qty FROM stock") == 7
    assert delete_bill(client, invoice).is_success
    assert scalar(server, "SELECT money FROM customers") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_trade_warehouse_and_price_checks_apply_to_edits_and_conversions(trade, kind):
    client, server = trade
    old = post(client, kind, **order(kind))["num"]
    target = "/api/" + kind
    porder = post(client, "porder/" + kind, partner="C" if kind == "sale" else "S",
                  mdate=DAY, wid=1, items=[line(1)])["num"]
    before = scalar(server, "SELECT qty FROM stock")
    for body in (order(kind, line(1, -2)), order(kind, wid=999)):
        assert client.post(target, json=body).status_code == 400
        assert edit_bill(client, target + "/" + old, json=body).status_code == 400
    with closing(server.db()) as c:
        c.execute("UPDATE warehouses SET stop=1 WHERE id=1")
        c.commit()
    assert client.post(target, json=order(kind)).status_code == 400
    assert edit_bill(client, target + "/" + old, json=order(kind, line(2))).status_code == 400
    result = client.post(f"/api/porder/{kind}/tobill", json=dict(num=porder, mdate=DAY))
    assert result.status_code == 400 and "仓库" in result.text
    assert scalar(server, "SELECT COUNT(*) FROM order_links") == 0
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT qty FROM stock") == before
    assert delete_bill(client, target + "/" + old).is_success
    assert scalar(server, "SELECT qty FROM stock") == 10


def test_stock_and_pending_documents_protect_master_data(trade):
    client, server = trade
    assert client.delete("/api/products/1").status_code == 400
    assert scalar(server, "SELECT qty FROM stock WHERE pid=1") == 10
    doc = post(client, "production/in_batch", wid=2, mdate=DAY, items=[line(1, pid=2)])["num"]
    assert client.delete("/api/warehouses/2").status_code == 400
    assert client.delete("/api/products/2").status_code == 400
    url = "/api/production/" + doc
    assert client.delete(url, headers=production_headers(client, url)).is_success
    post(client, "stock/adjpos", pid=2, wid=2, pos="R1")
    assert client.delete("/api/warehouses/2").is_success
    assert scalar(server, "SELECT COUNT(*) FROM stock WHERE wid=2") == 0
    assert client.delete("/api/products/2").is_success
    assert client.delete("/api/warehouses/1").status_code == 400


def test_zero_stock_with_history_still_protects_product_and_warehouse(trade):
    client, server = trade
    post(client, "stock/adjust", pid=2, wid=2, value=2)
    post(client, "stock/adjust", pid=2, wid=2, value=-2)
    assert client.delete("/api/warehouses/2").status_code == 400
    assert client.delete("/api/products/2").status_code == 400
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves WHERE pid=2 AND wid=2") == 2
    assert len(client.get("/api/moves?wid=2").json()) == 2


def test_bom_material_and_finished_product_cannot_be_deleted(trade):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','New material')")
        c.commit()
    post(client, "bom", pid=2, mid=3, qty=1)
    for pid in (2, 3):
        assert client.delete(f"/api/products/{pid}").status_code == 400
    assert client.get("/api/bom/2").json()[0]["mid"] == 3


@pytest.mark.parametrize("remaining", [0, 1])
def test_fifo_purchase_undo_preserves_unlayered_opening(trade, remaining):
    client, server = trade
    post(client, "cost_method", method="fifo")
    post(client, "stock/adjcost", pid=1, wid=1, cost=7)
    if remaining:
        post(client, "purchase", **order("purchase", line(1, 13)))
    before = client.get("/api/cost/valuation").json()["total"]
    assert before == 70 + 13 * remaining
    bill = post(client, "purchase", **order("purchase", line(2, 8)))["num"]
    url = "/api/purchase/" + bill
    assert edit_bill(client, url, json=order("purchase", line(3, 9))).is_success
    assert client.get("/api/cost/valuation").json()["total"] == before + 27
    assert delete_bill(client, url).is_success
    assert client.get("/api/cost/valuation").json()["total"] == before
    assert scalar(server, "SELECT cost FROM stock WHERE pid=1") == 7
