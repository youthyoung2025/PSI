"""Production ownership and role checks work for existing sessions on both clients."""
from contextlib import closing
from datetime import date
import json
import sys
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from conftest import production_headers, production_review
from test_mobile_web import mobile


def account(client, server, name, perms=None):
    with closing(server.db()) as c:
        c.execute('INSERT INTO users(username,password,realname,perms) VALUES (?,?,?,?)',
                  (name, 'admin', '同名', json.dumps(perms or {})))
        uid = c.execute('SELECT id FROM users WHERE username=?', (name,)).fetchone()[0]
        c.commit()
    token = client.post('/api/login', json=dict(username=name, password='admin')).json()['token']
    return uid, {'Authorization': 'Bearer ' + token}, mobile(client, name)


def body(receiver, dept='3'):
    return dict(wid=1, dept=dept, receiver=receiver, mdate=date.today().isoformat(),
                items=[dict(pid=1, qty=1)])


@pytest.mark.parametrize('kind', ['out', 'in'])
def test_production_maker_may_be_disabled_but_not_reassigned(app, kind):
    client, server = app
    uid, web, phone = account(client, server, 'maker')
    path = f'/api/users/{uid}'
    num = client.post(f'/api/production/{kind}_batch', headers=phone, json=body('recipient')).json()['num']
    doc = '/api/production/' + num
    if kind == 'in':
        production_review(client, num).raise_for_status()
    before = client.get(doc).json()
    assert client.put(path, json=dict(username='renamed')).status_code == 409
    assert client.delete(path).status_code == 409
    client.put(path, json=dict(username='maker', realname='Former maker', stop=1)).raise_for_status()
    assert client.get(doc, headers=web).status_code == 401
    assert client.get('/api/mobile/workspace', headers=phone).status_code == 401
    assert client.get(doc).json() == before


@pytest.mark.parametrize('action', ['add', 'rename'])
def test_orphaned_production_maker_cannot_be_claimed(app, action):
    client, server = app
    uid, web, phone = account(client, server, 'new-maker')
    num = client.post('/api/production/out_batch', json=body('recipient')).json()['num']
    with closing(server.db()) as c:
        c.execute('UPDATE productions SET operator=? WHERE num=?', ('former', num))
        c.commit()
    if action == 'add':
        response = client.post('/api/users', json=dict(username='former', password='test-pass-123'))
    else:
        response = client.put(f'/api/users/{uid}', json=dict(username='former'))
    assert response.status_code == 409
    assert not any(r['username'] == 'former' for r in client.get('/api/users').json())
    assert client.get('/api/production/' + num, headers=web).status_code == 404
    assert client.get('/api/mobile/document/prod_out/' + num, headers=phone).status_code == 404
    assert client.get('/api/report2/production_out', headers=web).json()['rows'] == []


@pytest.mark.parametrize('kind', ['out', 'in'])
def test_production_maker_rechecked_before_saving(app, kind):
    client, server = app
    uid, _, _ = account(client, server, 'former')
    identity = server._web_account('former')
    # 请求通过登录校验后、开始建单事务前，同名账号已经换人。
    client.delete(f'/api/users/{uid}').raise_for_status()
    new_id, _, _ = account(client, server, 'former')
    assert new_id != uid
    previous = server._ctx_user.set(identity)
    try:
        create = server.production_out_batch if kind == 'out' else server.production_in_batch
        with pytest.raises(HTTPException) as error:
            create(dict(body('recipient'), request_id='late-request'))
        assert error.value.status_code == 403
    finally:
        server._ctx_user.reset(previous)
    with closing(server.db()) as c:
        for table in ('productions', 'issue_requests', 'stock_moves'):
            assert not c.execute('SELECT 1 FROM ' + table).fetchone()
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0] == 10


def test_production_batches_follow_document_visibility(app):
    client, server = app
    uid, peer, _ = account(client, server, 'batchviewer')
    client.post('/api/cost_method', json=dict(method='fifo')).raise_for_status()
    doc = body('worker')
    doc['items'] = [dict(pid=2, qty=2, price=7)]
    nums = []
    for kind in ('in', 'out'):
        num = client.post('/api/production/' + kind + '_batch', json=doc).json()['num']
        production_review(client, num).raise_for_status()
        nums.append(num)
    for url in ('/api/batches', '/api/cost/layers', '/api/batch_moves/' + nums[1]):
        assert client.get(url).json()
        assert client.get(url, headers=peer).json() == []
    for headers in (None, peer):
        valuation = client.get('/api/cost/valuation?review=1', headers=headers).json()
        assert valuation.pop('layers') == client.get('/api/cost/layers', headers=headers).json()
        assert len(valuation.pop('expected')) == 64
        assert valuation == client.get('/api/cost/valuation', headers=headers).json()
    grant(client, uid, 'prod_in', dict(scope='all'))
    assert client.get('/api/batches', headers=peer).json()[0]['billnum'] == nums[0]
    assert client.get('/api/batch_moves/' + nums[1], headers=peer).json() == []


def test_local_production_export_invalidated_on_permission_change(app, monkeypatch, tmp_path):
    client, server = app
    monkeypatch.setitem(sys.modules, 'server', server)
    monkeypatch.setattr(server, '_rq_queue', lambda: None)
    monkeypatch.setattr(server._backup_tasks, 'EXPORT_DIR', str(tmp_path))
    uid, headers, _ = account(client, server, 'exporter')
    grant(client, uid, 'prod_out', dict(scope='all'))
    client.post('/api/production/out_batch', json=body('B')).raise_for_status()
    job = client.post('/api/jobs/export', json={'kind':'report2:production_out'}, headers=headers).json()
    assert job['result']['rows'] == 1
    url = '/api/jobs/' + job['job_id'] + '/download'
    assert client.get(url, headers=headers).status_code == 200
    assert client.get(url).status_code == 404
    grant(client, uid, 'prod_out', dict(scope='self'))
    assert client.get(url, headers=headers).status_code == 404


@pytest.mark.parametrize('key,kind,title', [('prod_out','out','生产领料'), ('prod_in','in','生产入库')])
def test_cross_month_mine_review_and_number(app, key, kind, title):
    client, server = app
    uid, maker, phone = account(client, server, 'creator')
    rid, reviewer, mobile_review = account(client, server, 'approver')
    _, peer, peer_phone = account(client, server, 'peer')
    grant(client, uid, key, dict(scope='all', audit=True, self_audit=False))
    grant(client, rid, key, dict(scope='department', department=3, create=False, audit=True, reverse=True))
    req = body('approver')
    req['mdate'] = '2024-11-30'
    req['items'].append(dict(pid=1, qty=1))
    create = '/api/production/' + kind + '_batch'
    num = client.post(create, json=req, headers=maker).json()['num']
    other = client.post(create, json=body('other','2')).json()['num']
    query = '/api/productions'
    dates = dict(ptype=title, d1='2024-12-01', d2='2024-12-31')
    def listed(h, **kw):
        res = client.get(query, headers=h, params={**dates, **kw})
        res.raise_for_status()
        return [r['num'] for r in res.json()]
    def counts(h):
        return client.get('/api/production_pending',headers=h).json()[key]
    def queue(h):
        return [r for r in client.get('/api/mobile/queue?include_created=1', headers=h).json() if r['key']==key]
    assert counts(maker)==dict(mine=1, review=1)
    assert counts(reviewer)==dict(mine=0, review=1)
    assert counts(peer)==dict(mine=0)
    assert queue(phone)==[dict(key=key, status='待审核', count=1),dict(key=key, status='待审核', count=1,mine=True)]
    assert queue(mobile_review)==[dict(key=key, status='待审核', count=1)]
    assert queue(peer_phone)==[]
    for h in (maker, phone):
        assert num not in listed(h)
        assert set(listed(h, awaiting=1))=={num,other}
        assert listed(h, mine=1)==[num,num]
        assert listed(h, pending=1)==[other]
        assert not listed(h, pending=1, num=num)
        assert not listed(h, mine=1, num=other)
        assert listed(h, num=' '+num.lower()+' ')==[num,num]
        assert listed(h, num=num[:-1])==[]
        assert not listed(h, pending=1, mine=1)
    for h in (reviewer, mobile_review):
        assert listed(h, pending=1)==[num,num]
        assert not listed(h, mine=1)
        assert not listed(h, num=other)
    for h in (peer, peer_phone):
        assert not listed(h, num=num)
        assert not listed(h, mine=1)
        assert not listed(h, pending=1)
    url = '/api/mobile/document/'+key+'/'+num+'/audit'
    client.post(url,headers=production_headers(client, url, mobile_review),json={'status':'已审核'}).raise_for_status()
    assert not listed(phone, mine=1)
    assert listed(phone, awaiting=1)==[other]
    assert not listed(mobile_review, pending=1)
    assert not queue(mobile_review)
    assert counts(maker)['mine']==0
    assert listed(phone, num=num)==[num,num]
    client.post(url,headers=production_headers(client, url, mobile_review),json={'status':'待审核'}).raise_for_status()
    assert counts(maker)['mine']==1
    assert listed(phone, mine=1)==[num,num]
    assert listed(mobile_review, pending=1)==[num,num]
    assert client.post(url,headers=phone,json={'status':'已审核'}).status_code==403
    grant(client, uid, key, dict(scope='self', create=False, audit=True, self_audit=True))
    assert listed(phone, mine=1)==listed(phone, pending=1)==[num,num]
    grant(client, uid, key, dict(scope='self',create=False), **{'menu:q_'+key:False})
    assert key not in client.get('/api/production_pending', headers=maker).json()
    assert not queue(phone)
    assert client.get(query, params={'ptype':title,'num':num},headers=phone).status_code==403


def grant(client, uid, key, rule, **extra):
    response = client.put(f'/api/users/{uid}/perms',
                          json={'perms': dict(extra, production={key: rule})})
    response.raise_for_status()


@pytest.mark.parametrize('key,kind,title', [('prod_out', 'out', '生产领料'), ('prod_in', 'in', '生产入库')])
def test_owner_only_and_separate_auditor(app, key, kind, title):
    client, server = app
    uid, pc, phone = account(client, server, 'maker')
    rid, supervisor, review = account(client, server, 'auditor')
    create = '/api/production/' + kind + '_batch'
    query = '/api/productions?ptype=' + title
    num = client.post(create, json=body('auditor'), headers=phone).json()['num']
    direct = '/api/production/' + num
    mobile_doc = '/api/mobile/document/' + key + '/' + num
    audit = dict(status='已审核')
    for h, path in [(pc, direct), (phone, mobile_doc)]:
        assert client.get(path, headers=h).json()['head']['actions'] == ['edit', 'delete']
        assert client.post(path + '/audit', headers=h, json=audit).status_code == 403
        assert client.get(query, headers=h).json()[0]['num'] == num
    for h, path in [(supervisor, direct), (review, mobile_doc)]:
        assert not client.get(query, headers=h).json()
        assert client.get(path, headers=h).status_code == 404
        assert client.post(path + '/audit', headers=h, json=audit).status_code == 403
        assert client.delete(path, headers=h).status_code == 403
    assert client.put(direct, headers=supervisor, json=body('X')).status_code == 403
    assert client.put('/api/users/' + str(rid) + '/perms', headers=supervisor, json={'perms': {}}).status_code == 403
    assert client.get('/api/mobile/queue', headers=phone).json() == []
    policy = dict(scope='department', department=3, create=False, edit='none', delete='none', audit=True)
    grant(client, rid, key, policy, **{'menu:' + key: False})
    client.post(create, json=body('outside', '2')).raise_for_status()
    client.post(create, json=body('inside', '仓库部')).raise_for_status()
    for h, path in [(supervisor, direct), (review, mobile_doc)]:
        assert len(client.get(query, headers=h).json()) == 2
        assert client.get(path, headers=h).json()['head']['actions'] == ['audit']
        assert client.post(create, headers=h, json=body('X')).status_code == 403
        assert client.delete(path, headers=h).status_code == 403
    assert client.get('/api/mobile/queue', headers=review).json() == [dict(key=key, count=2, status='待审核')]
    client.post(mobile_doc + '/audit', headers=production_headers(client, mobile_doc, review), json=audit).raise_for_status()
    assert client.get(direct).json()['logs'][0]['username'] == 'auditor'
    assert len(client.get(query + '&pending=1', headers=review).json()) == 1
    reverse = dict(status='待审核')
    assert client.post(direct + '/audit', headers=supervisor, json=reverse).status_code == 403
    grant(client, rid, key, dict(policy, reverse=True, audit=False))
    client.post(mobile_doc + '/audit', headers=production_headers(client, mobile_doc, review), json=reverse).raise_for_status()
    assert not client.get('/api/mobile/queue', headers=review).json()
    assert client.get(direct).json()['head']['audit'] == '待审核'
    grant(client, uid, key, dict(scope='self', audit=True, self_audit=False))
    assert not client.get('/api/mobile/queue', headers=phone).json()
    assert client.post(direct + '/audit', headers=pc, json=audit).status_code == 403
    grant(client, uid, key, dict(scope='self', audit=True, self_audit=True))
    assert client.get('/api/mobile/queue', headers=phone).json()[0]['count'] == 1
    client.post(direct + '/audit', headers=production_headers(client, direct, pc), json=audit).raise_for_status()
    grant(client, rid, key, dict(scope='self'))
    assert client.get(mobile_doc, headers=review).status_code == 404
    assert not client.get('/api/moves', headers=review).json()
    assert num not in client.get('/api/report2/production_' + kind, headers=supervisor).text
    assert num in client.get('/api/report2/production_' + kind, headers=pc).text
    assert client.get('/api/moves', headers=phone).json()[0]['billnum'] == num


def test_changes_are_independent_and_respect_department(app):
    client, server = app
    uid, pc, phone = account(client, server, 'operator1')
    num = client.post('/api/production/out_batch', json=body('A')).json()['num']
    url = '/api/production/' + num
    restricted = dict(scope='department', department=3, edit='scope', delete='self')
    grant(client, uid, 'prod_out', restricted)
    assert client.put(url, headers=pc, json=body('X', '2')).status_code == 403
    assert client.post('/api/production/out_batch', headers=phone, json=body('B', '2')).status_code == 403
    assert client.post('/api/matplan/toling', headers=pc, json=dict(body('X', '2'), num='A')).status_code == 403
    client.put(url, headers=production_headers(client, url, pc), json=body('X')).raise_for_status()
    assert client.get(url).json()['head']['operator'] == 'admin'
    assert client.delete(url, headers=pc).status_code == 403
    grant(client, uid, 'prod_out', dict(scope='all', edit='none', delete='scope', create=False))
    assert client.put(url, headers=pc, json=body('Y')).status_code == 403
    path = '/api/mobile/document/prod_out/' + num
    client.delete(path, headers=production_headers(client, path, phone)).raise_for_status()
    assert client.get(url).status_code == 404
    for bad in [dict(scope='department', department=-1), dict(scope='any'), dict(audit=1), dict(self_audit=True)]:
        assert client.put(f'/api/users/{uid}/perms', json={'perms': {'production': {'prod_out': bad}}}).status_code == 400


def test_non_owner_cannot_see_other_issue_in_warning_or_unfiltered_list(app):
    client, server = app
    uid, pc, phone = account(client, server, 'operator2')
    path = '/api/production/out_batch'
    num = client.post(path, json=body('receiver')).json()['num']
    for h in (pc, phone):
        warn = client.post(path, headers=h, json=body('receiver'))
        assert warn.status_code == 409 and num not in warn.text
    assert client.get('/api/productions', headers=pc).json() == []
    grant(client, uid, 'prod_out', dict(scope='all', audit=True), **{'menu:q_prod_out': False})
    assert client.get('/api/productions?ptype=生产领料', headers=pc).status_code == 403
    assert client.get('/api/mobile/queue', headers=phone).json() == []
    assert client.post('/api/production/' + num + '/audit', headers=pc, json={'status':'已审核'}).status_code == 403


def test_inconsistent_document_does_not_expose_partial_lines(app):
    client, server = app
    uid, pc, phone = account(client, server, 'operator3')
    req = body('R')
    req['items'].append(dict(pid=1, qty=2))
    num = client.post('/api/production/out_batch', headers=pc, json=req).json()['num']
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET operator='admin' WHERE id=(SELECT max(id) FROM productions WHERE num=?)", (num,))
        c.commit()
    grant(client, uid, 'prod_out', dict(scope='all', audit=True, self_audit=True))
    assert client.get('/api/production/' + num, headers=pc).status_code == 404
    assert not client.get('/api/productions?ptype=生产领料', headers=phone).json()
    assert not client.get('/api/mobile/queue', headers=phone).json()
    assert num not in client.get('/api/report2/production_out', headers=pc).text
    assert client.get('/api/production/' + num).status_code == 200
    assert client.get('/api/backups', headers=pc).status_code == 403


@pytest.mark.parametrize('key,kind', [('prod_out', 'out'), ('prod_in', 'in')])
def test_mobile_edit_only_checks_revision_and_scope(app, key, kind):
    client, server = app
    uid, pc, phone = account(client, server, 'editor')
    path = '/api/production/' + kind + '_batch'
    num = client.post(path, json=body('A')).json()['num']
    url = '/api/mobile/document/' + key + '/' + num
    assert client.put(url, headers=phone, json=body('B')).status_code == 403
    grant(client, uid, key, dict(scope='department', department=3, create=False, edit='scope'))
    head = client.get(url, headers=phone).json()['head']
    assert head['actions'] == ['edit']
    options = '/api/mobile/options/' + key
    assert len(client.get(options, headers=phone).json()['departments']) == 1
    assert client.get(options + '/products', headers=phone).status_code == 200
    req = dict(body('B'), revision=head['revision'])
    phone = {**phone, 'X-JXC-Expected': head['expected']}
    assert client.post(path, headers=phone, json=req).status_code == 403
    assert client.put(url, headers=phone, json=dict(req, dept='2')).status_code == 403
    assert client.put(url, headers=phone, json=req).json()['num'] == num
    assert client.get(url, headers=phone).json()['head']['operator'] == 'admin'
    assert client.put(url, headers=phone, json=req).status_code == 409
    production_review(client, num).raise_for_status()
    assert client.put(url, headers=phone, json=req).status_code == 409


def test_queued_production_report_rechecks_creator_and_scope(app, monkeypatch):
    client, server = app
    import tasks
    monkeypatch.setitem(sys.modules, 'server', server)
    uid, headers, _ = account(client, server, 'reporter')
    client.post('/api/production/out_batch', json=body('A')).raise_for_status()
    num = client.post('/api/production/out_batch', headers=headers, json=body('B')).json()['num']
    job = SimpleNamespace(id='test', get_status=lambda **kw: 'queued')
    def enqueue(func, *args, **kw):
        job.args = args
        return job
    monkeypatch.setattr(server, '_rq_queue', lambda: SimpleNamespace(enqueue=enqueue))
    client.post('/api/jobs/export', json={'kind':'report2:production_out'}, headers=headers).raise_for_status()
    _, _, rows = tasks._collect(*job.args)
    assert len(rows) == 1 and num in rows[0].values()
    server._check_export_job(server._web_account('reporter'), job)
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account('admin'), job)
    grant(client, uid, 'prod_out', dict(scope='self'), **{'menu:q_prod_out': False})
    assert client.get('/api/current_user', headers=headers).json()['perms']['menu:q_prod_out'] is False
    with pytest.raises(HTTPException):
        server._check_export_job(server._web_account('reporter'), job)
    with pytest.raises(HTTPException):
        tasks._collect(*job.args)
