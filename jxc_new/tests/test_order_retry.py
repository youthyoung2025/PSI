"""Creating an order and converting it are separate retry boundaries."""
from contextlib import closing

import pytest
from test_invoice_integrity import balances, race
from test_order_integrity import SOURCES, target
from test_production_permissions import account
from test_production_plan import material_balance
from test_stock_access import _before_write
from test_workflows import DAY, delete_bill, line, post, scalar, trade


def path(kind):
    return '/api/quote' if kind == 'quote' else '/api/porder/' + kind


def source(kind):
    data = dict(mdate=DAY, wid=1, memo='首批', keyman='A', items=[line(2, 9)], request_id='first')
    data['customer' if kind == 'quote' else 'partner'] = 'S' if kind == 'purchase' else 'C'
    return data


def key(kind):
    return 'quote' if kind == 'quote' else kind + '_order'


def lookup(client, kind, headers=None):
    return client.get(path(kind) + '/receipt?request_id=first', headers=headers)


@pytest.mark.parametrize('kind', SOURCES)
def test_same_order_only_converts_to_one_stock_and_partner_posting(trade, kind):
    client, server = trade
    with closing(server.db()) as c:
        c.execute('DELETE FROM stock WHERE pid=1')
        c.commit()
    post(client, 'suppliers', name='Opening')
    post(client, 'purchase', mdate=DAY, wid=1, supplier='Opening', items=[line(10, 5)])
    _, web, phone = account(client, server, 'maker')
    url, data = path(kind), source(kind)
    before = balances(server)
    assert material_balance(client) == (10, 50)
    replies = race(lambda: client.post(url, json=data, headers=web),
                   lambda: client.post(url, json=data, headers=phone))
    assert all(r.is_success for r in replies), [r.text for r in replies]
    orders = client.get(url).json()
    assert {r['num'] for r in orders} == {r.json()['num'] for r in replies}
    assert balances(server) == before
    convert = url + ('/tosale' if kind == 'quote' else '/tobill')
    bills = []
    for row in orders:
        req = dict(num=row['num'], mdate=DAY, request_id=row['num'])
        made = client.post(convert, json=req).json()
        assert client.post(convert, json=req).json()['billnum'] == made['billnum']
        bills.append(made['billnum'])
    qty, receivable, payable, count = balances(server)[:4]
    links = scalar(server, 'SELECT COUNT(*) FROM order_links')
    amount = material_balance(client)[1]
    actual = (len(orders), links, count - before[3], qty, amount, receivable, payable)
    expected = (1, 1, 1, 12, 68, 0, 18) if kind == 'purchase' else (1, 1, 1, 8, 40, 18, 0)
    assert actual == expected, f'orders, links, moves, stock, value, AR, AP: {actual}'
    saved, = [r.json() for r in replies if not r.json().get('replayed')]
    assert saved == dict(data, num=orders[0]['num'], total=18, kind=key(kind))
    replay = dict(saved, replayed=True)
    assert [r.json() for r in replies].count(replay) == 1
    assert lookup(client, kind, phone).json() == replay
    assert client.post(url, json=data, headers=web).json() == replay
    delete_bill(client, f'/api/{target(kind)}/{bills[0]}').raise_for_status()
    assert balances(server) == before and material_balance(client) == (10, 50)
    assert not scalar(server, 'SELECT COUNT(*) FROM order_links')
    assert client.post(url, json=data, headers=phone).json() == replay
    assert len(client.get(url).json()) == 1
    client.delete(url + '/' + saved['num']).raise_for_status()
    assert lookup(client, kind, web).status_code == 409
    assert client.post(url, json=data, headers=phone).status_code == 409
    assert client.get(url).json() == [] and balances(server) == before


@pytest.mark.parametrize('kind', SOURCES)
def test_source_request_conflict_or_another_batch(trade, kind):
    client, server = trade
    url = path(kind)
    data = dict(source(kind), items=[line(1, 0), line(0.1, 0.2), line(2, 4)])
    other = dict(data, memo='第二批')
    before = balances(server)
    a, b = race(lambda: client.post(url, json=data), lambda: client.post(url, json=other))
    assert sorted((a.status_code, b.status_code)) == [200, 409]
    accepted = data if a.is_success else other
    saved = (a if a.is_success else b).json()
    assert saved == dict(accepted, num=saved['num'], total=8.02, kind=key(kind))
    for change in [dict(mdate='2024-12-01'), dict(wid=2), dict(keyman='B'),
                   {'customer' if kind == 'quote' else 'partner': 'other'},
                   dict(items=data['items'][::-1]), dict(items=[line(1, 8.02)])]:
        assert client.post(url, json=dict(accepted, **change)).status_code == 409
    assert lookup(client, kind).json() == dict(saved, replayed=True)
    fresh = client.post(url, json=dict(accepted, request_id='second')).json()
    assert fresh['num'] != saved['num']
    assert len(client.get(url).json()) == 2
    assert balances(server) == before


@pytest.mark.parametrize('kind,query', [('purchase', 'q_cg_order'), ('sale', 'q_xs_order'), ('quote', 'q_xs_quote')])
def test_source_receipt_current_maker_rights_and_customer_scope(trade, kind, query):
    client, server = trade
    uid, web, phone = account(client, server, 'maker', {'menu:' + query: False})
    url, data = path(kind), source(kind)
    original = client.post(url, headers=phone, json=data).json()
    assert original == dict(data, num=original['num'], kind=key(kind), total=18)
    assert lookup(client, kind).status_code == 404
    assert client.post(url, json=data).json()['num'] != original['num']

    def denied():
        for headers in (web, phone):
            for response in (lookup(client, kind, headers), client.post(url, headers=headers, json=data)):
                assert response.status_code == 403 and original['num'] not in response.text

    def grant(perms):
        client.put(f'/api/users/{uid}/perms', json=dict(perms=perms)).raise_for_status()

    denied()
    for perm in ('menu:' + key(kind), 'products', target(kind), 'suppliers' if kind == 'purchase' else 'customers'):
        grant({perm: False})
        denied()
    # No rights to the destination bill are needed to confirm the source order.
    grant({'menu:' + target(kind): False})
    if kind != 'purchase':
        post(client, 'customers', name='D')
        post(client, 'custauth', username='maker', customers=['D'])
        denied()
        post(client, 'custauth', username='maker', customers=['C'])
    assert lookup(client, kind, phone).json() == dict(original, replayed=True)
    assert client.post(url, headers=web, json=data).json() == dict(original, replayed=True)
    assert len(client.get(url).json()) == 2


@pytest.mark.parametrize('operation', ['lookup', 'retry', 'conversion'])
@pytest.mark.parametrize('case,code', [('logout', 401), ('restore', 409), ('scope', 403), ('revoke', 403)])
def test_order_receipt_rechecks_session_on_same_snapshot(trade, monkeypatch, case, code, operation):
    client, server = trade
    uid, web, phone = account(client, server, 'maker')
    post(client, 'customers', name='D')
    data = source('sale')
    saved = client.post(path('sale'), json=data, headers=web).json()
    if operation == 'conversion':
        convert = dict(num=saved['num'], mdate=DAY, request_id='first')
        bill = client.post(path('sale') + '/tobill', json=convert, headers=web).json()['billnum']
    before = balances(server)

    def change(c):
        if case == 'logout':
            c.execute("DELETE FROM auth_tokens WHERE username='maker'")
        elif case == 'restore':
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif case == 'scope':
            c.execute("INSERT INTO customer_auth(username,customer) VALUES('maker','D')")
        else:
            c.execute('UPDATE users SET perms=? WHERE id=?', ('{"menu:q_xs_order":false}', uid))

    _before_write(server, monkeypatch, change)
    if operation == 'conversion':
        r = client.get('/api/order-receipt/sale?request_id=first', headers=phone)
        assert bill not in r.text
    elif operation == 'retry':
        r = client.post(path('sale'), json=data, headers=phone)
    else:
        r = lookup(client, 'sale', phone)
    assert r.status_code == code and saved['num'] not in r.text
    assert balances(server) == before
    assert scalar(server, 'SELECT COUNT(*) FROM sale_porders') == 1


@pytest.mark.parametrize('sql', [
    "UPDATE quote_orders SET memo='other' WHERE num=?",
    "UPDATE quote_orders SET operator='other' WHERE num=?",
    "UPDATE quote_order_items SET price=6,qty=3 WHERE num=?",
    "UPDATE quote_order_items SET total=9 WHERE num=?",
    "DELETE FROM quote_order_items WHERE num=?",
])
def test_quote_receipt_checks_actual_source(trade, sql):
    client, server = trade
    data = source('quote')
    num = post(client, 'quote', **data)['num']
    with closing(server.db()) as c:
        c.execute(sql, (num,))
        c.commit()
    assert lookup(client, 'quote').status_code == 409
    assert client.post(path('quote'), json=data).status_code == 409
    assert scalar(server, 'SELECT COUNT(*) FROM quote_orders') == 1


def test_order_receipt_separate_from_conversions_and_other_kinds(trade):
    client, server = trade
    for kind in SOURCES:
        data = source(kind)
        url = path(kind)
        saved = client.post(url, json=data).json()
        assert saved['kind'] == key(kind)
        assert lookup(client, kind).json() == dict(saved, replayed=True)
    sale = lookup(client, 'sale').json()
    conversion = dict(mdate=DAY, request_id='first', num=sale['num'])
    bill = post(client, 'porder/sale/tobill', **conversion)
    assert client.get('/api/order-receipt/sale?request_id=first').json()['billnum'] == bill['billnum']
    assert lookup(client, 'sale').json() == sale
    assert scalar(server, 'SELECT COUNT(*) FROM trade_requests') == 4


def test_order_queries_require_valid_id_and_only_stock_errors_mention_moves(trade):
    client, _ = trade
    for kind in SOURCES:
        for suffix in ('', '?request_id=', '?request_id=a/b', '?request_id=' + 'a' * 129):
            assert client.get(path(kind) + '/receipt' + suffix).status_code == 422
        missing = lookup(client, kind)
        assert missing.status_code == 404 and '库存流水' not in missing.json()['detail']
    for route in ('check', 'transfer', 'matplan'):
        r = client.get('/api/' + route + '/receipt?request_id=first')
        assert r.status_code == 404 and '库存流水' in r.json()['detail']


def test_incomplete_source_rolls_back_and_old_clients_work(trade, monkeypatch):
    client, server = trade
    url, data = path('purchase'), source('purchase')
    for invalid in ('', 'a/b', None, False, 'a' * 129):
        assert client.post(url, json=dict(data, request_id=invalid)).status_code == 422
    assert client.post(url, json=dict(data, wid=999)).status_code == 400

    def fail(*args):
        raise server.HTTPException(503, 'synthetic failure')

    with monkeypatch.context() as patch:
        patch.setattr(server, '_store_stock_request', fail)
        assert client.post(url, json=data).status_code == 503
    assert lookup(client, 'purchase').status_code == 404
    for table in ('purchase_porders', 'purchase_porder_items', 'trade_requests', 'production_sequences'):
        assert not scalar(server, 'SELECT COUNT(*) FROM ' + table)
    saved = client.post(url, json=data).json()
    assert saved['num'].endswith('001')
    legacy = dict(data)
    legacy.pop('request_id')
    old = [client.post(url, json=legacy).json() for _ in range(2)]
    assert all(set(r) == {'num', 'total'} for r in old)
    assert len({r['num'] for r in [saved, *old]}) == 3
