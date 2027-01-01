"""Count retries include unchanged products, which have no adjustment lines."""
from contextlib import closing

import pytest
from conftest import count_body, misc_headers
from test_inventory_sync import DAY, balances, bill, count_state, item, post
from test_issue_guard import concurrent
from test_mobile_web import mobile
from test_period_integrity import work
from test_production_permissions import account

PATH = '/api/check'
LOOKUP = PATH + '/receipt?request_id=count-1'


def count(client, headers, *lines):
    return count_body(client, dict(wid=1, mdate=DAY, memo='复盘', request_id='count-1',
                                   items=[dict(pid=pid, qty=qty) for pid, qty in lines]), headers)


def counts(server):
    with closing(server.db()) as c:
        return tuple(c.execute(f"SELECT COUNT(*) FROM {table} WHERE {field} LIKE 'PD%'").fetchone()[0]
                     for table, field in [('misc_stock', 'num'), ('purchase_orders', 'num'),
                                          ('inventory_reversals', 'billnum'), ('stock_moves', 'billnum'),
                                          ('misc_stock_items', 'num'), ('purchase_items', 'num')])


@pytest.mark.parametrize('blind', [False, True])
@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_same_unchanged_count_only_creates_one_pending_document(app, method, blind):
    client, server = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(10))
    _, web, phone = account(client, server, 'checker', {'menu:stock': not blind})
    body = count(client, web, (1, 10), (2, 10))
    before = balances(app)
    replies = concurrent(lambda: client.post(PATH, json=body, headers=web),
                         lambda: client.post(PATH, json=body, headers=phone),
                         lambda: client.post(PATH, json=body, headers=web))
    assert all(r.is_success for r in replies), [r.text for r in replies]
    assert balances(app) == before
    pending = work(client, phone)['check', False]
    assert (*counts(server), pending) == (1, 1, 1, 0, 0, 0, 1)
    saved, = [r.json() for r in replies if not r.json().get('replayed')]
    assert saved == dict(kind='check', num=saved['num'], request_id='count-1', audit='待审核',
                         mdate=DAY, wid=1, memo='复盘', items=[dict(pid=1, qty=10), dict(pid=2, qty=10)])
    assert saved['num'].startswith('PD')
    assert [r.json() for r in replies].count(dict(saved, replayed=True)) == 2
    assert client.get(LOOKUP, headers=phone).json() == dict(saved, replayed=True)
    assert client.get('/api/miscq/' + saved['num'], headers=web).json()['items'] == []
    other = client.post(PATH, json=dict(body, request_id='count-2'), headers=web).json()
    assert other['num'] != saved['num']
    assert counts(server) == (2, 2, 2, 0, 0, 0)


@pytest.mark.parametrize('method', ['moving', 'fifo'])
@pytest.mark.parametrize('qty', [0, 8.5, 12])
def test_mixed_count_retry_keeps_original_quantities_and_value(app, method, qty):
    client, server = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', item(10))
    _, web, phone = account(client, server, 'blind', {'menu:stock': False})
    body = count(client, web, (2, qty), (1, 10))
    before = balances(app)
    first, second = concurrent(lambda: client.post(PATH, headers=phone, json=body),
                               lambda: client.post(PATH, headers=web, json=body))
    assert first.is_success and second.is_success
    saved, = [r.json() for r in (first, second) if not r.json().get('replayed')]
    num = saved['num']
    assert saved == dict(kind='check', request_id='count-1', num=num, audit='待审核',
                         mdate=DAY, wid=1, memo='复盘', items=[dict(pid=2, qty=qty), dict(pid=1, qty=10)])
    assert counts(server) == (1, 1, 1, 1, 1, 1)
    assert balances(app) == (qty, qty * 5, qty, qty if method == 'fifo' else 0)
    route = '/api/miscq/' + num
    for status in ('已审核', '待审核'):
        client.post(route + '/audit', json=dict(status=status)).raise_for_status()
        state = count_state(server)
        replay = dict(saved, replayed=True, audit=status)
        assert client.get(LOOKUP, headers=phone).json() == replay
        assert client.post(PATH, headers=web, json=body).json() == replay
        stale = client.post(PATH, headers=phone, json=dict(body, request_id='count-2'))
        assert stale.status_code == 409 and stale.headers['X-JXC-Conflict'] == 'count-version'
        assert count_state(server) == state
    path = '/api/mobile/document/check/' + num
    client.delete(path, headers=misc_headers(client, path, phone)).raise_for_status()
    assert balances(app) == before
    assert counts(server) == (0, 0, 0, 0, 0, 0)
    state = count_state(server)
    assert client.get(LOOKUP, headers=phone).status_code == 409
    assert client.post(PATH, json=body, headers=web).status_code == 409
    assert count_state(server) == state


def test_count_request_conflict_including_unchanged_rows(app):
    client, server = app
    bill(client, 'purchase', item(10))
    body = count(client, None, (1, 10), (2, 10))
    other = dict(body, memo='第二批')
    replies = concurrent(lambda: client.post(PATH, json=body), lambda: client.post(PATH, json=other))
    assert sorted(r.status_code for r in replies) == [200, 409]
    data = body if replies[0].is_success else other
    saved = next(r.json() for r in replies if r.is_success)
    lines = body['items']
    state = count_state(server)
    for change in (dict(wid=2), dict(mdate='2025-01-01'), dict(items=lines[::-1]), dict(items=lines[:1]),
                   dict(items=[dict(lines[0], qty=9), lines[1]]),
                   dict(items=[lines[0], dict(lines[1], count_version='a' * 64)])):
        assert client.post(PATH, json=dict(data, **change)).status_code == 409
    assert count_state(server) == state
    assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    bill(client, 'sale', item(1, 7))
    after = count_state(server)
    assert client.post(PATH, json=data).json() == dict(saved, replayed=True)
    assert count_state(server) == after


def test_count_only_maker_with_current_rights_recovers(app):
    client, server = app
    uid, web, phone = account(client, server, 'counter', {'menu:r2_pandian': False})
    body = count(client, web, (1, 10))
    saved = client.post(PATH, headers=phone, json=body).json()
    assert client.get(LOOKUP).status_code == 404
    assert client.post(PATH, json=count(client, None, (1, 10))).json()['num'] != saved['num']
    state = count_state(server)
    for right in ('menu:r2_pandian', 'reports', 'menu:check', 'products', 'stock'):
        client.put(f'/api/users/{uid}/perms', json={'perms': {right: False}}).raise_for_status()
        for headers in (web, phone):
            for r in (client.get(LOOKUP, headers=headers), client.post(PATH, json=body, headers=headers)):
                assert r.status_code == 403 and saved['num'] not in r.text
    client.put(f'/api/users/{uid}/perms', json={'perms': {}}).raise_for_status()
    assert client.get(LOOKUP, headers=web).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=body, headers=phone).json() == dict(saved, replayed=True)
    assert count_state(server) == state


@pytest.mark.parametrize('sql', [
    "UPDATE misc_stock SET reason='other' WHERE num=?",
    "UPDATE purchase_orders SET memo='other' WHERE num=?",
    "UPDATE misc_stock_items SET qty=7 WHERE num=?",
    "DELETE FROM purchase_items WHERE num=?",
    "UPDATE stock_moves SET direction=1 WHERE billnum=?",
    "DELETE FROM inventory_reversals WHERE billnum=?",
    "UPDATE inventory_reversals SET state='{}' WHERE billnum=?",
    "UPDATE misc_stock SET audit='unknown' WHERE num=?",
])
def test_count_receipt_needs_both_documents_and_original_posting(app, sql):
    client, server = app
    body = count(client, None, (1, 8))
    num = client.post(PATH, json=body).json()['num']
    with closing(server.db()) as c:
        c.execute(sql, (num,))
        c.commit()
    state = count_state(server)
    assert client.get(LOOKUP).status_code == 409
    assert client.post(PATH, json=body).status_code == 409
    assert count_state(server) == state


def test_count_failure_legacy_clients_and_closed_period(app, monkeypatch):
    client, server = app
    body = count(client, None, (1, 10))
    for bad in ('', 'a/b', None, False, 'a' * 129):
        assert client.post(PATH, json=dict(body, request_id=bad)).status_code == 422
    legacy = dict(body)
    legacy.pop('request_id')
    old = [client.post(PATH, json=legacy).json() for _ in range(2)]
    assert all(set(r) == {'num'} for r in old) and old[0] != old[1]
    state = count_state(server)

    def fail(*args):
        raise server.HTTPException(503, 'synthetic failure')

    with monkeypatch.context() as patch:
        patch.setattr(server, '_store_stock_request', fail)
        assert client.post(PATH, json=count(client, None, (1, 7))).status_code == 503
    assert count_state(server) == state
    assert client.get(LOOKUP).status_code == 404
    saved = client.post(PATH, json=body).json()
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (DAY[:7],))
        c.commit()
    state = count_state(server)
    assert client.get(LOOKUP, headers=mobile(client)).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=body).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=dict(body, request_id='count-2')).status_code == 409
    assert count_state(server) == state
