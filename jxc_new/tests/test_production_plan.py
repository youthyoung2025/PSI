"""Inventory invariants across plan, issue, return and receipt transactions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from threading import Barrier
from conftest import production_headers, production_review

from test_production_reversal import post, receipt, audit, stocks, moves
from test_mobile_web import mobile


def plan_for(client, qty=1, rate=2):
    post(client, 'bom', pid=2, mid=1, qty=rate)
    return post(client, 'matplan', pid=2, wid=1, qty=qty, mdate=date.today().isoformat())['num']


def convert(client, plan):
    return post(client, 'matplan/toling', num=plan, mdate=date.today().isoformat(), dept='3', receiver='A')['num']


def single(client, plan='', pid=1, qty=1, kind='out'):
    return post(client, 'production/' + kind, plan_num=plan, mdate=date.today().isoformat(),
                pid=pid, qty=qty, wid=1)['num']


def race(client, *calls):
    ready = Barrier(len(calls))

    def send(call):
        url = '/api/' + call[0]
        headers = production_headers(client, url) if call[0].startswith('production/') else {}
        ready.wait(timeout=10)
        return client.post(url, headers=headers, json=call[1]).status_code

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        assert sorted(pool.map(send, calls)) == [200, 409]


def test_plan_stock_cycle(app):
    client, server = app
    plan = plan_for(client, rate=10)
    issue = convert(client, plan)
    assert stocks(server) == {1: 10} and not moves(server, issue)
    assert client.post('/api/matplan/toling', json=dict(num=plan, mdate='2026-12-12')).status_code == 409
    assert client.delete('/api/matplan/' + plan).status_code == 409
    doc = single(client, plan, 2, 1, 'in')
    assert production_review(client, doc).status_code == 409
    assert not moves(server, doc)
    audit(client, issue)
    audit(client, issue)
    assert stocks(server).get(1) == 0
    audit(client, doc)
    assert stocks(server) == {1: 0, 2: 1} and moves(server, doc) == [(2, 1, 1, 1)]
    assert production_review(client, issue, '待审核').status_code == 409
    assert stocks(server) == {1: 0, 2: 1}
    audit(client, doc, '待审核')
    assert stocks(server) == {1: 0, 2: 0}
    audit(client, issue, '待审核')
    assert stocks(server) == {1: 10, 2: 0}


def test_multiple_materials_and_returns(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Material 2')")
        c.execute("UPDATE products SET price_in=5 WHERE id=1")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (3,1,10)")
        c.commit()
    post(client, 'bom', pid=2, mid=3, qty=1)
    plan = plan_for(client, qty=2)
    doc = receipt(client, plan=plan)
    audit(client, single(client, plan, qty=3))
    assert client.get('/api/matplan/' + plan).json()['head']['status'] == '部分领料'
    assert production_review(client, doc).status_code == 409
    audit(client, single(client, plan, pid=3, qty=2))
    audit(client, doc)
    audit(client, single(client, plan, qty=2))
    body = dict(mdate=date.today().isoformat(), wid=1, plan_num=plan, items=[dict(pid=1, qty=1)])
    ret = post(client, 'misc/scrt', **body)['num']
    assert client.post(f'/api/miscq/{ret}/audit', json=dict(status='待审核')).status_code == 409
    for qty in (4, 5):
        body['items'][0]['qty'] = qty
        assert client.post('/api/misc/scrt', json=body).status_code == 409
    assert stocks(server) == {1: 6, 2: 1, 3: 8}
    data = client.get('/api/matplan/' + plan).json()
    assert data['received'] == 1 and data['head']['status'] == '部分入库'
    item = next(i for i in data['items'] if i['pid'] == 1)
    assert [item[k] for k in ('issued', 'returned', 'net', 'expected', 'variance', 'amount')] == [5, 1, 4, 2, 2, 20]
    audit(client, receipt(client, plan=plan))
    assert client.get('/api/matplan/' + plan).json()['head']['status'] == '已入库'
    assert client.delete('/api/misc/scrt/' + ret).is_success
    assert stocks(server) == {1: 5, 2: 2, 3: 8}


def test_existing_issue_link_and_mobile_receipt(app):
    client, server = app
    issue = single(client)
    assert stocks(server) == {1: 10}
    plan = plan_for(client)
    url = f'/api/matplan/{plan}/link'
    assert client.post(url, json=dict(issue_num=issue)).status_code == 409
    audit(client, issue)
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.commit()
    wrong = post(client, 'matplan', pid=2, qty=1, wid=2, mdate=date.today().isoformat())['num']
    assert client.post(f'/api/matplan/{wrong}/link', json=dict(issue_num=issue)).status_code == 409
    post(client, f'matplan/{plan}/link', issue_num=issue)
    assert client.post(url, json=dict(issue_num=issue)).status_code == 409
    assert stocks(server) == {1: 9} and len(moves(server, issue)) == 1
    phone = mobile(client)
    for key in ('prod_out', 'prod_in', 'scrt'):
        opts = client.get('/api/mobile/options/' + key, headers=phone).json()
        assert plan in {p['num'] for p in opts['plans']}
    assert client.post('/api/production/in_batch', json=dict(wid=1, items=[dict(pid=2, qty=1)])).status_code == 409
    doc = receipt(client, plan=plan)
    url = '/api/mobile/document/prod_in/' + doc
    assert client.post(url + '/audit', headers=production_headers(client, url, phone), json=dict(status='已审核')).is_success
    assert client.get(url, headers=phone).json()['head']['plan_num'] == plan
    assert stocks(server) == {1: 9, 2: 1}


def test_parallel_plan_conversion_and_receipts(app):
    client, server = app
    plan = plan_for(client)
    request = ('matplan/toling', dict(num=plan, mdate=date.today().isoformat()))
    race(client, request, request)
    issue, = client.get('/api/matplan/' + plan).json()['documents']
    audit(client, issue['num'])
    docs = [receipt(client, plan=plan) for _ in range(2)]
    race(client, *((f'production/{doc}/audit', dict(status='已审核')) for doc in docs))
    assert stocks(server) == {1: 8, 2: 1}


def test_existing_issue_link_requires_current_admin(app):
    client, server = app
    plan = plan_for(client)
    issue = single(client)
    audit(client, issue)
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=0 WHERE username='admin'")
        c.commit()
    assert client.post(f'/api/matplan/{plan}/link', json=dict(issue_num=issue)).status_code == 403
    assert client.get('/api/production/' + issue).json()['head']['plan_num'] == ''
    assert stocks(server) == {1: 9}


def test_parallel_undo_issue_and_receive(app):
    client, server = app
    plan = plan_for(client)
    issue = convert(client, plan)
    audit(client, issue)
    doc = receipt(client, plan=plan)
    race(client, (f'production/{doc}/audit', dict(status='已审核')),
         (f'production/{issue}/audit', dict(status='待审核')))
    assert stocks(server) in ({1: 8, 2: 1}, {1: 10})
