"""Differential SQLite engine tests. Run python native/verify_engine.py [extension-path]."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
import math
from pathlib import Path
import random
import sqlite3
import sys

APP = Path(__file__).resolve().parents[1] / 'jxc_new'
sys.path.insert(0, str(APP))
import amounts
import decimal_sql


FUNCTIONS = dict(add=amounts.money_sum, sub=lambda a, b: amounts.money_sum(a, -b),
                 mul=amounts.line, div=amounts.ratio)


def reference(conn):
    # Register the Python implementation explicitly, even when automatic native loading is enabled.
    conn.create_aggregate('jxc_sum', 1, decimal_sql._Sum)
    for name, fn in FUNCTIONS.items():
        conn.create_function('jxc_' + name, 2, decimal_sql._non_null(fn), deterministic=True)


def install(conn, path):
    reference(conn)
    calls = Counter()
    series = []

    def counted(name, fn):
        def apply(*args):
            calls[name] += 1
            return fn(*args)
        return apply

    def total(text):
        series.append(text)
        return decimal_sql._legacy_total(text)

    for name, fn in FUNCTIONS.items():
        conn.create_function('jxc_py_' + name, 2, counted(name, decimal_sql._non_null(fn)))
    conn.create_function('jxc_py_total', 1, counted('total', total))
    conn.enable_load_extension(True)
    try:
        conn.load_extension(str(path))
    finally:
        conn.enable_load_extension(False)
    assert conn.execute('SELECT psi_native_version()').fetchone() == ('2.8.0',)
    return calls, series


def outcome(conn, sql, params):
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.Error as error:
        return type(error)


def check(path, count):
    rng = random.Random(280)
    with closing(sqlite3.connect(':memory:')) as py, closing(sqlite3.connect(':memory:')) as native:
        reference(py)
        calls, series = install(native, path)
        comparisons = Counter()

        def compare(sql, params=()):
            expected = outcome(py, sql, params)
            got = outcome(native, sql, params)
            assert got == expected, (sql, params, got, expected)
            comparisons['errors' if isinstance(got, type) else 'results'] += 1
            return got

        def binary(name, a, b):
            return compare(f'SELECT jxc_{name}(?,?)', (a, b))

        def aggregate(values):
            if not values:
                return compare('SELECT jxc_sum(NULL) WHERE 0')
            placeholders = ','.join(['(?)'] * len(values))
            return compare(f'WITH rows(v) AS (VALUES {placeholders}) SELECT jxc_sum(v) FROM rows', values)

        # The fast paths must not enter a Python callback.
        for name in FUNCTIONS:
            for pair in [(0.1, 0.2), (-1, 3), (None, 1), (1, None), (1e-10, 2)]:
                binary(name, *pair)
        assert binary('sub', 2**53 + 1, 2**53) == [(1.0,)]
        assert aggregate([]) == aggregate([None, None]) == [(None,)]
        assert aggregate([2**63 - 1, -2**63, 0.1, 0.2, None]) == [(-0.7,)]
        assert aggregate([1e16, 1, -1e16]) == [(1.0,)]
        # Aggregates stage 32 native inputs. Preserve the high integer bit,
        # the subtotal and the final result on both sides of a batch boundary.
        sizes = (31, 32, 33, 63, 64, 65, 128)
        for n in sizes:
            assert aggregate([0.1] * n + [-0.1] * n) == [(0.0,)]
        assert aggregate([1] * 31 + [2**63 - 1] + [-1] * 31 + [-2**63]) == [(-1.0,)]
        assert not calls, calls

        # Unsupported operands must reach the matching helper with their original types.
        for name in FUNCTIONS:
            binary(name, 1e30, 1e30)
            binary(name, -0.10000000009, 1.2345678912)
            assert calls[name] == 2
        assert binary('div', 1, 0) is sqlite3.OperationalError
        assert binary('add', 2**53, 1) is sqlite3.OperationalError
        assert aggregate([1e-10, 0.1, -0.1, 6e-11, 4e-11, None]) == [(2e-10,)]
        assert [Decimal(x) for x in series[-1].split(',')] == [Decimal('1e-10'), Decimal('6e-11'), Decimal('4e-11')]
        assert aggregate([2**53 + 1, 1e-11, -2**53]) == [(1.0,)]
        assert series[-1].split(',')[0] == str(2**53 + 1)
        assert aggregate([1e28, 1e28, -1e28, -1e28, -0.1]) == [(-0.1,)]
        assert aggregate([-6e-11, -4e-11]) == [(-1e-10,)]
        for n in sizes:
            # A single Python callback must receive the exact prefix and all
            # subsequent original terms, even across full batches and NULLs.
            before = calls['total']
            assert aggregate([0.1] * n + [6e-11, None] + [-0.1] * n + [4e-11]) == [(1e-10,)]
            assert calls['total'] == before + 1
            assert Decimal(series[-1].split(',')[0]) == Decimal(n) / 10
            assert aggregate([1] * n + ['6e-11'] + [0] * 32 + [4e-11] + [-1] * n) == [(1e-10,)]
        assert aggregate([1e-10, -1e-10] * 32 + [1e120]) is sqlite3.OperationalError
        assert aggregate([2**53 + 1]) is sqlite3.OperationalError
        for group in [[1e120], [1e-10, -1e-10, 1e120], [1e126, 1.0, -1.0], [1e308, -1e308, 0.25], ['1.234567890121', '-0.01'],
                      [0.1, -9e-11, '1e-11'], [-1e-10, 9.99e-11], ['1,2'], ['1\x002'], [b'42']]:
            aggregate(group)
        compare('WITH t(k,v) AS (VALUES (1,NULL),(2,0.1),(3,6e-11),(2,0.2),(3,4e-11)) '
                'SELECT k,jxc_sum(v),jxc_sum(-v) FROM t GROUP BY k ORDER BY k')

        edges = [None, 0, 1, -1, 2**63 - 1, -2**63, 0.1, 0.3333333333, -1.2345678901,
                 0.30000000000000004, 1e-10, -5e-11, 5e-324, 1e23, 1e28, 1e100, 1e300,
                 math.inf, -math.inf, math.nan, '0.2', '-0.00000000015', 'bad', b'42']

        def number():
            if rng.randrange(4) == 0:
                return rng.choice(edges)
            return rng.randint(-10**13, 10**13) / 10 ** rng.randint(0, 13)

        for _ in range(count):
            a, b = number(), number()
            for name in FUNCTIONS:
                binary(name, a, b)
            aggregate([number() for _ in range(rng.randrange(1, 17))])

        # Failures inside arithmetic must not leave a partially posted statement.
        native.execute('CREATE TABLE entries(amount REAL)')
        assert outcome(native, 'INSERT INTO entries VALUES (jxc_add(0.1,0.2)),(jxc_div(1,0))', ()) is sqlite3.OperationalError
        assert native.execute('SELECT count(*) FROM entries').fetchone() == (0,)
        assert binary('add', 0.1, 0.2) == [(0.3,)]

        def connection_probe(_):
            with closing(sqlite3.connect(':memory:')) as conn:
                install(conn, path)
                return conn.execute('SELECT jxc_sum(v), jxc_add(1e-11, 0.3) FROM '
                                    '(SELECT 6e-11 v UNION ALL SELECT 4e-11)').fetchone()

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert list(pool.map(connection_probe, range(12))) == [(1e-10, 0.3)] * 12
        print(f"SQLite {sqlite3.sqlite_version}, {sum(comparisons.values())} comparisons, "
              f"{comparisons['errors']} matching errors, 12 independent connections passed")


if __name__ == '__main__':
    default = 'psi_core_windows_x86_64.dll' if sys.platform == 'win32' else 'psi_core_linux_x86_64.so'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library', type=Path, nargs='?', default=APP / 'native' / default)
    parser.add_argument('--cases', type=int, default=2000)
    args = parser.parse_args()
    check(args.library.resolve(strict=True), args.cases)
