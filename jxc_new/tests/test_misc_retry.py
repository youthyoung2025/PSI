"""Immediate stock documents must not post again after a lost response."""
from contextlib import closing

import pytest
from test_issue_guard import concurrent
from test_mobile_web import mobile
from test_production_permissions import account
from test_production_plan import cost_plan, material_balance, purchase_material, returned, single
from test_production_reversal import audit, post, stocks
from test_stock_access import snapshot

RETURN = '/api/misc/scrt'
LOOKUP = '/receipt?request_id=same-01'


def repeat(client, path, body):
    phone = mobile(client)
    replies = concurrent(lambda: client.post(path, json=body),
                         lambda: client.post(path, json=body, headers=phone),
                         lambda: client.post(path, json=body))
    assert all(r.is_success for r in replies), [r.text for r in replies]
    return [r.json() for r in replies]


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_one_material_return_and_later_partial_return(app, method):
    client, server = app
    plan = cost_plan(app, method)
    purchase_material(client, (10, 4))
    audit(client, single(client, plan, qty=10))
    assert material_balance(client) == (0, 0)
    body = dict(returned(plan, 1, 2), request_id='same-01', reason='余料', keyman='A')
    replies = repeat(client, RETURN, body)
    assert material_balance(client) == (3, 12)
    item = client.get('/api/matplan/' + plan).json()['items'][0]
    assert (item['returned'], item['net']) == (3, 7)
    saved, = [r for r in replies if not r.get('replayed')]
    assert replies.count(dict(saved, replayed=True)) == 2
    assert saved == dict(ok=1, num=saved['num'], request_id='same-01', kind='scrt',
                         audit='已审核', total=297, mdate=body['mdate'], wid=1, plan_num=plan,
                         reason='余料', partner='余料', keyman='A', items=[dict(i, memo='') for i in body['items']])
    assert saved['num'].startswith('TL')
    for change in (dict(plan_num=''), dict(keyman='B'), dict(items=body['items'][::-1])):
        assert client.post(RETURN, json=dict(body, **change)).status_code == 409
    other = post(client, 'misc/scrt', **dict(body, request_id='next'))
    assert other['num'] != saved['num']
    assert material_balance(client) == (6, 24)
    before = snapshot(server)
    assert client.get(RETURN + LOOKUP, headers=mobile(client)).json() == dict(saved, replayed=True)
    assert client.post(RETURN, json=dict(body, plan_num=' ' + plan)).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


@pytest.mark.parametrize('kind,prefix,qty', [('baoyi', 'BY', 12), ('baosun', 'BS', 8)])
def test_one_stock_adjustment(app, kind, prefix, qty):
    client, server = app
    path = '/api/misc/' + kind
    body = dict(returned('', 2), request_id='same-01', reason='盘点', partner='仓库')
    replies = repeat(client, path, body)
    assert stocks(server)[1] == qty
    saved, = [r for r in replies if not r.get('replayed')]
    assert replies.count(dict(saved, replayed=True)) == 2
    assert saved['num'].startswith(prefix) and saved['kind'] == kind
    assert saved['total'] == 198 and saved['partner'] == '仓库'
    state = snapshot(server)
    assert len([r for r in state['stock_moves'] if r['billnum'] == saved['num']]) == 1
    assert client.get(path + LOOKUP, headers=mobile(client)).json() == dict(saved, replayed=True)
    assert client.post(path, json=dict(body, reason='改动')).status_code == 409
    assert snapshot(server) == state


def test_failed_return_and_receipt_failure_roll_back_everything(app, monkeypatch):
    client, server = app
    plan = cost_plan(app, 'fifo')
    purchase_material(client, (4, 5))
    audit(client, single(client, plan, qty=4))
    body = dict(returned(plan, 4), request_id='same-01')
    before = snapshot(server)
    assert client.post(RETURN, json=dict(returned(plan, 5), request_id='same-01')).status_code == 409
    assert client.get(RETURN + LOOKUP).status_code == 404

    def fail(*args):
        raise server.HTTPException(503, 'synthetic receipt failure')

    with monkeypatch.context() as patch:
        patch.setattr(server, '_store_stock_request', fail)
        assert client.post(RETURN, json=body).status_code == 503
    assert snapshot(server) == before
    assert client.get(RETURN + LOOKUP).status_code == 404
    post(client, 'misc/scrt', **body)
    assert material_balance(client) == (4, 20)


@pytest.mark.parametrize('action', ['edit', 'delete', 'line', 'move', 'proof', 'header'])
def test_changed_or_missing_return_is_not_confirmed_or_reposted(app, action):
    client, server = app
    body = dict(returned('', 2), request_id='same-01')
    num = post(client, 'misc/scrt', **body)['num']
    url = RETURN + '/' + num
    if action == 'edit':
        client.put(url, json=body).raise_for_status()  # Identical lines, but new posting.
    elif action == 'delete':
        client.delete(url).raise_for_status()
        assert stocks(server)[1] == 10
    else:
        sql = {'line': "UPDATE misc_stock_items SET memo='other' WHERE num=?",
               'move': "UPDATE stock_moves SET price=0 WHERE billnum=?",
               'proof': "UPDATE inventory_reversals SET state='{}' WHERE billnum=?",
               'header': "UPDATE misc_stock SET plan_num='wrong' WHERE num=?"}
        with closing(server.db()) as c:
            c.execute(sql[action], (num,))
            c.commit()
    before = snapshot(server)
    assert client.get(RETURN + LOOKUP).status_code == 409
    assert client.post(RETURN, json=body).status_code == 409
    assert snapshot(server) == before


@pytest.mark.parametrize('kind,permission', [('scrt', 'menu:q_sc_ret'), ('baoyi', 'menu:baoyi'),
                                              ('baosun', 'menu:r2_baosun'), ('scrt', 'products')])
def test_misc_actor_and_current_rights(app, kind, permission):
    client, server = app
    uid, web, phone = account(client, server, 'storekeeper')
    path = '/api/misc/' + kind
    body = dict(returned('', 1), request_id='same-01')
    saved = client.post(path, headers=phone, json=body).json()
    assert client.get(path + LOOKUP, headers=web).json() == dict(saved, replayed=True)
    assert client.get(path + LOOKUP).status_code == 404
    assert client.post(path, json=body).json()['num'] != saved['num']
    client.put(f'/api/users/{uid}/perms', json={'perms': {permission: False}}).raise_for_status()
    before = snapshot(server)
    for headers in (web, phone):
        for r in (client.get(path + LOOKUP, headers=headers), client.post(path, json=body, headers=headers)):
            assert r.status_code == 403 and saved['num'] not in r.text
    assert snapshot(server) == before


def test_create_only_cannot_read_back_material_cost(app):
    client, server = app
    _, web, phone = account(client, server, 'maker', {'menu:q_sc_ret': False})
    body = dict(returned('', 1), request_id='same-01')
    saved = client.post(RETURN, headers=phone, json=body).json()
    assert saved['items'] == [dict(pid=1, qty=1, price=99, memo='')]
    assert client.get(RETURN + LOOKUP, headers=phone).status_code == 403
    assert client.post(RETURN, headers=web, json=body).status_code == 403
    assert stocks(server)[1] == 11
    created = client.post(RETURN, headers={**web, 'X-JXC-Client': 'desktop-web'},
                          json=dict(body, request_id='next')).raise_for_status().json()
    assert 'expected' not in created


@pytest.mark.parametrize('kind', ['scrt', 'baoyi', 'baosun'])
def test_desktop_posting_receipt_binds_exact_version_only_for_desktop(app, kind):
    client, server = app
    _, web, phone = account(client, server, 'clerk')
    desktop = {**web, 'X-JXC-Client': 'desktop-web'}
    path = '/api/misc/' + kind
    body = dict(returned('', 1), request_id='same-01')
    result = client.post(path, headers=desktop, json=body).raise_for_status().json()
    url = path + '/' + result['num']
    version = client.get(url, headers=desktop).json()['head']['expected']
    assert result.get('expected') == version
    assert client.get(path + LOOKUP, headers=desktop).json() == dict(result, replayed=True)
    assert client.post(path, headers=desktop, json=body).json() == dict(result, replayed=True)
    for headers in (web, phone):
        reply = client.get(path + LOOKUP, headers=headers).raise_for_status().json()
        assert 'expected' not in reply and dict(reply, expected=version) == dict(result, replayed=True)
    same = client.put(url, headers={**desktop, 'X-JXC-Expected': version}, json=body).raise_for_status().json()
    assert same['expected'] != version and same['total'] == result['total']
    assert client.get(path + LOOKUP, headers=desktop).status_code == 409
    assert client.delete(url, headers={**desktop, 'X-JXC-Expected': version}).status_code == 409


def test_misc_conflicting_submissions_and_closed_period(app):
    client, server = app
    body = dict(returned('', 2), request_id='same-01')
    other = dict(returned('', 1), request_id='same-01')
    replies = concurrent(lambda: client.post(RETURN, json=body), lambda: client.post(RETURN, json=other))
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = body if replies[0].is_success else other
    saved = next(r.json() for r in replies if r.is_success)
    assert stocks(server)[1] == 10 + winner['items'][0]['qty']
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (body['mdate'][:7],))
        c.commit()
    before = snapshot(server)
    assert client.get(RETURN + LOOKUP).json() == dict(saved, replayed=True)
    assert client.post(RETURN, json=winner).json() == dict(saved, replayed=True)
    assert client.post(RETURN, json=dict(body, request_id='next')).status_code == 409
    assert snapshot(server) == before


def test_misc_request_scope_and_legacy_clients(app):
    client, server = app
    body = returned('', 1)
    for invalid in ('', None, False, 'x/y', 'x' * 129):
        assert client.post(RETURN, json=dict(body, request_id=invalid)).status_code == 422
    assert len({post(client, 'misc/scrt', **body)['num'] for _ in range(2)}) == 2
    for kind in ('scrt', 'baoyi', 'baosun', 'misc_in', 'misc_out'):
        path = '/api/misc/' + kind
        saved = post(client, 'misc/' + kind, **body, request_id='same-01')
        if kind in ('misc_in', 'misc_out'):
            assert saved['audit'] == '待审核' and saved['expected'] and saved['request_id'] == 'same-01'
            assert client.get(path + LOOKUP, headers=mobile(client)).json() == dict(saved, replayed=True)
        assert client.get(path + LOOKUP).json() == dict(saved, replayed=True)
    assert stocks(server)[1] == 13
    with closing(server.db()) as c:
        assert {r[0] for r in c.execute("SELECT kind FROM trade_requests")} == {'scrt', 'baoyi', 'baosun', 'misc_in', 'misc_out'}
