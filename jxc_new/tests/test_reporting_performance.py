"""跨引擎报表验收。比较查询数量与业务结果，避免依赖主机负载的耗时断言。"""
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sys

import openpyxl
import pytest
from test_production_permissions import account
from test_stock_access import _before_write


def get(client, endpoint):
    result = client.get('/api/' + endpoint)
    assert result.is_success, result.text
    return result.json()


def put(client, endpoint, **data):
    result = client.post('/api/' + endpoint, json=data)
    assert result.is_success, result.text
    return result.json()


def test_period_report_boundaries_and_single_statement(app):
    client, server = app
    # A 有 10 件导入期初，没有对应流水。B 的结存为 2+4-1+3。
    with closing(server.db()) as c:
        c.execute("INSERT INTO stock(pid,wid,qty,price,cost) VALUES (2,1,8,1,1)")
        c.executemany("INSERT INTO stock_moves(pid,wid,mdate,direction,qty,btype) VALUES(2,1,?,?,?,'测试')", [
            ('2024-12-31', 1, 2), ('2025-01-01', 1, 4), ('2025-01-31 23:59:59', -1, 1), ('2025-02-01', 1, 3)])
        c.commit()
        statements = []
        class Counter:
            _is_pg = c._is_pg
            _raw = c._raw

            def execute(self, sql, params=()):
                statements.append(sql)
                return c.execute(sql, params)
        counter = Counter()
        a, b = server.inventory_reports.period(counter, '2025-01-01', '2025-01-31')
        assert len(statements) == 1
        expected_ctes = 2 if c._is_pg and c._raw.server_version >= 120000 else 0
        assert statements[0].count('AS MATERIALIZED') == expected_ctes
        assert a['begin'] == a['end'] == 10
        assert [b[k] for k in ('begin','inq','outq','end')] == [2, 4, 1, 5]
        statements.clear()
        flow, = server.inventory_reports.inout(counter, '2025-01-01', '2025-01-31')
        assert len(statements) == 1
        assert (flow['in_qty'], flow['out_qty']) == (4, 1)
        assert server.inventory_reports.period(c)[1]['begin'] == 0
        assert server.inventory_reports.period(c, '', '2025-01-31')[1]['end'] == 5
        assert server.inventory_reports.period(c, '2025-02-01')[1]['begin'] == 5
        changed = get(client, 'report2/inout_summary?d1=2025-01-01&d2=2025-01-31')['rows']
        assert (changed[0]['in_qty'], changed[0]['out_qty']) == (4, 1)
        assert c.execute('SELECT COUNT(*) FROM stock_moves_daily').fetchone()[0] == 0
    assert client.get('/api/report2/shoufacun?d1=2025-02-01&d2=2025-01-01').status_code == 400


def test_period_totals_preserve_legacy_rounding_and_null_groups(app):
    _, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Other')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (2,1,0.1),(2,2,0.2)")
        # 旧导入记录可能多于十位小数。本期合计后截断，期后流水先逐行算方向金额。
        c.executemany("INSERT INTO stock_moves(pid,wid,mdate,direction,qty) VALUES (2,1,?,?,?)", [
            ("2025-01-01", 1, 0.1), ("2025-01-02", 1, 0.2),
            ("2025-01-02", 1, 0.00000000009), ("2025-01-02", 1, 0.00000000009),
            ("2025-01-31 23:59:59", -1, 0.0000000001), ("2025-01-31", 1, None),
            ("2025-02-01", 1, 0.00000000009), ("2025-02-01", 1, 0.00000000009)])
        dates = ('2025-01-01', '2025-01-31')
        a, b = server.inventory_reports.period(c, *dates)
        assert [a[k] for k in ('begin', 'inq', 'outq', 'end')] == [10, 0, 0, 10]
        assert [b[k] for k in ('begin', 'inq', 'outq', 'end')] == [0, 0.3000000001, 0.0000000001, 0.3]
        flow, = server.inventory_reports.inout(c, *dates)
        assert (flow['in_qty'], flow['out_qty']) == (b['inq'], b['outq'])
        if c._is_pg:
            class Original:
                _is_pg = False  # 在同一个 PostgreSQL 快照上调用原有 jxc_sum。
                execute = c.execute

            for query in (server.inventory_reports.period, server.inventory_reports.inout):
                for bounds in (('', ''), dates, ('', dates[1]), (dates[0], ''), ('2025-03-01', '')):
                    assert query(c, *bounds) == query(Original(), *bounds)


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_opening_inventory_and_cost_views(app, method):
    client, _ = app
    put(client, 'cost_method', method=method)
    pid = put(client, 'products', code='X', name='X', sort='办公用品', pym='x', unit='件',
              init_wid=1, init_qty=10, init_price=10)['id']
    put(client,'purchase',supplier='S',wid=1,mdate=date.today().isoformat(),items=[dict(pid=pid,qty=10,price=20)])
    for path, field in [('stock','total'), ('stock2','amount'), ('report/inventory_summary','amount')]:
        row = next(r for r in get(client,path) if r['code']=='X')
        assert row[field] == 300 and row['qty'] == 20
    assert get(client,'cost/valuation')['total'] == get(client,'dashboard2')['stock_value'] == 300
    assert client.post('/api/cost_method',json={'method':'other'}).status_code == 400


def test_mrp_single_snapshot(app):
    client, _ = app
    assert get(client, 'mrp') == []
    put(client, 'bom', pid=2, mid=1, qty=3)
    row, = get(client, 'mrp?pid=2&qty=5')
    assert (row['need'], row['stock'], row['short']) == (15, 10, 5)
    row, = get(client, 'mrp?pid=1&qty=2')
    assert (row['need'], row['stock'], row['short']) == (2, 10, 0)
    for n in (3,4):
        put(client, 'porder/sale', partner='C', wid=1, mdate=date.today().isoformat(), items=[dict(pid=2,qty=n,price=8)])
    row, = get(client, 'mrp')
    assert row['need'] == 21 and row['short'] == 11
    assert row['src'].count('销售订单') == 2


def test_mrp_stopped_material_blocks_new_results_and_keeps_history(app):
    client, server = app
    product = dict(code='A', name='Material', unit='pc', sort='Part', pym='A')
    client.put('/api/products/1', json=product).raise_for_status()
    put(client, 'bom', pid=2, mid=1, qty=2)
    day = date.today().isoformat()
    order = put(client, 'porder/sale', partner='C', wid=1, mdate=day, items=[dict(pid=2, qty=3, price=1)])
    manual = dict(pid=2, qty=3)
    saved = put(client, 'mrp/run', **manual)
    before = get(client, 'mrp?review=1')
    headers = {'X-JXC-Client': 'desktop-web', 'X-JXC-Expected': before['expected']}
    client.put('/api/products/1', json=dict(product, stop=1)).raise_for_status()
    assert client.post('/api/matplan', json=dict(manual, wid=1, mdate=day)).status_code == 400
    assert client.get('/api/bom_tree/2').status_code == 409
    status = [client.get('/api/mrp', params=params).status_code for params in (manual, {})]
    status.append(client.post('/api/mrp/run', json=manual).status_code)
    status.append(client.post('/api/mrp/run', json={}, headers=headers).status_code)
    assert status == [409] * 4
    assert get(client, 'mrp/runs/' + saved['num'])['result'] == saved['rows']
    assert [r['num'] for r in get(client, 'mrp/runs')] == [saved['num']]
    client.put('/api/products/1', json=dict(product, stop=0)).raise_for_status()
    fresh = put(client, 'mrp/run')
    assert fresh['num'].endswith('002') and order['num'] in fresh['rows'][0]['src']
    with closing(server.db()) as c:
        assert c.execute('SELECT qty FROM stock WHERE pid=1').fetchone()[0] == 10
        assert not c.execute('SELECT 1 FROM stock_moves').fetchone()


@pytest.mark.parametrize('case', ['orphan', 'missing_id', 'self', 'missing_rate', 'zero', 'negative', 'precision'])
def test_mrp_bad_recipe_cannot_become_finished_goods_or_zero_demand(app, case):
    client, server = app
    mid, rate = {
        'orphan': (999, 1), 'missing_id': (None, 1), 'self': (2, 1), 'missing_rate': (1, None),
        'zero': (1, 0), 'negative': (1, -1), 'precision': (1, 0.0000000001),
    }[case]
    with closing(server.db()) as c:
        c.execute('INSERT INTO boms(pid,mid,qty) VALUES (2,?,?)', (mid, rate))
        c.commit()
    plan = dict(pid=2, qty=0.1)
    read = client.get('/api/mrp', params=dict(plan, review=1))
    write = client.post('/api/mrp/run', json=plan)
    assert (read.status_code, write.status_code) == (409, 409)
    assert 'rows' not in read.json() and 'expected' not in read.json()
    assert get(client, 'mrp/runs') == []


@pytest.mark.parametrize('case', ['stopped_product', 'missing_product', 'empty', 'mixed', 'null_qty'])
def test_mrp_bad_open_order_not_silently_omitted_or_netted(app, case):
    client, server = app
    put(client, 'bom', pid=2, mid=1, qty=2)
    with closing(server.db()) as c:
        c.execute("INSERT INTO sale_porders(num) VALUES ('XSD1'),('XSD2')")
        c.execute("INSERT INTO sale_porder_items(num,pid,qty) VALUES ('XSD1',1,20)")
        if case != 'empty':
            c.execute("INSERT INTO sale_porder_items(num,pid,qty) VALUES ('XSD2',2,3)")
        if case == 'stopped_product':
            c.execute("UPDATE products SET stop=1 WHERE id=2")
        elif case == 'missing_product':
            c.execute("DELETE FROM products WHERE id=2")
        elif case in ('mixed', 'null_qty'):
            c.execute("INSERT INTO sale_porder_items(num,pid,qty) VALUES ('XSD2',2,?)",
                      (-1 if case == 'mixed' else None,))
        c.commit()
    read = client.get('/api/mrp?review=1')
    write = client.post('/api/mrp/run', json={})
    assert (read.status_code, write.status_code) == (409, 409)
    assert 'XSD2' in read.json()['detail'] and 'rows' not in read.json()
    assert get(client, 'mrp/runs') == []
    assert get(client, 'mrp?pid=1&qty=1')[0]['need'] == 1
    with closing(server.db()) as c:
        c.execute("UPDATE sale_porders SET status='已出库' WHERE num='XSD2'")
        c.commit()
    row, = get(client, 'mrp')
    assert row['need'] == 20 and 'XSD1' in row['src']


def _warehouse_plan(client, server):
    put(client, 'warehouses', name='Spare')
    put(client, 'bom', pid=2, mid=1, qty=3)
    put(client, 'porder/sale', partner='C', wid=1, mdate=date.today().isoformat(),
        items=[dict(pid=2, qty=3, price=8)])
    with closing(server.db()) as c:
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,2.25)")
        c.commit()


def _stop_warehouse(client, wid, stop=1):
    name = next(r['name'] for r in get(client, 'warehouses') if r['id'] == wid)
    client.put(f'/api/warehouses/{wid}', json=dict(name=name, stop=stop)).raise_for_status()


@pytest.mark.parametrize('query', ['mrp', 'mrp?pid=2&qty=3', 'bom_tree/2?qty=3'])
def test_planning_excludes_stopped_stock_but_keeps_open_demand(app, query):
    client, server = app
    _warehouse_plan(client, server)

    def check(shortage):
        data = get(client, query)
        row, = data['summary'] if isinstance(data, dict) else data
        assert (row.get('need', row.get('total_qty')), row['stock'], row['short']) == (9, 12.25, shortage)
        return row

    check(0)
    _stop_warehouse(client, 1)
    assert check(6.75)['active_stock'] == 2.25
    _stop_warehouse(client, 2)
    assert check(9)['active_stock'] == 0
    _stop_warehouse(client, 1, 0)
    assert check(0)['active_stock'] == 10
    assert get(client, 'bom_cost/2')[0]['stock'] == 12.25
    assert sorted(r['qty'] for r in get(client, 'stock2')) == [2.25, 10]


def test_no_bom_fallback_keeps_ledger_but_not_orphaned_or_closed_stock(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("UPDATE warehouses SET stop=NULL WHERE id=1")
        c.execute("INSERT INTO warehouses(name,stop) VALUES ('Closed',1),('Spare',0)")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,-1),(1,3,0.1),(1,999,5)")
        c.commit()
    row, = get(client, 'mrp?pid=1&qty=10.1000000001')
    assert (row['stock'], row['active_stock'], row['short']) == (14.1, 10.1, 0.0000000001)
    assert '无BOM' in row['src']


def test_mrp_review_rejects_warehouse_change_and_preserves_saved_scope(app):
    client, server = app
    _warehouse_plan(client, server)
    before = get(client, 'mrp?review=1')
    _stop_warehouse(client, 1)
    web = {'X-JXC-Client': 'desktop-web', 'X-JXC-Expected': before['expected']}
    assert client.post('/api/mrp/run', headers=web, json={}).status_code == 409
    assert get(client, 'mrp/runs') == []
    current = get(client, 'mrp?review=1')
    web['X-JXC-Expected'] = current['expected']
    saved = client.post('/api/mrp/run', headers=web, json={}).json()
    assert saved['num'].endswith('001') and saved['rows'] == current['rows']
    _stop_warehouse(client, 1, 0)
    assert get(client, 'mrp')[0]['short'] == 0
    row, = get(client, 'mrp/runs/' + saved['num'])['result']
    assert (row['stock'], row['active_stock'], row['short']) == (12.25, 2.25, 6.75)


def test_bom_maintenance_never_previews_a_stopped_warehouse(app):
    client, server = app
    _warehouse_plan(client, server)
    stamp = get(client, 'bom/2?review=1')['expected']
    _stop_warehouse(client, 1)
    review = get(client, 'bom/2?review=1')
    assert (review['warehouse'], review['rows'][0]['stock_qty']) == ('Spare', 2.25)
    assert get(client, 'bom/2')[0]['stock_qty'] == 2.25
    _stop_warehouse(client, 2)
    empty = get(client, 'bom/2?review=1')
    assert empty['warehouse'] is None and empty['rows'][0]['stock_qty'] is None
    assert get(client, 'bom/2')[0]['stock_qty'] is None
    assert stamp == review['expected'] == empty['expected']


@pytest.mark.parametrize('pid,qty', [(2, 0), (2, -1), (0, 4), (-1, 2), (999, 1), (2**63, 1)])
def test_mrp_invalid_plan_never_defaults_to_orders(app, pid, qty):
    client, server = app
    body = dict(pid=pid, qty=qty)
    assert client.get('/api/mrp', params=body).status_code == 400
    assert client.post('/api/mrp/run', json=body).status_code == 400
    with closing(server.db()) as c:
        assert not c.execute("SELECT 1 FROM production_sequences WHERE series LIKE 'MR%'").fetchone()
    assert get(client, 'mrp/runs') == []


@pytest.mark.parametrize('denied', ['products', 'stock', 'menu:stock', 'menu:mrp', 'menu:mrp_log'])
def test_mrp_menu_checks_apply_to_read_and_write(app, denied):
    client, server = app
    _, headers, _ = account(client, server, 'planner', {denied: False})
    run = put(client, 'mrp/run', pid=2, qty=1)
    detail = '/api/mrp/runs/' + run['num']
    for url in ('/api/mrp/runs', detail):
        assert client.get(url, headers=headers).status_code == (200 if denied == 'menu:mrp' else 403)
    assert client.delete(detail, headers=headers).status_code == 403
    assert client.get(detail).json()['result'] == run['rows']
    assert client.get('/api/mrp', headers=headers).status_code == (200 if denied == 'menu:mrp_log' else 403)
    manual = dict(pid=2, qty=3)
    # The query-only BOM page can calculate a single plan, but cannot write history.
    can_plan = denied in ('menu:mrp', 'menu:mrp_log')
    assert client.get('/api/mrp', headers=headers, params=manual).status_code == (200 if can_plan else 403)
    assert client.post('/api/mrp/run', headers=headers, json=manual).status_code == (200 if denied == 'menu:mrp_log' else 403)
    if denied == 'menu:mrp':
        _, none, _ = account(client, server, 'no-plan', {'menu:mrp': False, 'menu:bom_query': False})
        assert client.get('/api/mrp', headers=none, params=manual).status_code == 403


@pytest.mark.parametrize('limit', ['customers', 'sale', 'menu:q_xs_order'])
def test_mrp_order_scope_covers_legacy_history(app, limit):
    client, server = app
    _, headers, _ = account(client, server, 'planner', {} if limit == 'customers' else {limit: False})
    put(client, 'bom', pid=2, mid=1, qty=2)
    orders = []
    for name, count in [('C', 2), ('D', 9)]:
        put(client, 'customers', name=name)
        orders.append(put(client, 'porder/sale', partner=name, wid=1, mdate=date.today().isoformat(),
                          items=[dict(pid=2, qty=count, price=1)])['num'])
    saved = put(client, 'mrp/run', pid=0, qty=0)
    row, = saved['rows']
    assert (row['need'], row['stock'], row['short']) == (22, 10, 12)
    assert all(num in row['src'] for num in orders)
    with closing(server.db()) as c:
        # The old version also stored all orders when pid was provided without a quantity.
        c.execute("INSERT INTO mrp_runs(num,pid,plan_qty,result) VALUES ('legacy',2,0,?)", (json.dumps([row]),))
        c.commit()
    if limit == 'customers':
        assert client.get('/api/mrp', headers=headers).json() == [row]
        put(client, 'custauth', username='planner', customers=['C'])
        assert client.get('/api/porder/sale/' + orders[0], headers=headers).is_success
        assert client.get('/api/porder/sale/' + orders[1], headers=headers).status_code == 404
    assert client.get('/api/mrp', headers=headers).status_code == 403
    assert client.post('/api/mrp/run', json={}, headers=headers).status_code == 403
    for number in (saved['num'], 'legacy'):
        path = '/api/mrp/runs/' + number
        assert client.get(path, headers=headers).status_code == 404
        assert client.delete(path, headers=headers).status_code == 404
        assert client.get(path).json()['result'] == [row]
    assert client.get('/api/mrp/runs', headers=headers).json() == []
    plan = client.post('/api/mrp/run', json=dict(pid=2, qty=2), headers=headers).json()
    assert plan['rows'][0]['need'] == 4 and plan['rows'][0]['src'] == '手动计划'
    history = client.get('/api/mrp/runs?review=1', headers=headers).json()
    assert history['manual_only'] and [r['num'] for r in history['rows']] == [plan['num']]
    assert client.get('/api/mrp/runs/' + plan['num'], headers=headers).json()['result'] == plan['rows']
    if limit == 'customers':
        put(client, 'custauth', username='planner', customers=[])
        assert client.get('/api/mrp', headers=headers).json() == [row]
        assert not client.get('/api/mrp/runs?review=1', headers=headers).json()['manual_only']


@pytest.mark.parametrize('action', ['save', 'delete'])
@pytest.mark.parametrize('change,code', [('logout', 401), ('restore', 409), ('revoke', 403), ('restrict', 403)])
def test_mrp_write_rechecks_session_and_authorization(app, monkeypatch, change, code, action):
    client, server = app
    uid, headers, _ = account(client, server, 'planner')
    saved = client.post('/api/mrp/run', json={}, headers=headers).json()
    def invalidate(c):
        if change == 'logout':
            c.execute("DELETE FROM auth_tokens WHERE username='planner'")
        elif change == 'restore':
            c.execute("UPDATE settings SET value='replaced' WHERE key=?", (server._backup_tasks.JOB_EPOCH_KEY,))
        elif change == 'restrict':
            c.execute("INSERT INTO customer_auth(username,customer) VALUES ('planner','C')")
        else:
            c.execute("UPDATE users SET perms=? WHERE id=?", ('{"menu:mrp":false}', uid))
    _before_write(server, monkeypatch, invalidate)
    if action == 'save':
        response = client.post('/api/mrp/run', json={}, headers=headers)
    else:
        response = client.delete('/api/mrp/runs/' + saved['num'], headers=headers)
    assert response.status_code == (404 if action == 'delete' and change == 'restrict' else code)
    assert [r['num'] for r in get(client, 'mrp/runs')] == [saved['num']]


def test_mrp_web_requires_original_result_and_retains_history(app):
    client, server = app
    _, other, _ = account(client, server, 'other')
    put(client, 'bom', pid=2, mid=1, qty=2)
    data = dict(pid=2, qty=6)
    url = 'mrp?pid=2&qty=6&review=1'
    before = get(client, url)
    assert before['rows'][0]['short'] == 2
    web = {'X-JXC-Client': 'desktop-web'}
    assert client.post('/api/mrp/run', headers=web, json=data).status_code == 409
    web['X-JXC-Expected'] = before['expected']
    assert client.post('/api/mrp/run', headers={**other, **web}, json=data).status_code == 409
    assert client.post('/api/mrp/run', headers=web, json=dict(data, qty=5)).status_code == 409
    put(client, 'bom', pid=2, mid=1, qty=3)
    assert client.post('/api/mrp/run', headers=web, json=data).status_code == 409
    web['X-JXC-Expected'] = get(client, url)['expected']
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET qty=13 WHERE pid=1")
        c.commit()
    assert client.post('/api/mrp/run', headers=web, json=data).status_code == 409
    current = get(client, url)
    web['X-JXC-Expected'] = current['expected']
    run = client.post('/api/mrp/run', headers=web, json=data).json()
    assert run['num'].endswith('001') and run['rows'] == current['rows']
    assert run['rows'][0]['short'] == 5
    path = '/api/mrp/runs/' + run['num']
    with closing(server.db()) as c:
        c.execute("UPDATE products SET stop=1 WHERE id=2")
        c.commit()
    assert client.get('/api/' + url).status_code == 400
    assert client.post('/api/mrp/run', headers=web, json=data).status_code == 400
    assert client.get(path).json()['result'] == run['rows']
    assert client.delete(path, headers=web).status_code == 409
    assert client.delete(path, headers={'X-JXC-Client': 'desktop-web'}).status_code == 409
    web['X-JXC-Expected'] = get(client, 'mrp/runs?review=1')['rows'][0]['expected']
    assert client.delete(path, headers=web).is_success
    assert client.delete(path, headers=web).status_code == 404


def test_mrp_delete_requires_original_operator_or_admin(app):
    client, server = app
    uid, first, _ = account(client, server, 'planner')
    _, other, _ = account(client, server, 'other')
    path = '/api/mrp/runs?review=1'
    run = client.post('/api/mrp/run', headers=first, json=dict(pid=2, qty=3)).json()
    detail = '/api/mrp/runs/' + run['num']
    assert client.delete(f'/api/users/{uid}').status_code == 409
    assert client.put(f'/api/users/{uid}', json=dict(username='new-name')).status_code == 409
    assert 'expected' not in client.get(path, headers=other).json()['rows'][0]
    assert client.delete(detail, headers=other).status_code == 403
    own = client.get(path, headers=first).json()['rows'][0]['expected']
    assert client.delete(detail, headers={'X-JXC-Expected': own}).status_code == 409
    assert client.delete(detail, headers={**first, 'X-JXC-Expected': own}).is_success
    archived = client.post('/api/mrp/run', headers=first, json={}).json()
    with closing(server.db()) as c:
        c.execute("UPDATE mrp_runs SET operator='former'")
        c.commit()
    assert client.post('/api/users', json=dict(username='former', password='test-pass-123')).status_code == 409
    assert client.delete('/api/mrp/runs/' + archived['num']).is_success


@pytest.mark.parametrize('denied', ['products', 'menu:bom_query', 'stock', 'menu:stock', 'menu:bizcenter'])
def test_bom_query_and_stock_are_separate_permissions(app, denied):
    client, server = app
    put(client, 'bom', pid=2, mid=1, qty=2)
    _, headers, _ = account(client, server, 'reader', {denied: False})
    assert client.get('/api/bom_tree/2', headers=headers).status_code == 403
    for query in ('bom_query?kw=B', 'bom_reverse?kw=A', 'bom_cost/2'):
        result = client.get('/api/' + query, headers=headers)
        if denied in ('products', 'menu:bom_query'):
            assert result.status_code == 403
            continue
        assert result.is_success
        component, = result.json()
        if query == 'bom_cost/2':
            assert component['qty'] == 2
            assert component['stock'] == (10 if denied == 'menu:bizcenter' else None)
    assert get(client, 'bom_cost/2')[0]['stock'] == 10


def _shared_material(server):
    with closing(server.db()) as c:
        c.execute("INSERT INTO products(code,name) VALUES ('C','Case'),('D','Cover')")
        c.execute("INSERT INTO boms(pid,mid,qty) VALUES (2,3,1),(2,4,1),(3,1,6),(4,1,7)")
        c.commit()


def test_bom_tree_reused_stock_is_counted_once(app):
    client, server = app
    _shared_material(server)
    _, headers, _ = account(client, server, 'reader', {'menu:bom': False})
    tree = client.get('/api/bom_tree/2?depth=2', headers=headers).json()
    parts = [r for r in tree['details'] if r['code'] == 'A']
    material, = [r for r in tree['summary'] if r['code'] == 'A']
    assert (material['total_qty'], material['stock'], material['short'], material['occurrences']) == (13, 10, 3, 2)
    assert [(r['path'], r['total_qty'], r['short']) for r in parts] == [('B/C', 6, 0), ('B/D', 7, 3)]
    assert sum(r['short'] for r in parts) == material['short']
    with closing(server.db()) as c:
        assert c.execute("SELECT qty FROM stock WHERE pid=1").fetchone()[0] == 10
        assert not c.execute("SELECT 1 FROM stock_moves").fetchone()
        c.execute("INSERT INTO warehouses(name) VALUES ('Other')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,1.25)")
        c.commit()
        queries = []
        class Counter:
            def execute(self, sql, args=()):
                queries.append(sql)
                return c.execute(sql, args)
        data = server.inventory_reports.bom_tree(Counter(), 2, 2, 6)
        assert len(queries) == 2
        assert [r['short'] for r in data['details'] if r['code'] == 'A'] == [0.75, 14]
        assert next(r['short'] for r in data['summary'] if r['code'] == 'A') == 14.75


def test_shared_material_excludes_closed_stock_across_paths(app):
    client, server = app
    _shared_material(server)
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Spare')")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,6.25)")
        c.commit()
    _stop_warehouse(client, 1)
    data = get(client, 'bom_tree/2')
    material, = [r for r in data['summary'] if r['code'] == 'A']
    assert (material['stock'], material['active_stock'], material['short']) == (16.25, 6.25, 6.75)
    assert [r['short'] for r in data['details'] if r['code'] == 'A'] == [0, 6.75]


def test_bom_tree_fractional_plan_and_compounded_scrap(app):
    client, _ = app
    pid = put(client, 'products', code='X', name='Part', sort='办公用品', pym='x', unit='件')['id']
    put(client, 'bom_item', pid=2, mid=pid, qty=4, scrap=10)
    put(client, 'bom_item', pid=pid, mid=1, qty=5, scrap=5, substitute='C')
    tree = get(client, 'bom_tree/2?qty=0.5')
    parent, leaf = tree['details']
    assert tree['qty'] == 0.5 and (parent['qty_per'], parent['total_qty']) == (4.4, 2.2)
    assert (leaf['qty_per'], leaf['total_qty'], leaf['short'], leaf['substitute']) == (5.25, 11.55, 1.55, 'C')
    assert get(client, 'mrp?pid=2&qty=0.5')[0]['need'] == 2
    assert get(client, 'bom_tree/1')['summary'] == []


@pytest.mark.parametrize('params', ['qty=0', 'qty=-1', 'depth=0', 'depth=33', 'qty=0.00000000001'])
def test_bom_tree_rejects_invalid_inputs(app, params):
    client, _ = app
    assert client.get('/api/bom_tree/2?' + params).status_code in (400, 422)
    assert client.get('/api/bom_tree/999').status_code == 404


@pytest.mark.parametrize('case', ['depth', 'cycle', 'orphan', 'inactive', 'root', 'zero', 'scrap', 'precision', 'limit'])
def test_bom_tree_never_reports_incomplete_requirements(app, monkeypatch, case):
    client, server = app
    _shared_material(server)
    changes = {
        'cycle': 'INSERT INTO boms(pid,mid,qty) VALUES (1,2,1)',
        'orphan': 'INSERT INTO boms(pid,mid,qty) VALUES (2,999,1)',
        'inactive': 'UPDATE products SET stop=1 WHERE id=1',
        'root': 'UPDATE products SET stop=1 WHERE id=2',
        'zero': 'UPDATE boms SET qty=0 WHERE mid=1',
        'scrap': 'UPDATE boms SET scrap=-1 WHERE mid=1',
        'precision': 'UPDATE boms SET qty=0.0000000001 WHERE mid=1',
    }
    if case in changes:
        with closing(server.db()) as c:
            c.execute(changes[case])
            c.commit()
    if case == 'limit':
        monkeypatch.setattr(server.inventory_reports, '_TREE_LIMIT', 3)
    params = {'depth': dict(depth=1), 'precision': dict(qty=0.1)}.get(case, {})
    result = client.get('/api/bom_tree/2', params=params)
    assert result.status_code == 409 and 'summary' not in result.json()


def test_async_headers_match_data(app, monkeypatch, tmp_path):
    client, server = app
    tasks = server._backup_tasks
    monkeypatch.setitem(sys.modules,'server',server)
    monkeypatch.setattr(tasks,'EXPORT_DIR',str(tmp_path))
    put(client,'purchase',supplier='S',wid=1,mdate=date.today().isoformat(),items=[dict(pid=2,qty=3,price=20)])
    user = server._web_account('admin')
    kind = 'report2:shoufacun'
    exported = tasks.export_excel(kind, dict(requested_by='admin', user_id=user['id'],
                                             scope=server._export_scope(user, kind), epoch=user['job_epoch']))
    path = Path(exported['file'])
    book = openpyxl.load_workbook(path, read_only=True)
    try:
        header, a, b = list(book.active.values)
        assert b[header.index('编码')] == 'B'
        assert b[header.index('本期收入')] == b[header.index('期末结存')] == 3
        assert a[header.index('期初')] == 10
    finally:
        book.close()


def test_assets_cache_and_private_api(app):
    client, _ = app
    assert 'no-store' in client.get('/api/products').headers['cache-control']
    js = client.get('/static/mobile/app.js?v=271',headers={'accept-encoding':'gzip'})
    assert 'public' in js.headers['cache-control'] and js.headers.get('content-encoding') == 'gzip'
    assert 'no-store' in client.get('/').headers['cache-control']


def test_old_pg_single_precision_cost_is_upgraded(app):
    _, server = app
    with closing(server.db()) as c:
        if c._is_pg:
            c.execute('ALTER TABLE stock ALTER COLUMN cost TYPE FLOAT4')
            c.execute('ALTER TABLE sale_items ALTER COLUMN cost TYPE FLOAT4')
        c.execute('UPDATE stock SET cost=9.75 WHERE pid=1')
        c.execute('DELETE FROM schema_migrations WHERE version=29')
        c.commit()
    assert server.migrations.apply_all() == [29]
    with closing(server.db()) as c:
        assert c.execute('SELECT cost FROM stock WHERE pid=1').fetchone()[0] == 9.75
        if c._is_pg:
            for table in ('stock','sale_items'):
                assert c.execute("SELECT data_type FROM information_schema.columns WHERE table_name=? AND column_name='cost'",
                                 (table,)).fetchone()[0] == 'double precision'


def test_order_and_quote_reports(app):
    client, _ = app
    params = dict(wid=1, mdate=date.today().isoformat(), items=[dict(pid=2,qty=4,price=7)])
    for route, partner, report in [('porder/purchase', {'partner':'S'}, 'purchase_order'),
                                   ('porder/sale', {'partner':'C'}, 'sale_order'),
                                   ('quote', {'customer':'C'}, 'sale_quote')]:
        num = put(client, route, **params, **partner)['num']
        data = get(client, 'report2/' + report)
        assert len(data['rows']) == 1
        assert data['rows'][0]['单号'] == num and data['rows'][0]['金额'] == 28
        assert client.get('/api/export/' + report).is_success
        assert get(client, 'report2/' + report + '?d2=1999-01-01')['rows'] == []
        assert get(client, 'report2/' + report + '?d1=2099-12-31')['rows'] == []


def test_transfer_one_row_and_warehouse_names(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.commit()
    today = date.today().isoformat()
    put(client,'purchase',supplier='S',wid=1,mdate=today,items=[dict(pid=2,qty=5,price=10)])
    put(client,'transfer',mdate=today,wid_from=1,wid_to=2,items=[dict(pid=2,qty=3)])
    row, = get(client, f'report2/diaobo?d1={today}&d2={today}')['rows']
    assert (row['from_warehouse'], row['to_warehouse'], row['qty']) == ('总仓库','Second',3)
    assert get(client, 'report2/diaobo?d2=1999-01-01')['rows'] == []
    assert client.get('/api/report2/diaobo?d2=1999-01-01&d1=2001-01-01').status_code == 400


def test_sync_export_without_redis(app, monkeypatch, tmp_path):
    from io import BytesIO
    client, server = app
    monkeypatch.setitem(sys.modules,'server',server)
    monkeypatch.setattr(server._backup_tasks,'EXPORT_DIR',str(tmp_path))
    job = put(client, 'jobs/export', kind='report2:shoufacun')
    assert job['mode'] == 'sync' and 'file' not in job['result']
    uri = 'jobs/' + job['job_id']
    assert get(client,uri)['status'] == 'finished'
    data = client.get('/api/' + uri + '/download')
    assert data.is_success
    wb = openpyxl.load_workbook(BytesIO(data.content),read_only=True)
    try:
        header, a, _ = list(wb.active.values)
        assert a[header.index('期初')] == 10
    finally:
        wb.close()
    assert client.post('/api/jobs/export',json={'kind':'report2:missing'}).status_code == 400
    assert client.get('/api/jobs/sync-missing/download').status_code == 404
