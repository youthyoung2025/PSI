"""采购、销售、分层耗用和单据回冲的账面成本必须守恒到小数第十位。"""
from contextlib import closing
from datetime import date

import pytest

from test_workflows import delete_bill


def trade(client, kind, *lines, lot=''):
    party = {'customer': 'C'} if kind == 'sale' else {'supplier': 'S'}
    items = [dict(pid=2, qty=qty, price=price, batchno=lot) for qty, price in lines]
    response = client.post('/api/' + kind, json=dict(**party, wid=1, mdate=date.today().isoformat(), items=items))
    assert response.is_success, response.text
    return response.json()['num']


def values(server, sql, *args):
    with closing(server.db()) as c:
        return [tuple(row[i] for i in range(len(row))) for row in c.execute(sql, args)]


def stock(server):
    return values(server, 'SELECT qty,cost,cost_amount FROM stock WHERE pid=2 AND wid=1')[0]


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_full_depletion_stores_unrounded_cost_and_undo(app, method):
    client, server = app
    assert client.post('/api/cost_method', json={'method': method}).is_success
    trade(client, 'purchase', (1, 1))
    second = trade(client, 'purchase', (2, 2))
    if method == 'moving':
        assert stock(server) == (3, 1.6666666666, 5)
    sale = trade(client, 'sale', (3, 4))
    assert values(server, 'SELECT cost,cost_amount FROM sale_items WHERE num=?', sale) == [(1.6666666666, 5)]
    assert stock(server)[2] == (None if method == 'fifo' else 0)
    assert delete_bill(client, '/api/sale/' + sale).is_success
    if method == 'fifo':
        assert values(server, 'SELECT qty_remain,cost_amount FROM cost_layers ORDER BY id') == [(1, 1), (2, 4)]
    else:
        assert stock(server) == (3, 1.6666666666, 5)
    assert delete_bill(client, '/api/purchase/' + second).is_success
    assert stock(server) == (1, 1, None if method == 'fifo' else 1)


def test_moving_partial_sales_and_undo_after_new_receipt(app):
    client, server = app
    trade(client, 'purchase', (1, 1), (2, 2))
    sale = trade(client, 'sale', (1, 3), (1, 3))
    assert stock(server) == (1, 1.6666666667, 1.6666666667)
    assert values(server, 'SELECT cost_amount FROM sale_items ORDER BY id') == [(1.6666666666,), (1.6666666667,)]
    trade(client, 'purchase', (1, 3))
    assert delete_bill(client, '/api/sale/' + sale).is_success
    assert stock(server) == (4, 2, 8)


@pytest.mark.parametrize('prices', [(1, 1.0000000002), (1.0000000002, 1)])
def test_moving_purchase_undo_cannot_erase_residual(app, prices):
    client, server = app
    trade(client, 'purchase', (1, prices[0]))
    second = trade(client, 'purchase', (1, prices[1]))
    sale = trade(client, 'sale', (1, 3))
    assert delete_bill(client, '/api/purchase/' + second).status_code == 409
    assert stock(server) == (1, 1.0000000001, 1.0000000001)
    assert delete_bill(client, '/api/sale/' + sale).is_success
    assert delete_bill(client, '/api/purchase/' + second).is_success
    assert stock(server) == (1, prices[0], prices[0])


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_one_tenth_billionth_survives_split_and_restore(app, method):
    client, server = app
    assert client.post('/api/cost_method', json={'method': method}).is_success
    trade(client, 'purchase', (1.0000000002, 0.6), lot='tiny')
    # 模拟迁移前未保存账面总额的记录。出库时从原始数量和成本推算一次。
    with closing(server.db()) as c:
        c.execute('UPDATE stock SET cost_amount=NULL,cost=0.6 WHERE pid=2')
        c.execute('UPDATE cost_layers SET cost_amount=NULL WHERE pid=2')
        c.commit()
    sale = trade(client, 'sale', (1e-10, 1), (1e-10, 1), lot='tiny')
    assert values(server, 'SELECT qty_remain FROM inv_batches WHERE pid=2') == [(1,)]
    if method == 'fifo':
        assert values(server, 'SELECT cost_amount FROM cost_moves ORDER BY cost_amount DESC') == [(1e-10,), (0,)]
        assert values(server, 'SELECT qty_remain,cost_amount FROM cost_layers') == [(1, 0.6)]
    else:
        assert stock(server) == (1, 0.6000000001, 0.6000000001)
    assert delete_bill(client, '/api/sale/' + sale).is_success
    assert values(server, 'SELECT qty_remain FROM inv_batches WHERE pid=2') == [(1.0000000002,)]
    if method == 'fifo':
        assert values(server, 'SELECT qty_remain,cost_amount FROM cost_layers') == [(1.0000000002, 0.6000000001)]
    else:
        assert stock(server) == (1.0000000002, 0.5999999999, 0.6000000001)
