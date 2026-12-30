"""Lookup and posting share inclusive thresholds and the oldest tie-breaker for old imports."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier

import pytest

from test_production_permissions import account
from test_stock_access import _before_write
from test_workflows import change_headers, edit_bill, line, order, post, scalar, trade


TIERS = '/api/price_tiers'
TIER = dict(pid=1, min_qty=2, price=12)
WEB = {'X-JXC-Client': 'desktop-web'}


def _review(client, headers=None, pid=1):
    result = client.get(TIERS, params=dict(pid=pid, review=1), headers=headers)
    result.raise_for_status()
    data = result.json()
    assert data['pid'] == pid and len(data['expected']) == 64 and 'job_epoch' not in data
    return data


def _headers(review, headers=None):
    return {**(headers or {}), **WEB, 'X-JXC-Expected': review['expected']}


@pytest.mark.parametrize('denied', ['menu:bizcenter', 'products', 'menu:products', 'sale', 'menu:sale', 'customers'])
def test_tier_management_is_distinct_from_sale_entry(trade, denied):
    client, server = trade
    _, user, _ = account(client, server, 'clerk', {denied: False})
    post(client, 'price_tiers', **TIER)
    before = _review(client)
    for suffix in ('', '?pid=1', '?pid=1&review=1'):
        assert client.get(TIERS + suffix, headers=user).status_code == 403
    assert client.post(TIERS, json=dict(TIER, price=1), headers=user).status_code == 403
    assert client.delete(TIERS + '/' + str(before['rows'][0]['id']), headers=user).status_code == 403
    assert _review(client) == before
    lookup = client.get('/api/price_lookup?pid=1&qty=3', headers=user)
    can_sell = denied in ('menu:bizcenter', 'menu:products')
    if can_sell:
        assert lookup.json() == dict(price=12, source='tier')
    else:
        assert lookup.status_code == 403
    # An ordinary sale using automatic pricing must still charge the original amount.
    result = client.post('/api/sale', json=order('sale', line(3, 0)), headers=user if can_sell else {})
    assert result.json()['total'] == 36
    assert scalar(server, 'SELECT money FROM customers') == 36
    assert scalar(server, 'SELECT qty FROM stock') == 7


@pytest.mark.parametrize('action', ['save', 'delete'])
@pytest.mark.parametrize('change,code', [('logout', 401), ('restore', 409), ('revoke', 403), ('stop', 400)])
def test_tier_write_checks_current_account_and_product(app, monkeypatch, action, change, code):
    client, server = app
    uid, user, _ = account(client, server, 'clerk', {'stock': False, 'menu:stock': False})
    post(client, 'price_tiers', **TIER)
    before = _review(client, user)

    def invalidate(c):
        if change == 'logout':
            c.execute("DELETE FROM auth_tokens WHERE username='clerk'")
        elif change == 'restore':
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif change == 'stop':
            c.execute('UPDATE products SET stop=1 WHERE id=1')
        else:
            c.execute('UPDATE users SET perms=? WHERE id=?', ('{"menu:products":false}', uid))

    _before_write(server, monkeypatch, invalidate)
    headers = _headers(before, user)
    if action == 'delete':
        result = client.delete(TIERS + '/' + str(before['rows'][0]['id']), headers=headers)
    else:
        result = client.post(TIERS, json=dict(TIER, price=1), headers=headers)
    assert result.status_code == code
    assert client.get(TIERS).json() == before['rows']


def test_tier_review_binds_actor_book_product_and_default_price(app):
    client, server = app
    _, user, _ = account(client, server, 'clerk')
    old = _review(client)
    assert client.get(TIERS + '?review=1').status_code == 409
    for invalid in (WEB, {'X-JXC-Expected': ''}, {'X-JXC-Expected': 'bad'}, _headers(old, user),
                    _headers(_review(client, pid=2)), [('X-JXC-Expected', old['expected'])] * 2):
        assert client.post(TIERS, json=TIER, headers=invalid).status_code == 409
    for body in (dict(TIER, pid=True), dict(TIER, expected=old['expected']), dict(TIER, price='')):
        assert client.post(TIERS, json=body).status_code == 422
    for sql, args in [('UPDATE products SET price_sale=17 WHERE id=1', ()),
                      ("UPDATE settings SET value='other' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))]:
        with closing(server.db()) as c:
            c.execute(sql, args)
            c.commit()
        assert client.post(TIERS, json=TIER, headers=_headers(old)).status_code == 409
        old = _review(client)
        assert old['rows'] == []
    body = dict(TIER, min_qty=0.5, price=0)
    client.post(TIERS, json=body, headers=_headers(old)).raise_for_status()
    assert client.get('/api/price_lookup?pid=1&qty=0.5').json() == dict(price=0, source='tier')
    assert client.get('/api/price_lookup?pid=1&qty=0.4999999999').json() == dict(price=17, source='default')
    for query in ('pid=999', 'pid=1&qty=0', 'pid=1&qty=-1'):
        assert client.get('/api/price_lookup?' + query).status_code == 400
    fresh = _review(client)
    target = TIERS + '/' + str(fresh['rows'][0]['id'])
    assert client.delete(target, headers=WEB).status_code == 409
    assert client.delete(target, headers=_headers(old)).status_code == 409
    assert client.delete(target, headers=_headers(fresh, user)).status_code == 409
    assert _review(client) == fresh
    client.delete(target, headers=_headers(fresh)).raise_for_status()
    assert client.delete(target, headers=_headers(fresh)).status_code == 409
    assert client.get(TIERS).json() == []


@pytest.mark.parametrize('race', ['create', 'replace', 'delete'])
def test_competing_tier_edits_commit_only_once(app, race):
    client, server = app
    _, user, _ = account(client, server, 'clerk', {'stock': False, 'menu:stock': False})
    if race != 'create':
        post(client, 'price_tiers', **TIER)
    readers = [_review(client, h) for h in ({}, user)]
    start = Barrier(2)

    def submit(i):
        headers = _headers(readers[i], user if i else {})
        start.wait(timeout=20)
        if race == 'delete' and i:
            return client.delete(TIERS + '/' + str(readers[i]['rows'][0]['id']), headers=headers).status_code
        return client.post(TIERS, json=dict(TIER, price=8+i), headers=headers).status_code

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(submit, [0, 1]))
    assert sorted(results) == [200, 409]
    winner = results.index(200)
    assert [r['price'] for r in _review(client)['rows']] == ([] if race == 'delete' and winner else [8+winner])


def test_tier_lookup_is_same_as_posting(app):
    client, server = app
    with closing(server.db()) as conn:
        conn.executemany('INSERT INTO price_tiers(pid,min_qty,price) VALUES(?,?,?)',
                         [(1, 1, 8.3), (1, 3, 7.0000000001), (1, 3, 6), (1, 5, 4)])
        conn.commit()
    for qty, expected in [('2.9999999999', 8.3), ('3', 7.0000000001), ('5', 4)]:
        assert client.get('/api/price_lookup', params=dict(pid=1, qty=qty)).json()['price'] == expected
    result = client.post('/api/sale', json=dict(customer='X', mdate=date.today().isoformat(), wid=1,
                                                items=[dict(pid=1, qty=3, price=0)]))
    assert result.status_code == 200 and result.json()['total'] == 21.0000000003


@pytest.mark.parametrize('mode', ['new', 'edit'])
@pytest.mark.parametrize('tier', [False, True])
def test_web_sale_does_not_post_a_price_above_the_preview(trade, mode, tier):
    client, server = trade
    with closing(server.db()) as c:
        c.execute('UPDATE products SET price_sale=12 WHERE id=1')
        if tier:
            c.execute('INSERT INTO price_tiers(pid,min_qty,price) VALUES(1,2,8.0000000001)')
        c.commit()
    headers = {'X-JXC-Client': 'desktop-web'}
    url = '/api/sale'
    if mode == 'edit':
        original = post(client, 'sale', **order('sale', line(1, 6), request_id='old-sale'))
        url += '/' + original['num']
        headers = change_headers(client, url, 'edit', headers)
    send = client.put if mode == 'edit' else client.post
    body = order('sale', line(1, 3), line(2, 0), paid=1, pay_account='现金账户', request_id='web-price')

    def balances():
        with closing(server.db()) as c:
            return tuple([dict(r) for r in c.execute('SELECT * FROM ' + table + ' ORDER BY 1')] for table in
                         ('sale_orders', 'sale_items', 'stock', 'stock_moves', 'customers', 'bank_accounts',
                          'bank_bills', 'trade_requests', 'cost_moves', 'batch_moves', 'inv_batches'))

    before = balances()
    response = send(url, json=body, headers=headers)
    assert (response.status_code, scalar(server, 'SELECT money FROM customers')) == (409, 6 if mode == 'edit' else 0)
    assert '第 2 行' in response.text and ('8.0000000001' if tier else '12') in response.text
    assert balances() == before
    if mode == 'edit':
        assert client.get('/api/trade-receipt/sale?request_id=old-sale').json()['num'] == original['num']
    body['items'][1]['price'] = 8
    saved = send(url, json=body, headers=headers)
    assert saved.is_success and saved.json()['total'] == 19
    assert scalar(server, 'SELECT money FROM customers') == 18
    assert scalar(server, 'SELECT qty FROM stock') == 7
    assert scalar(server, 'SELECT COUNT(*) FROM bank_bills') == 1


def test_web_sale_zero_autoprice_and_converted_agreement_still_work(trade):
    client, server = trade
    headers = {'X-JXC-Client': 'desktop-web'}
    data = order('sale', line(1, 0), request_id='zero')
    first = client.post('/api/sale', json=data, headers=headers).json()
    assert first['total'] == 0
    with closing(server.db()) as c:
        c.execute('UPDATE products SET price_sale=12 WHERE id=1')
        c.commit()
    assert client.post('/api/sale', json=data, headers=headers).json() == dict(first, replayed=True, audit='待审核')
    quote = post(client, 'quote', **order('sale', line(1, 0)))
    number = post(client, 'quote/tosale', num=quote['num'], mdate=data['mdate'])['billnum']
    updated = edit_bill(client, '/api/sale/' + number, json=order('sale', line(1, 0), memo='ok'), headers=headers)
    assert updated.is_success and updated.json()['total'] == 0
    assert scalar(server, 'SELECT money FROM customers') == 0
    assert scalar(server, 'SELECT qty FROM stock') == 8
