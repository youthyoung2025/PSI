"""HTTP 快速编码与同步 Excel 导出必须保留账目、列序和权限。"""
from contextlib import closing
from datetime import date
from io import BytesIO

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
import openpyxl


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
