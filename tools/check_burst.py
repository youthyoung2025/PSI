"""100 个真实 HTTP 会话的开单、失败隔离、FIFO 和持久化验证。

项目根目录执行 python tools/check_burst.py，可加 --sync FULL。
加 --require-batching 时，必须有真实合批、独立失败和匹配的提交统计。
仅使用 load_100 创建的临时服务、账户和 SQLite 数据。前两轮报告纯写延迟，
混合轮在收到成功响应时另开连接查单，含读回干扰，不作为纯写性能数字。
"""
import argparse
import contextlib
import shutil
import sqlite3
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_DOWN
from pathlib import Path

import httpx

from load_100 import (
    COUNT, CUSTOMER, DAY, SUPPLIER, USERS, api, burst, check, fixtures,
    money, output, temporary_server, timings,
)


def cut(value):
    """独立十进制参照，不导入服务的计算模块或 SQL 扩展。"""
    return value.quantize(Decimal('1e-10'), rounding=ROUND_DOWN)


def item(pid, qty, price, batch=''):
    return dict(pid=pid, qty=qty, price=price, batchno=batch)


def order(tag, i):
    marker = f'{tag}-{i:03}'
    if tag == 'seed':
        lines = [item(1, 20.05, 4.2500000005, 'early'), item(1, 30.2, 6.8750000007, 'late'),
                 item(2, 3.0000000001, 2.65, 'initial'), item(3, 1, 3.3333333334, 'limited')]
    elif tag.startswith('buy'):
        lines = [item(2, 0.1234567891, 1.0050000001 if i % 2 else 2.6750000001, marker)]
    elif tag == 'invalid_buy':
        # 第二行商品不存在，整单应在商品校验时拒绝，第一行不得增加限量库存。
        lines = [item(3, 1, 99, marker), item(COUNT + 1, 1, 1)]
    elif tag == 'limited':
        lines = [item(3, 0.1, 8.200000001, 'limited')]
    elif tag == 'precision':
        lines = [item(1, 0.1, 1.00000000001)]
    else:
        # 实物指定后到批，成本仍需先消耗早到层。无效单先预留有效批，第二批失败。
        lines = [item(1, 0.2, 10.1500000005, 'late'),
                 item(2, 0.1, 2.6750000009, 'missing' if tag == 'invalid_sale' else '')]
    body = dict(mdate=DAY, wid=1, custom_num=marker, request_id='test-' + marker, items=lines, paid=0.1000000001)
    if tag.startswith('buy') or tag in ('seed', 'invalid_buy'):
        return 'purchase', dict(body, supplier=SUPPLIER)
    return 'sale', dict(body, customer=CUSTOMER)


def line_total(line):
    return cut(money(line['qty']) * money(line['price']))


def accept(receipts, i, task, data):
    kind, body = task
    num = data['num']
    check(num.startswith('XS' if kind == 'sale' else 'CG') and num not in receipts, '单号错误或重复')
    total = sum(map(line_total, body['items']))
    check(money(data['total']) == total, f'{num} 返回金额有误')
    receipts[num] = (i, kind, body, total)


def mixed_wave(pool, clients, db, receipts):
    # 交错提交，避免把失败请求集中在尾批。实际提交顺序由服务决定。
    tags = ['buy_mix', 'sell_mix', 'limited', 'invalid_buy', 'sell_mix',
            'limited', 'invalid_sale', 'buy_mix', 'limited', 'snapshot'] * 10
    tags[9::20] = ['precision'] * 5
    gate = threading.Barrier(USERS, timeout=30)

    def send(i):
        tag = tags[i]
        kind, body = order(tag, i) if tag != 'snapshot' else ('dashboard2', None)
        gate.wait()
        start = time.perf_counter()
        response = clients[i].post(kind, json=body) if body else clients[i].get(kind)
        elapsed = (time.perf_counter() - start) * 1000
        data = response.json()
        if body and response.status_code == 200:
            # 独立只读连接在 HTTP 成功响应后立即能看到完整单据，不等待队列排空。
            with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
                row = c.execute(f'SELECT o.custom_num,COUNT(*) FROM {kind}_orders o JOIN {kind}_items i '
                                'ON o.num=i.num WHERE o.num=? GROUP BY o.custom_num', (data['num'],)).fetchone()
                check(row == (body['custom_num'], len(body['items'])), f'{tag} 先返回成功再提交或明细未写全')
        return response.status_code, data, elapsed

    results = list(pool.map(send, range(USERS)))
    errors = {'invalid_buy': '商品不存在', 'invalid_sale': '指定批号', 'precision': '小数最多支持 10 位', 'limited': '库存不足'}
    snapshots, counts = [], Counter()
    for i, (status, data, _) in enumerate(results):
        tag = tags[i]
        counts[tag, status] += 1
        if tag == 'snapshot':
            check(status == 200, '并发看板请求异常')
            snapshots.append(data)
        elif tag in errors and not (tag == 'limited' and status == 200):
            check(status == 400 and errors[tag] in data.get('detail', ''), f'{tag} 未按预期拒绝：{status} {data}')
        else:
            check(status == 200, f'{tag} 正常开单失败：{status} {data}')
            accept(receipts, i, order(tag, i), data)
    check(counts['limited', 200] == 10 and counts['limited', 400] == 20, '限量库存超卖或少卖')
    output(phase='mixed100', outcomes={f'{k}/{s}': n for (k, s), n in counts.items()},
           latency=timings([r[2] for r in results]))
    return snapshots, sum(status == 400 for status, _, _ in results)


DASH = ('month_sale', 'purchase_total', 'receivable', 'payable', 'gross', 'stock_value')


def snapshot(data):
    check(data['today_sale'] == data['month_sale'] and data['month_profit'] == data['gross'], '看板内部金额冲突')
    return tuple(money(data[k]) for k in DASH)


def replay(db, receipts, snapshots):
    """只用实际提交次序和预先构造的请求，重算全部明细、批次、成本流水及每个合法快照。"""
    with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
        nums = [r[0] for r in c.execute('SELECT billnum FROM stock_moves WHERE pid<=3 GROUP BY billnum ORDER BY MIN(id)')]
    check(set(nums) == set(receipts), '库存流水单号与成功响应不一致')
    rows, lots = defaultdict(list), defaultdict(list)
    sales = purchases = receivable = payable = cost = Decimal(0)
    base = (COUNT - 3) * Decimal('85')
    states = []
    for num in nums:
        user, kind, body, total = receipts[num]
        is_sale = kind == 'sale'
        marker, operator = body['custom_num'], f'qa{user:03}'
        paid = money(body['paid'])
        rows['trade_requests'].append((operator, kind, body['request_id'], num))
        rows[kind + '_orders'].append((num, marker, operator, total, paid, 1, CUSTOMER if is_sale else SUPPLIER))
        if is_sale:
            sales += total
            receivable += total - paid
        else:
            purchases += total
            payable += total - paid
        for it in body['items']:
            pid, batch = it['pid'], it['batchno']
            qty, price, total_line = money(it['qty']), money(it['price']), line_total(it)
            fields = (num, pid, qty, price, total_line, batch)
            rows['stock_moves'].append((num, pid, 1, qty, price, -1 if is_sale else 1, operator))
            if not is_sale:
                rows['purchase_items'].append((*fields, total_line))
                lots[pid].append(dict(num=num, batch=batch, price=price, qty=qty, physical=qty, fifo=qty))
                continue
            physical = fifo = qty
            amount = Decimal(0)
            for lot in lots[pid]:
                if physical and lot['physical'] and (not batch or batch == lot['batch']):
                    take = min(physical, lot['physical'])
                    lot['physical'] -= take
                    physical -= take
                    rows['batch_moves'].append((num, pid, lot['batch'], take))
                if fifo and lot['fifo']:
                    take = min(fifo, lot['fifo'])
                    before = cut(lot['fifo'] * lot['price'])
                    lot['fifo'] -= take
                    fifo -= take
                    value = before - cut(lot['fifo'] * lot['price'])
                    rows['cost_moves'].append((num, pid, 1, lot['num'], lot['price'], take, value))
                    amount += value
                if not physical and not fifo:
                    break
            check(not physical and not fifo, f'{num} 出库时无足够批次或成本层')
            rows['sale_items'].append((*fields, amount, cut(amount / qty)))
            cost += amount
        states.append((sales, purchases, receivable, payable, sales - cost, base + purchases - cost))
    check(all(snapshot(d) in states[2 * USERS:] for d in snapshots), '并发看板读到过期或不完整的单据快照')
    for pid, records in lots.items():
        for lot in records:
            qty, price = lot['fifo'], lot['price']
            rows['inv_batches'].append((lot['num'], pid, 1, lot['batch'], lot['qty'], lot['physical'], price))
            rows['cost_layers'].append((lot['num'], pid, 1, qty, price, cut(qty * price)))
        rows['stock'].append((pid, 1, sum(r['physical'] for r in records)))
        rows['products'].append((pid, records[-1]['price']))
    rows['customers'].append((CUSTOMER, receivable))
    rows['suppliers'].append((SUPPLIER, payable))
    return rows, states[-1]


SQL = {
    'trade_requests': 'u.username,r.kind,r.request_id,r.billnum FROM trade_requests r LEFT JOIN users u ON u.id=r.user_id',
    'sale_orders': 'num,custom_num,operator,total,paid,wid,customer FROM sale_orders',
    'purchase_orders': 'num,custom_num,operator,total,paid,wid,supplier FROM purchase_orders',
    'sale_items': 'num,pid,qty,price,total,batchno,cost_amount,cost FROM sale_items',
    'purchase_items': 'num,pid,qty,price,total,batchno,cost_amount FROM purchase_items',
    'stock_moves': "billnum,pid,wid,qty,price,direction,operator FROM stock_moves WHERE btype<>'期初库存'",
    'batch_moves': 'm.billnum,m.pid,b.batchno,m.qty FROM batch_moves m LEFT JOIN inv_batches b ON b.id=m.batch_id',
    'cost_moves': 'm.billnum,m.pid,m.wid,l.billnum,l.unit_cost,m.qty,m.cost_amount FROM cost_moves m '
                  'LEFT JOIN cost_layers l ON l.id=m.layer_id',
    'inv_batches': 'billnum,pid,wid,batchno,qty_in,qty_remain,price FROM inv_batches',
    'cost_layers': 'billnum,pid,wid,qty_remain,unit_cost,cost_amount FROM cost_layers',
    'stock': 'pid,wid,qty FROM stock WHERE pid<=3',
    'products': 'id,price_in FROM products WHERE id<=3',
    'customers': 'name,money FROM customers',
    'suppliers': 'name,money FROM suppliers',
}


def verify_database(db, expected):
    with contextlib.closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as c:
        check(c.execute('PRAGMA integrity_check').fetchall() == [('ok',)], 'SQLite 文件校验失败')
        check(not c.execute('PRAGMA foreign_key_check').fetchone(), 'SQLite 外键异常')
        for name, sql in SQL.items():
            actual = Counter(tuple(money(x) if isinstance(x, float) else x for x in r)
                             for r in c.execute('SELECT ' + sql))
            wanted = Counter(expected[name])
            if actual != wanted:
                raise AssertionError(f'{name} 差异，缺少 {next(iter(wanted-actual), None)}，多出 {next(iter(actual-wanted), None)}')
        check(c.execute('SELECT COUNT(*) FROM stock WHERE pid>3 AND qty=20 AND wid=1').fetchone()[0] == COUNT - 3,
              '其他商品库存被改动')


def verify_api(pool, clients, receipts, rows, final, require_batching):
    expected = defaultdict(list)
    for kind in ('sale_items', 'purchase_items'):
        for line in rows[kind]:
            expected[line[0]].append(line[1:])

    def read(i):
        for num, (user, kind, body, total) in receipts.items():
            if user != i:
                continue
            detail = api(clients[i], f'{kind}/{num}')
            head = detail['head']
            check((head['num'], head['custom_num'], head['operator'], money(head['total'])) ==
                  (num, body['custom_num'], f'qa{i:03}', total), f'{num} 回读单头不符')
            for wanted, saved in zip(expected[num], detail['items'], strict=True):
                actual = (saved['pid'], money(saved['qty']), money(saved['price']), money(saved['total']),
                          saved['batchno'], money(saved['cost_amount']))
                if kind == 'sale':
                    actual += (money(saved['cost']),)
                check(wanted == actual, f'{num} 回读明细、批号或成本不符')

    list(pool.map(read, range(USERS)))
    client = clients[0]
    check(snapshot(api(client, 'dashboard2')) == final, '看板与持久化数据不符')
    stock = {r['pid']: r for r in api(client, 'stock2?wid=1&kw=QA0000')}
    for pid, _, qty in rows['stock']:
        value = sum(r[-1] for r in rows['cost_layers'] if r[1] == pid)
        check((money(stock[pid]['qty']), money(stock[pid]['amount'])) == (qty, value), f'商品 {pid} 库存估值不符')
    health = api(client, 'health')
    check(health['status'] == 'ok', '服务健康检查异常')
    output(phase='readback', bills=len(receipts), **dict(zip(DASH, final)),
           **{k: health[k] for k in ('bill_writer', 'native', 'admission') if k in health})
    gate = health.get('admission', {})
    check(not gate.get('queue_full_total') and not gate.get('queue_timeout_total'), '测试出现排队失败')
    if require_batching:
        stats = health.get('bill_writer') or {}
        check(stats.get('largest_batch', 0) > 1 and 0 < stats.get('commits_total', 0) < len(receipts),
              '未观察到多单合批或未减少实际提交次数')
        check(stats.get('committed_total') == len(receipts) and stats.get('failed_total', 0) > 0,
              '合批成功计数与实际单据不一致，或未覆盖失败隔离')
        check(not any(stats.get(k) for k in ('pending', 'rejected_total', 'batch_failures_total', 'cleanup_errors_total')),
              '合批有未完成、排队拒绝、整批失败或清理异常')


def run(path, sync, require_batching):
    with temporary_server(sync) as (base, db, secret, pid), contextlib.ExitStack() as scope:
        fixtures(db)
        clients = [scope.enter_context(httpx.Client(base_url=base, trust_env=False, timeout=60)) for _ in range(USERS)]
        pool = scope.enter_context(ThreadPoolExecutor(max_workers=USERS))
        users = [dict(username=f'qa{i:03}', password=secret) for i in range(USERS)]
        login = burst(pid, pool, clients, 'login', [('login', user) for user in users])
        for user, client, (status, data) in zip(users, clients, login):
            check(status == 200 and data.get('username') == user['username'], '登录异常')
            client.headers['Authorization'] = 'Bearer ' + data['token']
        check(len({d['token'] for _, d in login}) == USERS, '登录令牌重复')
        api(clients[0], 'cost_method', method='fifo')
        receipts = {}
        seed = order('seed', 0)
        accept(receipts, 0, seed, api(clients[0], seed[0], **seed[1]))
        for tag in ('buy', 'sell'):
            tasks = [order(tag, i) for i in range(USERS)]
            results = burst(pid, pool, clients, tag + '100', tasks)
            for i, (status, data) in enumerate(results):
                check(status == 200, f'{tag} 并发开单失败 {status} {data}')
                accept(receipts, i, tasks[i], data)
        api(clients[0], 'dashboard2')
        snapshots, rejected = mixed_wave(pool, clients, db, receipts)
        rows, final = replay(db, receipts, snapshots)
        verify_database(db, rows)
        verify_api(pool, clients, receipts, rows, final, require_batching)
        # 开单完成后做检查点，只复制主文件。关闭服务后再独立打开，排除依赖进程内状态或未合并 WAL。
        with contextlib.closing(sqlite3.connect(db, timeout=20)) as c:
            result = c.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
            check(result[0] == 0 and result[1] == result[2], f'WAL 检查点失败 {result}')
            shutil.copyfile(db, path)
    verify_database(path, rows)
    output(complete=True, sync=sync, verified_purchases=len(rows['purchase_orders']),
           verified_sales=len(rows['sale_orders']), rejected=rejected, reopened_database=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sync', choices=['NORMAL', 'FULL'], default='NORMAL')
    parser.add_argument('--require-batching', action='store_true', help='要求 /health 确认合批已生效')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='psi-verify-') as name:
        run(Path(name).resolve() / 'snapshot.db', args.sync, args.require_batching)
