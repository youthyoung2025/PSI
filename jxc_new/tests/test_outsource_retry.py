"""Desktop-only outsourcing documents post inventory as soon as they are saved."""
from contextlib import closing

import pytest
from test_issue_guard import concurrent
from test_production_permissions import account
from test_production_reversal import stocks
from test_stock_access import snapshot
from test_transfer_cost import DAY, books, buy, post, values  # noqa: F401

KINDS = {'wailiao': ('WL', 'q_ww_ling'), 'watui': ('WT', 'q_ww_tui'), 'wairu': ('WR', 'q_ww_in')}
LOOKUP = '/receipt?request_id=batch-1'


def document():
    return dict(mdate=DAY, wid=1, reason='加工厂甲', partner='加工厂甲', keyman='A', request_id='batch-1',
                items=[dict(pid=2, qty=1, price=7, memo='第一批'), dict(pid=2, qty=2, price=9, memo='第二批')])


@pytest.mark.parametrize('method', ['moving', 'fifo'])
@pytest.mark.parametrize('kind', KINDS)
def test_outsource_single_posting_and_cost(books, method, kind):
    client, server = books
    post(client, 'cost_method', method=method)
    buy(client, 1, 4, 10, 'A')
    buy(client, 1, 6, 20, 'B')
    path = '/api/misc/' + kind
    body = document()

    def save():
        return client.post(path, json=body)

    replies = concurrent(save, save, save)
    assert all(r.is_success for r in replies), [r.text for r in replies]
    expected = (7, 130 if method == 'fifo' else 112) if kind == 'wailiao' else (13, 185)
    assert (stocks(server)[2], values(client)['总仓库']) == expected
    results = [r.json() for r in replies]
    saved, = [r for r in results if not r.get('replayed')]
    assert saved['num'].startswith(KINDS[kind][0])
    assert saved == dict(body, kind=kind, num=saved['num'], ok=1, plan_num='', total=25, audit='已审核')
    assert results.count(dict(saved, replayed=True)) == 2
    state = snapshot(server)
    assert len(state['misc_stock']) == 1
    assert len([r for r in state['stock_moves'] if r['billnum'] == saved['num']]) == 2
    for change in (dict(partner='加工厂乙'), dict(items=body['items'][::-1]), dict(wid=2)):
        assert client.post(path, json=dict(body, **change)).status_code == 409
    assert client.get(path + LOOKUP).json() == dict(saved, replayed=True)
    assert snapshot(server) == state
    client.delete(path + '/' + saved['num']).raise_for_status()
    assert (stocks(server)[2], values(client)['总仓库']) == (10, 160)
    before = snapshot(server)
    assert client.post(path, json=body).status_code == 409
    assert client.get(path + LOOKUP).status_code == 409
    assert snapshot(server) == before


@pytest.mark.parametrize('kind', KINDS)
def test_outsource_entry_only_revocation_and_mobile_scope(books, kind):
    client, server = books
    buy(client, 1, 10, 10, 'A')
    path = '/api/misc/' + kind
    query = 'menu:' + KINDS[kind][1]
    uid, web, phone = account(client, server, 'subcontractor', {query: False})
    body = document()
    desktop = {**web, 'X-JXC-Client': 'desktop-web'}
    saved = client.post(path, json=body, headers=desktop).raise_for_status().json()
    assert saved['kind'] == kind and saved['items'] == body['items'] and 'expected' not in saved
    before = snapshot(server)
    assert client.get(path + LOOKUP).status_code == 404
    assert client.get(path + LOOKUP, headers=web).status_code == 403
    assert client.post(path, json=body, headers=web).status_code == 403
    client.put(f'/api/users/{uid}/perms', json={'perms': {}}).raise_for_status()
    assert client.get(path + LOOKUP, headers=web).json() == dict(saved, replayed=True)
    assert client.get(path + LOOKUP, headers=phone).status_code == 403
    assert client.post(path, json=dict(body, request_id='new'), headers=phone).status_code == 403
    assert kind not in client.get('/api/mobile/workspace', headers=phone).json()['rights']
    for permission in (query, 'menu:' + kind, 'stock', 'products'):
        client.put(f'/api/users/{uid}/perms', json={'perms': {permission: False}}).raise_for_status()
        for r in (client.get(path + LOOKUP, headers=web), client.post(path, json=body, headers=web)):
            assert r.status_code == 403 and saved['num'] not in r.text
    assert snapshot(server) == before


@pytest.mark.parametrize('kind', KINDS)
def test_outsource_desktop_receipt_identifies_exact_posting(books, kind):
    client, server = books
    buy(client, 1, 10, 10, 'A')
    _, web, _ = account(client, server, 'subcontractor')
    desktop = {**web, 'X-JXC-Client': 'desktop-web'}
    path = '/api/misc/' + kind
    body = dict(document(), reason='加工更正', partner='厂甲')
    saved = client.post(path, json=body, headers=desktop).raise_for_status().json()
    url = path + '/' + saved['num']
    head = client.get(url, headers=desktop).raise_for_status().json()['head']
    version = head['expected']
    assert saved['expected'] == version and head['actions'] == ['edit', 'delete']
    assert client.get(path + LOOKUP, headers=desktop).json() == dict(saved, replayed=True)
    assert client.post(path, headers=desktop, json=body).json() == dict(saved, replayed=True)
    assert 'expected' not in client.get(path + LOOKUP, headers=web).raise_for_status().json()
    assert client.get(path, headers=desktop, params={'pending': True}).json() == []
    headers = {**desktop, 'X-JXC-Expected': version}
    updated = client.put(url, headers=headers, json=body).raise_for_status().json()
    assert updated['expected'] != version and updated['total'] == saved['total']
    before = snapshot(server)
    assert client.get(path + LOOKUP, headers=desktop).status_code == 409
    assert client.post(path, headers=desktop, json=body).status_code == 409
    assert client.delete(url, headers=headers).status_code == 409
    assert client.delete('/api/miscq/' + saved['num'], headers=headers).status_code == 409
    assert client.post(url + '/audit', headers=headers, json={'status': '待审核'}).status_code == 400
    assert snapshot(server) == before


@pytest.mark.parametrize('kind', KINDS)
def test_outsource_edit_invalidates_original_receipt(books, kind):
    client, server = books
    buy(client, 1, 10, 10, 'A')
    path = '/api/misc/' + kind
    body = document()
    num = post(client, 'misc/' + kind, **body)['num']
    client.put(path + '/' + num, json=dict(body, partner='加工厂乙')).raise_for_status()
    assert client.get(path + '/' + num).json()['head']['partner'] == '加工厂乙'
    before = snapshot(server)
    assert client.get(path + LOOKUP).status_code == 409
    assert client.post(path, json=body).status_code == 409
    assert snapshot(server) == before


def test_outsource_receipts_survive_later_business_and_period_close(books):
    client, server = books
    body = document()
    path = '/api/misc/wailiao'
    before = snapshot(server)
    assert client.post(path, json=body).status_code == 400
    assert client.get(path + LOOKUP).status_code == 404
    assert snapshot(server) == before
    buy(client, 1, 10, 10, 'A')
    saved = {key: post(client, 'misc/' + key, **body) for key in KINDS}
    assert len({r['num'] for r in saved.values()}) == 3
    other = post(client, 'misc/wailiao', **dict(body, request_id='batch-2'))
    assert other['num'] != saved['wailiao']['num']
    assert stocks(server)[2] == 10
    with closing(server.db()) as c:
        c.execute("INSERT INTO periods(period,status) VALUES(?,'已结账')", (DAY[:7],))
        c.commit()
    before = snapshot(server)
    for kind, result in saved.items():
        path = '/api/misc/' + kind
        assert client.get(path + LOOKUP).json() == dict(result, replayed=True)
        assert client.post(path, json=body).json() == dict(result, replayed=True)
        assert client.post(path, json=dict(body, request_id='new')).status_code == 409
    assert snapshot(server) == before


def test_outsource_concurrent_different_partners_and_legacy_submissions(books):
    client, server = books
    path = '/api/misc/watui'
    body = document()
    replies = concurrent(lambda: client.post(path, json=body),
                         lambda: client.post(path, json=dict(body, partner='加工厂乙')))
    assert sorted(r.status_code for r in replies) == [200, 409]
    receipt = client.get(path + LOOKUP).json()
    assert receipt['partner'] == ('加工厂甲' if replies[0].is_success else '加工厂乙')
    assert stocks(server)[2] == 3
    body.pop('request_id')
    legacy = [post(client, 'misc/watui', **body) for _ in range(2)]
    assert all('request_id' not in r for r in legacy)
    assert legacy[0]['num'] != legacy[1]['num']
    assert stocks(server)[2] == 9
