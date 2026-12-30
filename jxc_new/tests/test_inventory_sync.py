"""盘点、退货和调整的实存、批次、估值与回冲必须在同一事务内生效。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest
from conftest import adjustment_headers, count_body
from test_production_permissions import account
from test_workflows import delete_bill

DAY = date.today().isoformat()


def post(client, path, **body):
    if path == 'check':
        body = count_body(client, body)
    headers = adjustment_headers(client, body) if path.startswith('stock/adj') else {}
    response = client.post('/api/' + path, json=body, headers=headers)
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
    purchase = bill(client, 'purchase', item(0.3, 1.005))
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
        assert [r[0] for r in c.execute('SELECT billnum FROM inventory_reversals')] == [purchase]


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


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_count_reversal_after_sale_is_removed(app, method):
    client, _ = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(5))
    opening = balances(app)
    count = bill(client, 'check', item(6))
    counted = balances(app)
    sale = bill(client, 'sale', item(2, 11))
    route = '/api/miscq/' + count
    assert client.delete(route).status_code == 409
    assert balances(app)[:2] == (4, 20)
    delete_bill(client, '/api/sale/' + sale).raise_for_status()
    assert balances(app) == counted
    client.delete(route).raise_for_status()
    assert balances(app) == opening


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_count_reversal_after_multi_price_purchase_is_removed(app, method):
    client, _ = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(5))
    opening = balances(app)
    count = bill(client, 'check', item(6))
    counted = balances(app)
    purchase = bill(client, 'purchase', item(1, 11), item(2, 0))
    route = '/api/miscq/' + count
    assert client.delete(route).status_code == 409
    assert balances(app)[:2] == (9, 41)
    delete_bill(client, '/api/purchase/' + purchase).raise_for_status()
    assert balances(app) == counted
    client.delete(route).raise_for_status()
    assert balances(app) == opening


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
    assert client.post('/api/check', json=count_body(client, body)).status_code == 409
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0] == 10
        assert c.execute("SELECT COUNT(*) FROM stock_moves WHERE btype='库存盘点'").fetchone()[0] == 0


def test_concurrent_adjustment_cannot_overdraw(app):
    client, _ = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', item(0.3))
    start = Barrier(2)
    body = dict(wid=1, pid=2, mode='add', value=-0.2)
    headers = adjustment_headers(client, body)

    def submit(_):
        start.wait(timeout=15)
        return client.post('/api/stock/adjust', json=body, headers=headers).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [200, 409]
    assert client.post('/api/stock/adjust', json=body, headers=adjustment_headers(client, body)).status_code == 400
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
    headers = adjustment_headers(client, body)
    assert client.post(url, json=body, headers=headers).status_code == 400
    post(client, 'month_close/' + DAY[:7])
    result = client.post(url, json=dict(body, value=1), headers=headers)
    assert result.status_code == 409 and '已结账' in result.text


def count_state(server):
    with closing(server.db()) as c:
        return {table: [dict(r) for r in c.execute('SELECT * FROM ' + table + ' ORDER BY 1,2')]
                for table in ('stock', 'stock_moves', 'cost_layers', 'inv_batches', 'cost_moves', 'batch_moves',
                              'purchase_orders', 'purchase_items', 'misc_stock', 'misc_stock_items',
                              'inventory_reversals', 'production_sequences')}


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_adjustment_set_does_not_overwrite_sales_or_replenishment(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(10))
    body = dict(wid=1, pid=2, mode='set', value=10)
    headers = adjustment_headers(client, body)
    bill(client, 'sale', item(3, 8))
    for qty in (7, 10):
        if qty == 10:
            bill(client, 'purchase', item(3))
        assert balances(app)[:3] == (qty, qty * 5, qty)
        before = count_state(server)
        result = client.post('/api/stock/adjust', json=body, headers=headers)
        assert result.status_code == 409 and result.headers['X-JXC-Conflict'] == 'stock-version'
        assert count_state(server) == before
    post(client, 'stock/adjust', **dict(body, value=0))
    assert balances(app) == (0, 0, 0, 0)


def test_adjustment_cost_uses_reviewed_balance_and_keeps_exact_remainder(app):
    client, server = app
    body = dict(wid=1, pid=2, cost=5)
    bill(client, 'purchase', item(10))
    headers = adjustment_headers(client, body)
    bill(client, 'purchase', item(10, 9))
    before = count_state(server)
    assert client.post('/api/stock/adjcost', json=body, headers=headers).status_code == 409
    assert count_state(server) == before and balances(app)[:2] == (20, 140)
    bill(client, 'sale', item(20, 10))
    bill(client, 'purchase', item(1, 1))
    bill(client, 'purchase', item(2, 2))
    row = client.get('/api/stock/adjust?wid=1&pid=2').json()
    assert (row['qty'], row['cost'], row['amount']) == (3, 1.6666666666, 5)
    before = count_state(server)
    post(client, 'stock/adjcost', wid=1, pid=2, cost=row['cost'])
    assert count_state(server) == before and balances(app)[:2] == (3, 5)


@pytest.mark.parametrize('action', ['adjust', 'adjcost', 'adjpos'])
def test_adjustment_requires_exact_operator_and_target(app, action):
    client, server = app
    _, web, _ = account(client, server, 'adjuster')
    post(client, 'warehouses', name='Second')
    body = dict(wid=1, pid=2, value=4, cost=7, pos='A')
    url = '/api/stock/' + action
    before = count_state(server)
    headers = adjustment_headers(client, body, web)
    stamp = headers['X-JXC-Expected']
    assert len(stamp) == 64 and 'expected' not in client.get('/api/stock2').json()[0]
    for data, auth in [(body, web), (body, {'X-JXC-Expected': stamp}),
                       (dict(body, wid=2), headers), (dict(body, pid=1), headers),
                       (body, [*headers.items(), ('X-JXC-Expected', stamp)])]:
        assert client.post(url, json=data, headers=auth).status_code == 409
    for bad in (dict(wid=False), dict(pid=True), dict(wid='1'), dict(pid=2.0), dict(pid=2**63)):
        assert client.post(url, json={**body, **bad}, headers=headers).status_code == 422
    assert count_state(server) == before
    with closing(server.db()) as c:
        c.execute("UPDATE settings SET value='other-book' WHERE key='_psi_job_epoch'")
        c.commit()
    assert client.post(url, json=body, headers=headers).status_code == 409
    assert count_state(server) == before
    client.post(url, json=body, headers=adjustment_headers(client, body, web)).raise_for_status()
    after = count_state(server)
    assert after != before
    assert client.post(url, json=body, headers=headers).status_code == 409
    assert count_state(server) == after


@pytest.mark.parametrize('action', ['adjust', 'adjcost', 'adjpos'])
def test_adjustment_concurrent_first_write(app, action):
    client, server = app
    _, web, _ = account(client, server, 'second-adjuster')
    body = dict(wid=1, pid=2, mode='add', value=2, cost=5, pos='Rack A')
    headers = [adjustment_headers(client, body, who) for who in (None, web)]
    start = Barrier(2)
    def submit(auth):
        start.wait(timeout=15)
        return client.post('/api/stock/' + action, json=body, headers=auth).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, headers)) == [200, 409]
    assert len(count_state(server)['stock_moves']) == int(action == 'adjust')
    row = client.get('/api/stock/adjust?wid=1&pid=2').json()
    assert 'last_move' not in row
    assert (row['qty'], row['cost'], row['pos']) == {
        'adjust': (2, 0, ''), 'adjcost': (0, 5, ''), 'adjpos': (0, 0, 'Rack A')}[action]


def test_adjustment_rejects_changed_position_cost_or_price(app):
    client, server = app
    body = dict(wid=1, pid=2, value=2)
    for action in ('price', 'adjpos', 'adjcost'):
        headers = adjustment_headers(client, body)
        if action == 'price':
            with closing(server.db()) as c:
                c.execute('UPDATE products SET price_in=3 WHERE id=2')
                c.commit()
        elif action == 'adjpos':
            post(client, 'stock/adjpos', wid=1, pid=2, pos='Bin 2')
        else:
            post(client, 'stock/adjcost', wid=1, pid=2, cost=4)
        before = count_state(server)
        assert client.post('/api/stock/adjust', json=body, headers=headers).status_code == 409
        assert count_state(server) == before
    post(client, 'stock/adjust', **body)
    assert balances(app)[:3] == (2, 8, 2)


@pytest.mark.parametrize('method', ['moving', 'fifo'])
@pytest.mark.parametrize('mobile', [False, True])
@pytest.mark.parametrize('blind', [False, True])
def test_stale_count_rejects_whole_document(app, method, mobile, blind):
    client, server = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(10))
    _, web, phone = account(client, server, 'checker', {'menu:stock': not blind})
    path = '/api/mobile/options/check/products?wid=1' if mobile else '/api/check/options?wid=1'
    headers = phone if mobile else web

    def load():
        rows = client.get(path, headers=headers).json()
        assert {r['id'] for r in rows} == {1, 2}
        assert all('last_move' not in r and len(r['count_version']) == 64 for r in rows)
        if blind:
            assert all(r['available'] is None for r in rows)
        return {r['id']: r['count_version'] for r in rows}

    stamps = load()
    def submit():
        lines = [dict(pid=pid, qty=qty, count_version=stamps[pid]) for pid, qty in [(1, 8), (2, 10)]]
        return client.post('/api/check', headers=headers, json=dict(wid=1, mdate=DAY, items=lines))

    bill(client, 'sale', item(3, 8))
    assert balances(app)[:3] == (7, 35, 7)
    before = count_state(server)
    conflict = submit()
    assert conflict.status_code == 409 and conflict.headers['X-JXC-Conflict'] == 'count-version'
    assert count_state(server) == before
    bill(client, 'purchase', item(3))
    assert balances(app)[:3] == (10, 50, 10)
    before = count_state(server)
    assert submit().status_code == 409
    assert count_state(server) == before
    stamps = load()
    submit().raise_for_status()
    assert client.get('/api/stock?kw=Material').json()[0]['qty'] == 8


@pytest.mark.parametrize('change', ['missing', 'account', 'warehouse', 'product', 'permission', 'epoch'])
def test_count_version_matches_review_scope(app, change):
    client, server = app
    bill(client, 'purchase', item(10))
    _, web, _ = account(client, server, 'counter')
    post(client, 'warehouses', name='Second')
    body = count_body(client, dict(wid=1, mdate=DAY, items=[item(9)]), web)
    if change == 'missing':
        del body['items'][0]['count_version']
    elif change == 'account':
        web = None
    elif change == 'warehouse':
        body['wid'] = 2
    elif change == 'product':
        body['items'][0]['pid'] = 1
    else:
        with closing(server.db()) as c:
            if change == 'permission':
                c.execute("UPDATE users SET perms=? WHERE username='counter'", ('{"menu:stock":false}',))
            else:
                c.execute("UPDATE settings SET value='new-book' WHERE key='_psi_job_epoch'")
            c.commit()
    before = count_state(server)
    response = client.post('/api/check', headers=web, json=body)
    assert response.status_code == 409 and response.headers['X-JXC-Conflict'] == 'count-version'
    assert count_state(server) == before


def test_count_rejects_ambiguous_identity_and_date(app):
    client, server = app
    body = count_body(client, dict(wid=1, mdate=DAY, items=[item(0, pid=1)]))
    before = count_state(server)
    for bad in (dict(wid=True), dict(items=[dict(body['items'][0], pid='1')]), dict(mdate=DAY+'T12:00')):
        assert client.post('/api/check', json={**body, **bad}).status_code in (400, 422)
    assert count_state(server) == before
    client.post('/api/check', json=body).raise_for_status()
    assert client.get('/api/stock?wid=1').json()[0]['qty'] == 0


def test_competing_counts_apply_once(app):
    client, server = app
    bill(client, 'purchase', item(10))
    original = count_body(client, dict(wid=1, mdate=DAY, items=[item(9)]))
    start = Barrier(2)
    def submit(qty):
        data = dict(original, items=[dict(original['items'][0], qty=qty)])
        start.wait()
        return client.post('/api/check', json=data).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [8, 9]))
    assert sorted(results) == [200, 409]
    qty = 8 + results.index(200)
    assert balances(app)[:3] == (qty, qty * 5, qty)
    assert len(count_state(server)['misc_stock']) == 1
