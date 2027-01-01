"""Concurrent submissions and mobile removal, using isolated SQLite and PostgreSQL fixtures."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import json
from threading import Barrier

import pytest

from test_mobile_web import mobile
from test_production_permissions import account
from test_production_plan import plan_for
from test_workflows import change_headers
from conftest import count_body, misc_headers, production_headers, production_review

PATH = '/api/production/out_batch'
DAY = date.today().isoformat()
ISSUE = dict(mdate=DAY, wid=1, dept='3', receiver='A', items=[dict(pid=1, qty=2)])


def concurrent(*calls):
    ready = Barrier(len(calls))

    def send(call):
        ready.wait(15)
        return call()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(send, calls))


def test_same_request_retry_and_conflicting_body(app):
    client, server = app
    body = dict(ISSUE, request_id='repeat')
    assert client.post(PATH, json=dict(body, items=[dict(pid=1, qty=100)])).status_code == 400
    results = concurrent(*([lambda: client.post(PATH, json=body)] * 5))
    assert all(r.is_success for r in results)
    assert len({r.json()['num'] for r in results}) == 1
    assert sum(bool(r.json().get('replayed')) for r in results) == 4
    assert client.post(PATH, json=dict(body, receiver='B')).status_code == 409
    num = results[0].json()['num']
    assert production_review(client, num).is_success
    assert client.post(PATH, json=body).json()['audit'] == '已审核'
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(*) FROM productions').fetchone()[0] == 1
        assert c.execute('SELECT qty FROM stock').fetchone()[0] == 8
    assert production_review(client, num, '待审核').is_success
    replay = client.post(PATH, json=body).json()
    assert replay['audit'] == '待审核' and replay['replayed'] and '_revision' not in replay
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock').fetchone()[0] == 10
        assert not c.execute('SELECT 1 FROM stock_moves').fetchone()


@pytest.mark.parametrize('change', ['edited', 'read_revoked', 'old_receipt'])
def test_issue_retry_never_confirms_a_changed_or_hidden_document(app, change):
    client, server = app
    uid, web, phone = account(client, server, 'issue-maker')
    data = dict(ISSUE, request_id='retry-after-change')
    saved = client.post(PATH, headers=phone, json=data).json()
    num = saved['num']
    assert client.post(PATH, headers=web, json=data).json() == dict(saved, replayed=True)
    if change == 'edited':
        url = '/api/production/' + num
        client.put(url, headers=production_headers(client, url), json=dict(ISSUE, items=[dict(pid=1, qty=5)])).raise_for_status()
    elif change == 'read_revoked':
        client.put(f'/api/users/{uid}/perms', json=dict(perms={'menu:q_prod_out': False})).raise_for_status()
        assert client.get('/api/production/' + num, headers=web).status_code in (403, 404)
    else:
        with closing(server.db()) as c:
            c.execute('UPDATE issue_requests SET result=? WHERE username=?', (json.dumps(saved), 'issue-maker'))
            c.commit()
    for headers in (web, phone):
        retry = client.post(PATH, headers=headers, json=data)
        assert retry.status_code in ((403, 404) if change == 'read_revoked' else (409,))
        assert num not in retry.text
        assert 'X-JXC-Duplicate' not in retry.headers
    with closing(server.db()) as c:
        assert [row[0] for row in c.execute('SELECT qty FROM productions')] == [5 if change == 'edited' else 2]
        assert c.execute('SELECT qty FROM stock').fetchone()[0] == 10
        assert not c.execute('SELECT 1 FROM stock_moves').fetchone()


def test_identical_pc_phone_and_stale_confirmation(app):
    client, server = app
    phone = mobile(client)
    results = concurrent(lambda: client.post(PATH, json=ISSUE),
                         lambda: client.post(PATH, json=ISSUE, headers=phone))
    ok, warn = sorted(results, key=lambda r: r.status_code)
    assert (ok.status_code, warn.status_code) == (200, 409)
    assert ok.json()['num'] in warn.json()['detail']
    body = dict(ISSUE, request_id='second', dept='仓库部', receiver=' A ', memo='repeat',
                items=[dict(pid=1, qty=0.4), dict(pid=1, qty=1.6)])
    warning = client.post(PATH, headers=phone, json=body)
    assert warning.status_code == 409
    again = dict(body, duplicate_confirmation=warning.headers['X-JXC-Duplicate'])
    second = client.post(PATH, headers=phone, json=again).json()['num']
    assert second != ok.json()['num'] and second.endswith('002')
    assert client.post(PATH, headers=phone, json=again).json()['num'] == second
    stale = client.post(PATH, json=dict(ISSUE, duplicate_confirmation=warn.headers['X-JXC-Duplicate']))
    assert stale.status_code == 409 and second in stale.json()['detail']
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(DISTINCT num) FROM productions').fetchone()[0] == 2
        assert c.execute('SELECT COUNT(*) FROM stock_moves').fetchone()[0] == 0


def test_issue_window_order_and_differences(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute('INSERT INTO stock(pid,wid,qty) VALUES (2,1,10)')
        c.commit()
    pair = [dict(pid=1, qty=.3), dict(pid=2, qty=2)]
    assert client.post(PATH, json=dict(ISSUE, items=pair)).is_success
    lines = [pair[1], dict(pid=1, qty=.1), dict(pid=1, qty=.2)]
    assert client.post(PATH, json=dict(ISSUE, items=lines)).status_code == 409
    for change in ({'receiver': 'B'}, {'dept': '1'}, {'mdate': '2000-02-01'}, {}):
        assert client.post(PATH, json={**ISSUE, **change}).is_success
    with closing(server.db()) as c:
        c.execute("UPDATE productions SET makedate='2000-01-01 00:00:00'")
        c.commit()
    assert client.post(PATH, json=ISSUE).is_success


def test_plan_conversion_and_deletion(app):
    client, server = app
    plan = plan_for(client)
    first = client.post('/api/production/out', json=dict(ISSUE, qty=2, pid=1)).json()['num']
    body = dict(num=plan, mdate=DAY, dept='3', receiver='A', request_id='plan')
    path = '/api/matplan/toling'
    warning = client.post(path, json=body)
    assert warning.status_code == 409 and first in warning.json()['detail']
    confirmed = dict(body, duplicate_confirmation=warning.headers['X-JXC-Duplicate'])
    num = client.post(path, json=confirmed).json()['num']
    assert client.post(path, json=confirmed).json()['num'] == num
    url = '/api/mobile/document/prod_out/' + num
    assert client.delete(url, headers=production_headers(client, url, mobile(client))).is_success
    assert client.get('/api/matplan/' + plan).json()['head']['status'] == '待领料'
    assert client.post(path, json=confirmed).status_code == 409


def test_phone_delete_after_reversal(app):
    client, server = app
    phone = mobile(client)
    num = client.post(PATH, json=ISSUE).json()['num']
    path = '/api/mobile/document/prod_out/' + num
    assert client.delete(path).status_code == 403
    assert client.delete('/api/production/' + num, headers=phone).status_code == 403
    assert client.delete(path.replace('prod_out', 'prod_in'), headers=phone).status_code == 404
    assert client.get(path, headers=phone).json()['head']['unposted']
    assert client.post(path+'/audit', headers=production_headers(client, path, phone), json=dict(status='已审核')).is_success
    assert client.delete(path, headers=phone).status_code == 409
    assert production_review(client, num, '待审核').is_success
    assert client.delete(path, headers=production_headers(client, path, phone)).is_success
    assert client.delete(path, headers=phone).status_code == 404
    assert client.get('/api/mobile/queue', headers=phone).json() == []
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock').fetchone()[0] == 10
        assert c.execute('SELECT COUNT(*) FROM stock_moves').fetchone()[0] == 0
        assert c.execute('SELECT COUNT(*) FROM production_audit_logs').fetchone()[0] == 2


def test_protected_issue_and_concurrent_delete(app):
    client, server = app
    phone = mobile(client)
    num = client.post(PATH, json=ISSUE).json()['num']
    path = '/api/mobile/document/prod_out/' + num
    with closing(server.db()) as c:
        c.execute("INSERT INTO material_requisitions(num,production_num) VALUES('OLD',?)", (num,))
        c.commit()
        assert not client.get(path, headers=phone).json()['head']['unposted']
        assert client.delete(path, headers=phone).status_code == 409
        c.execute("DELETE FROM material_requisitions WHERE num='OLD'")
        c.execute("UPDATE productions SET stock_applied=1 WHERE num=?", (num,))
        c.commit()
        assert client.delete(path, headers=phone).status_code == 409
        c.execute("UPDATE productions SET stock_applied=0 WHERE num=?", (num,))
        c.commit()
    remove = production_headers(client, path, phone)
    confirm = production_headers(client, '/api/production/' + num)
    delete, audit = concurrent(lambda: client.delete(path, headers=remove),
                               lambda: client.post(f'/api/production/{num}/audit', headers=confirm, json=dict(status='已审核')))
    assert (delete.status_code, audit.status_code) in ((200, 404), (409, 200))
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock').fetchone()[0] == (10 if delete.is_success else 8)


def test_transfer_with_insufficient_stock_and_funds_type(app):
    client, server = app
    phone = mobile(client)
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES('Second')")
        c.commit()
    num = client.post('/api/transfer', json=dict(wid_from=1, wid_to=2, mdate=DAY, items=ISSUE['items'])).json()['num']
    with closing(server.db()) as c:
        c.execute('UPDATE stock SET qty=1 WHERE wid=2 AND pid=1')
        c.commit()
    path = '/api/mobile/document/transfer/' + num
    assert client.delete(path, headers=misc_headers(client, path, phone)).status_code == 400
    with closing(server.db()) as c:
        assert c.execute('SELECT COUNT(*) FROM stock_moves WHERE billnum=?', (num,)).fetchone()[0] == 2
    num = client.post('/api/income_expense', json=dict(ietype='收入', mdate=DAY, amount=2, account='现金账户')).json()['num']
    assert client.delete('/api/mobile/document/expense/' + num, headers=phone).status_code == 404
    assert client.delete('/api/mobile/document/income/' + num, headers=phone).is_success


@pytest.mark.parametrize('key,path,extra', [
    ('prod_in', 'production/in_batch', {}),
    ('misc_in', 'misc/misc_in', {}), ('misc_out', 'misc/misc_out', {}),
    ('transfer', 'transfer', dict(wid_from=1, wid_to=2)), ('check', 'check', {}),
    ('purchase', 'purchase', dict(supplier='S')), ('sale', 'sale', dict(customer='C')),
    ('income', 'income_expense', dict(ietype='收入')), ('expense', 'income_expense', dict(ietype='支出')),
    ('s_prepaid', 'fundbill', dict(btype='预付款')), ('c_prepaid', 'fundbill', dict(btype='预收款')),
])
def test_delete_pending_documents(app, key, path, extra):
    client, server = app
    phone = mobile(client)
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES('Second')")
        c.execute("INSERT INTO customers(name) VALUES('C')")
        c.execute("INSERT INTO suppliers(name) VALUES('S')")
        c.execute('UPDATE bank_accounts SET balance=100')
        c.commit()
    data = dict(wid=1, mdate=DAY, items=[dict(pid=1, qty=1, price=2)], account='现金账户',
                amount=1, partner='C', **extra)
    if key == 'check':
        data = count_body(client, data)
    num = client.post('/api/'+path, json=data).json()['num']
    url = f'/api/mobile/document/{key}/{num}'
    assert key in client.get('/api/mobile/workspace', headers=phone).json()['delete_impact']
    if key in ('purchase', 'sale'):
        phone = change_headers(client, url, 'delete', phone)
    if key == 'prod_in':
        phone = production_headers(client, url, phone)
    if key in ('misc_in', 'misc_out', 'check', 'transfer'):
        phone = misc_headers(client, url, phone)
    result = client.delete(url, headers=phone)
    assert result.is_success, result.text
    assert client.delete(url, headers=phone).status_code == 404
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE wid=1 AND pid=1').fetchone()[0] == 10
        assert c.execute('SELECT COUNT(*) FROM stock_moves').fetchone()[0] == 0
        assert c.execute('SELECT COUNT(*) FROM bank_accounts WHERE balance<>100').fetchone()[0] == 0
