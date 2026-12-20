"""Read path microbenchmark. Builds entirely synthetic tables in a private in-memory SQLite."""
from contextlib import closing
import json
import sqlite3
import statistics
import time


def run(db, sql, params):
    plan = [r[3] for r in db.execute('EXPLAIN QUERY PLAN ' + sql, params)]
    expected = db.execute(sql, params).fetchall()
    times = []
    for _ in range(7):
        start = time.perf_counter_ns()
        for _ in range(40):
            assert db.execute(sql, params).fetchall() == expected
        times.append((time.perf_counter_ns() - start) / 40000)
    return dict(plan=plan, median_us=statistics.median(times), matched=len(expected)), expected


if __name__ == '__main__':
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript("""
        CREATE TABLE price_tiers(id INTEGER PRIMARY KEY, pid INTEGER, min_qty REAL, price REAL);
        CREATE TABLE inv_batches(id INTEGER PRIMARY KEY, pid INTEGER,wid INTEGER,batchno TEXT,qty_remain REAL);
        CREATE INDEX idx_inv_batches_pid ON inv_batches(pid,wid,qty_remain);
        CREATE INDEX idx_batch_open ON inv_batches(pid,wid,id) WHERE qty_remain>0;
        """)
        db.executemany('INSERT INTO price_tiers(pid,min_qty,price) VALUES(?,?,?)',
                       ((i, j, 6 - j / 100) for i in range(5000) for j in range(1,9)))
        db.executemany('INSERT INTO inv_batches(pid,wid,batchno,qty_remain) VALUES(?,?,?,?)',
                       ((i // 2000, 1, str(i), 1) for i in range(40000)))
        for index, sql, params in [
            ('idx_price_lookup ON price_tiers(pid,min_qty DESC,id)',
             'SELECT price FROM price_tiers WHERE pid=? AND min_qty<=? ORDER BY min_qty DESC,id LIMIT 1',(4999, 6.1)),
            ('idx_batch_number_open ON inv_batches(pid,wid,batchno,id,qty_remain) WHERE qty_remain>0',
             'SELECT id,qty_remain FROM inv_batches WHERE pid=? AND wid=? AND batchno=? AND qty_remain>0 ORDER BY id',
             (19, 1, '39999')),
        ]:
            before, result = run(db, sql, params)
            db.execute('CREATE INDEX ' + index)
            after, actual = run(db, sql, params)
            assert actual == result and len(actual) == 1 and index.split()[0] in str(after['plan'])
            print(json.dumps(dict(rows=40000, index=index, before=before, after=after, equal=True)))
