"""PSI / JXC 2.7.0 的独立回归用例，修复后应通过。

把本文件放在该版本的 jxc_new/tests/，使用项目自带 conftest.py 的 app 夹具。
在安装项目运行和测试依赖的临时副本中，从 jxc_new 目录运行
    python -m pytest -q tests/test_psi_inventory.py
默认使用每例独立的临时 SQLite 库。请勿指向真实业务系统。
在原版上预计有 6 个失败。每项断言表达期望值，故障重现时会显示实际值。
"""

from contextlib import closing
from datetime import date

import pytest

DAY = date.today().isoformat()
PID = 2  # conftest.py 建立的 B 产品，期初库存为零。


def post(client, path, **payload):
    response = client.post("/api/" + path, json=payload)
    assert response.is_success, (path, response.status_code, response.text[:300])
    return response.json()


def get(client, path):
    response = client.get("/api/" + path)
    assert response.is_success, (path, response.status_code, response.text[:300])
    return response.json()


@pytest.fixture
def business(app):
    client, server = app
    post(client, "customers", name="Test Customer")
    post(client, "suppliers", name="Test Supplier")
    return client, server


def trade(client, kind, qty, price, batch=""):
    partner = {"supplier": "Test Supplier"} if kind == "purchase" else {"customer": "Test Customer"}
    item = dict(pid=PID, qty=qty, price=price, batchno=batch)
    num = post(client, kind, mdate=DAY, wid=1, items=[item], **partner)["num"]
    assert post(client, f"{kind}/{num}/audit", status="已审核")["status"] == "已审核"
    return num


def valuation(client):
    return [r for r in get(client, "cost/valuation")["rows"] if r["code"] == "B"]


@pytest.mark.parametrize("path", ["products", "warehouses"])
def test_empty_install_lists(app, path):
    """新库初始化后，两个主数据列表均应能读取。"""
    client, _ = app
    assert get(client, "health")["status"] == "ok"
    assert isinstance(get(client, path), list)


def test_transfer_preserves_value(business):
    """将同一批商品移到空仓，数量和总成本都应守恒。"""
    client, server = business
    with closing(server.db()) as conn:
        conn.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        wid = conn.execute("SELECT id FROM warehouses WHERE name='Second'").fetchone()[0]
        conn.commit()
    post(client, "cost_method", method="moving")
    trade(client, "purchase", 10, 10, "LOT")
    before = sum(r["amount"] for r in valuation(client))
    assert before == 100
    num = post(client, "transfer", mdate=DAY, wid_from=1, wid_to=wid, items=[dict(pid=PID, qty=4)])["num"]
    post(client, f"miscq/{num}/audit", status="已审核")
    rows = valuation(client)
    assert sum(r["qty"] for r in rows) == 10
    assert sum(r["amount"] for r in rows) == pytest.approx(before), rows


def test_transfer_moves_batch_to_destination(business):
    """批次余额应随商品一起到达新仓。"""
    client, server = business
    with closing(server.db()) as conn:
        conn.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        wid = conn.execute("SELECT id FROM warehouses WHERE name='Second'").fetchone()[0]
        conn.commit()
    trade(client, "purchase", 10, 10, "LOT")
    num = post(client, "transfer", mdate=DAY, wid_from=1, wid_to=wid, items=[dict(pid=PID, qty=4)])["num"]
    post(client, f"miscq/{num}/audit", status="已审核")
    with closing(server.db()) as conn:
        rows = conn.execute(
            "SELECT wid, SUM(qty_remain) FROM inv_batches WHERE pid=? AND batchno=? GROUP BY wid",
            (PID, "LOT"),
        ).fetchall()
    assert {r[0]: r[1] for r in rows} == {1: 6, wid: 4}


def test_later_purchase_preserves_sales_profit(business):
    """后续采购的价格变化不应改写已审核销售的毛利。"""
    client, server = business
    trade(client, "purchase", 1, 10)
    num = trade(client, "sale", 1, 15)
    assert get(client, "report/profit")[0]["profit"] == 5
    trade(client, "purchase", 1, 20)
    with closing(server.db()) as conn:
        unit_cost = conn.execute("SELECT cost FROM sale_items WHERE num=?", (num,)).fetchone()[0]
    assert unit_cost == 10
    assert get(client, "report/profit")[0]["profit"] == pytest.approx(15 - unit_cost)


def test_fifo_value_matches_open_layers(business):
    """同一种商品的 FIFO 估值应等于所有剩余成本层金额之和。"""
    client, _ = business
    post(client, "cost_method", method="fifo")
    trade(client, "purchase", 10, 10, "F1")
    trade(client, "purchase", 10, 20, "F2")
    layers = get(client, f"cost/layers?pid={PID}")
    actual_layers = sum(x["qty_remain"] * x["unit_cost"] for x in layers)
    assert actual_layers == 300
    assert sum(r["amount"] for r in valuation(client)) == pytest.approx(actual_layers)
