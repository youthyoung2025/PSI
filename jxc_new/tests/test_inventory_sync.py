"""盘点、退货和调整的实存、批次、估值与回冲必须在同一事务内生效。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest

DAY = date.today().isoformat()


def post(client, path, **body):
    response = client.post('/api/' + path, json=body)
    assert response.is_success, response.text
    return response.json()


def item(qty, price=5, pid=2):
    return dict(pid=pid, qty=qty, price=price)


def bill(client, kind, *items):
    party = {'purchase': {'supplier': 'S'}, 'sale': {'customer': 'C'},
             'purchase_return': {'partner': 'S'}, 'sale_return': {'partner': 'C'}}
    return post(client, kind, wid=1, mdate=DAY, items=items, **party.get(kind, {}))['num']


def balances(app):
    client, server = app
    row = next(r for r in client.get('/api/stock2?wid=1').json() if r['pid'] == 2)
    with closing(server.db()) as c:
        lots = [c.execute(f'SELECT COALESCE(jxc_sum(qty_remain),0) FROM {table} WHERE pid=2 AND wid=1').fetchone()[0]
                for table in ('inv_batches', 'cost_layers')]
    return row['qty'], row['amount'], *lots


@pytest.mark.parametrize('kind', ['check', 'purchase_return', 'stock/adjust'])
def test_fifo_deplete_and_restock(app, kind):
    client, server = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', item(10))
    if kind == 'stock/adjust':
        post(client, kind, wid=1, pid=2, mode='set', value=6)
    elif kind == 'check':
        bill(client, kind, item(6))
    else:
        bill(client, kind, item(4))
    assert balances(app) == (6, 30, 6, 6)
    bill(client, 'sale', item(6, 12))
    bill(client, 'purchase', item(1, 9))
    assert balances(app) == (1, 9, 1, 1)
    sale = bill(client, 'sale', item(1, 12))
    with closing(server.db()) as c:
        assert c.execute('SELECT cost FROM sale_items WHERE num=?', (sale,)).fetchone()[0] == 9


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_returns_price_cost_and_undo(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name) VALUES ('C')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.commit()
    bill(client, 'purchase', item(0.3, 1.005))
    before = balances(app)
    assert before == (0.3, 0.3015, 0.3, 0.3 if method == 'fifo' else 0)
    ct = bill(client, 'purchase_return', item(0.1, 2.675), item(0.1, 2.675))
    assert balances(app) == (0.1, 0.1005, 0.1, 0.1 if method == 'fifo' else 0)
    with closing(server.db()) as c:
        assert c.execute('SELECT money FROM suppliers').fetchone()[0] == -0.2335
    assert client.delete('/api/purchase_return/' + ct).is_success
    assert balances(app) == before
    xt = bill(client, 'sale_return', item(0.1, 2.675))
    assert balances(app) == (0.4, 0.402, 0.4, 0.4 if method == 'fifo' else 0)
    with closing(server.db()) as c:
        assert c.execute('SELECT cost_amount FROM purchase_items WHERE num=?', (xt,)).fetchone()[0] == 0.1005
        assert c.execute('SELECT money FROM customers').fetchone()[0] == -0.2675
    assert client.delete('/api/sale_return/' + xt).is_success
    assert balances(app) == before
    with closing(server.db()) as c:
        assert c.execute('SELECT money FROM customers').fetchone()[0] == 0
        assert c.execute('SELECT money FROM suppliers').fetchone()[0] == 0.3015
        assert c.execute('SELECT COUNT(*) FROM inventory_reversals').fetchone()[0] == 0


def test_fifo_count_gain_loss_restores_exact_layers(app):
    client, _ = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', item(1, 5), item(2, 8))
    loss = bill(client, 'check', item(1))
    assert balances(app) == (1, 8, 1, 1)
    gain = bill(client, 'check', item(2))
    assert balances(app) == (2, 16, 2, 2)
    assert client.delete('/api/miscq/' + loss).status_code == 409
    assert client.delete('/api/miscq/' + gain).is_success
    assert client.delete('/api/miscq/' + loss).is_success
    assert balances(app) == (3, 21, 3, 3)


def test_refuse_damaged_balance_or_spent_return(app):
    client, server = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', item(1))
    xt = bill(client, 'sale_return', item(1, 12))
    bill(client, 'sale', item(2, 12))
    bill(client, 'purchase', item(2, 9))
    assert client.delete('/api/sale_return/' + xt).status_code == 409
    assert balances(app) == (2, 18, 2, 2)
    with closing(server.db()) as c:
        c.execute('UPDATE stock SET qty=1 WHERE pid=2')
        c.commit()
    body = dict(wid=1, mdate=DAY, items=[item(1, pid=1), item(0)])
    assert client.post('/api/check', json=body).status_code == 409
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0] == 10
        assert c.execute("SELECT COUNT(*) FROM stock_moves WHERE btype='库存盘点'").fetchone()[0] == 0


def test_concurrent_adjustment_cannot_overdraw(app):
    client, _ = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', item(0.3))
    start = Barrier(2)

    def submit(_):
        start.wait(timeout=15)
        return client.post('/api/stock/adjust', json=dict(wid=1, pid=2, mode='add', value=-0.2)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 400]
    assert balances(app) == (0.1, 0.5, 0.1, 0.1)


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_cost_remainder_and_missing_evidence(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    # 每次拆分会产生超过十位的小数，撤销时应精确恢复原金额。
    bill(client, 'purchase', item(0.3, 0.3333333334))
    before = balances(app)
    assert before[1] == 0.1
    ct = bill(client, 'purchase_return', item(0.1), item(0.1))
    assert client.delete('/api/purchase_return/' + ct).is_success
    assert balances(app) == before
    pd = bill(client, 'check', item(0.1))
    partial = balances(app)
    with closing(server.db()) as c:
        c.execute('DELETE FROM batch_moves WHERE billnum=?', (pd,))
        c.commit()
    assert client.delete('/api/miscq/' + pd).status_code == 409
    assert balances(app) == partial
    with closing(server.db()) as c:
        c.execute('DELETE FROM inventory_reversals WHERE billnum=?', (pd,))
        c.commit()
    assert client.delete('/api/miscq/' + pd).status_code == 409
    assert balances(app) == partial


def test_stock_adjust_checks_period_and_sign(app):
    client, _ = app
    url = '/api/stock/adjust'
    body = dict(wid=1, pid=2, mode='set', value=-1)
    assert client.post(url, json=body).status_code == 400
    post(client, 'month_close/' + DAY[:7])
    assert client.post(url, json=dict(body, value=1)).status_code == 409
