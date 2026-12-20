"""Isolated, alternating native vs fallback timings. No application database is opened."""
import argparse
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import statistics
import sys
from time import perf_counter_ns

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'jxc_new'))
sys.path.insert(0, str(ROOT / 'native'))
os.environ['JXC_NATIVE'] = 'required'
import decimal_sql
import fast_sheet
import native_core
from precision_input import excel_cell
from verify_engine import reference


def measure(name, old, new, rounds, decode=lambda x: x):
    a, b = old(), new()
    if decode(a) != decode(b):
        raise RuntimeError('两种实现结果不同 ' + name)
    samples = [[], []]
    for i in range(rounds):
        for index in (i % 2, 1 - i % 2):
            start = perf_counter_ns()
            value = (old, new)[index]()
            duration = perf_counter_ns() - start
            if not isinstance(value, bytes) and value != a:
                raise RuntimeError('重复运行出现差异 ' + name)
            samples[index].append(round(duration / 1_000_000, 3))
    times = [statistics.median(group) for group in samples]
    print(json.dumps(dict(test=name, fallback_ms=times[0], native_ms=times[1],
                          factor=round(times[0] / times[1], 2), matches=True, samples=samples,
                          file_bytes=[len(a), len(b)] if isinstance(a, bytes) else None)))


def decimal_tests(rounds):
    with closing(sqlite3.connect(':memory:')) as py, closing(sqlite3.connect(':memory:')) as native:
        reference(py)
        decimal_sql.register(native)
        if not native_core.status()['sqlite']:
            raise RuntimeError('需要本机 SQLite 扩展')
        for conn in (py, native):
            conn.execute('CREATE TABLE details(qty REAL, cost REAL)')
            conn.executemany('INSERT INTO details VALUES (?, ?)',
                             (((i % 367 + 1) / 1000, (i % 733 + 1) / 100) for i in range(20000)))
        for expr in ['jxc_sum(qty)', 'jxc_sum(jxc_mul(qty,cost))',
                     'jxc_sum(jxc_sub(cost,qty))', 'jxc_sum(jxc_div(cost,qty))']:
            sql = 'SELECT ' + expr + ' FROM details'
            measure('20000 ' + expr, lambda: py.execute(sql).fetchone(), lambda: native.execute(sql).fetchone(), rounds)


def spreadsheet(rounds):
    rows = [dict(code=f'P{n:05d}', name='中文商品 & 型号 <' + str(n % 2500) + '>',
                 category='设备配件', warehouse='成品库', qty=n % 50 + 0.0000000001, unit='件',
                 cost=1.2345678901, total=123456.1234567891, position='1号货架', note=None,
                 barcode=str(6900000000000 + n), state=False, number=n) for n in range(5000)]

    def normal():
        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet('数据')
        keys = list(rows[0])
        ws.append([excel_cell(ws, key) for key in keys])
        for row in rows:
            ws.append([excel_cell(ws, row[k]) for k in keys])
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def decode(data):
        with closing(openpyxl.load_workbook(BytesIO(data), read_only=True)) as book:
            return list(book.active.values)

    measure('xlsx 5000 x 13', normal, lambda: fast_sheet.xlsx(native_core.library(), rows), rounds, decode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rounds', type=int, default=5, choices=range(1, 32))
    opts = parser.parse_args()
    decimal_tests(opts.rounds)
    spreadsheet(opts.rounds)
