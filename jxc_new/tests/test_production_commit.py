"""A queued production action must still be authorized when it starts writing."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from threading import Barrier, Event

import pytest
from conftest import production_headers

from test_production_permissions import account, body
from test_production_plan import plan_for
from test_production_reversal import audit, post, stocks


def business_state(server):
    tables = ('productions', 'production_audit_logs', 'stock', 'stock_moves', 'inv_batches',
              'batch_moves', 'cost_moves', 'material_plans', 'material_plan_items',
              'inventory_reversals', 'cost_layers', 'issue_requests', 'periods', 'vouchers', 'production_sequences')
    with closing(server.db()) as c:
        return {name: sorted(tuple(dict(row).values()) for row in c.execute('SELECT * FROM ' + name))
                for name in tables}


@pytest.mark.parametrize('kind', ['in', 'out'])
@pytest.mark.parametrize('mobile', [False, True])
def test_production_identity_and_date_are_not_coerced(app, kind, mobile):
    client, server = app
    _, desk, phone = account(client, server, 'production-clerk')
    headers = phone if mobile else desk
    base = dict(body('A'), mdate='2028-02-29', request_id='only-valid-post', items=[dict(pid=1, qty=0.25)])
    path = '/api/production/' + kind + '_batch'
    bad = [dict(wid=value) for value in (None, False, True, 0, -1, 1.9, '1', 2**63)]
    bad += [dict(items=[*base['items'], dict(pid=value, qty=1)]) for value in (True, 1.9, '1', 0, 2**63)]
    bad += [dict(mdate=value) for value in (None, False, '', '2026-02-29', '20261201', '2026-12-01 extra')]
    bad += [dict(items=value) for value in ([None], [dict(qty=1)], {'pid': 1}, '1')]
    bad += [dict(plan_num=False)]
    if kind == 'out':
        bad.append(dict(receiver=['A']))
    before = business_state(server)
    for change in bad:
        result = client.post(path, headers=headers, json={**base, **change})
        assert result.status_code == 400, (change, result.status_code)
    assert business_state(server) == before
    made = client.post(path, headers=headers, json=base)
    made.raise_for_status()
    num = made.json()['num']
    if kind == 'out':
        replay = client.post(path, headers=headers, json=base).json()
        assert replay['replayed'] and replay['num'] == num
    edit = ('/api/mobile/document/prod_' + kind + '/' if mobile else '/api/production/') + num
    original = client.get(edit, headers=headers).json()
    head = original['head']
    assert head['mdate'] == '2028-02-29' and head['wid'] == 1
    assert original['items'][0]['qty'] == 0.25
    confirmed = {**headers, 'X-JXC-Expected': head['expected']}
    before = business_state(server)
    for change in bad:
        data = {**base, 'revision': head.get('revision'), **change}
        result = client.put(edit, headers=confirmed, json=data)
        assert result.status_code == 400, (change, result.status_code)
    assert client.get(edit, headers=headers).json() == original
    assert business_state(server) == before
    edited = dict(base, revision=head.get('revision'), items=[dict(pid=1, qty=0.5)])
    del edited['mdate']
    client.put(edit, headers=confirmed, json=edited).raise_for_status()
    assert client.get(edit, headers=headers).json()['head']['mdate'] == '2028-02-29'
    audit(client, num)
    assert stocks(server) == {1: 9.5 if kind == 'out' else 10.5}


@pytest.mark.parametrize('kind', ['in', 'out'])
def test_single_production_input_before_numbering(app, kind):
    client, server = app
    path = '/api/production/' + kind
    before = business_state(server)
    data = dict(wid=1, pid=1, qty=0.5, mdate='2026-12-01')
    for value in (True, 1.9, '1', 0, 2**63):
        for key in ('pid', 'wid'):
            assert client.post(path, json={**data, key: value}).status_code == 422
    for value in ('', '2026-12-01 00:00:00'):
        assert client.post(path, json=dict(data, mdate=value)).status_code == 400
    assert business_state(server) == before
    client.post(path, json=data).raise_for_status()
    assert stocks(server) == {1: 10}


def test_plan_issue_rejects_malformed_day_before_claiming_request(app):
    client, server = app
    plan = plan_for(client)
    data = dict(num=plan, request_id='plan-day', dept='3', receiver='A')
    before = business_state(server)
    for day in ('2026-12-01 bad', '2026-02-30', ''):
        assert client.post('/api/matplan/toling', json=dict(data, mdate=day)).status_code == 400
    assert business_state(server) == before
    issue = post(client, 'matplan/toling', **data, mdate='2026-12-01')
    assert issue['audit'] == '待审核'
    assert stocks(server) == {1: 10}


@pytest.mark.parametrize('kind', ['in', 'out'])
@pytest.mark.parametrize('mobile', [False, True])
@pytest.mark.parametrize('action', ['audit', 'delete', 'edit', 'cycle_edit', 'cycle_reverse'])
def test_stale_production_detail_cannot_change_new_content_or_review_cycle(app, kind, mobile, action):
    client, server = app
    key = 'prod_' + kind
    rule = dict(scope='all', audit=True, reverse=True, edit='scope', delete='scope')
    _, web, phone = account(client, server, 'second', {'production': {key: rule}})
    num = post(client, 'production/' + kind + '_batch', **body('A'))['num']
    desk = '/api/production/' + num
    url = '/api/mobile/document/' + key + '/' + num if mobile else desk
    headers = phone if mobile else web
    if action == 'cycle_reverse':
        audit(client, num)
    seen = client.get(url, headers=headers).json()
    assert seen['items'][0]['qty'] == 1
    old = {**headers, 'X-JXC-Expected': seen['head']['expected']}
    if action == 'cycle_edit':
        audit(client, num)
        audit(client, num, '待审核')
    else:
        if action == 'cycle_reverse':
            audit(client, num, '待审核')
        data = body('B')
        data['items'][0]['qty'] = 3
        updated = client.put(desk, json=data, headers=production_headers(client, desk)).json()
        assert updated['expected'] == client.get(desk).json()['head']['expected']
        if action == 'cycle_reverse':
            audit(client, num)
    before = business_state(server)
    if action in ('audit', 'cycle_reverse'):
        status = '已审核' if action == 'audit' else '待审核'
        result = client.post(url + '/audit', headers=old, json={'status': status})
    elif action == 'delete':
        result = client.delete(url, headers=old)
    else:
        result = client.put(url, headers=old, json=dict(body('Old'), revision=seen['head'].get('revision')))
    assert result.status_code == 409, result.text
    assert before == business_state(server)
    fresh = client.get(url, headers=headers).json()
    assert fresh['head']['expected'] != old['X-JXC-Expected']
    assert fresh['items'][0]['qty'] == (1 if action == 'cycle_edit' else 3)
    if action == 'audit':
        ok = client.post(url + '/audit', headers=production_headers(client, url, headers), json={'status': status})
        assert ok.json()['expected'] == client.get(url, headers=headers).json()['head']['expected']
        assert stocks(server) == {1: 7 if kind == 'out' else 13}


@pytest.mark.parametrize('case', ['missing', 'wrong_user', 'other_doc', 'edit', 'period', 'restore', 'late_line'])
def test_production_confirmation_is_bound_to_operator_book_period_and_all_lines(app, case):
    client, server = app
    data = dict(body('A'), mdate='2025-05-03', items=[dict(pid=1, qty=2), dict(pid=1, qty=1)])
    created = post(client, 'production/out_batch', **data)
    num = created['num']
    url = '/api/production/' + num
    headers = production_headers(client, url)
    assert created['expected'] == headers['X-JXC-Expected']
    if case == 'missing':
        headers = {}
    elif case == 'wrong_user':
        rule = dict(scope='all', audit=True, edit='scope', delete='scope')
        _, actor, _ = account(client, server, 'reviewer', {'production': {'prod_out': rule}})
        headers.update(actor)
    elif case == 'other_doc':
        other = post(client, 'production/out_batch', **dict(data, receiver='B'))
        headers['X-JXC-Expected'] = other['expected']
    elif case == 'edit':
        client.put(url, json=data, headers=headers).raise_for_status()
    elif case == 'period':
        post(client, 'month_close/2025-05')
        post(client, 'period_reopen/2025-05')
    else:
        with closing(server.db()) as c:
            if case == 'restore':
                c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            else:
                c.execute("UPDATE productions SET qty=4 WHERE id=(SELECT MAX(id) FROM productions)")
            c.commit()
    before = business_state(server)
    for r in (client.put(url, json=data, headers=headers), client.delete(url, headers=headers),
              client.post(url + '/audit', json={'status': '已审核'}, headers=headers)):
        assert r.status_code == 409 and r.headers.get('X-JXC-Conflict') == 'production-version', r.text
    assert business_state(server) == before


@pytest.mark.parametrize('competing', ['edit', 'audit', 'delete'])
def test_production_edit_races_another_operator(app, competing):
    client, server = app
    num = post(client, 'production/out_batch', **body('A'))['num']
    url = '/api/production/' + num
    rule = dict(scope='all', audit=True, edit='scope', delete='scope')
    _, other, _ = account(client, server, 'reviewer', {'production': {'prod_out': rule}})
    h1 = production_headers(client, url)
    h2 = production_headers(client, url, other)
    start = Barrier(2)

    def change(action, headers):
        start.wait(15)
        if action == 'audit':
            return client.post(url + '/audit', json=dict(status='已审核'), headers=headers)
        if action == 'delete':
            return client.delete(url, headers=headers)
        qty = 3 if headers is h1 else 4
        return client.put(url, json=dict(body('Changed'), items=[dict(pid=1, qty=qty)]), headers=headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(change, 'edit', h1), pool.submit(change, competing, h2)
        one, two = first.result(), second.result()
    assert one.is_success != two.is_success
    assert (two if one.is_success else one).status_code in (400, 404, 409)
    assert stocks(server) == {1: 9 if two.is_success and competing == 'audit' else 10}
    final = client.get(url)
    if two.is_success and competing == 'delete':
        assert final.status_code == 404
    else:
        assert final.json()['items'][0]['qty'] == (3 if one.is_success else 4 if competing == 'edit' else 1)


def before_lock(server, monkeypatch, change):
    original = server._locked_production

    def delayed(c, num):
        with closing(server.db()) as other:
            change(other)
            other.commit()
        return original(c, num)

    monkeypatch.setattr(server, '_locked_production', delayed)


@pytest.mark.parametrize('kind', ['in', 'out'])
@pytest.mark.parametrize('mobile', [False, True])
@pytest.mark.parametrize('action', ['audit', 'reverse', 'edit', 'delete'])
def test_current_production_rights_are_required_at_commit(app, monkeypatch, kind, mobile, action):
    client, server = app
    key = 'prod_' + kind
    rule = dict(scope='all', audit=True, reverse=True, edit='scope', delete='scope', create=False)
    uid, desk, phone = account(client, server, 'staffer', {'production': {key: rule}})
    num = post(client, 'production/' + kind + '_batch', **body('A'))['num']
    if action == 'reverse':
        audit(client, num)
    url = '/api/mobile/document/' + key + '/' + num if mobile else '/api/production/' + num
    headers = phone if mobile else desk
    head = client.get(url, headers=headers).json()['head']
    headers = {**headers, 'X-JXC-Expected': head['expected']}
    assert action in head['actions']
    before = business_state(server)

    def revoke(c):
        rule[action] = 'none' if action in ('edit', 'delete') else False
        c.execute('UPDATE users SET perms=? WHERE id=?', (json.dumps({'production': {key: rule}}), uid))

    before_lock(server, monkeypatch, revoke)
    if action == 'edit':
        result = client.put(url, headers=headers, json=dict(body('B'), revision=head.get('revision'), memo='new'))
    elif action == 'delete':
        result = client.delete(url, headers=headers)
    else:
        status = '已审核' if action == 'audit' else '待审核'
        result = client.post(url + '/audit', headers=headers, json={'status': status})
    assert result.status_code == 403, result.text
    assert business_state(server) == before
    assert action not in client.get(url, headers=headers).json()['head']['actions']


def test_link_respects_closed_issue_month(app):
    client, server = app
    plan = plan_for(client)
    issue = post(client, 'production/out_batch', **dict(body('A'), mdate='2025-03-28'))['num']
    audit(client, issue)
    post(client, 'month_close/2025-03')
    before = business_state(server)
    url = '/api/matplan/' + plan + '/link'
    result = client.post(url, json=dict(issue_num=issue))
    assert result.status_code == 409 and '已结账' in result.text
    assert business_state(server) == before
    post(client, 'period_reopen/2025-03')
    client.post(url, json=dict(issue_num=issue)).raise_for_status()
    detail = client.get('/api/production/' + issue).json()
    assert detail['head']['plan_num'] == plan and stocks(server) == {1: 9}
    assert [row['action'] for row in detail['logs']] == ['审核', '关联计划']


@pytest.mark.parametrize('change,code', [
    ('stopped', 401), ('replaced', 403), ('logout', 401), ('expired', 401),
    ('scope', 403), ('self_audit', 403), ('menu', 403), ('module', 403), ('restore', 409)
])
def test_late_reviewer_cannot_post_after_identity_or_scope_changes(app, monkeypatch, change, code):
    client, server = app
    rule = dict(scope='all', audit=True, self_audit=True)
    perms = {'production': {'prod_out': rule}}
    uid, desk, phone = account(client, server, 'reviewer', perms)
    original = desk if change == 'self_audit' else {}
    doc = client.post('/api/production/out_batch', json=body('A'), headers=original).json()['num']
    path = '/api/mobile/document/prod_out/' + doc
    assert 'audit' in client.get(path, headers=phone).json()['head']['actions']
    phone = production_headers(client, path, phone)
    before = business_state(server)

    def update(c):
        if change == 'stopped':
            c.execute('UPDATE users SET stop=1 WHERE id=?', (uid,))
        elif change == 'replaced':
            c.execute('DELETE FROM users WHERE id=?', (uid,))
            c.execute('INSERT INTO users(username,perms) VALUES (?,?)', ('reviewer', json.dumps(perms)))
        elif change == 'logout':
            c.execute("DELETE FROM auth_tokens WHERE username='reviewer'")
        elif change == 'expired':
            c.execute("UPDATE auth_tokens SET expires_at='2001-01-01 00:00:00' WHERE username='reviewer'")
        elif change == 'restore':
            c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        else:
            if change == 'scope':
                rule.update(scope='department', department=2)
            elif change == 'self_audit':
                rule['self_audit'] = False
            else:
                perms['stock' if change == 'module' else 'menu:q_prod_out'] = False
            c.execute('UPDATE users SET perms=? WHERE id=?', (json.dumps(perms), uid))

    before_lock(server, monkeypatch, update)
    result = client.post(path + '/audit', json={'status': '已审核'}, headers=phone)
    assert result.status_code == code, result.text
    assert business_state(server) == before


def test_real_permission_update_while_mobile_edit_is_waiting(app, monkeypatch):
    client, server = app
    rule = dict(scope='all', edit='scope', create=False)
    uid, _, phone = account(client, server, 'editor', {'production': {'prod_in': rule}})
    num = post(client, 'production/in_batch', **body('A'))['num']
    url = '/api/mobile/document/prod_in/' + num
    head = client.get(url, headers=phone).json()['head']
    phone = {**phone, 'X-JXC-Expected': head['expected']}
    data = dict(body('B', '2'), revision=head['revision'])
    before = business_state(server)
    started, proceed = Event(), Event()
    original = server._locked_production

    def pause(c, number):
        started.set()
        assert proceed.wait(15)
        return original(c, number)

    monkeypatch.setattr(server, '_locked_production', pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(client.put, url, json=data, headers=phone)
        try:
            assert started.wait(15)
            rule.update(scope='department', department=3)
            update = {'perms': {'production': {'prod_in': rule}}}
            if server.dbcompat._PG:
                client.put(f'/api/users/{uid}/perms', json=update).raise_for_status()
            else:
                # SQLite admits one write per app. Run the same admin handler on a separate connection.
                token = client.headers['Authorization'].removeprefix('Bearer ')
                assert server.users_perms(uid, server.PermsReq(**update), token) == {'ok': 1}
        finally:
            proceed.set()
        assert future.result(timeout=15).status_code == 403
    assert business_state(server) == before
    client.put(url, json=dict(data, dept='3'), headers=phone).raise_for_status()
    assert client.get(url, headers=phone).json()['head']['operator'] == 'admin'


def test_audit_log_records_current_operator_name_without_changing_owner(app, monkeypatch):
    client, server = app
    uid, desk, _ = account(client, server, 'auditor', {'production': {'prod_out': dict(scope='all', audit=True)}})
    num = post(client, 'production/out_batch', **body('A'))['num']
    path = '/api/production/' + num
    desk = production_headers(client, path, desk)
    before_lock(server, monkeypatch, lambda c: c.execute("UPDATE users SET realname='New' WHERE id=?", (uid,)))
    client.post(path + '/audit', headers=desk, json={'status': '已审核'}).raise_for_status()
    result = client.get(path).json()
    log, = result['logs']
    assert result['head']['operator'] == 'admin' and result['head']['auditor'] == 'New'
    assert log['realname'] == 'New' and log['username'] == 'auditor'
    assert stocks(server) == {1: 9}


@pytest.mark.parametrize('mode', ['lost_admin', 'replaced', 'restore'])
def test_link_checks_identity_and_admin_after_lock(app, monkeypatch, mode):
    client, server = app
    uid, desk, _ = account(client, server, 'linker')
    with closing(server.db()) as c:
        c.execute('UPDATE users SET is_admin=1 WHERE id=?', (uid,))
        c.commit()
    plan = plan_for(client)
    issue = post(client, 'production/out_batch', **body('A'))['num']
    audit(client, issue)
    before = business_state(server)

    def change(c):
        if mode == 'lost_admin':
            c.execute('UPDATE users SET is_admin=0 WHERE id=?', (uid,))
        elif mode == 'replaced':
            c.execute('DELETE FROM users WHERE id=?', (uid,))
            c.execute("INSERT INTO users(username,is_admin) VALUES ('linker',1)")
        else:
            c.execute("UPDATE settings SET value='restored' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))

    before_lock(server, monkeypatch, change)
    result = client.post('/api/matplan/' + plan + '/link', json=dict(issue_num=issue), headers=desk)
    assert result.status_code == (409 if mode == 'restore' else 403)
    assert business_state(server) == before


@pytest.mark.parametrize('path', ['production/out', 'production/in', 'production/out_batch',
                                  'production/in_batch', 'matplan/toling', 'replay'])
def test_inflight_creation_or_replay_cannot_cross_ledger_reset(app, monkeypatch, path):
    client, server = app
    data = dict(body('A'), request_id='request', pid=1, qty=1)
    if path == 'matplan/toling':
        data['num'] = plan_for(client)
    if path == 'replay':
        path = 'production/out_batch'
        post(client, path, **data)
    before = business_state(server)
    original = server._token_get

    def after_auth(*args, **kwargs):
        user = original(*args, **kwargs)
        with closing(server.db()) as c:
            c.execute("UPDATE settings SET value='reset' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
            c.commit()
        return user

    monkeypatch.setattr(server, '_token_get', after_auth)
    result = client.post('/api/' + path, json=data)
    assert result.status_code == 409 and '账套' in result.text
    assert business_state(server) == before
