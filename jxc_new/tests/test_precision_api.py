"""从原始 HTTP 数字到库存、往来、报表、凭证与工作簿，按指定十进制值逐项核对。"""
from contextlib import closing
from datetime import date
from io import BytesIO

import openpyxl
import pytest
from conftest import adjustment_headers, count_body

DAY = date.today().isoformat()


def post(cl, path, **data):
    response = cl.post('/api/' + path, json=data)
    assert response.is_success, response.text
    return response.json()


def trade(cl, kind, price, **kw):
    party = {'customer': 'C'} if kind == 'sale' else {'supplier': 'S'}
    return post(cl, kind, **party, **kw, wid=1, mdate=DAY, items=[dict(pid=2, qty=1, price=price)])


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_full_ten_place_ledger(app, method):
    cl, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name) VALUES ('C')")
        c.execute("INSERT INTO suppliers(name) VALUES ('S')")
        c.commit()
    post(cl, 'cost_method', method=method)
    assert trade(cl, 'purchase', '1.0050000001')['total'] == 1.0050000001
    sale = trade(cl, 'sale', '2.6750000009', paid='0.0000000001', freight=0.2, discount=0.1)
    assert sale['total'] == 2.6750000009
    for path in ('dashboard', 'dashboard2'):
        dash = cl.get('/api/' + path).json()
        assert dash['month_profit'] == 1.6700000008
        assert dash['receivable'] == 2.7750000008
        assert dash['payable'] == 1.0050000001
    assert cl.get('/api/finance/summary2?kind=customer').json()[0]['total_owed'] == 2.7750000008
    assert cl.get('/api/report/profit').json()[0]['cost'] == 1.0050000001
    post(cl, 'month_close/' + DAY[:7])
    with closing(server.db()) as c:
        assert c.execute("SELECT amount FROM vouchers WHERE source='成本' AND srcnum=?", (sale['num'],)).fetchone()[0] == 1.0050000001
        assert c.execute("SELECT amount FROM vouchers WHERE source='销售' AND srcnum=?", (sale['num'],)).fetchone()[0] == 2.6750000009


def test_precision_before_float_and_invalid_rollback(app):
    cl, server = app
    # 两个输入若先转 double，将与精确 1 或 123456.1234567891 无法区别。
    for value in ['1.000000000000000000001', '123456.1234567891001', '0.00000000001',
                  '"1.00000000001"', '"123456789.1234567891"', '123456789.1234567891']:
        payload = '{"mdate":"' + DAY + '","supplier":"S","wid":1,"items":[{"pid":2,"qty":1,"price":' + value + '}]}'
        r = cl.post('/api/purchase', content=payload, headers={'content-type': 'application/json'})
        assert r.status_code in (400, 422), (value, r.text)
    with closing(server.db()) as c:
        for table in ('purchase_orders', 'purchase_items', 'stock_moves', 'inv_batches'):
            assert c.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0
    assert trade(cl, 'purchase', '123456.1234567891')['total'] == 123456.1234567891
    row, = cl.get('/api/stock2?kw=Product').json()
    assert row['cost'] == row['amount'] == 123456.1234567891
    wb = openpyxl.load_workbook(BytesIO(server._excel_bytes([row], None)), read_only=True)
    header, saved = wb.active.values
    assert saved[header.index('cost')] == '123456.1234567891'
    wb.close()


def test_decimal_sql_primitives(app):
    _, server = app
    with closing(server.db()) as c:
        result = c.execute('SELECT jxc_div(-2,3), jxc_mul(?,?), jxc_sub(?,?), jxc_add(?,?), jxc_div(1,NULL)',
                           (1.0000000009, 0.5, 0.3, 0.1, 0.1, 0.2)).fetchone()
        assert [result[i] for i in range(5)] == [-0.6666666666, 0.5000000004, 0.2, 0.3, None]
        assert c.execute('SELECT jxc_sum(v) FROM (SELECT ? AS v UNION ALL SELECT ?) q', (0.1, 0.2)).fetchone()[0] == 0.3


def test_line_truncation_and_balance_rollback(app):
    cl, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO suppliers(name,money) VALUES ('S',1000000000)")
        c.commit()
    assert cl.post('/api/purchase', json=dict(mdate=DAY, wid=1, supplier='S',
                    items=[dict(pid=2, qty=1, price=1e-10)])).status_code in (400, 422)
    with closing(server.db()) as c:
        assert c.execute("SELECT money FROM suppliers WHERE name='S'").fetchone()[0] == 1000000000
        assert not c.execute('SELECT * FROM stock WHERE pid=2').fetchone()
    doc = post(cl,'purchase',supplier='X',wid=1,mdate=DAY,
               items=[dict(pid=2,qty=0.5,price=1.0000000009),dict(pid=2,qty=1,price=2.675)])
    assert doc['total'] == 3.1750000004


def test_large_turnover_keeps_tenth_digit(app):
    cl, server = app
    # 周转天数第十位超出 JSON 数字的无损范围，单项切为十进制文本，整张看板仍应可用。
    with closing(server.db()) as c:
        c.execute("UPDATE stock SET cost=17263.628000024 WHERE pid=1")
        c.execute("UPDATE stock SET cost_amount=172636.2800002404 WHERE pid=1")
        c.commit()
    trade(cl, 'purchase', '7.2200000006')
    trade(cl, 'sale', 10)
    dash = cl.get('/api/dashboard2')
    assert dash.is_success, dash.text
    assert dash.json()['turnover_days'] == '717325.2630992821'


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_direct_cost_price_is_not_recovered_from_truncated_line(app, method):
    cl, _ = app
    post(cl, 'cost_method', method=method)
    post(cl,'purchase',supplier='S',wid=1,mdate=DAY,items=[dict(pid=2,qty=1.1234567891,price=1.0000000001)])
    def cost():
        return next(x for x in cl.get('/api/stock2').json() if x['pid']==2)['cost']
    assert cost() == 1.0000000001
    assert cl.post('/api/cost_method',json={'method':'moving' if method=='fifo' else 'fifo'}).status_code == 409
    change = dict(pid=2, wid=1, cost=1.2345678912)
    r = cl.post('/api/stock/adjcost', json=change, headers=adjustment_headers(cl, change))
    if method == 'moving':
        assert r.is_success
        assert cost() == 1.2345678912
    else:
        assert r.status_code == 409
        assert cost() == 1.0000000001
    post(cl,'check',**count_body(cl,dict(wid=1,mdate=DAY,items=[dict(pid=2,qty=1)])))


def test_migrate_v30_and_keep_legacy_values(app):
    cl, server = app
    trade(cl,'purchase',2.675)
    with closing(server.db()) as c:
        c.execute('DELETE FROM schema_migrations WHERE version=31')
        c.execute('DROP TABLE inventory_reversals')
        for table in ('stock','cost_layers','cost_moves','sale_items','purchase_items'):
            c.execute(f'ALTER TABLE {table} DROP COLUMN cost_amount')
        if c._is_pg:
            c.execute('DROP VIEW trade_sales,trade_purchases')
            # PG 的早期安装可能保留了 32 位 REAL 费用列。
            c.execute('ALTER TABLE sale_orders ALTER COLUMN freight TYPE float4')
            c.execute('ALTER TABLE products ALTER COLUMN price_sale2 TYPE float4')
            for view in next(sql for ver, _, sql in server.migrations.MIGRATIONS if ver==23)[:2]:
                c.execute(view)
        c.commit()
    assert server.migrations.apply_all() == [31]
    assert server.migrations.apply_all() == []
    trade(cl,'sale',1.005,freight=1.0000000001)
    with closing(server.db()) as c:
        assert c.execute('SELECT freight FROM trade_sales').fetchone()[0] == 1.0000000001
        assert c.execute('SELECT total FROM trade_purchases').fetchone()[0] == 2.675
        c.execute('UPDATE products SET price_sale2=?',(1.0000000001,))
        assert c.execute('SELECT price_sale2 FROM products LIMIT 1').fetchone()[0] == 1.0000000001
