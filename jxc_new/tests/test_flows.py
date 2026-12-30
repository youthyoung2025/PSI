"""Same black-box checks for both branches. Each test uses a different temporary database."""
from contextlib import closing
from datetime import date
import pytest
from conftest import adjustment_headers, count_body, misc_headers, production_headers, production_review

DAY = date.today().isoformat()
OK = {"status": "已审核"}
UNDO = {"status": "待审核"}


def send(client, path, **body):
    if path == "check":
        body = count_body(client, body)
    url = "/api/" + path
    headers = production_headers(client, url) if path.startswith('production/') and path.endswith('/audit') else {}
    if path.startswith(('misc/', 'miscq/')) and path.endswith('/audit'):
        headers = misc_headers(client, url)
    if path.startswith('stock/adj'):
        headers = adjustment_headers(client, body)
    resp = client.post(url, json=body, headers=headers)
    assert resp.is_success, (path, resp.status_code, resp.text[:250])
    return resp.json()


def scalar(server, sql, *args):
    with closing(server.db()) as c:
        return c.execute(sql, args).fetchone()[0]


def qty(server, pid=1, wid=1):
    return scalar(server, "SELECT COALESCE(SUM(qty),0) FROM stock WHERE pid=? AND wid=?", pid, wid)


def line(q, pid=1, price=5):
    return dict(pid=pid, qty=q, price=price)


def buy(client, q, price=5, pid=2, day=DAY):
    return send(client, "purchase", supplier="S", wid=1, mdate=day, items=[line(q, pid, price)])["num"]


def issue(client, *lines, day=DAY):
    return send(client, "production/out_batch", dept="3", receiver="Tester", wid=1,
                items=list(lines), mdate=day)["num"]


def audit(client, num):
    return send(client, f"production/{num}/audit", **OK)


def warehouses(server):
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.commit()


def move(q=4, pid=2):
    return dict(wid_from=1, wid_to=2, mdate=DAY, items=[line(q, pid)])


def test_disallow_negative_adjustment(app):
    client, server = app
    body = dict(pid=1, wid=1, mode="add", value=-11)
    r = client.post("/api/stock/adjust", json=body, headers=adjustment_headers(client, body))
    assert (r.status_code, qty(server)) == (400, 10)


def test_combine_outgoing_rows(app):
    client, server = app
    r = client.post("/api/misc/misc_out", json=dict(wid=1, mdate=DAY, items=[line(6), line(6)]))
    if r.is_success:
        url = "/api/misc/misc_out/" + r.json()["num"] + "/audit"
        r = client.post(url, json=OK, headers=misc_headers(client, url))
    assert (r.status_code, qty(server)) in [(400, 10), (409, 10), (422, 10)]


def test_misc_state_agrees_with_posting(app):
    client, server = app
    n = send(client, "misc/misc_out", wid=1, mdate=DAY, items=[line(3)])["num"]
    send(client, f"miscq/{n}/audit", **OK)
    flag = scalar(server, "SELECT stock_applied FROM misc_stock WHERE num=?", n)
    state = scalar(server, "SELECT audit FROM misc_stock WHERE num=?", n)
    assert (state, flag, qty(server)) == ("已审核", 1, 7)


def test_closed_month_transfer(app):
    client, server = app
    warehouses(server)
    send(client, "month_close/" + DAY[:7])
    r = client.post("/api/transfer", json=move(4, 1))
    assert (r.status_code, qty(server), qty(server, 1, 2)) == (409, 10, 0)


def test_approved_transfer_cannot_be_deleted(app):
    client, server = app
    warehouses(server)
    buy(client, 10)
    n = send(client, "transfer", **move())["num"]
    send(client, "miscq/" + n + "/audit", **OK)
    r = client.delete("/api/miscq/" + n)
    assert (r.status_code, qty(server, 2), qty(server, 2, 2)) == (409, 6, 4)


def test_transfer_value(app):
    client, server = app
    warehouses(server)
    send(client, "cost_method", method="moving")
    buy(client, 10, 12)
    before = client.get("/api/cost/valuation").json()["total"]
    assert before == 120
    send(client, "transfer", **move())
    after = client.get("/api/cost/valuation").json()["total"]
    sale = send(client, "sale", wid=2, customer="C", mdate=DAY, items=[line(1, 2, 15)])["num"]
    cost = scalar(server, "SELECT cost FROM sale_items WHERE num=?", sale)
    assert (before, after, cost) == (120, 120, 12)


@pytest.mark.parametrize("flow", ["issue", "check", "purchase_return"])
def test_fifo_after_stock_operation(app, flow):
    client, server = app
    send(client, "cost_method", method="fifo")
    buy(client, 10)
    if flow == "issue":
        audit(client, issue(client, line(4, 2)))
    elif flow == "check":
        send(client, "check", wid=1, mdate=DAY, items=[line(6, 2)])
    else:
        send(client, "purchase_return", wid=1, partner="S", mdate=DAY, items=[line(4, 2)])
    remaining = [scalar(server, f"SELECT SUM(qty_remain) FROM {t} WHERE pid=2")
                 for t in ("inv_batches", "cost_layers")]
    assert [qty(server, 2), *remaining] == [6, 6, 6]


def test_fifo_issue_changes_next_sale_cost(app):
    client, server = app
    send(client, "cost_method", method="fifo")
    buy(client, 10, 5)
    buy(client, 10, 9)
    audit(client, issue(client, line(10, 2)))
    sale = send(client, "sale", wid=1, mdate=DAY, customer="C", items=[line(1, 2, 15)])["num"]
    assert (qty(server, 2), scalar(server, "SELECT cost FROM sale_items WHERE num=?", sale)) == (9, 9)


def test_issue_reversal_requires_original_movement(app):
    client, server = app
    n = issue(client, line(2))
    audit(client, n)
    assert qty(server) == 8
    with closing(server.db()) as c:
        c.execute("DELETE FROM stock_moves WHERE billnum=?", (n,))
        c.commit()
    r = production_review(client, n, "待审核")
    assert (r.status_code, qty(server)) == (409, 8)


def test_backdated_issue(app):
    client, server = app
    n = issue(client, line(2), day="2024-11-30")
    audit(client, n)
    posted = scalar(server, "SELECT mdate FROM stock_moves WHERE billnum=?", n)
    assert posted[:10] == "2024-11-30"


def test_decimal_split_issue(app):
    client, server = app
    buy(client, 0.3)
    r = client.post("/api/production/out_batch", json=dict(mdate=DAY, wid=1, dept="3",
                    receiver="Tester", items=[line(0.1, 2), line(0.2, 2)]))
    if r.is_success:
        r = production_review(client, r.json()["num"])
    assert (r.status_code, qty(server, 2)) == (200, 0)


def test_issued_material_then_stock_count(app):
    client, server = app
    send(client, "cost_method", method="fifo")
    buy(client, 10)
    audit(client, issue(client, line(4, 2)))
    r = client.post("/api/check", json=count_body(client, dict(mdate=DAY, wid=1, items=[line(6, 2)])))
    assert (r.status_code, qty(server, 2)) == (200, 6), r.text


def test_receipt_not_double_consumed(app):
    client, server = app
    send(client, "bom", pid=2, mid=1, qty=2)
    plan = send(client, "matplan", pid=2, wid=1, qty=1, mdate=DAY)["num"]
    n = send(client, "matplan/toling", num=plan, dept="3", receiver="Tester", mdate=DAY)["num"]
    audit(client, n)
    doc = send(client, "production/in_batch", wid=1, plan_num=plan, mdate=DAY, items=[line(1, 2)])["num"]
    audit(client, doc)
    audit(client, doc)
    assert (qty(server), qty(server, 2)) == (8, 1)
    send(client, "production/" + doc + "/audit", **UNDO)
    send(client, "production/" + n + "/audit", **UNDO)
    assert (qty(server), qty(server, 2)) == (10, 0)


def valuation(client):
    return client.get('/api/cost/valuation').json()['total']


def layers(server):
    with closing(server.db()) as c:
        return [[tuple(r) for r in c.execute(f"SELECT * FROM {table} ORDER BY id")]
                for table in ('inv_batches', 'cost_layers')]


@pytest.mark.parametrize('method', ['moving', 'fifo'])
@pytest.mark.parametrize('kind', ['issue', 'misc_out'])
def test_outgoing_roundtrip_across_batches(app, method, kind):
    client, server = app
    send(client, 'cost_method', method=method)
    buy(client, 4, 5)
    buy(client, 6, 10)
    before = layers(server)
    items = [line(2, 2), line(3, 2)]
    if kind == 'issue':
        n = issue(client, *items)
        url = f'production/{n}/audit'
    else:
        n = send(client, 'misc/misc_out', wid=1, mdate=DAY, items=items)['num']
        url = f'miscq/{n}/audit'
    send(client, url, **OK)
    send(client, url, **OK)
    assert qty(server, 2) == 5
    assert valuation(client) == (50 if method == 'fifo' else 40)
    assert scalar(server, "SELECT SUM(qty_remain) FROM inv_batches WHERE pid=2") == 5
    if kind == 'misc_out':
        assert client.delete('/api/miscq/' + n).status_code == 409
        url = f'misc/misc_out/{n}/audit'
    send(client, url, **UNDO)
    send(client, url, **UNDO)
    assert (qty(server, 2), valuation(client), layers(server)) == (10, 80, before)
    for table in ('inventory_reversals', 'stock_moves', 'cost_moves', 'batch_moves'):
        assert not scalar(server, f"SELECT COUNT(*) FROM {table} WHERE billnum=?", n)


@pytest.mark.parametrize('damage', [
    "DELETE FROM inventory_reversals WHERE billnum=?",
    "UPDATE inventory_reversals SET state='{}' WHERE billnum=?",
    "UPDATE stock_moves SET qty=1 WHERE billnum=?",
    "DELETE FROM batch_moves WHERE billnum=?",
    "DELETE FROM cost_moves WHERE billnum=?",
])
def test_damaged_issue_does_not_restore_stock(app, damage):
    client, server = app
    send(client, 'cost_method', method='fifo')
    buy(client, 10, 12)
    n = issue(client, line(2, 2))
    audit(client, n)
    with closing(server.db()) as c:
        c.execute(damage, (n,))
        c.commit()
    r = production_review(client, n, "待审核")
    assert r.status_code == 409
    assert scalar(server, 'SELECT audit FROM productions WHERE num=?', n) == '已审核'
    assert (qty(server, 2), valuation(client)) == (8, 96)


def test_closed_period_blocks_production_and_misc(app):
    client, server = app
    a = issue(client, line(2))
    audit(client, a)
    b = issue(client, line(3))
    n = send(client, 'misc/misc_out', wid=1, mdate=DAY, items=[line(3)])['num']
    send(client, 'month_close/' + DAY[:7])
    for path, status in [(f'production/{a}', UNDO), (f'production/{b}', OK),
                         (f'miscq/{n}', OK), (f'misc/misc_out/{n}', OK)]:
        assert client.post(f'/api/{path}/audit', json=status).status_code == 409
    assert client.delete('/api/production/' + b).status_code == 409
    assert qty(server) == 8


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_material_return_uses_issued_cost_and_reverses(app, method):
    client, server = app
    send(client, 'cost_method', method=method)
    buy(client, 10, 5)
    buy(client, 10, 9)
    send(client, 'bom', pid=1, mid=2, qty=10)
    plan = send(client, 'matplan', pid=1, wid=1, qty=1, mdate=DAY)['num']
    n = send(client, 'matplan/toling', num=plan, dept='3', receiver='Tester', mdate=DAY)['num']
    audit(client, n)
    before = layers(server)
    body = dict(wid=1, plan_num=plan, mdate=DAY, items=[line(2, 2, 99)])
    ret = send(client, 'misc/scrt', **body)['num']
    assert (qty(server, 2), valuation(client)) == (12, 100 if method == 'fifo' else 84)
    body['items'] = [line(11, 2)]
    assert client.put('/api/misc/scrt/' + ret, json=body).status_code == 409
    assert (qty(server, 2), valuation(client)) == (12, 100 if method == 'fifo' else 84)
    client.delete('/api/misc/scrt/' + ret).raise_for_status()
    assert layers(server) == before
    send(client, f'production/{n}/audit', **UNDO)
    assert (qty(server, 2), valuation(client)) == (20, 140)


def test_misc_in_cannot_reverse_consumed_stock(app):
    client, server = app
    n = send(client, 'misc/misc_in', wid=1, mdate=DAY, items=[line(3, 2), line(3, 2)])['num']
    send(client, f'miscq/{n}/audit', **OK)
    assert (qty(server, 2), valuation(client)) == (6, 30)
    audit(client, issue(client, line(2, 2)))
    url = f'/api/miscq/{n}/audit'
    assert client.post(url, json=UNDO, headers=misc_headers(client, url)).status_code == 400
    assert (qty(server, 2), valuation(client)) == (4, 20)


def test_pending_issue_with_residual_move_cannot_post_or_delete(app):
    client, server = app
    n = issue(client, line(2))
    with closing(server.db()) as c:
        c.execute("INSERT INTO stock_moves(billnum,pid,wid,qty,direction) VALUES(?,1,1,2,-1)", (n,))
        c.commit()
    assert production_review(client, n).status_code == 409
    url = '/api/production/' + n
    assert client.delete(url, headers=production_headers(client, url)).status_code == 409
    assert qty(server) == 10


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_transfer_unbatched_opening_then_issue_and_undo(app, method):
    client, server = app
    warehouses(server)
    send(client, 'cost_method', method=method)
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET cost=7 WHERE pid=1")
        c.commit()
    transfer = send(client, 'transfer', **move(4, 1))['num']
    n = send(client, 'production/out_batch', wid=2, dept='3', receiver='Tester', mdate=DAY,
             items=[line(1)])['num']
    audit(client, n)
    assert (qty(server, 1, 2), valuation(client)) == (3, 63)
    send(client, f'production/{n}/audit', **UNDO)
    client.delete('/api/miscq/' + transfer).raise_for_status()
    assert (qty(server), qty(server, 1, 2), valuation(client)) == (10, 0, 70)


def test_fifo_new_inbound_does_not_reprice_opening(app):
    client, server = app
    send(client, 'cost_method', method='fifo')
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET cost=7 WHERE pid=1")
        c.commit()
    n = send(client, 'misc/misc_in', wid=1, mdate=DAY, items=[line(2, 1, 10)])['num']
    send(client, f'miscq/{n}/audit', **OK)
    assert valuation(client) == 90
    send(client, f'miscq/{n}/audit', **UNDO)
    assert valuation(client) == 70


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_290_opening_requires_cost_review_then_issue_and_reverse(app, method):
    client, server = app
    send(client, 'cost_method', method=method)
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET price=7,cost=0 WHERE pid=1")
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator) "
                  "VALUES('QC1','期初库存',1,1,10,7,1,'系统')")
        c.execute("UPDATE schema_migrations SET name='生产领料请求去重及近期单据查询' WHERE version=27")
        c.execute("DELETE FROM schema_migrations WHERE version=32")
        c.commit()
    assert server.migrations.apply_all() == [32]
    assert server.migrations.apply_all() == []
    assert valuation(client) == 0 and layers(server) == [[], []]
    n = issue(client, line(2))
    response = production_review(client, n)
    assert response.status_code == 409 and '期初' in response.text
    assert qty(server) == 10
    send(client, 'stock/adjcost', pid=1, wid=1, cost=7)
    audit(client, n)
    assert (qty(server), valuation(client)) == (8, 56)
    send(client, f'production/{n}/audit', **UNDO)
    assert (qty(server), valuation(client), layers(server)) == (10, 70, [[], []])


def test_missing_new_opening_batch_is_not_legacy(app):
    client, server = app
    pid = send(client, 'products', code='C', name='New', pym='N', sort='原料', unit='件',
               init_wid=1, init_qty=10, init_price=7)['id']
    with closing(server.db()) as c:
        c.execute("DELETE FROM inv_batches WHERE pid=?", (pid,))
        c.commit()
    n = issue(client, line(2, pid))
    assert production_review(client, n).status_code == 409
    assert qty(server, pid) == 10


def test_verified_quantity_ledger_and_new_batch_checks(app):
    client, server = app
    with closing(server.db()) as c:
        c.executemany("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,legacy_opening) "
                      "VALUES(?,?,1,1,?,0,?,2)", [('OLD1','其它入库',13,1), ('OLD2','生产领料',3,-1)])
        c.commit()
    n = issue(client, line(2))
    audit(client, n)
    assert qty(server) == 8
    send(client, f'production/{n}/audit', **UNDO)
    assert qty(server) == 10
    new = send(client, 'misc/misc_in', wid=1, mdate=DAY, items=[line(2, 1, 7)])['num']
    send(client, f'miscq/{new}/audit', **OK)
    audit(client, n)
    send(client, f'production/{n}/audit', **UNDO)
    assert qty(server) == 12
    with closing(server.db()) as c:
        c.execute("UPDATE inv_batches SET qty_remain=1 WHERE billnum=?", (new,))
        c.commit()
    assert production_review(client, n).status_code == 409
    with closing(server.db()) as c:
        c.execute("DELETE FROM inv_batches WHERE billnum=?", (new,))
        c.commit()
    assert production_review(client, n).status_code == 409
    assert qty(server) == 12


def test_unverified_old_receipts_still_block_issue(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction) "
                  "VALUES('OLD','其它入库',1,1,10,0,1)")
        c.commit()
    n = issue(client, line(1))
    assert production_review(client, n).status_code == 409
    assert qty(server) == 10
