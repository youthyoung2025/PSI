"""Production receipt reversals must undo the original posting exactly once."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest
from conftest import production_headers, production_review


def post(client, path, **body):
    response = client.post("/api/" + path, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def receipt(client, *items, wid=1, plan=''):
    return post(client, "production/in_batch", mdate=date.today().isoformat(), wid=wid,
                plan_num=plan,
                items=[dict(pid=p, qty=q) for p, q in (items or [(2, 1)])])["num"]


def audit(client, num, status="已审核"):
    production_review(client, num, status).raise_for_status()


def stocks(server, wid=1):
    with closing(server.db()) as c:
        return {r["pid"]: r["qty"] for r in c.execute("SELECT pid,qty FROM stock WHERE wid=?", (wid,))}


def moves(server, num):
    with closing(server.db()) as c:
        return [(r["pid"], r["wid"], r["qty"], r["direction"]) for r in c.execute(
            "SELECT * FROM stock_moves WHERE billnum=? ORDER BY id", (num,))]


def old_receipt(server, *, single=False, material=True):
    # Pre-upgrade SCR receipts posted both legs under the receipt number.
    with closing(server.db()) as c:
        num = 'SCR20261211001'
        c.execute("INSERT INTO productions(num,mdate,ptype,pid,wid,qty,audit,stock_applied) "
                  "VALUES (?,?,'生产入库',2,1,1,?,1)", (num, '2026-12-11', '待审核' if single else '已审核'))
        if material:
            c.execute("UPDATE stock SET qty=qty-2 WHERE pid=1 AND wid=1")
            c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,direction) VALUES (?,?,1,1,2,-1)",
                      (num, '生产领料' if single else '生产入库'))
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES(2,1,1)")
        c.execute("INSERT INTO stock_moves(billnum,btype,pid,wid,qty,direction) VALUES (?,'生产入库',2,1,1,1)", (num,))
        c.execute("UPDATE productions SET receipt_moves_hash=? WHERE num=?",
                  (server._receipt_hash(server._receipt_moves(c, num)), num))
        c.commit()
    return num


def issue_plan(client, qty=1, wid=1, pid=2):
    day = date.today().isoformat()
    plan = post(client, 'matplan', mdate=day, wid=wid, pid=pid, qty=qty)['num']
    issue = post(client, 'matplan/toling', mdate=day, num=plan)['num']
    audit(client, issue)
    return plan, issue


def test_changed_bom_and_reapproval(app):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    plan, issue = issue_plan(client)
    num = receipt(client, plan=plan)
    audit(client, num)
    assert stocks(server) == {1: 8, 2: 1}
    post(client, "bom", pid=2, mid=1, qty=5)
    audit(client, num, "待审核")
    assert stocks(server) == {1: 8, 2: 0}
    assert not moves(server, num)
    audit(client, num)
    assert stocks(server) == {1: 8, 2: 1}
    assert moves(server, num) == [(2, 1, 1, 1)]
    assert moves(server, issue) == [(1, 1, 2, -1)]


@pytest.mark.parametrize("change", ["replace", "remove", "add"])
def test_bom_membership_changes(app, change):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Replacement')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (3,1,20)")
        c.commit()
    if change != "add":
        post(client, "bom", pid=2, mid=1, qty=2)
    num = old_receipt(server, material=change != "add")
    if change != "add":
        bid = client.get("/api/bom/2").json()[0]["id"]
        assert client.delete(f"/api/bom/{bid}").is_success
    if change != "remove":
        post(client, "bom", pid=2, mid=3, qty=4)
    audit(client, num, "待审核")
    assert stocks(server) == {1: 10, 2: 0, 3: 20}


def test_multiline_shared_material_and_other_warehouse(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Product 2')")
        c.execute("INSERT INTO warehouses(name) VALUES ('Other')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,30)")
        c.commit()
    post(client, "bom", pid=2, mid=1, qty=1.5)
    post(client, "bom", pid=3, mid=1, qty=2)
    plan1, _ = issue_plan(client)
    other = receipt(client, plan=plan1)
    audit(client, other)
    plan2, _ = issue_plan(client, qty=1.5, wid=2)
    plan3, _ = issue_plan(client, qty=2, wid=2, pid=3)
    num = receipt(client, (2, 1), (2, 0.5), wid=2, plan=plan2)
    second = receipt(client, (3, 2), wid=2, plan=plan3)
    audit(client, second)
    audit(client, num)
    assert stocks(server, 2) == {1: 23.75, 2: 1.5, 3: 2}
    post(client, "bom", pid=2, mid=1, qty=3)
    audit(client, num, "待审核")
    audit(client, second, "待审核")
    assert stocks(server, 2) == {1: 23.75, 2: 0, 3: 0}
    assert stocks(server) == {1: 8.5, 2: 1}
    assert len(moves(server, other)) == 1


@pytest.mark.parametrize("action", ["audit", "edit", "delete"])
def test_single_receipt_legacy_material_type(app, action):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    num = old_receipt(server, single=True)
    assert stocks(server) == {1: 8, 2: 1}
    post(client, "bom", pid=2, mid=1, qty=5)
    url = f"/api/production/{num}"
    if action == "audit":
        audit(client, num)
        audit(client, num, "待审核")
    elif action == "edit":
        plan = post(client, 'matplan', mdate=date.today().isoformat(), wid=1, pid=2, qty=2)['num']
        assert client.put(url, headers=production_headers(client, url),
                          json=dict(plan_num=plan, dept="Workshop", wid=1, items=[dict(pid=2, qty=2)])).is_success
    else:
        assert client.delete(url, headers=production_headers(client, url)).is_success
    assert stocks(server) == {1: 10, 2: 0}
    assert not moves(server, num)


def test_insufficient_finished_goods_rolls_back(app):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    plan, _ = issue_plan(client, qty=3)
    num = receipt(client, (2, 2), (2, 1), plan=plan)
    audit(client, num)
    before = moves(server, num)
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET qty=2 WHERE pid=2")
        c.commit()
    result = production_review(client, num, "待审核")
    assert result.status_code == 400 and "库存不足" in result.text
    assert stocks(server) == {1: 4, 2: 2}
    assert moves(server, num) == before
    bill = client.get(f"/api/production/{num}").json()
    assert bill["head"]["audit"] == "已审核" and len(bill["logs"]) == 1


def test_before_upgrade_no_checksum(app):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    num = old_receipt(server)
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET receipt_moves_hash=NULL WHERE num=?", (num,))
        c.commit()
    post(client, "bom", pid=2, mid=1, qty=5)
    audit(client, num, "待审核")
    assert stocks(server) == {1: 10, 2: 0}


def test_intermediate_product_requires_its_own_issue(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Final product')")
        c.commit()
    post(client, "bom", pid=2, mid=1, qty=2)
    post(client, "bom", pid=3, mid=2, qty=1)
    plan, _ = issue_plan(client)
    mid = receipt(client, plan=plan)
    audit(client, mid)
    final, issue = issue_plan(client, pid=3)
    num = receipt(client, (3, 1), plan=final)
    audit(client, num)
    assert stocks(server) == {1: 8, 2: 0, 3: 1}
    post(client, "bom", pid=3, mid=2, qty=5)
    audit(client, num, "待审核")
    audit(client, issue, "待审核")
    audit(client, mid, "待审核")
    assert stocks(server) == {1: 8, 2: 0, 3: 0}
    with closing(server.db()) as c:
        first_issue = c.execute("SELECT num FROM productions WHERE plan_num=? AND ptype='生产领料'", (plan,)).fetchone()[0]
    audit(client, first_issue, "待审核")
    assert stocks(server) == {1: 10, 2: 0, 3: 0}


def test_failed_receipt_has_no_partial_posting(app):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    day = date.today().isoformat()
    plan = post(client,'matplan',pid=2,qty=2,wid=1,mdate=day)['num']
    num = receipt(client, (2, 1), (2, 1),plan=plan)
    response = production_review(client, num)
    assert response.status_code == 409 and "领料" in response.text
    assert not moves(server, num)
    assert stocks(server) == {1: 10}
    issue = post(client,'matplan/toling',mdate=day,num=plan)['num']
    audit(client, issue)
    audit(client, num)
    assert stocks(server) == {1: 6, 2: 2}


@pytest.mark.parametrize("damage", ["DELETE FROM stock_moves WHERE direction=1",
                                    "DELETE FROM stock_moves WHERE direction=-1",
                                    "UPDATE stock_moves SET qty=9 WHERE direction=-1"])
def test_damaged_movements_refused(app, damage):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    num = old_receipt(server)
    with closing(server.db()) as c:
        c.execute(damage)
        c.commit()
    before = moves(server, num)
    result = production_review(client, num, "待审核")
    assert result.status_code == 409 and "流水" in result.text
    assert stocks(server) == {1: 8, 2: 1}
    assert moves(server, num) == before
    assert client.get(f"/api/production/{num}").json()["head"]["audit"] == "已审核"


def test_simultaneous_approval_and_reversal(app):
    client, server = app
    post(client, "bom", pid=2, mid=1, qty=2)
    plan, _ = issue_plan(client)
    num = receipt(client, plan=plan)
    for status, expected in (("已审核", {1: 8, 2: 1}), ("待审核", {1: 8, 2: 0})):
        barrier = Barrier(4)
        url = '/api/production/' + num
        headers = production_headers(client, url)

        def submit(_):
            barrier.wait(timeout=15)
            client.post(url + '/audit', json={'status': status}, headers=headers).raise_for_status()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(submit, range(4)))
        assert stocks(server) == expected
    assert not moves(server, num)
    assert [r["action"] for r in client.get(f"/api/production/{num}").json()["logs"]] == ["审核", "反审"]
