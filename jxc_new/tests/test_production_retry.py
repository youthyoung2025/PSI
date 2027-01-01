"""Production receipts: retry is not a second delivery or a new approval."""
from contextlib import closing
from datetime import date

import pytest
from conftest import production_headers, production_review
from test_issue_guard import concurrent
from test_mobile_web import mobile
from test_production_permissions import account, grant
from test_production_plan import plan_for
from test_production_reversal import moves, stocks

PATH = '/api/production/in_batch'
LOOKUP = '/api/production/in-receipt?request_id=repeat-in'
DAY = date.today().isoformat()
BODY = dict(mdate=DAY, wid=1, dept='3', request_id='repeat-in',
            items=[dict(pid=2, qty=2, price=0), dict(pid=2, qty=1, price=3)])


def test_concurrent_receipt_then_review_and_reverse(app):
    client, server = app
    phone = mobile(client)
    with closing(server.db()) as c:
        c.execute('UPDATE products SET price_in=5 WHERE id=2')
        c.commit()
    responses = concurrent(lambda: client.post(PATH, json=BODY),
                           lambda: client.post(PATH, json=BODY, headers=phone),
                           lambda: client.post(PATH, json=BODY))
    assert all(r.is_success for r in responses), [r.text for r in responses]
    assert len({r.json()['num'] for r in responses}) == 1
    saved, = [r.json() for r in responses if not r.json().get('replayed')]
    num = saved['num']
    assert saved['total'] == 13 and saved['items'] == [dict(pid=2, qty=2, price=5), dict(pid=2, qty=1, price=3)]
    assert saved['kind'] == 'prod_in' and saved['request_id'] == 'repeat-in'
    assert saved['mdate'] == DAY and saved['wid'] == 1 and saved['plan_num'] == ''
    assert not moves(server, num) and not stocks(server).get(2)
    assert client.get(LOOKUP, headers=phone).json() == dict(saved, replayed=True)
    with closing(server.db()) as c:
        c.execute('UPDATE products SET price_in=8 WHERE id=2')
        c.commit()
    assert client.post(PATH, json=dict(BODY, memo='different')).status_code == 409
    assert client.post(PATH, json=dict(BODY, items=BODY['items'][::-1])).status_code == 409
    production_review(client, num).raise_for_status()
    confirmed = client.post(PATH, json=BODY, headers=phone).json()
    assert confirmed == dict(saved, replayed=True, audit='已审核')
    assert stocks(server)[2] == 3 and len(moves(server, num)) == 2
    production_review(client, num, '待审核').raise_for_status()
    checked = client.get(LOOKUP).json()
    assert checked == dict(saved, replayed=True)
    stale = client.post('/api/production/' + num + '/audit', json={'status': '已审核'},
                        headers={'X-JXC-Expected': checked['expected']})
    assert stale.status_code == 409
    assert not moves(server, num) and not stocks(server).get(2)
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(*) FROM productions').fetchone()[0] == 2
        assert c.execute('SELECT COUNT(*) FROM production_audit_logs').fetchone()[0] == 2


def test_single_receipt_and_independent_batches(app):
    client, _ = app
    path = '/api/production/in'
    body = dict(mdate=DAY, wid=1, pid=2, qty=1)
    first = client.post(path, json=dict(body, request_id='repeat-in')).json()
    assert client.post(path, json=dict(body, request_id='repeat-in')).json() == dict(first, replayed=True)
    assert client.get(LOOKUP).json()['num'] == first['num']
    assert client.post(path, json=dict(body, request_id='repeat-in', qty=2)).status_code == 409
    second = client.post(path, json=dict(body, request_id='second')).json()
    old = [client.post(path, json=body).json()['num'] for _ in range(2)]
    assert len({first['num'], second['num'], *old}) == 4


def test_invalid_failed_and_closed_receipt(app):
    client, server = app
    for value in ('', ' bad', 'a/b', 'x' * 129, None, False, 1):
        assert client.post(PATH, json=dict(BODY, request_id=value)).status_code in (400, 422)
    assert client.get('/api/production/in-receipt?request_id=bad/').status_code == 422
    assert client.post(PATH, json=dict(BODY, items=[dict(pid=2, qty=-1)])).status_code == 400
    assert client.get(LOOKUP).status_code == 404
    with closing(server.db()) as c:
        for table in ('productions', 'trade_requests'):
            assert not c.execute('SELECT 1 FROM ' + table).fetchone()
    saved = client.post(PATH, json=BODY).json()
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (DAY[:7],))
        c.commit()
    assert client.post(PATH, json=BODY).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=dict(BODY, request_id='closed')).status_code == 409
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(*) FROM trade_requests').fetchone()[0] == 1


def test_receipt_plan_and_create_only(app):
    client, server = app
    plan = plan_for(client, qty=3)
    _, web, phone = account(client, server, 'writer', {'menu:q_prod_in': False})
    assert client.post(PATH, headers=web, json=BODY).status_code == 409
    data = dict(BODY, plan_num=' ' + plan + ' ')
    first = client.post(PATH, headers=phone, json=data).json()
    assert first['plan_num'] == plan and first['expected'] is None and 'items' not in first
    for headers in (web, phone):
        assert client.get(LOOKUP, headers=headers).status_code == 403
        assert client.post(PATH, headers=headers, json=data).status_code == 403
    saved = client.post(PATH, json=data).json()
    assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=dict(data, plan_num=plan)).json()['num'] == saved['num']
    assert client.post(PATH, json=BODY).status_code == 409


@pytest.mark.parametrize('change', ['epoch', 'login'])
def test_inflight_lookup_does_not_cross_reset_or_logout(app, monkeypatch, change):
    client, server = app
    saved = client.post(PATH, json=BODY).json()
    original = server._token_get

    def after_auth(*args, **kwargs):
        user = original(*args, **kwargs)
        with closing(server.db()) as c:
            if change == 'epoch':
                c.execute("UPDATE settings SET value='reset' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            else:
                c.execute('DELETE FROM auth_tokens')
            c.commit()
        return user

    monkeypatch.setattr(server, '_token_get', after_auth)
    result = client.get(LOOKUP)
    assert result.status_code == (409 if change == 'epoch' else 401)
    assert saved['num'] not in result.text


@pytest.mark.parametrize('change', ['edit', 'delete', 'read', 'create', 'department'])
def test_no_confirmation_of_deleted_changed_or_hidden_receipt(app, change):
    client, server = app
    uid, web, phone = account(client, server, 'maker')
    body = dict(BODY, items=[dict(pid=2, qty=2, price=5)])
    saved = client.post(PATH, headers=phone, json=body).json()
    num = saved['num']
    assert client.get(LOOKUP).status_code == 404
    assert client.post(PATH, json=body).json()['num'] != num
    assert client.get(LOOKUP, headers=web).json() == dict(saved, replayed=True)
    url = '/api/production/' + num
    if change == 'edit':
        client.put(url, headers=production_headers(client, url), json=body).raise_for_status()
    elif change == 'delete':
        client.delete(url, headers=production_headers(client, url)).raise_for_status()
    elif change == 'read':
        grant(client, uid, 'prod_in', {}, **{'menu:q_prod_in': False})
    elif change == 'create':
        grant(client, uid, 'prod_in', dict(create=False))
    else:
        grant(client, uid, 'prod_in', dict(scope='department', department=1))
    for headers in (web, phone):
        for response in (client.get(LOOKUP, headers=headers), client.post(PATH, headers=headers, json=body)):
            assert response.status_code in ((409,) if change in ('edit', 'delete') else (403, 404))
            assert num not in response.text
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(DISTINCT num) FROM productions').fetchone()[0] == (1 if change == 'delete' else 2)
        assert not c.execute('SELECT 1 FROM stock_moves').fetchone()
