"""Conversion is a posting, not a second order or a retry after a reversal."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys

import openpyxl
import pytest
from fastapi import HTTPException

from test_invoice_integrity import balances, race
from test_production_permissions import account
from test_workflows import DAY, MONTH, delete_bill, edit_bill, line, order, post, review, scalar, trade


SOURCES = ("purchase", "sale", "quote")


def make(client, kind, *items):
    path = "quote" if kind == "quote" else "porder/" + kind
    data = dict(mdate=DAY, wid=1, items=list(items) or [line(2, 5)])
    data["customer" if kind == "quote" else "partner"] = "S" if kind == "purchase" else "C"
    num = post(client, path, **data)["num"]
    url = "/api/" + path + ("/tosale" if kind == "quote" else "/tobill")
    return url, dict(num=num, mdate=DAY, request_id="convert-1")


def target(kind):
    return "purchase" if kind == "purchase" else "sale"


def lookup(client, kind, body, headers=None):
    return client.get("/api/order-receipt/" + kind, params=dict(request_id=body["request_id"]), headers=headers)


@pytest.mark.parametrize("kind", SOURCES)
def test_delayed_request_after_delete_cannot_post_again(trade, kind):
    client, server = trade
    url, body = make(client, kind)
    before = balances(server)
    num = client.post(url, json=body).json()["billnum"]
    after = balances(server)
    assert after[:4] == ((12, 0, 10, 1) if kind == "purchase" else (8, 10, 0, 1))
    delete_bill(client, f"/api/{target(kind)}/{num}").raise_for_status()
    assert balances(server) == before
    assert client.post(url, json=body).status_code == 409
    assert balances(server) == before
    assert lookup(client, kind, body).status_code == 409
    assert not scalar(server, "SELECT count(*) FROM order_links")
    again = client.post(url, json=body | dict(request_id="new")).json()["billnum"]
    assert again != num and balances(server) == after
    assert client.post(url, json=body).status_code == 409


@pytest.mark.parametrize("kind", SOURCES)
def test_conversion_cannot_change_party_but_can_correct_quantity(trade, kind):
    client, server = trade
    side = target(kind)
    field = "supplier" if side == "purchase" else "customer"
    post(client, field + "s", name="D")
    url, body = make(client, kind)
    num = client.post(url, json=body).json()["billnum"]
    bill = f"/api/{side}/{num}"
    before = balances(server)
    edit = order(side, line(3), memo="updated")
    assert edit_bill(client, bill, json=edit | {field: "D"}).status_code == 409
    assert balances(server) == before
    assert scalar(server, f"SELECT money FROM {field}s WHERE name='D'") == 0
    assert lookup(client, kind, body).json()["billnum"] == num
    edit_bill(client, bill, json=edit).raise_for_status()
    assert lookup(client, kind, body).status_code == 409
    assert client.post(url, json=body).status_code == 409
    delete_bill(client, bill).raise_for_status()
    assert balances(server)[:4] == (10, 0, 0, 0)


@pytest.mark.parametrize("kind", SOURCES)
def test_two_clients_same_conversion_request_one_receipt(trade, kind):
    client, server = trade
    _, web, phone = account(client, server, "clerk")
    url, body = make(client, kind)
    first, second = race(lambda: client.post(url, headers=web, json=body),
                         lambda: client.post(url, headers=phone, json=body))
    assert first.status_code == second.status_code == 200
    num = first.json()["billnum"]
    assert second.json()["billnum"] == num
    assert sum(bool(r.json().get("replayed")) for r in (first, second)) == 1
    assert lookup(client, kind, body).status_code == 404
    _, other = make(client, kind)
    for headers in (web, phone):
        assert lookup(client, kind, body, headers).json() == dict(
            order_num=body["num"], kind=kind, mdate=DAY, billnum=num, total=10, replayed=True, request_id="convert-1")
        for change in (other, dict(mdate="2025-03-01"), dict(request_id="another")):
            assert client.post(url, headers=headers, json=body | change).status_code == 409
    assert scalar(server, "SELECT count(*) FROM order_links") == 1
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1
    assert scalar(server, "SELECT count(*) FROM stock_moves") == 1
    post(client, "month_close/" + MONTH)
    assert client.post(url, headers=web, json=body).json()["replayed"]
    assert lookup(client, kind, body, phone).json()["billnum"] == num


@pytest.mark.parametrize("kind", ["sale", "quote"])
def test_agreed_gifts_do_not_make_extra_units_free_on_edit(trade, kind):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_sale=12 WHERE id=1")
        c.commit()
    url, body = make(client, kind, line(1, 0), line(2, 5))
    bill = "/api/sale/" + client.post(url, json=body).json()["billnum"]
    before = balances(server)
    headers = {"X-JXC-Client": "desktop-web"}
    excess = order("sale", line(1, 0), line(1, 0), line(1, 5))
    assert edit_bill(client, bill, json=excess, headers=headers).status_code == 409
    assert balances(server) == before
    split = order("sale", line(2, 5), line(0.7, 0), line(0.3, 0))
    assert edit_bill(client, bill, json=split, headers=headers).json()["total"] == 10
    assert balances(server)[:3] == before[:3]


@pytest.mark.parametrize("bad", [dict(request_id=""), dict(request_id="two words"), dict(request_id="x" * 129),
                                 dict(mdate="2026-02-29"), dict(mdate=DAY + "extra")])
def test_bad_request_does_not_convert_or_consume_number(trade, bad):
    client, server = trade
    url, body = make(client, "quote")
    assert client.post(url, json=body | bad).status_code in (400, 422)
    if "mdate" in bad:
        assert client.post("/api/quote", json=order("sale", **bad)).status_code == 400
    assert scalar(server, "SELECT status FROM quote_orders") == "待下单"
    assert not scalar(server, "SELECT count(*) FROM production_sequences WHERE series LIKE 'XS%'")
    assert not scalar(server, "SELECT count(*) FROM trade_requests")
    client.post(url, json=body).raise_for_status()


@pytest.mark.parametrize("kind", SOURCES)
def test_conversion_rechecks_both_menus_and_actor(trade, kind, monkeypatch):
    client, server = trade
    uid, web, phone = account(client, server, "clerk")
    url, body = make(client, kind)
    other = make(client, kind)[1] | dict(request_id="other")
    stale = server._web_account("clerk")
    source = "quote" if kind == "quote" else kind + "_order"
    query = {"quote": "q_xs_quote", "sale": "q_xs_order", "purchase": "q_cg_order"}[kind]
    bill_query = "q_cg_in" if kind == "purchase" else "q_xs_out"

    def revoke(page):
        client.put(f"/api/users/{uid}/perms", json=dict(perms={"menu:" + page: False})).raise_for_status()

    revoke(bill_query)
    # 允许录入但不能查询目标单的操作员，仍可完成第一次转单。
    num = client.post(url, json=body, headers=phone).json()["billnum"]
    for page in (bill_query, source, query, target(kind)):
        revoke(page)
        for headers in (web, phone):
            for r in (lookup(client, kind, body, headers), client.post(url, json=body, headers=headers)):
                assert r.status_code == 403 and num not in r.text
        if page != bill_query:
            with pytest.raises(HTTPException) as err:
                server._convert_order(kind, server.ToBillReq(**other), stale)
            assert err.value.status_code == 403
    monkeypatch.setattr(server, "auth", lambda token: stale)
    with pytest.raises(HTTPException) as err:
        server.order_receipt(kind, body["request_id"])
    assert err.value.status_code == 403
    assert scalar(server, "SELECT count(*) FROM order_links") == 1
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1


@pytest.mark.parametrize("kind", ["sale", "quote"])
def test_contact_scope_matches_list_detail_queue_reports_and_receipts(trade, kind, tmp_path, monkeypatch):
    client, server = trade
    monkeypatch.setitem(sys.modules, "server", server)
    monkeypatch.setattr(server._backup_tasks, "EXPORT_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_rq_queue", lambda: None)
    _, web, phone = account(client, server, "clerk")
    post(client, "customers", name="D")
    url, body = make(client, kind)
    num = client.post(url, json=body, headers=phone).json()["billnum"]
    make(client, kind)
    path = url.rsplit("/", 1)[0]
    visible = client.post(path, json=order("sale", customer="D", partner="D")).json()["num"]
    report = "sale_quote" if kind == "quote" else "sale_order"
    key = "quote" if kind == "quote" else "sale_order"
    job = client.post("/api/jobs/export", headers=web, json=dict(kind="report2:" + report)).json()
    link = "/api/jobs/" + job["job_id"] + "/download"
    assert client.get(link, headers=web).status_code == 200
    post(client, "custauth", username="clerk", customers=["D"])
    for headers in (web, phone):
        assert [r["num"] for r in client.get(path, headers=headers).json()] == [visible]
        assert client.get(path + "/" + body["num"], headers=headers).status_code == 404
        assert client.get(path + "/" + visible, headers=headers).is_success
        for r in (lookup(client, kind, body, headers), client.post(url, json=body, headers=headers)):
            assert r.status_code == 403 and num not in r.text
    queue = client.get("/api/mobile/queue", headers=phone).json()
    assert [r["count"] for r in queue if r["key"] == key] == [1]
    rows = client.get("/api/report2/" + report, headers=web, params=dict(d1=DAY, d2=DAY)).json()["rows"]
    assert [row["单号"] for row in rows] == [visible]
    assert client.get(link, headers=web).status_code == 404
    file = client.get("/api/export/" + report, headers=web)
    with closing(openpyxl.load_workbook(BytesIO(file.content), read_only=True)) as book:
        header, row = book.active.values
        assert row[header.index("单号")] == visible
    post(client, "custauth", username="clerk", customers=["C"])
    assert lookup(client, kind, body, web).json()["billnum"] == num


@pytest.mark.parametrize("kind", SOURCES)
def test_invalid_source_stock_identity_does_not_consume_conversion(trade, kind):
    client, server = trade
    url, body = make(client, kind)
    head, detail = server.order_flow.tables(kind)
    before = balances(server)
    for table, field in ((head, "wid"), (detail, "pid")):
        with closing(server.db()) as c:
            c.execute(f"UPDATE {table} SET {field}=-1 WHERE num=?", (body["num"],))
            c.commit()
        result = client.post(url, json=body)
        assert result.status_code == 409 and "编号异常" in result.text
        assert balances(server) == before
        assert not scalar(server, "SELECT count(*) FROM trade_requests")
        assert not scalar(server, "SELECT count(*) FROM order_links")
        assert scalar(server, f"SELECT status FROM {head}") == server.order_flow.STATES[kind][0]
        with closing(server.db()) as c:
            c.execute(f"UPDATE {table} SET {field}=1 WHERE num=?", (body["num"],))
            c.commit()
    assert client.post(url, json=body).json()["billnum"]


@pytest.mark.parametrize("kind", SOURCES)
def test_wrong_source_line_subtotals_block_even_if_sum_is_unchanged(trade, kind):
    client, server = trade
    url, body = make(client, kind, line(1, 3), line(1, 5))
    table = "quote_order_items" if kind == "quote" else kind + "_porder_items"
    with closing(server.db()) as c:
        c.execute(f"UPDATE {table} SET total=4")
        c.commit()
    assert client.post(url, json=body).status_code == 409
    assert balances(server)[:4] == (10, 0, 0, 0)
    assert not scalar(server, "SELECT count(*) FROM trade_requests")


@pytest.mark.parametrize("damage", ["DELETE FROM order_links", "UPDATE quote_orders SET status='待下单'",
                                    "UPDATE sale_items SET qty=1", "UPDATE quote_order_items SET price=4"])
def test_inconsistent_link_or_lines_do_not_confirm_or_reverse(trade, damage):
    client, server = trade
    url, body = make(client, "quote")
    num = client.post(url, json=body).json()["billnum"]
    before = balances(server)
    with closing(server.db()) as c:
        c.execute(damage)
        c.commit()
    assert lookup(client, "quote", body).status_code == 409
    assert client.post(url, json=body).status_code == 409
    assert delete_bill(client, "/api/sale/" + num).status_code == 409
    assert edit_bill(client, "/api/sale/" + num, json=order("sale")).status_code == 409
    assert before == balances(server)


def test_failed_purchase_reversal_does_not_reopen_source_or_lose_receipt(trade):
    client, server = trade
    url, body = make(client, "purchase")
    num = client.post(url, json=body).json()["billnum"]
    post(client, "sale", **order("sale", line(12)))
    before = balances(server)
    assert delete_bill(client, "/api/purchase/" + num).status_code == 409
    assert scalar(server, "SELECT status FROM purchase_porders") == "已入库"
    assert lookup(client, "purchase", body).json()["billnum"] == num
    assert client.post(url, json=body).json()["replayed"]
    assert balances(server) == before


@pytest.mark.parametrize("kind", SOURCES)
def test_competing_operators_and_different_requests_post_once(trade, kind):
    client, server = trade
    _, _, phone = account(client, server, "clerk")
    url, body = make(client, kind)
    responses = race(lambda: client.post(url, json=body),
                     lambda: client.post(url, headers=phone, json=body | dict(request_id="second")))
    assert sorted(r.status_code for r in responses) == [200, 409]
    assert scalar(server, "SELECT count(*) FROM trade_requests") == 1
    assert scalar(server, "SELECT count(*) FROM stock_moves") == 1
    num = scalar(server, "SELECT bill_num FROM order_links")
    review(client, f"{target(kind)}/{num}")
    assert client.delete(f"/api/{target(kind)}/{num}").status_code == 409
    review(client, f"{target(kind)}/{num}", "reverse")
    delete_bill(client, f"/api/mobile/document/{target(kind)}/{num}", headers=phone).raise_for_status()
    assert balances(server)[:4] == (10, 0, 0, 0)


@pytest.mark.parametrize("committed", [False, True])
def test_interruption_does_not_split_posting_and_receipt(trade, tmp_path, committed):
    client, server = trade
    url, body = make(client, "sale")
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(tmp_path / "exports"), REDIS_URL="", JXC_SQLITE_REUSE="0",
               JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")
    code = """
import json, os, sys, dbcompat
dbcompat.SQLITE_PATH = os.environ["SQL_PATH"]
import server
commit = dbcompat.Conn.commit
def interrupt(c):
    row = c.execute("SELECT billnum FROM trade_requests WHERE kind='conversion'").fetchone()
    if not row:
        return commit(c)
    assert c.execute("SELECT bill_num FROM order_links").fetchone()[0] == row[0]
    assert c.execute("SELECT qty FROM stock").fetchone()[0] == 8
    if sys.argv[2] == 'after':
        commit(c)
    os._exit(88)
dbcompat.Conn.commit = interrupt
server.auth = lambda token: server._web_account("admin")
server.porder_sale_tobill(server.ToBillReq(**json.loads(sys.argv[1])))
"""
    proc = subprocess.run([sys.executable, "-B", "-c", code, json.dumps(body), "after" if committed else "before"],
                          cwd=Path(server.__file__).parent, env=env, timeout=60)
    assert proc.returncode == 88
    assert lookup(client, "sale", body).status_code == (200 if committed else 404)
    assert scalar(server, "SELECT status FROM sale_porders") == ("已出库" if committed else "待出库")
    assert balances(server)[:4] == ((8, 10, 0, 1) if committed else (10, 0, 0, 0))
    assert client.post(url, json=body).json().get("replayed", False) is committed
    assert balances(server)[:4] == (8, 10, 0, 1)
