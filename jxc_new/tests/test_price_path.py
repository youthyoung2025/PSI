"""Lookup and posting share inclusive thresholds and the oldest tie-breaker for old imports."""
from contextlib import closing
from datetime import date

import pytest

from test_workflows import change_headers, edit_bill, line, order, post, scalar, trade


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
