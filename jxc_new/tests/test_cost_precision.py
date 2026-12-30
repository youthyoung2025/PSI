"""采购、销售、分层耗用和单据回冲的账面成本必须守恒到小数第十位。"""
from contextlib import closing
from datetime import date

import pytest

from test_trade_edit_integrity import snapshot
from test_workflows import delete_bill, edit_bill, post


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


def balance(client):
    row = next(r for r in client.get('/api/stock2?wid=1').json() if r['pid'] == 2)
    return row['qty'], row['amount']


def sale_state(server):
    return snapshot(server), values(server, 'SELECT * FROM cost_layers ORDER BY id')


def change_sale(client, num, action):
    url = '/api/sale/' + num
    if action == 'delete':
        return delete_bill(client, url)
    return edit_bill(client, url, json=dict(mdate=date.today().isoformat(), wid=1, customer='C',
                                            items=[dict(pid=2, qty=1, price=9)]))


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_sale_price_stays_on_document_and_movement_not_stock(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    trade(client, 'purchase', (4, 2))
    sale = trade(client, 'sale', (1, 8), (1, 11))

    def price():
        return values(server, 'SELECT price FROM stock WHERE pid=2 AND wid=1')[0][0]

    assert price() == 2
    assert values(server, 'SELECT price FROM stock_moves WHERE billnum=? ORDER BY id', sale) == [(8,), (11,)]
    assert values(server, 'SELECT total FROM sale_orders WHERE num=?', sale) == [(19,)]
    trade(client, 'purchase', (2, 7))
    assert price() == 7
    change_sale(client, sale, 'edit').raise_for_status()
    assert price() == 7
    assert values(server, 'SELECT price FROM stock_moves WHERE billnum=?', sale) == [(9,)]
    assert values(server, 'SELECT price FROM sale_items WHERE num=?', sale) == [(9,)]
    delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert price() == 7
    assert balance(client) == (6, 22)
    trade(client, 'purchase', (1, 0))
    assert price() == 0 and balance(client) == (7, 22)


@pytest.mark.parametrize('method', ['fifo', 'moving'])
@pytest.mark.parametrize('first', [0, 1])
def test_purchase_undo_uses_only_surviving_prices(app, method, first):
    client, server = app
    post(client, 'cost_method', method=method)
    with closing(server.db()) as c:
        c.execute('INSERT INTO stock(pid,wid,qty,price,cost) VALUES(2,1,0,4.25,0)')
        c.commit()

    def price():
        return values(server, 'SELECT price FROM stock WHERE pid=2 AND wid=1')[0][0]

    bills = [trade(client, 'purchase', (2, 5)), trade(client, 'purchase', (2, 7)),
             trade(client, 'purchase', (2, 9), (1, 0))]
    assert price() == 0
    delete_bill(client, '/api/purchase/' + bills[first]).raise_for_status()
    assert price() == 0
    delete_bill(client, '/api/purchase/' + bills[2]).raise_for_status()
    assert price() == (7 if first == 0 else 5)
    delete_bill(client, '/api/purchase/' + bills[1 - first]).raise_for_status()
    assert price() == 4.25 and balance(client) == (0, 0)


@pytest.mark.parametrize('damage', ['state', 'stock', 'layer', 'prior_price', 'prior_state', 'prior_move'])
def test_purchase_reversal_rejects_damaged_evidence_without_losing_receipt(app, damage):
    client, server = app
    post(client, 'cost_method', method='fifo')
    with closing(server.db()) as c:
        c.execute("INSERT INTO suppliers(name) VALUES('S')")
        c.commit()
    earlier = trade(client, 'purchase', (2, 5))
    data = dict(mdate=date.today().isoformat(), wid=1, supplier='S', request_id='purchase-proof',
                items=[dict(pid=2, qty=1, price=7), dict(pid=1, qty=1, price=4)])
    num = post(client, 'purchase', **data)['num']
    with closing(server.db()) as c:
        if damage == 'stock':
            c.execute('UPDATE stock SET price=77 WHERE pid=2')
        elif damage == 'layer':
            c.execute('DELETE FROM cost_layers WHERE billnum=? AND pid=2', (num,))
        elif damage == 'prior_price':
            c.execute('UPDATE stock_moves SET price=77 WHERE billnum=?', (earlier,))
        elif damage == 'prior_move':
            c.execute('DELETE FROM stock_moves WHERE billnum=?', (earlier,))
        else:
            c.execute("UPDATE inventory_reversals SET state='{}' WHERE billnum=?",
                      (earlier if damage == 'prior_state' else num,))
        c.commit()
    before = sale_state(server)
    evidence = values(server, 'SELECT * FROM inventory_reversals ORDER BY billnum')
    url = '/api/purchase/' + num
    assert delete_bill(client, url).status_code == 409
    assert edit_bill(client, url, json=dict(data, items=[dict(pid=2, qty=3, price=1)])).status_code == 409
    assert sale_state(server) == before
    assert values(server, 'SELECT * FROM inventory_reversals ORDER BY billnum') == evidence
    assert post(client, 'purchase', **data)['num'] == num


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_legacy_purchase_does_not_invent_an_original_price(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    buy = trade(client, 'purchase', (3, 7))
    with closing(server.db()) as c:
        c.execute('DELETE FROM inventory_reversals WHERE billnum=?', (buy,))
        c.execute('UPDATE stock SET price=17 WHERE pid=2')
        c.commit()
    later = trade(client, 'purchase', (2, 9))
    delete_bill(client, '/api/purchase/' + later).raise_for_status()
    assert values(server, 'SELECT price FROM stock WHERE pid=2') == [(17,)]
    delete_bill(client, '/api/purchase/' + buy).raise_for_status()
    assert values(server, 'SELECT price,qty FROM stock WHERE pid=2') == [(17, 0)]


@pytest.mark.parametrize('source,target', [('moving', 'fifo'), ('fifo', 'moving')])
@pytest.mark.parametrize('action', ['delete', 'edit'])
def test_method_switch_cannot_mix_sale_reversal_layers(app, source, target, action):
    client, server = app
    post(client, 'cost_method', method=source)
    trade(client, 'purchase', (1, 1), (2, 2))
    sale = trade(client, 'sale', (3, 8))
    assert balance(client) == (0, 0)
    post(client, 'cost_method', method=target)
    before = sale_state(server)
    blocked = change_sale(client, sale, action)
    assert blocked.status_code == 409 and '计价方法' in blocked.json()['detail']
    assert sale_state(server) == before
    post(client, 'cost_method', method=source)
    change_sale(client, sale, action).raise_for_status()
    if action == 'edit':
        delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert balance(client) == (3, 5)
    post(client, 'misc/baoyi', wid=1, mdate=date.today().isoformat(), items=[dict(pid=2, qty=1, price=6)])
    assert balance(client) == (4, 11)


def test_method_switch_on_depleted_balance_accepts_new_incoming(app):
    client, server = app
    trade(client, 'purchase', (1, 1), (2, 2))
    sale = trade(client, 'sale', (3, 8))
    assert stock(server)[2] == 0
    post(client, 'cost_method', method='fifo')
    num = post(client, 'misc/baoyi', wid=1, mdate=date.today().isoformat(), items=[dict(pid=2, qty=1, price=6)])['num']
    assert balance(client) == (1, 6)
    client.delete('/api/misc/baoyi/' + num).raise_for_status()
    assert balance(client) == (0, 0) and stock(server)[2] == 0
    post(client, 'cost_method', method='moving')
    delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert balance(client) == (3, 5)


@pytest.mark.parametrize('damage', ['batch', 'layer', 'amount'])
def test_fifo_sale_refuses_incomplete_reversal_and_preserves_receipt(app, damage):
    client, server = app
    post(client, 'cost_method', method='fifo')
    trade(client, 'purchase', (1, 1), (2, 2))
    data = dict(mdate=date.today().isoformat(), wid=1, customer='C', request_id='sale-evidence',
                items=[dict(pid=2, qty=3, price=8)])
    sale = post(client, 'sale', **data)['num']
    with closing(server.db()) as c:
        if damage == 'amount':
            c.execute('UPDATE cost_moves SET cost_amount=99 WHERE billnum=?', (sale,))
        elif damage == 'layer':
            c.execute('DELETE FROM cost_moves WHERE billnum=?', (sale,))
        else:
            c.execute('DELETE FROM batch_moves WHERE billnum=?', (sale,))
        c.commit()
    before = sale_state(server)
    assert delete_bill(client, '/api/sale/' + sale).status_code == 409
    assert balance(client) == (0, 0) and sale_state(server) == before
    assert post(client, 'sale', **data)['num'] == sale


@pytest.mark.parametrize('source,target', [('moving', 'fifo'), ('fifo', 'moving')])
def test_method_switch_rejects_opening_with_value_but_no_batch(app, source, target):
    client, server = app
    post(client, 'cost_method', method=source)
    with closing(server.db()) as c:
        if source == 'fifo':
            c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(2,1,3,2)')
            c.execute('INSERT INTO cost_layers(pid,wid,qty_remain,unit_cost,cost_amount) VALUES(2,1,1,1,1),(2,1,2,2,4)')
        else:
            c.execute('INSERT INTO stock(pid,wid,qty,cost,cost_amount) VALUES(2,1,3,1.6666666666,5)')
        c.commit()
    assert balance(client) == (3, 5)
    before = sale_state(server)
    assert client.post('/api/cost_method', json={'method': target}).status_code == 409
    assert client.get('/api/cost_method').json()['method'] == source
    assert balance(client) == (3, 5) and sale_state(server) == before
    post(client, 'cost_method', method=source)


@pytest.mark.parametrize('damage', ['quantity', 'value', 'linked', 'offset'])
def test_incompatible_opening_layers_cannot_enable_fifo(app, damage):
    client, server = app
    with closing(server.db()) as c:
        c.execute('UPDATE stock SET cost=2 WHERE pid=1')
        c.execute('INSERT INTO cost_layers(pid,wid,qty_remain,unit_cost,cost_amount,billnum) VALUES(1,1,?,2,?,?)',
                  (9 if damage == 'quantity' else 10, 21 if damage in ('value', 'offset') else 20,
                   'OLD' if damage == 'linked' else ''))
        if damage == 'offset':
            c.execute("INSERT INTO warehouses(name) VALUES('Second')")
            c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(1,2,10,2)')
            c.execute('INSERT INTO cost_layers(pid,wid,qty_remain,unit_cost,cost_amount) VALUES(1,2,10,2,19)')
        c.commit()
    before = sale_state(server)
    assert client.post('/api/cost_method', json={'method': 'fifo'}).status_code == 409
    assert client.get('/api/cost_method').json()['method'] == 'moving'
    assert sale_state(server) == before


@pytest.mark.parametrize('layered', [0, 2])
@pytest.mark.parametrize('action', ['edit', 'delete'])
def test_fifo_sale_restores_opening_cost_after_replenishment(app, layered, action):
    client, server = app
    post(client, 'cost_method', method='fifo')
    with closing(server.db()) as c:
        c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(2,1,10,5)')
        c.commit()
    if layered:
        trade(client, 'purchase', (layered, 3))
    sale = trade(client, 'sale', (10 + layered, 10))
    assert balance(client) == (0, 0)
    trade(client, 'purchase', (1, 90))
    assert balance(client) == (1, 90)
    change_sale(client, sale, action).raise_for_status()
    if action == 'edit':
        delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert balance(client) == (11 + layered, 140 + 3 * layered)
    assert stock(server)[1:] == (5, None)
    trade(client, 'sale', (11 + layered, 10))
    assert balance(client) == (0, 0)
    assert values(server, 'SELECT cost_amount FROM sale_items') == [(140 + 3 * layered,)]


def test_fifo_sale_cannot_reprice_remaining_opening(app):
    client, server = app
    post(client, 'cost_method', method='fifo')
    with closing(server.db()) as c:
        c.execute('INSERT INTO stock(pid,wid,qty,cost) VALUES(2,1,10,5)')
        c.commit()
    sale = trade(client, 'sale', (4, 10))
    post(client, 'stock/adjcost', wid=1, pid=2, cost=7)
    before = sale_state(server)
    assert delete_bill(client, '/api/sale/' + sale).status_code == 409
    assert sale_state(server) == before and balance(client) == (6, 42)
    post(client, 'stock/adjcost', wid=1, pid=2, cost=5)
    delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert balance(client) == (10, 50)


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
