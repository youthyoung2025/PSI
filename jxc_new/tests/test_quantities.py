# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""小数库存、批次、FIFO 层和调拨的出入库必须精确且原子。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest

from test_workflows import delete_bill

DAY = date.today().isoformat()


@pytest.fixture
def ledger(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('B')")
        c.execute("INSERT INTO customers(name) VALUES ('C')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.commit()
    assert client.post("/api/cost_method", json={"method": "fifo"}).is_success
    return app


def trade(client, kind, *amounts, lot="B", wid=1):
    partner = {"customer": "C"} if kind == "sale" else {"supplier": "S"}
    items = [dict(pid=2, qty=q, price=10, batchno=lot) for q in amounts]
    return client.post("/api/" + kind, json=dict(**partner, wid=wid, mdate=DAY, items=items))


def balances(server, wid=1):
    with closing(server.db()) as c:
        return [c.execute(f"SELECT {col} FROM {t} WHERE pid=2 AND wid=?", (wid,)).fetchone()[0]
                for t, col in (("stock", "qty"), ("inv_batches", "qty_remain"), ("cost_layers", "qty_remain"))]


@pytest.mark.parametrize("lot", ["B", ""])
def test_decimal_depletion_and_undo(ledger, lot):
    client, server = ledger
    assert trade(client, "purchase", 0.3).is_success
    nums = []
    for expected in (0.2, 0.1, 0):
        result = trade(client, "sale", 0.1, lot=lot)
        assert result.is_success, result.text
        nums.append(result.json()["num"])
        assert balances(server) == [expected] * 3
    assert trade(client, "sale", 1e-12, lot=lot).status_code == 400
    for num in reversed(nums):
        assert delete_bill(client, "/api/sale/" + num).is_success
    assert balances(server) == [0.3] * 3


def test_repeated_lines_exact_and_no_rounding(ledger):
    client, server = ledger
    assert trade(client, "purchase", 0.3).is_success
    assert trade(client, "sale", 0.1, 0.2000000000000001).status_code == 400
    assert balances(server) == [0.3] * 3
    result = trade(client, "sale", 0.1, 0.2)
    assert result.is_success, result.text
    assert balances(server) == [0] * 3
    assert delete_bill(client, "/api/sale/" + result.json()["num"]).is_success
    assert balances(server) == [0.3] * 3


def test_fractional_transfer_reversal_and_destination(ledger):
    client, server = ledger
    assert trade(client, "purchase", 0.3).is_success
    payload = dict(mdate=DAY, wid_from=1, wid_to=2, items=[dict(pid=2, qty=q) for q in (0.1, 0.2)])
    moved = client.post("/api/transfer", json=payload)
    assert moved.is_success, moved.text
    assert balances(server) == [0] * 3
    assert client.delete("/api/miscq/" + moved.json()["num"]).is_success
    assert balances(server) == [0.3] * 3
    assert client.post("/api/transfer", json=payload).is_success
    assert trade(client, "sale", 0.3, wid=2).is_success
    with closing(server.db()) as c:
        for table in ("inv_batches", "cost_layers"):
            assert not c.execute(f"SELECT 1 FROM {table} WHERE pid=2 AND qty_remain<>0").fetchone()


def test_sub_micro_quantities(ledger):
    client, server = ledger
    assert trade(client, "purchase", 3e-12).status_code == 400
    assert trade(client, "purchase", 3e-10).is_success
    assert trade(client, "sale", 1e-10).is_success
    assert balances(server) == [2e-10] * 3
    assert trade(client, "sale", 2e-10).is_success
    assert balances(server) == [0] * 3


def test_concurrent_exact_sales(ledger):
    client, server = ledger
    assert trade(client, "purchase", 0.3).is_success
    barrier = Barrier(5)

    def submit(i):
        barrier.wait(timeout=15)
        return trade(client, "sale", 0.1, lot=("B" if i % 2 else "")).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = sorted(pool.map(submit, range(5)))
    assert results == [200, 200, 200, 400, 400]
    assert balances(server) == [0] * 3
    with closing(server.db()) as c:
        for table in ("sale_orders", "batch_moves", "cost_moves"):
            assert c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 3


def test_concurrent_first_receipts(ledger):
    client, server = ledger
    barrier = Barrier(3)

    def submit(_):
        barrier.wait(timeout=15)
        return trade(client, "purchase", 0.1).status_code

    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(submit, range(3))) == [200, 200, 200]
    assert trade(client, "sale", 0.3).is_success
    with closing(server.db()) as c:
        assert c.execute("SELECT qty FROM stock WHERE pid=2").fetchone()[0] == 0
        for table in ("inv_batches", "cost_layers"):
            assert c.execute(f"SELECT COUNT(*) FROM {table} WHERE pid=2 AND qty_remain=0").fetchone()[0] == 3
