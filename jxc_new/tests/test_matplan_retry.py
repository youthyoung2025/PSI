"""Material plan creation must not multiply the plans available to issue."""
from contextlib import closing

import pytest
from test_issue_guard import DAY, concurrent
from test_production_permissions import account
from test_production_plan import material_balance, purchase_material
from test_production_reversal import audit, moves, post
from test_stock_access import _before_write, snapshot


PATH = '/api/matplan'
BODY = dict(mdate=DAY, wid=1, pid=2, qty=1.5, memo='装配', request_id='batch-1')
LOOKUP = PATH + '/receipt?request_id=batch-1'


@pytest.mark.parametrize('method,value', [('moving', 112), ('fifo', 130)])
def test_same_submission_yields_only_one_convertible_plan(app, method, value):
    client, server = app
    post(client, 'cost_method', method=method)
    with closing(server.db()) as c:
        c.execute('DELETE FROM stock WHERE pid=1')
        c.commit()
    purchase_material(client, (4, 10), (6, 20))
    post(client, 'bom', pid=2, mid=1, qty=2)
    replies = concurrent(lambda: client.post(PATH, json=BODY), lambda: client.post(PATH, json=BODY))
    assert all(r.is_success for r in replies), [r.text for r in replies]
    plans = client.get(PATH).json()
    assert {p['num'] for p in plans} == {r.json()['num'] for r in replies}
    issues = []
    for index, plan in enumerate(plans):
        issue = post(client, 'matplan/toling', num=plan['num'], mdate=DAY, dept='3',
                     receiver=f'操作员{index}')['num']
        assert not moves(server, issue)
        issues.append(issue)
    assert material_balance(client) == (10, 160)
    for issue in issues:
        audit(client, issue)
        assert moves(server, issue) == [(1, 1, 3, -1)]
    issued = material_balance(client)
    for issue in reversed(issues):
        audit(client, issue, '待审核')
        assert not moves(server, issue)
    assert material_balance(client) == (10, 160)
    assert (len(plans), len(issues), issued) == (1, 1, (7, value))
    saved, = [r.json() for r in replies if not r.json().get('replayed')]
    assert saved == dict(BODY, kind='matplan', num=plans[0]['num'], materials=1)
    assert saved['num'].startswith('JH')
    replay = dict(saved, replayed=True)
    assert [r.json() for r in replies].count(replay) == 1
    assert client.get(LOOKUP).json() == replay
    assert client.post(PATH, json=BODY).json() == replay
    assert len(client.get(PATH).json()) == 1


def test_independent_batches_keep_issue_warning_and_original_bom(app):
    client, server = app
    post(client, 'bom', pid=2, mid=1, qty=2)
    first = post(client, 'matplan', **BODY)
    other = post(client, 'matplan', **dict(BODY, request_id='batch-2'))
    assert first['num'] != other['num']
    request = dict(mdate=DAY, dept='3', receiver='A')
    issue = post(client, 'matplan/toling', num=first['num'], **request)['num']
    warning = client.post(PATH + '/toling', json=dict(request, num=other['num']))
    assert warning.status_code == 409 and warning.headers['X-JXC-Duplicate']
    audit(client, issue)
    with closing(server.db()) as c:
        c.execute('UPDATE boms SET qty=3 WHERE pid=2 AND mid=1')
        c.commit()
    before = snapshot(server)
    assert client.get(LOOKUP).json() == dict(first, replayed=True)
    assert client.post(PATH, json=BODY).json() == dict(first, replayed=True)
    assert snapshot(server) == before
    assert client.get(PATH + '/' + first['num']).json()['items'][0]['qty'] == 3
    fresh = post(client, 'matplan', **dict(BODY, request_id='batch-3'))
    assert client.get(PATH + '/' + fresh['num']).json()['items'][0]['qty'] == 4.5


def test_plan_same_id_different_content_or_deleted(app):
    client, server = app
    post(client, 'bom', pid=2, mid=1, qty=2)
    other = dict(BODY, qty=2)
    results = concurrent(lambda: client.post(PATH, json=BODY), lambda: client.post(PATH, json=other))
    assert sorted(r.status_code for r in results) == [200, 409]
    saved = next(r.json() for r in results if r.is_success)
    data = BODY if results[0].is_success else other
    before = snapshot(server)
    for change in (dict(mdate='2023-02-01'), dict(wid=2), dict(pid=1), dict(memo='不同批次')):
        assert client.post(PATH, json=dict(data, **change)).status_code == 409
    assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    assert snapshot(server) == before
    client.delete(PATH + '/' + saved['num']).raise_for_status()
    after = snapshot(server)
    assert client.post(PATH, json=data).status_code == 409
    assert client.get(LOOKUP).status_code == 409
    assert snapshot(server) == after


def test_plan_lookup_needs_same_maker_and_current_rights(app):
    client, server = app
    post(client, 'bom', pid=2, mid=1, qty=2)
    uid, web, phone = account(client, server, 'planner', {'menu:q_plan': False})
    first = client.post(PATH, headers=web, json=BODY).json()
    assert first == dict(BODY, kind='matplan', num=first['num'], materials=1)
    assert client.get(LOOKUP).status_code == 404
    assert post(client, 'matplan', **BODY)['num'] != first['num']
    before = snapshot(server)
    for key in ('menu:q_plan', 'menu:matplan', 'stock', 'products'):
        client.put(f'/api/users/{uid}/perms', json={'perms': {key: False}}).raise_for_status()
        for r in (client.get(LOOKUP, headers=web), client.post(PATH, headers=web, json=BODY)):
            assert r.status_code == 403 and first['num'] not in r.text
    client.put(f'/api/users/{uid}/perms', json={'perms': {'menu:stock': False}}).raise_for_status()
    assert client.get(LOOKUP, headers=web).json() == dict(first, replayed=True)
    assert client.post(PATH, headers=web, json=BODY).json() == dict(first, replayed=True)
    assert client.get(LOOKUP, headers=phone).status_code == 403
    assert client.post(PATH, headers=phone, json=BODY).status_code == 403
    assert snapshot(server) == before


@pytest.mark.parametrize('retry', [False, True])
@pytest.mark.parametrize('case,code', [('restore', 409), ('logout', 401), ('revoke', 403)])
def test_plan_rechecks_session_before_recovery(app, monkeypatch, case, code, retry):
    client, server = app
    post(client, 'bom', pid=2, mid=1, qty=2)
    uid, web, _ = account(client, server, 'planner')
    saved = client.post(PATH, headers=web, json=BODY).json()
    before = snapshot(server)

    def change(c):
        if case == 'restore':
            c.execute("UPDATE settings SET value='new' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif case == 'logout':
            c.execute("DELETE FROM auth_tokens WHERE username='planner'")
        else:
            c.execute('UPDATE users SET perms=? WHERE id=?', ('{"menu:q_plan":false}', uid))

    _before_write(server, monkeypatch, change)
    response = client.post(PATH, headers=web, json=BODY) if retry else client.get(LOOKUP, headers=web)
    assert response.status_code == code and saved['num'] not in response.text
    assert snapshot(server) == before


@pytest.mark.parametrize('sql', [
    "UPDATE material_plans SET memo='changed' WHERE num=?",
    "UPDATE material_plans SET operator='other' WHERE num=?",
    'UPDATE material_plan_items SET qty=2 WHERE num=?',
    'UPDATE material_plan_items SET stock_qty=20 WHERE num=?',
    'DELETE FROM material_plan_items WHERE num=?',
])
def test_changed_plan_cannot_be_confirmed_or_recreated(app, sql):
    client, server = app
    post(client, 'bom', pid=2, mid=1, qty=2)
    saved = post(client, 'matplan', **BODY)
    with closing(server.db()) as c:
        c.execute(sql, (saved['num'],))
        c.commit()
    before = snapshot(server)
    assert client.get(LOOKUP).status_code == 409
    assert client.post(PATH, json=BODY).status_code == 409
    assert snapshot(server) == before


def test_plan_failure_rolls_back_and_legacy_request_is_independent(app, monkeypatch):
    client, server = app
    for invalid in ('', 'bad/id', None, False, 'a' * 129):
        assert client.post(PATH, json=dict(BODY, request_id=invalid)).status_code == 422
    assert client.post(PATH, json=BODY).status_code == 400
    assert client.get(LOOKUP).status_code == 404
    post(client, 'bom', pid=2, mid=1, qty=2)
    before = snapshot(server)

    def fail(*args):
        raise server.HTTPException(503, 'synthetic failure')

    with monkeypatch.context() as patch:
        patch.setattr(server, '_store_stock_request', fail)
        assert client.post(PATH, json=BODY).status_code == 503
    assert client.get(LOOKUP).status_code == 404
    assert snapshot(server) == before
    saved = post(client, 'matplan', **BODY)
    legacy = dict(BODY)
    legacy.pop('request_id')
    old = [post(client, 'matplan', **legacy) for _ in range(2)]
    assert all(set(r) == {'num', 'materials'} for r in old)
    assert len({r['num'] for r in [saved, *old]}) == 3
