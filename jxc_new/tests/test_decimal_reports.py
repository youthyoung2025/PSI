"""金额、余量、成本分摊及历史数据在 SQLite 和 PostgreSQL 上应完全一致。"""
from contextlib import closing
from datetime import date
from decimal import Decimal
import json

import pytest


def test_stock_period_valuation_and_mrp(app):
    _, server = app
    reports = server.inventory_reports
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("UPDATE stock SET qty=0.1 WHERE pid=1")
        c.execute("INSERT INTO stock(pid,wid,qty,cost) VALUES (2,1,0.1,0.3333333339),(2,2,0.3000000001,0.7)")
        c.executemany("INSERT INTO stock_moves(pid,wid,mdate,direction,qty) VALUES (2,1,?,?,?)", [
            ('2025-01-01', 1, 0.1), ('2025-01-02', 1, 0.2),
            ('2025-01-03', -1, 0.0000000009), ('2025-02-01', 1, 0.1000000001)])
        period = reports.period(c, '2025-01-01', '2025-01-31')[1]
        assert [period[k] for k in ('begin', 'inq', 'outq', 'end')] == [0.0000000009, 0.3, 0.0000000009, 0.3]
        movement, = reports.inout(c, '2025-01-01', '2025-01-02')
        assert (movement['in_qty'], movement['out_qty']) == (0.3, 0)
        inventory = reports.summary(c, 'moving')[1]
        assert (inventory['qty'], inventory['amount']) == (0.4000000001, 0.2433333333)
        assert server.transfer_cost.total(c, 'moving') == 0.2433333333
        c.execute("INSERT INTO boms(pid,mid,qty) VALUES (2,1,0.3333333339)")
        c.execute("INSERT INTO sale_porders(num) VALUES ('XSD1')")
        c.execute("INSERT INTO sale_porder_items(num,pid,qty) VALUES ('XSD1',2,0.1),('XSD1',2,0.2)")
        for pid, qty in [(2, 0.3), (0, 0)]:
            row, = reports.requirements(c, pid, qty)
            assert (row['need'], row['short']) == (0.1000000001, 0.0000000001)


def test_profit_uses_line_cost_snapshot_and_legacy_fallback(app):
    _, server = app
    reports = server.profit_reports
    with closing(server.db()) as c:
        c.execute("INSERT INTO sale_orders(num,mdate,total) VALUES ('XS1','2025-01-01',3.3)")
        c.execute("INSERT INTO sale_items(num,pname,qty,price,total,cost,cost_amount) VALUES "
                  "('XS1','旧销售',0.3,1,0.3,0.3333333339,NULL),('XS1','新销售',3,1,3,0.3333333333,1)")
        c.execute("INSERT INTO purchase_orders(num,mdate,total) VALUES ('XT1','2025-01-02',0.4)")
        c.execute("INSERT INTO purchase_items(num,pname,qty,price,total,cost_amount) VALUES "
                  "('XT1','旧退货',0.1,1,0.1,NULL),('XT1','新退货',3,0.1,0.3,0.2)")
        rows = {r['pname']: r for r in reports.detail(c, '', '')}
        assert {name: (r['cost'], r['profit']) for name, r in rows.items()} == {
            '旧销售': (0.1000000001, 0.1999999999), '新销售': (1, 2),
            '旧退货': (0, -0.1), '新退货': (-0.2, -0.1)}
        assert rows['新退货']['price_in'] == 0.0666666666
        assert reports.gross(c, '2025-01-01', '2025-01-31') == 1.9999999999
        assert dict(reports.dashboard_totals(c, '2025-01')) == dict(
            gross=1.9999999999, month_profit=1.9999999999, month_cost=0.9000000001)
        assert reports.trend(c, '2025-01')[-1]['sale'] == 2.9


def test_ledger_opening_flow_invoices_and_statement(app):
    _, server = app
    ledger = server.trade_ledger
    with closing(server.db()) as c:
        c.execute("INSERT INTO customers(name,money) VALUES ('C',0.2000000015)")
        c.execute("INSERT INTO sale_orders(num,mdate,customer,total,freight,misc_fee,discount,paid) VALUES "
                  "('XS1','2024-12-31','C',0.1,0,0,0,0),"
                  "('XS2','2025-01-01','C',0.2,0.0000000009,0.0000000008,0.0000000003,0.1)")
        c.execute("INSERT INTO purchase_orders(num,mdate,supplier,total) VALUES "
                  "('XT1','2025-01-02','销售退货:C',0.0000000003)")
        c.execute("INSERT INTO bank_bills(num,mdate,partner,btype,amount) VALUES "
                  "('SK1','2025-01-03','C','收款单',0.0000000005)")
        c.execute("INSERT INTO invoices(num,mdate,partner,itype,amount) VALUES "
                  "('KP1','2025-01-01','C','客户发票',0.1),('KP2','2025-01-02','C','客户发票',0.1000000002)")
        period = ('2025-01-01', '2025-01-31')
        summary, = ledger.summary(c, 'customer', *period)
        assert summary['prev_owed'] == 0.1000000009
        assert (summary['payable'], summary['paid'], summary['discount']) == (0.2000000011, 0.1000000005, 0.0000000003)
        assert (summary['invoiced'], summary['uninvoiced']) == (0.2000000002, 0.0000000009)
        flow = ledger.flow(c, 'customer', 'C', *period)
        assert [r['balance'] for r in flow['rows']] == [0.2000000023, 0.200000002, 0.2000000015]
        bill = ledger.statement(c, 'customer', 'C', *period)
        assert sum(Decimal(str(r['total'])) for r in bill['rows']) == Decimal('0.1000000006')
        assert bill['summary']['total_owed'] == flow['final_balance'] == summary['owed'] == 0.2000000015


@pytest.mark.parametrize('method', ['fifo', 'moving'])
def test_transfer_cost_splits_without_losing_last_decimal_and_reverses(app, method):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("INSERT INTO stock(pid,wid,qty,cost,cost_amount) VALUES (2,1,0.3,0.3333333339,?)",
                  (None if method == 'fifo' else 0.1000000001,))
        if method == 'fifo':
            c.execute("INSERT INTO cost_layers(pid,wid,qty_remain,unit_cost,cost_amount) "
                      "VALUES (2,1,0.3,0.3333333339,0.1000000001)")
        c.commit()
    assert client.post('/api/cost_method', json={'method': method}).is_success
    result = client.post('/api/transfer', json=dict(mdate=date.today().isoformat(), wid_from=1, wid_to=2,
                                                  items=[dict(pid=2, qty=q) for q in (0.1, 0.2)]))
    assert result.is_success, result.text
    num = result.json()['num']
    with closing(server.db()) as c:
        parts = [r[0] for r in c.execute("SELECT total FROM misc_stock_items WHERE num=? ORDER BY id", (num,))]
        assert parts == ([0.0333333334, 0.0666666667] if method == 'fifo' else [0.0333333333, 0.0666666668])
        assert c.execute("SELECT total FROM misc_stock WHERE num=?", (num,)).fetchone()[0] == 0.1000000001
        assert server.transfer_cost.valuation(c, method)['total'] == 0.1000000001
        if method == 'fifo':
            assert [r[0] for r in c.execute("SELECT cost_amount FROM cost_layers WHERE wid=2 ORDER BY id")] == parts
            assert [r[0] for r in c.execute("SELECT cost_amount FROM cost_moves ORDER BY qty")] == parts
    assert client.delete('/api/miscq/' + num).is_success
    with closing(server.db()) as c:
        assert server.transfer_cost.total(c, method) == 0.1000000001
        if method == 'fifo':
            assert c.execute("SELECT cost_amount FROM cost_layers WHERE wid=1").fetchone()[0] == 0.1000000001


def test_legacy_five_column_transfer_snapshot(app):
    client, server = app
    with closing(server.db()) as c:
        c.execute("INSERT INTO warehouses(name) VALUES ('Second')")
        c.execute("UPDATE stock SET cost=0.3 WHERE pid=1")
        c.execute("INSERT INTO cost_layers(pid,wid,qty_remain,unit_cost) VALUES (1,1,10,0.3)")
        c.commit()
    assert client.post('/api/cost_method', json={'method': 'fifo'}).is_success
    response = client.post('/api/transfer', json=dict(mdate=date.today().isoformat(), wid_from=1, wid_to=2,
                                                    items=[dict(pid=1, qty=2)]))
    num = response.json()['num']
    with closing(server.db()) as c:
        # 模拟升级前写入的调拨凭据。新增金额列均为空。
        state = json.loads(c.execute("SELECT transfer_state FROM misc_stock WHERE num=?", (num,)).fetchone()[0])
        state['before'] = [row[:5] for row in state['before']]
        c.execute("UPDATE cost_layers SET cost_amount=NULL")
        c.execute("UPDATE cost_moves SET cost_amount=NULL")
        state['signature'] = server.transfer_cost._signature(c, num, state['before'], 'fifo')
        c.execute("UPDATE misc_stock SET transfer_state=? WHERE num=?", (json.dumps(state), num))
        c.commit()
    assert client.delete('/api/miscq/' + num).is_success
    with closing(server.db()) as c:
        assert server.transfer_cost.total(c, 'fifo') == 3
        assert c.execute("SELECT qty_remain FROM cost_layers").fetchone()[0] == 10
