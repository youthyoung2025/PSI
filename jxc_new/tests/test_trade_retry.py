"""A lost trade response must not cause another stock or bank posting."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Barrier, Event

import pytest

from test_production_permissions import account
from test_workflows import MONTH, delete_bill, edit_bill, identity, line, order, post, review, scalar, trade


@pytest.mark.parametrize("kind,party,sign", [("sale", "customers", 1), ("purchase", "suppliers", -1)])
def test_trade_receipt_recovers_lost_response_once(trade, kind, party, sign):
    client, server = trade
    with closing(server.db()) as c:
        c.execute("UPDATE bank_accounts SET balance=100 WHERE name='现金账户'")
        c.commit()
    body = order(kind, line(2), paid=5, pay_account="现金账户", request_id="receipt")
    first = post(client, kind, **body)
    retry = post(client, kind, **body)
    saved = (
        scalar(server, f"SELECT count(*) FROM {kind}_orders"),
        scalar(server, "SELECT qty FROM stock"),
        scalar(server, f"SELECT money FROM {party}"),
        scalar(server, "SELECT balance FROM bank_accounts WHERE name='现金账户'"),
        scalar(server, "SELECT count(*) FROM bank_bills"),
        scalar(server, "SELECT count(*) FROM stock_moves"),
    )
    assert saved == (1, 10 - 2 * sign, 15, 100 + 5 * sign, 1, 1)
    assert retry == dict(first, replayed=True, audit="待审核")
    assert client.post("/api/" + kind, json=body | dict(paid=6)).status_code == 409
    assert post(client, kind, **body)["num"] == first["num"]
    assert scalar(server, f"SELECT money FROM {party}") == 15


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_trade_retry_races_across_mobile_and_desktop(trade, kind):
    client, server = trade
    _, web, phone = account(client, server, "counter")
    body = order(kind, line(2), request_id="same-submit")
    start = Barrier(2)

    def save(headers):
        start.wait(timeout=15)
        result = client.post("/api/" + kind, json=body, headers=headers)
        result.raise_for_status()
        return result.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(save, (web, phone))
    assert a["num"] == b["num"]
    assert sorted(x.get("replayed", False) for x in (a, b)) == [False, True]
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT qty FROM stock") == (12 if kind == "purchase" else 8)
    assert scalar(server, "SELECT last_seq FROM production_sequences") == 1


def test_interleaved_purchase_and_sale_retries_only_number_posted_bills(trade):
    client, server = trade
    actors = [identity(client, "A"), identity(client, "B"), None]
    jobs = [(kind, actor) for actor in actors for kind in ("sale", "purchase")]
    start = Barrier(len(jobs))

    def save(job):
        kind, headers = job
        payload = order(kind, line(1, 10 if kind == "sale" else 5), request_id="one")
        start.wait(20)
        result = client.post("/api/" + kind, headers=headers, json=payload)
        assert result.status_code == 200, result.text
        return result.json()

    with ThreadPoolExecutor(len(jobs)) as pool:
        first = list(pool.map(save, jobs))
        retried = list(pool.map(save, jobs))
    assert len({r["num"] for r in first}) == 6
    assert all(not r.get("replayed") for r in first)
    assert all(r["replayed"] and r["num"] == old["num"] for old, r in zip(first, retried, strict=True))
    assert scalar(server, "SELECT SUM(last_seq) FROM production_sequences") == 6
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 6
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 6
    assert scalar(server, "SELECT qty FROM stock") == 10
    assert scalar(server, "SELECT money FROM customers") == 30
    assert scalar(server, "SELECT money FROM suppliers") == 15


def test_contended_stock_rejections_leave_no_numbers_or_receipts(trade):
    client, server = trade
    actors = [identity(client, "A"), identity(client, "B"), None]
    start = Barrier(8)

    def sell(i):
        start.wait(20)
        body = order("sale", line(2), request_id=f"sale-{i}")
        return client.post("/api/sale", headers=actors[i % len(actors)], json=body)

    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(sell, range(8)))
    assert sorted(r.status_code for r in results) == [200] * 5 + [400] * 3
    assert all("库存不足" in r.text for r in results if r.status_code == 400)
    assert len({r.json()["num"] for r in results if r.is_success}) == 5
    assert scalar(server, "SELECT SUM(last_seq) FROM production_sequences") == 5
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 5
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 5
    assert scalar(server, "SELECT qty FROM stock") == 0
    assert scalar(server, "SELECT money FROM customers") == 100


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_trade_request_identifies_attempt_not_content(trade, kind):
    client, server = trade
    a, b = (identity(client, name) for name in ("A", "B"))
    url = "/api/" + kind
    body = order(kind, request_id="first")
    assert client.post(url, headers=a, json=body | dict(paid=1, pay_account="unknown")).status_code == 400
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 0
    assert scalar(server, "SELECT COUNT(*) FROM production_sequences") == 0
    attempts = [(a, body), (b, body), (a, body | dict(request_id="second")),
                (a, order(kind)), (a, order(kind))]
    numbers = [client.post(url, headers=h, json=data).json()["num"] for h, data in attempts]
    assert len(set(numbers)) == len(attempts)
    assert client.post(url, headers=a, json=body).json()["num"] == numbers[0]
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 5
    assert scalar(server, "SELECT last_seq FROM production_sequences") == 5


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_trade_retry_cannot_recreate_or_overwrite_changed_bill(trade, kind):
    client, server = trade
    body = order(kind, request_id="already-posted")
    url = "/api/" + kind
    num = post(client, kind, **body)["num"]
    detail = url + "/" + num
    edit_bill(client, detail, json=order(kind, line(3))).raise_for_status()
    assert client.post(url, json=body).status_code == 409
    assert scalar(server, f"SELECT total FROM {kind}_orders") == 30
    delete_bill(client, detail).raise_for_status()
    assert client.post(url, json=body).status_code == 409
    other = body | dict(request_id="second")
    delete_bill(client, url + "/" + post(client, kind, **other)["num"]).raise_for_status()
    assert client.post(url, json=other).status_code == 409
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 0
    assert scalar(server, "SELECT qty FROM stock") == 10


def test_trade_receipt_rechecks_access_and_freezes_auto_price(trade):
    client, server = trade
    uid, web, phone = account(client, server, "counter")
    post(client, "customers", name="D")
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_sale=7 WHERE id=1")
        c.commit()
    body = order("sale", line(1, 0), request_id="auto-price")
    url = "/api/sale"
    first = client.post(url, json=body, headers=web).json()
    assert first["total"] == 7
    with closing(server.db()) as c:
        c.execute("UPDATE products SET price_sale=11 WHERE id=1")
        c.commit()
    post(client, "custauth", username="counter", customers=["D"])
    assert client.post(url, json=body, headers=phone).status_code == 403
    post(client, "custauth", username="counter", customers=["C"])
    path = f"/api/users/{uid}/perms"
    client.put(path, json={"perms": {"menu:sale": False}}).raise_for_status()
    assert client.post(url, json=body, headers=web).status_code == 403
    client.put(path, json={"perms": {}}).raise_for_status()
    assert client.post(url, json=body, headers=phone).json() == dict(first, replayed=True, audit="待审核")
    assert scalar(server, "SELECT money FROM customers WHERE name='C'") == 7


def test_trade_request_rejects_malformed_ids_and_separates_kinds(trade):
    client, server = trade
    for key in ("", " key", "key ", "x\0y", "x" * 129, 123, None):
        assert client.post("/api/sale", json=order("sale", request_id=key)).status_code in (400, 422)
    for kind in ("purchase", "sale"):
        body = order(kind, request_id="shared")
        first = post(client, kind, **body)
        assert post(client, kind, **body) == dict(first, replayed=True, audit="待审核")
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 2


@pytest.mark.parametrize("kind,menu", [("sale", "q_xs_out"), ("purchase", "q_cg_in")])
def test_trade_receipt_lookup_is_read_only_and_personal(trade, kind, menu):
    client, server = trade
    uid, web, phone = account(client, server, "counter")
    body = order(kind, request_id="check-me")
    url = "/api/" + kind
    lookup = "/api/trade-receipt/" + kind + "?request_id=check-me"
    assert client.get(lookup, headers=web).status_code == 404
    first = client.post(url, json=body, headers=phone).json()
    detail = url + "/" + first["num"]
    assert client.get(lookup).status_code == 404
    assert edit_bill(client, detail, json=order(kind, line(-1))).status_code == 400
    for headers in (web, phone):
        assert client.get(lookup, headers=headers).json() == dict(
            first, request_id="check-me", replayed=True, audit="待审核")
    review(client, f"{kind}/{first['num']}")
    assert client.get(lookup, headers=web).json()["audit"] == "已审核"
    assert client.post(url, json=body, headers=phone).json()["audit"] == "已审核"
    review(client, f"{kind}/{first['num']}", "reverse")
    path = f"/api/users/{uid}/perms"
    for denied in (menu, kind):
        client.put(path, json={"perms": {"menu:" + denied: False}}).raise_for_status()
        for headers in (web, phone):
            assert client.get(lookup, headers=headers).status_code == 403
            assert client.post(url, headers=headers, json=body).status_code == 403
    client.put(path, json={"perms": {}}).raise_for_status()
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    delete_bill(client, detail).raise_for_status()
    assert client.get(lookup, headers=phone).status_code == 409
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 0


def test_trade_receipt_migration_keeps_existing_orders(trade):
    client, server = trade
    first = post(client, "sale", **order("sale"))
    with closing(server.db()) as c:
        c.execute("DROP TABLE trade_requests")
        c.execute("DELETE FROM schema_migrations WHERE version=34")
        c.commit()
    assert client.get("/api/health").status_code == 503
    assert server.migrations.apply_all() == [34]
    assert server.migrations.apply_all() == []
    assert client.get("/api/health").status_code == 200
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 0
    assert scalar(server, "SELECT num FROM sale_orders") == first["num"]
    assert scalar(server, "SELECT qty FROM stock") == 9


@pytest.mark.parametrize("kind", ["purchase", "sale", "purchase_return", "sale_return"])
@pytest.mark.parametrize("committed", [False, True])
def test_trade_receipt_survives_process_interruption(trade, tmp_path, kind, committed):
    client, server = trade
    body = order(kind, line(2), request_id="interrupted")
    if kind.endswith("_return"):
        del body["supplier"]
        body["partner"] = "C" if kind == "sale_return" else "S"
    env = dict(os.environ, SQL_PATH=str(tmp_path / "test.db"), BACKUP_DIR=str(tmp_path / "backups"),
               EXPORT_DIR=str(tmp_path / "exports"), REDIS_URL="", JXC_SQLITE_REUSE="0",
               JXC_DB_DSN=server.dbcompat.DSN if server.dbcompat._PG else "")
    # 只中断临时子进程中已经写完单据与回执的交易。
    code = """
import json, os, sys, dbcompat
dbcompat.SQLITE_PATH = os.environ["SQL_PATH"]
import server
commit = dbcompat.Conn.commit
def interrupt(c):
    receipt = c.execute("SELECT billnum FROM trade_requests WHERE request_id='interrupted'").fetchone()
    if not receipt:
        return commit(c)
    assert c.execute("SELECT 1 FROM stock_moves WHERE billnum=?", (receipt[0],)).fetchone()
    if sys.argv[3] == 'after':
        commit(c)
    os._exit(88)
dbcompat.Conn.commit = interrupt
body = json.loads(sys.argv[2])
user = server._web_account("admin")
if sys.argv[1].endswith('_return'):
    prefix = 'XT' if sys.argv[1] == 'sale_return' else 'CT'
    server._posting.add(server.ReturnReq(**body), user, prefix, server._insert_return)
elif sys.argv[1] == 'sale':
    server._posting.add(server.SaleReq(**body), user, 'XS', server._insert_sale)
else:
    server._posting.add(server.PurchaseReq(**body), user, 'CG', server._insert_purchase)
"""
    process = subprocess.run([sys.executable, "-B", "-c", code, kind, json.dumps(body),
                              "after" if committed else "before"],
                             cwd=Path(server.__file__).parent, env=env, timeout=60)
    assert process.returncode == 88
    lookup = f"/api/trade-receipt/{kind}?request_id=interrupted"
    response = client.get(lookup)
    assert response.status_code == (200 if committed else 404)
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == int(committed)
    result = post(client, kind, **body)
    assert result.get("replayed", False) is committed
    if committed:
        assert response.json()["num"] == result["num"]
    assert client.get(lookup).json()["num"] == post(client, kind, **body)["num"] == result["num"]
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 1
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
    assert scalar(server, "SELECT qty FROM stock") == (12 if kind in ("purchase", "sale_return") else 8)
    if kind.endswith("_return"):
        party = "customers" if kind == "sale_return" else "suppliers"
        assert scalar(server, f"SELECT money FROM {party}") == -20
        assert scalar(server, "SELECT COUNT(*) FROM inventory_reversals") == 1


@pytest.mark.parametrize("kind", ["purchase", "sale"])
def test_trade_receipt_during_same_operators_queued_close(trade, monkeypatch, kind):
    client, server = trade
    body = order(kind, request_id="posted")
    first = post(client, kind, **body)
    operator = server._web_account("admin")
    locked, waiting = Event(), Event()
    acquire = server._period_lock

    def overlap(c, period, *, exclusive=False):
        if not exclusive:
            waiting.set()
        acquire(c, period, exclusive=exclusive)
        if exclusive:
            locked.set()
            if c._is_pg:
                # 月结已取得期间独占锁，等同一制单人申请共享锁，再让月结核对账号。
                assert waiting.wait(15)

    monkeypatch.setattr(server, "_period_lock", overlap)
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(server._close_period, MONTH, "admin", operator["id"], operator["job_epoch"], revision=0)
        assert locked.wait(15)
        denied = client.post("/api/" + kind, json=body | dict(request_id="new"))
        assert job.result(timeout=15)["ok"] == 1
    assert denied.status_code == 409 and "已结账" in denied.text
    assert post(client, kind, **body)["num"] == first["num"]
    assert scalar(server, "SELECT COUNT(*) FROM trade_requests") == 1
    assert scalar(server, "SELECT COUNT(*) FROM stock_moves") == 1
