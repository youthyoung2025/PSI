"""收发存报表基准。仅使用临时 SQLite 或本机临时 PostgreSQL，关闭外部数据库与缓存。"""
import argparse
from contextlib import closing, ExitStack
import importlib
import json
import os
from pathlib import Path
import secrets
import statistics
import sys
import tempfile
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres", action="store_true", help="使用 pgserver 创建独立的临时 PostgreSQL 实例")
    parser.add_argument("--products", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if not 1 <= args.products <= 100_000 or not 1 <= args.rounds <= 100:
        parser.error("商品数应为 1 至 100000，轮次为 1 至 100")
    sys.path.insert(0, str((args.root / "jxc_new").resolve()))
    os.environ.update(JXC_DB_DSN="", REDIS_URL="", REDIS_PASSWORD="", JXC_ADMIN_PASSWORD=secrets.token_urlsafe(32))
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        if args.postgres:
            from pgserver import get_server
            pg = stack.enter_context(get_server(Path(temp) / 'pg'))
            os.environ['JXC_DB_DSN'] = pg.get_uri()
        dbcompat = importlib.import_module("dbcompat")
        if args.postgres and not dbcompat._PG:
            raise RuntimeError('临时 PostgreSQL 未启动，终止基准测试')
        dbcompat.SQLITE_PATH = str(Path(temp) / "bench.db")
        srv = importlib.import_module("server")
        with closing(srv.db()) as db:
            db.executemany("INSERT INTO products(code,name) VALUES (?,?)",
                           [(f"T{i:06d}", f"商品{i}") for i in range(1, args.products+1)])
            db.executemany("INSERT INTO stock(pid,wid,qty,price,cost) VALUES (?,1,10,8,8)",
                           [(i,) for i in range(1, args.products+1)])
            db.executemany("INSERT INTO stock_moves(mdate,pid,wid,btype,direction,qty,price) VALUES (?,?,1,'测试',?,?,8)",
                           ((f"2026-01-{d:02d}", i, 1 if d%2 else -1, 2 if d%2 else 1)
                            for i in range(1, args.products+1) for d in range(1, 21)))
            db.commit()
        token = secrets.token_urlsafe(24)
        srv._token_put(token, "admin", "基准", 1, {})
        def run():
            return srv.report2("shoufacun", token, "2026-01-05", "2026-01-20")["rows"]
        count = 0
        execute = dbcompat.Conn.execute
        def counted(self, sql, params=()):
            nonlocal count
            if any(t in sql.lower() for t in ("from stock", "from products")):
                count += 1
            return execute(self, sql, params)
        dbcompat.Conn.execute = counted
        try:
            rows = run()
        finally:
            dbcompat.Conn.execute = execute
        assert len(rows) == args.products
        assert all(tuple(row[k] for k in ("begin", "inq", "outq", "end")) == (2,16,8,10) for row in rows)
        timings = []
        for _ in range(args.rounds):
            t0 = time.perf_counter()
            result = run()
            timings.append(1000*(time.perf_counter()-t0))
            assert result == rows
        print(json.dumps(dict(engine="PostgreSQL" if args.postgres else "SQLite", products=args.products, moves=20*args.products, business_queries=count,
                              rounds=args.rounds, median_ms=round(statistics.median(timings), 3),
                              times_ms=[round(t, 3) for t in timings])))
if __name__ == "__main__":
    main()
