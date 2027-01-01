"""A retry of one posted transfer must never move the goods a second time."""
import sys
from contextlib import closing
from io import BytesIO

import openpyxl
import pytest
from test_issue_guard import concurrent
from test_mobile_web import mobile
from test_production_permissions import account
from test_stock_access import snapshot
from test_transfer_cost import books, buy, move, post, values  # noqa: F401

PATH = '/api/transfer'
LOOKUP = PATH + '/receipt?request_id=one-transfer'


@pytest.mark.parametrize('with_id', [False, True])
def test_transfer_keyman_is_not_the_operator(books, with_id):
    client, _ = books
    data = dict(move(2, pid=1), keyman='二仓小林')
    if with_id:
        data['request_id'] = 'one-transfer'
    saved = post(client, 'transfer', **data)
    head = client.get('/api/miscq/' + saved['num']).json()['head']
    assert (head['operator'], head['keyman']) == ('admin', '二仓小林')
    if with_id:
        assert saved['keyman'] == data['keyman']
        assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    else:
        assert set(saved) == {'num'}


@pytest.mark.parametrize('first,second', [('甲', '乙'), ('甲', ''), ('', '乙')])
def test_transfer_keyman_is_part_of_request(books, first, second):
    client, server = books
    data = dict(move(2, pid=1), request_id='one-transfer', keyman=first)
    saved = post(client, 'transfer', **data)
    before = snapshot(server)
    assert client.post(PATH, json=dict(data, keyman=second)).status_code == 409
    assert client.post(PATH, json=data).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


def test_transfer_concurrent_keyman_conflict_posts_once(books):
    client, server = books
    phone = mobile(client)
    data = dict(move(2, pid=1), request_id='one-transfer')
    replies = concurrent(lambda: client.post(PATH, json=dict(data, keyman='甲')),
                         lambda: client.post(PATH, json=dict(data, keyman='乙'), headers=phone))
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = '甲' if replies[0].is_success else '乙'
    assert client.get(LOOKUP).json()['keyman'] == winner
    assert {r['wid']: r['qty'] for r in snapshot(server)['stock'] if r['pid'] == 1} == {1: 8, 2: 2}


def test_transfer_no_keyman_preserves_unnamed_receipt(books):
    client, server = books
    data = dict(move(2, pid=1), request_id='one-transfer')
    saved = post(client, 'transfer', **data)
    assert 'keyman' not in saved
    assert client.get('/api/miscq/' + saved['num']).json()['head']['keyman'] is None
    before = snapshot(server)
    assert client.post(PATH, json=dict(data, keyman='')).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=dict(data, keyman='补名')).status_code == 409
    assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


def test_transfer_keyman_report_job(books, monkeypatch, tmp_path):
    client, server = books
    monkeypatch.setitem(sys.modules, 'server', server)
    monkeypatch.setattr(server._backup_tasks, 'EXPORT_DIR', str(tmp_path))
    monkeypatch.setattr(server, '_rq_queue', lambda: None)
    saved = post(client, 'transfer', **dict(move(1, pid=1), keyman='二仓小林'))
    job = post(client, 'jobs/export', kind='report2:diaobo')
    assert job['status'] == 'finished' and 'file' not in job['result']
    result = client.get('/api/jobs/' + job['job_id'] + '/download')
    result.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as book:
        header, line = book.active.values
        assert line[0] == saved['num'] and line[header.index('经手人')] == '二仓小林'
        assert line[header.index('操作员')] == 'admin'


def test_transfer_keyman_mobile_and_exports(books):
    client, _ = books
    phone = mobile(client)
    options = '/api/mobile/options/'
    assert client.get(options + 'transfer', headers=phone).json()['transfer_keyman'] is True
    assert 'transfer_keyman' not in client.get(options + 'check', headers=phone).json()
    data = dict(move(2, pid=1), request_id='one-transfer', keyman='二仓小林')
    saved = client.post(PATH, headers=phone, json=data).json()
    post(client, 'miscq/' + saved['num'] + '/audit', status='已审核')
    assert client.get(LOOKUP, headers=phone).json() == dict(saved, replayed=True, audit='已审核')
    row, = client.get('/api/report2/diaobo').json()['rows']
    assert (row['keyman'], row['operator']) == ('二仓小林', 'admin')
    post(client, 'transfer', **dict(move(1, pid=1), keyman='另一人'))
    hit, = client.get('/api/miscq?bname=调拨&kw=小林').json()
    assert (hit['num'], hit['keyman']) == (saved['num'], '二仓小林')
    for path, column, count in [('miscq?btype=调拨&kw=小林', '制单人', 1), ('diaobo', '操作员', 2)]:
        result = client.get('/api/export/' + path)
        result.raise_for_status()
        with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as book:
            header, *lines = book.active.values
            assert len(lines) == count
            line, = [line for line in lines if line[0] == saved['num']]
            assert (line[header.index('经手人')], line[header.index(column)]) == ('二仓小林', 'admin')


def test_transfer_full_number_does_not_match_other_notes_or_keyman(books):
    client, _ = books
    num = post(client, 'transfer', **dict(move(1, pid=1), keyman='二仓小林'))['num']
    post(client, 'transfer', **dict(move(1, pid=1), keyman=num, memo='关联 ' + num))
    params = dict(bname='调拨', kw=num.lower())
    row, = client.get('/api/miscq', params=params).json()
    assert row['num'] == num
    assert client.get('/api/miscq', params=dict(params, wto=1)).json() == []
    assert client.get('/api/miscq', params=dict(params, audit='已审核')).json() == []
    assert client.get('/api/miscq', params=dict(params, d2='2000-01-01')).json() == []
    result = client.get('/api/export/miscq', params={'btype': '调拨', 'kw': num})
    result.raise_for_status()
    with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as book:
        header, line = book.active.values
        assert line[0] == num and line[header.index('经手人')] == '二仓小林'


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_transfer_one_posting_and_recovery_after_later_business(books, method):
    client, server = books
    post(client, 'cost_method', method=method)
    buy(client, 1, 4, 10, 'A')
    buy(client, 1, 6, 20, 'B')
    phone = mobile(client)
    data = dict(move(1, 2), request_id='one-transfer', memo='one trip')
    responses = concurrent(lambda: client.post(PATH, json=data),
                           lambda: client.post(PATH, json=data, headers=phone),
                           lambda: client.post(PATH, json=data))
    assert all(r.is_success for r in responses), [r.text for r in responses]
    state = snapshot(server)
    actual = {r['wid']: r['qty'] for r in state['stock'] if r['pid'] == 2}
    assert actual == {1: 7, 2: 3}
    assert len({r.json()['num'] for r in responses}) == 1
    saved, = [r.json() for r in responses if not r.json().get('replayed')]
    num = saved['num']
    assert num.startswith('DB') and saved['kind'] == 'transfer'
    assert saved['request_id'] == data['request_id'] and saved['audit'] == '待审核'
    assert saved['items'] == [dict(pid=2, qty=1, memo=''), dict(pid=2, qty=2, memo='')]
    assert 'transfer_state' not in saved
    assert len([r for r in state['stock_moves'] if r['billnum'] == num]) == 4
    amount = 30 if method == 'fifo' else 48
    assert values(client) == {'总仓库': 160 - amount, 'Second': amount}
    for change in (dict(memo='other'), dict(wid_to=3), dict(items=data['items'][::-1])):
        assert client.post(PATH, json=dict(data, **change)).status_code == 409
    assert client.get(LOOKUP, headers=phone).json() == dict(saved, replayed=True)
    assert snapshot(server) == state
    post(client, 'miscq/' + num + '/audit', status='已审核')
    second = post(client, 'transfer', **dict(data, request_id='next-transfer'))
    assert second['num'] != num
    later = snapshot(server)
    assert client.post(PATH, json=data, headers=phone).json() == dict(saved, replayed=True, audit='已审核')
    assert client.get(LOOKUP).json()['audit'] == '已审核'
    assert snapshot(server) == later


def test_transfer_failure_rollback_legacy_and_deleted_request(books):
    client, server = books
    buy(client, 1, 5, 7, 'A')
    for invalid in ('', 'x/y', 'x' * 129, False, None):
        assert client.post(PATH, json=dict(move(1), request_id=invalid)).status_code == 422
    assert client.post(PATH, json=dict(move(6), request_id='one-transfer')).status_code == 400
    assert client.get(LOOKUP).status_code == 404
    with closing(server.db()) as c:
        assert not c.execute("SELECT 1 FROM trade_requests WHERE kind='transfer'").fetchone()
    data = dict(move(5), request_id='one-transfer')
    saved = post(client, 'transfer', **data)
    num = saved['num']
    assert client.post(PATH, json=data).json()['num'] == num
    client.delete('/api/miscq/' + num).raise_for_status()
    state = snapshot(server)
    assert client.post(PATH, json=data).status_code == 409
    assert client.get(LOOKUP).status_code == 409
    assert snapshot(server) == state
    assert len({post(client, 'transfer', **move(1))['num'] for _ in range(2)}) == 2


def test_conflicting_transfers_and_closed_month(books):
    client, server = books
    data = dict(move(2, pid=1), request_id='one-transfer')
    other = dict(data, items=[dict(pid=1, qty=3)])
    replies = concurrent(lambda: client.post(PATH, json=data), lambda: client.post(PATH, json=other))
    assert sorted(r.status_code for r in replies) == [200, 409]
    winner = data if replies[0].is_success else other
    saved = next(r.json() for r in replies if r.is_success)
    assert saved['items'][0]['qty'] == winner['items'][0]['qty']
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (data['mdate'][:7],))
        c.commit()
    before = snapshot(server)
    assert client.post(PATH, json=winner).json() == dict(saved, replayed=True)
    assert client.post(PATH, json=dict(data, request_id='another')).status_code == 409
    assert client.get(LOOKUP).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


def test_transfer_write_only_receipt_and_late_read_permission(books):
    client, server = books
    uid, web, phone = account(client, server, 'writer', {'menu:r2_diaobo': False})
    data = dict(move(2, pid=1), request_id='one-transfer', keyman='二仓小林')
    saved = client.post(PATH, headers=phone, json=data).json()
    assert saved['keyman'] == data['keyman']
    assert 'total' not in saved and 'price' not in saved['items'][0]
    before = snapshot(server)
    for headers in (web, phone):
        assert client.get(LOOKUP, headers=headers).status_code == 403
        assert client.post(PATH, json=data, headers=headers).status_code == 403
    client.put(f'/api/users/{uid}/perms', json={'perms': {}}).raise_for_status()
    assert client.get(LOOKUP, headers=web).json() == dict(saved, replayed=True)
    assert snapshot(server) == before


@pytest.mark.parametrize('permission', ['menu:r2_diaobo', 'menu:transfer', 'stock', 'products'])
def test_transfer_receipt_rechecks_current_permissions(books, permission):
    client, server = books
    uid, web, phone = account(client, server, 'shipper')
    data = dict(move(2, pid=1), request_id='one-transfer')
    saved = client.post(PATH, json=data, headers=web).json()
    num = saved['num']
    assert client.get(LOOKUP, headers=phone).json() == dict(saved, replayed=True)
    assert client.get(LOOKUP).status_code == 404
    assert client.post(PATH, json=data).json()['num'] != num
    client.put(f'/api/users/{uid}/perms', json={'perms': {permission: False}}).raise_for_status()
    before = snapshot(server)
    for headers in (web, phone):
        for response in (client.get(LOOKUP, headers=headers), client.post(PATH, json=data, headers=headers)):
            assert response.status_code == 403 and num not in response.text
    assert snapshot(server) == before


@pytest.mark.parametrize('fault', ['line', 'move', 'header', 'keyman', 'missing_keyman'])
def test_damaged_transfer_is_not_confirmed(books, fault):
    client, server = books
    data = dict(move(2, pid=1), request_id='one-transfer', keyman='二仓小林')
    num = post(client, 'transfer', **data)['num']
    with closing(server.db()) as c:
        if fault == 'line':
            c.execute('UPDATE misc_stock_items SET qty=3 WHERE num=?', (num,))
        elif fault == 'move':
            c.execute('DELETE FROM stock_moves WHERE billnum=? AND direction=1', (num,))
        elif fault in ('keyman', 'missing_keyman'):
            c.execute('UPDATE misc_stock SET keyman=? WHERE num=?', ('乙' if fault == 'keyman' else None, num))
        else:
            c.execute("UPDATE misc_stock SET reason='other' WHERE num=?", (num,))
        c.commit()
    before = snapshot(server)
    assert client.get(LOOKUP).status_code == 409
    assert client.post(PATH, json=data).status_code == 409
    assert snapshot(server) == before
