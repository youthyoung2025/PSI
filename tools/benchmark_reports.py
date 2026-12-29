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


def compare_aggregates(db, reports, products, rounds):
    """在同一份 PostgreSQL 测试数据上，交替运行原 jxc_sum 和新聚合。"""
    class Original:
        _is_pg = False  # 仅选择原 SQL，仍交给同一个 PostgreSQL 连接执行。
        execute = db.execute

    connections = {"jxc_sum": Original(), "numeric": db}
    results = {}
    for name, report in (("shoufacun", reports.period), ("inout_summary", reports.inout)):
        expected = report(connections["jxc_sum"], "2026-01-05", "2026-01-20")
        assert len(expected) == products and report(db, "2026-01-05", "2026-01-20") == expected
        times = {key: [] for key in connections}
        for index in range(rounds):
            for key in (connections if index % 2 == 0 else reversed(connections)):
                start = time.perf_counter()
                rows = report(connections[key], "2026-01-05", "2026-01-20")
                times[key].append(1000 * (time.perf_counter() - start))
                assert rows == expected
        results[name] = {key: round(statistics.median(values), 3) for key, values in times.items()}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres", action="store_true", help="使用 pgserver 创建独立的临时 PostgreSQL 实例")
    parser.add_argument("--analyze", action="store_true", help="导入样本后刷新临时 PostgreSQL 的三张表统计信息")
    parser.add_argument("--compare-aggregates", action="store_true", help="对照收发存和出入库汇总的两种 PostgreSQL 聚合")
    parser.add_argument("--products", type=int, default=1000)
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if (args.compare_aggregates or args.analyze) and not args.postgres:
        parser.error("--compare-aggregates 和 --analyze 仅适用于 --postgres")
    if not 1 <= args.products <= 100_000 or not 1 <= args.rounds <= 100:
        parser.error("商品数应为 1 至 100000，轮次为 1 至 100")
    sys.path.insert(0, str((args.root / "jxc_new").resolve()))
    password = secrets.token_urlsafe(32)
    os.environ.update(JXC_DB_DSN="", REDIS_URL="", REDIS_PASSWORD="", JXC_ADMIN_PASSWORD=password,
                      JXC_SQLITE_REUSE="0", JXC_SNAPSHOT_REUSE="0")
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        os.environ.update(BACKUP_DIR=temp, EXPORT_DIR=str(Path(temp) / "exports"))
        if args.postgres:
            from pgserver import get_server
            # Windows 上 initdb 会以受限身份运行，不能进入 Python 独占的临时目录。
            pgdir = Path(temp).with_name("psi-bench-" + secrets.token_hex(16))
            pgdir.mkdir()
            pg = stack.enter_context(get_server(pgdir, cleanup_mode="delete"))
            os.environ['JXC_DB_DSN'] = pg.get_uri()
        dbcompat = importlib.import_module("dbcompat")
        if dbcompat._PG != args.postgres or dbcompat.DSN != os.environ["JXC_DB_DSN"]:
            raise RuntimeError('数据库不是指定的临时实例，终止基准测试')
        if dbcompat._POOL is not None:
            stack.callback(dbcompat._POOL.closeall)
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
            if args.analyze:
                for table in ("stock_moves", "stock", "products"):
                    db.execute("ANALYZE " + table)
            db.commit()
        token = srv.login(srv.LoginReq(username="admin", password=password))["token"]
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
        assert count == 1
        assert all(tuple(row[k] for k in ("begin", "inq", "outq", "end")) == (2,16,8,10) for row in rows)
        timings = []
        for _ in range(args.rounds):
            t0 = time.perf_counter()
            result = run()
            timings.append(1000*(time.perf_counter()-t0))
            assert result == rows
        output = dict(engine="PostgreSQL" if args.postgres else "SQLite", products=args.products, moves=20*args.products, business_queries=count,
                      analyze=args.analyze, rounds=args.rounds, median_ms=round(statistics.median(timings), 3),
                      times_ms=[round(t, 3) for t in timings])
        if args.compare_aggregates:
            with closing(srv.db()) as db:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                output["aggregate_median_ms"] = compare_aggregates(db, srv.inventory_reports, args.products, args.rounds)
        print(json.dumps(output))
if __name__ == "__main__":
    main()
