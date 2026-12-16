"""历史销售使用成交成本，两个看板、经营分析、Excel 与月结共享口径。"""
from contextlib import closing
from datetime import date, timedelta
from io import BytesIO

import openpyxl
import pytest


DAY = date.today().isoformat()
MONTH = DAY[:7]
PREVIOUS = (date.today().replace(day=1) - timedelta(days=1)).isoformat()


def post(client, path, **data):
    r = client.post('/api/' + path, json=data)
    assert r.is_success, r.text
    return r.json()


def get(client, path):
    r = client.get('/api/' + path)
    assert r.is_success, r.text
    return r.json()


def bill(client, kind, lines, day=DAY):
    if kind.endswith('_return'):
        party = {'partner': 'C' if kind == 'sale_return' else 'S'}
    else:
        party = {'customer': 'C'} if kind == 'sale' else {'supplier': 'S'}
    items = [dict(pid=2, qty=n, price=price) for n, price in lines]
    return post(client, kind, items=items, wid=1, mdate=day, **party)['num']


@pytest.mark.parametrize('method', ['moving', 'fifo'])
def test_line_costs_exports_dashboard_and_voucher(app, method):
    client, server = app
    post(client, 'cost_method', method=method)
    bill(client, 'purchase', [(1, 4), (1, 8)])
    sale = bill(client, 'sale', [(1, 10), (1, 15)])
    bill(client, 'purchase', [(2, 50)])
    # 同一销售单两行同品，各有自己的历史成本，不能重新按商品/单号连接。
    rows = get(client, 'report/profit')
    costs = [4, 8] if method == 'fifo' else [6, 6]
    assert [r['price_in'] for r in rows] == costs
    assert sum(r['profit'] for r in rows) == 13
    assert get(client, 'dashboard')['month_profit'] == 13
    dashboard = get(client, 'dashboard2')
    assert dashboard['month_profit'] == dashboard['gross'] == 13
    assert dashboard['turnover_days'] == round(dashboard['stock_value'] * 30 / 12, 1)
    summary = get(client, f'report2/jingying?d1={DAY}&d2={DAY}')['rows']
    assert {r['item']: r['amount'] for r in summary}['销售毛利'] == 13
    response = client.get('/api/export/profit')
    book = openpyxl.load_workbook(BytesIO(response.content), read_only=True)
    header, *records = book.active.values
    assert [row[header.index('cost')] for row in records] == costs
    post(client, 'month_close/' + MONTH)
    with closing(server.db()) as c:
        voucher = c.execute("SELECT amount FROM vouchers WHERE srcnum=? AND source='成本'", (sale,)).fetchone()
    assert voucher[0] == sum(r['cost'] for r in rows) == 12


def test_return_signs_and_monthly_boundaries(app):
    client, _ = app
    bill(client, 'purchase', [(8, 10)], PREVIOUS)
    bill(client, 'sale', [(1, 18)], PREVIOUS)
    bill(client, 'sale', [(2, 25)])
    bill(client, 'sale_return', [(1, 10)])
    bill(client, 'purchase_return', [(1, 10)])
    bill(client, 'purchase', [(1, 40)])
    rows = get(client, f'report/profit?d1={DAY}&d2={DAY}')
    assert len(rows) == 2
    returned, = [r for r in rows if r['qty'] < 0]
    assert (returned['qty'], returned['total'], returned['profit']) == (-1, -10, -10)
    assert sum(r['profit'] for r in rows) == 20
    assert get(client, 'dashboard')['month_profit'] == 20
    d = get(client, 'dashboard2')
    assert (d['month_profit'], d['gross'], d['margin_rate']) == (20, 28, 50)
    assert len(d['trend']) == 12
    assert d['trend'][-2]['sale'] == 18
    assert d['trend'][-1] == dict(month=MONTH[5:] + '月', sale=40, purchase=30, expense=0)
    assert d['trend'][-3]['sale'] == 0


def test_trend_single_query_december_and_january(app):
    _, server = app
    queries = []

    class CountQueries:
        def execute(self, sql, args):
            queries.append(sql)
            return c.execute(sql, args)

    with closing(server.db()) as c:
        c.execute("INSERT INTO income_expense(num,mdate,ietype,amount) VALUES ('A','2024-12-31','支出',10),"
                  "('B','2025-01-01','支出',15), ('C','2025-01-31','收入',40), ('D','2025-02-01','支出',3)")
        trend = server.profit_reports.trend(CountQueries(), '2025-01')
        assert len(queries) == 1
        assert [row['expense'] for row in trend] == [0] * 10 + [10, 15]
        assert server.profit_reports.month_after('2025-12') == '2026-01-01'


def test_dashboard_values_fifo_layers_once(app):
    client, _ = app
    post(client, 'cost_method', method='fifo')
    bill(client, 'purchase', [(10, 10), (10, 20)])
    assert get(client, 'dashboard')['stock_value'] == 300
    d = get(client, 'dashboard2')
    assert d['stock_value'] == d['stale_value'] == 300
    assert d['sku_count'] == 2  # 测试夹具预置了一个零成本且有库存的商品。
