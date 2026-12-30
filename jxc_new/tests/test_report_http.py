"""HTTP 快速编码与同步 Excel 导出必须保留账目、列序和权限。"""
from contextlib import closing
from datetime import date, timedelta
from io import BytesIO

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
import openpyxl
import pytest

from test_reporting_performance import get, put


@pytest.mark.parametrize('method', ['moving', 'fifo'])
@pytest.mark.parametrize('sold', [3, 10])
def test_stop_does_not_remove_stock_or_activity_from_reports(app, method, sold):
    client, _ = app
    put(client, 'cost_method', method=method)
    product = dict(code='ZZ', name='Stock test', pym='Z', sort='Parts', unit='pc')
    pid = put(client, 'products', **product)['id']
    put(client, 'products', **dict(product, code='EMPTY', stop=1))
    put(client, 'purchase', wid=1, mdate='2025-02-05', supplier='S', items=[dict(pid=pid, qty=10, price=5)])
    put(client, 'sale', wid=1, mdate='2025-02-07', customer='C', items=[dict(pid=pid, qty=sold, price=7)])
    period = 'report2/shoufacun?d1=2025-02-01&d2=2025-02-28'
    summary = 'report/inventory_summary'
    before = get(client, period)['rows'], get(client, summary)
    client.put('/api/products/' + str(pid), json=dict(product, stop=1)).raise_for_status()
    assert all(r['id'] != pid for r in get(client, 'products?for_bill=1'))
    assert get(client, period)['rows'] == before[0] and get(client, summary) == before[1]
    assert not any(r['code'] == 'EMPTY' for rows in before for r in rows)
    inventory = next(r for r in before[1] if r['code'] == 'ZZ')
    assert [inventory[k] for k in ('bought', 'sold', 'qty', 'amount')] == [10, sold, 10 - sold, (10 - sold) * 5]
    assert next(r for r in get(client, 'stock2') if r['pid'] == pid)['amount'] == inventory['amount']
    for endpoint, expected in [('shoufacun?d1=2025-02-01&d2=2025-02-28', (0, 10, sold, 10 - sold)),
                               ('inventory_summary', (10 - sold, inventory['amount'], sold, 10))]:
        result = client.get('/api/export/' + endpoint)
        result.raise_for_status()
        with closing(openpyxl.load_workbook(BytesIO(result.content), read_only=True)) as book:
            row, = [r for r in book.active.values if r[0] == 'ZZ']
            assert row[-4:] == expected
    for day, expected in [('2025-02-04', 0), ('2025-02-06', 10), ('2025-02-28', 10 - sold)]:
        rows = get(client, f'report2/shoufacun?d1={day}&d2={day}')['rows']
        assert [r['end'] for r in rows if r['code'] == 'ZZ'] == ([expected] if expected else [])
        history = get(client, 'stock_history?date=' + day)
        assert sum(r['qty'] for r in history if r['code'] == 'ZZ') == expected


def test_history_keeps_unrecorded_opening_and_excludes_future_sales(app):
    client, _ = app
    today = date.today().isoformat()
    future = (date.today() + timedelta(days=3)).isoformat()
    put(client, 'sale', wid=1, mdate='2025-02-07', customer='C', items=[dict(pid=1, qty=2, price=3)])
    put(client, 'sale', wid=1, mdate=future, customer='C', items=[dict(pid=1, qty=3, price=3)])
    assert get(client, 'stock2')[0]['qty'] == 5
    assert get(client, 'stock_history')[0]['qty'] == 8
    for day, expected in [('2025-02-06', 10), ('2025-02-07', 8), (today, 8), (future, 5)]:
        history = get(client, 'stock_history?date=' + day + '&wid=1')
        report = get(client, 'report2/shoufacun?d2=' + day)['rows']
        assert next(r for r in report if r['code'] == 'A')['end'] == expected
        assert next(r for r in history if r['code'] == 'A')['qty'] == expected
    for params in [{'date': '2025-02-29'}, {'date': '2025-02-01T00:00'}, {'wid': -1}, {'wid': 2**63}]:
        assert client.get('/api/stock_history', params=params).status_code == 400


def test_history_uses_one_cutoff_per_warehouse_and_handles_legacy_time(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("UPDATE products SET stop=1 WHERE id=1")
        c.execute("UPDATE stock SET qty=9.7 WHERE pid=1")
        c.execute("INSERT INTO stock(pid,wid,qty) VALUES (1,2,2.3)")
        c.executemany("INSERT INTO stock_moves(pid,wid,mdate,direction,qty) VALUES (1,?,'2025-01-31 23:59:59',?,?)",
                      [(1, -1, 0.1), (2, 1, 0.1), (1, -1, 0.2), (2, 1, 0.2)])
        c.commit()
    for day, expected in [('2025-01-30', [10, 2]), ('2025-01-31', [9.7, 2.3])]:
        url = 'stock_history?date=' + day
        assert [r['qty'] for r in get(client, url)] == expected
        for wid, qty in enumerate(expected, 1):
            assert [r['qty'] for r in get(client, url + '&wid=' + str(wid))] == [qty]
        summary = get(client, f'report2/shoufacun?d1={day}&d2={day}')['rows']
        assert next(r for r in summary if r['code'] == 'A')['end'] == 12


def test_report_http_matches_original_rows(app):
    client, server = app
    token = client.headers['Authorization'].split()[1]
    today = date.today().isoformat()
    with closing(server.db()) as c:
        c.execute("UPDATE products SET name='测试 & A<>B', unit='件', price_in=4.123456 WHERE id=2")
        c.commit()
    for path, partner, qty, price in [('purchase', {'supplier': 'S'}, 2.25, 4.125),
                                      ('sale', {'customer': 'C'}, 0.125, 13.75)]:
        result = client.post('/api/' + path, json=dict(wid=1, mdate=today, **partner,
                             items=[dict(pid=2, qty=qty, price=price)]))
        assert result.is_success, result.text
    for path, fn in [('stock', server.stock_list), ('stock2', server.stock2_list),
                     ('report/sales_summary', server.report_sales), ('report/product_rank', server.report_rank),
                     ('report/profit', server.report_profit), ('report/customer_account', server.report_customer),
                     ('report/inventory_summary', server.report_inventory)]:
        expected = JSONResponse(jsonable_encoder(fn(token=token)))
        assert client.get('/api/' + path).content == expected.body
    assert client.get('/api/stock?for_bill=1').content == server.stock_list(token, for_bill=True).body
    report = server.report2('shoufacun', token, today, today)
    params = dict(d1=today, d2=today)
    assert client.get('/api/report2/shoufacun', params=params).content == JSONResponse(jsonable_encoder(report)).body
    response = client.get('/api/export/shoufacun', params=params)
    with closing(openpyxl.load_workbook(BytesIO(response.content), read_only=True)) as book:
        header, *rows = book.active.values
        assert list(header) == report['cols']
        assert rows == [tuple(None if item == '' else item for item in row.values()) for row in report['rows']]
        assert rows[1] == ('B', '测试 & A<>B', '件', 0, 2.25, 0.125, 2.125)


def test_report_permissions_checked_on_every_request(app):
    client, server = app
    paths = ['/api/report2/shoufacun', '/api/stock2', '/api/export/shoufacun']
    for path in paths:
        assert client.get(path).is_success
        assert client.get(path, headers={'Authorization': ''}).status_code == 401
    with closing(server.db()) as c:
        c.execute("UPDATE users SET is_admin=0,perms=? WHERE username='admin'",
                  ('{"stock":false,"reports":false,"export":false}',))
        c.commit()
    for path in paths:
        assert client.get(path).status_code == 403


def test_workbook_reuse_depends_on_content_and_permission(app, monkeypatch):
    from unittest.mock import Mock
    client, server = app
    monkeypatch.setenv("JXC_XLSX_REUSE", "1")
    with closing(server.db()) as conn:
        for i in range(110):
            conn.execute("INSERT INTO products(code,name) VALUES(?,?)", (f"Q{i:04}", "零件"))
        conn.commit()
    render = Mock(wraps=server._excel_bytes)
    query = Mock(wraps=server._report_rows)
    monkeypatch.setattr(server, "_excel_bytes", render)
    monkeypatch.setattr(server, "_report_rows", query)
    url = "/api/export/shoufacun"
    first = client.get(url)
    assert first.is_success
    assert client.get(url).content == first.content
    assert query.call_count == 2 and render.call_count == 1
    assert client.get(url, headers={"Authorization": ""}).status_code == 401
    with closing(server.db()) as conn:
        conn.execute("UPDATE stock SET qty=9.125 WHERE pid=1")
        conn.commit()
    updated = client.get(url)
    assert updated.is_success and updated.content != first.content
    with closing(openpyxl.load_workbook(BytesIO(updated.content), read_only=True)) as book:
        assert list(book.active.values)[1][-1] == 9.125
    assert render.call_count == 2
    monkeypatch.setenv("JXC_XLSX_REUSE", "0")
    assert client.get(url).is_success
    assert render.call_count == 3
    with closing(server.db()) as conn:
        conn.execute("UPDATE users SET is_admin=0,perms=? WHERE username='admin'", ('{"export":false}',))
        conn.commit()
    assert client.get(url).status_code == 403
    assert render.call_count == 3
