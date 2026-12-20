# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
# Modified in PSI 2.7.4-local (2026-12-16). See CHANGELOG.md.
"""本机并发校验。只对临时目录中的应用副本和空白 SQLite 库运行。

在项目根目录执行 python tools/load_100.py。需要项目依赖、httpx，Windows 还需 psutil。
输出每轮 HTTP 数据与最终对账。100 个用户共用一次性随机密码，
各有独立的真实登录会话，启动单个 Uvicorn 进程，服务仅监听本机回环。
不使用外部服务参数、现有数据或运行中的应用。
"""

import argparse
import contextlib
import datetime
import json
import math
import os
import secrets
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import httpx
import openpyxl

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT.parent / "jxc_new"
COUNT = 2000
USERS = 100
ROUNDS = 3
DAY = datetime.date.today().isoformat()
D = Decimal
CUSTOMER = "并发校验客户"
SUPPLIER = "并发校验供货方"


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def money(x):
    return D(str(x))


def output(**values):
    print(json.dumps(values, ensure_ascii=False, default=str), flush=True)


def api(client, url, **payload):
    response = client.post(url, json=payload) if payload else client.get(url)
    response.raise_for_status()
    return response.json()


def resources(pid):
    """仅统计服务进程。峰值是自进程启动以来的高水位，单位 MiB。"""
    if sys.platform.startswith("linux"):
        status = Path(f"/proc/{pid}/status").read_text()
        mem = {
            r.split(":")[0]: int(r.split()[1])
            for r in status.splitlines()
            if r.startswith(("VmRSS:", "VmHWM:"))
        }
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (
            (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK"),
            mem["VmRSS"] / 1024,
            mem["VmHWM"] / 1024,
        )
    try:
        import psutil
    except ImportError:
        return None
    proc = psutil.Process(pid)
    cpu = proc.cpu_times()
    mem = proc.memory_info()
    peak = getattr(mem, "peak_wset", None)
    return (cpu.user + cpu.system, mem.rss / 2**20, peak / 2**20 if peak else None)


def metrics(pid, initial=None):
    final = resources(pid)
    if final is None:
        return {"metrics": "不可用，请安装 psutil"}
    return {
        "server_cpu_s": round(final[0] - (initial[0] if initial else 0), 3),
        "rss_mib": round(final[1], 2),
        "peak_rss_mib": round(final[2], 2) if final[2] else None,
    }


def affinity(pid=None):
    """读取实际允许使用的逻辑 CPU，编号不一定从零开始。"""
    if hasattr(os, "sched_getaffinity"):
        return sorted(os.sched_getaffinity(pid or 0))
    if os.name == "nt":
        import psutil
        return sorted(psutil.Process(pid).cpu_affinity())
    return None


# 子进程自己绑定随机端口并返回实际 PID。Windows 虚拟环境中 Popen.pid
# 可能只指向跳转程序。父进程正常退出、取消或关闭窗口后，管道都会断开。
_BOOT = """
import json
import os
import socket
import sys
import threading
from pathlib import Path

# 只在临时服务内、应用探测硬件及创建线程之前设置，不改变压测客户端或已运行的服务。
if len(sys.argv) > 2:
    cpus = json.loads(sys.argv[2])
    if os.name == "nt":
        import psutil
        psutil.Process().cpu_affinity(cpus)
    else:
        os.sched_setaffinity(0, cpus)

import uvicorn

appdir = Path.cwd().resolve()
sys.path.insert(0, str(appdir))
import dbcompat

if dbcompat.DSN or Path(dbcompat.SQLITE_PATH).resolve() != appdir / "jxc_new.db":
    raise RuntimeError("Unexpected database path")
# 仅在临时子进程中注入额外等待。原始提交照常执行，生产服务不会加载这个脚本。
delay = int(sys.argv[1])
if delay:
    import time
    real_commit = dbcompat.Conn.commit
    def slow_commit(self):
        time.sleep(delay / 1000)
        return real_commit(self)
    dbcompat.Conn.commit = slow_commit
server = uvicorn.Server(uvicorn.Config("server:app", host="127.0.0.1", port=0, workers=1, access_log=False))

def watch_parent():
    try:
        os.read(sys.stdin.fileno(), 1)
    finally:
        server.should_exit = True

threading.Thread(target=watch_parent, daemon=True).start()
with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    info = {"port":sock.getsockname()[1], "pid":os.getpid()}
    Path("endpoint.tmp").write_text(json.dumps(info), encoding="ascii")
    os.replace("endpoint.tmp", "endpoint.json")
    server.run(sockets=[sock])
"""


def stop_server(proc):
    """先请求 Uvicorn 正常关闭。超时才清理本次测试启动的进程树。"""
    if proc.stdin:
        with contextlib.suppress(OSError):
            proc.stdin.close()
    try:
        proc.wait(timeout=8)
        return
    except subprocess.TimeoutExpired:
        pass
    if os.name == "nt":
        import psutil

        with contextlib.suppress(psutil.NoSuchProcess):
            parent = psutil.Process(proc.pid)
            if proc.poll() is None:
                descendants = parent.children(recursive=True)
                for child in reversed(descendants):
                    with contextlib.suppress(psutil.NoSuchProcess):
                        child.terminate()
                _, pending = psutil.wait_procs(descendants, timeout=3)
                for child in pending:
                    with contextlib.suppress(psutil.NoSuchProcess):
                        child.kill()
                psutil.wait_procs(pending, timeout=3)
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=4)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


@contextlib.contextmanager
def temporary_server(sync="NORMAL", delay_ms=0, *, native="auto", batch=True, profile="auto", server_cpus=None):
    if os.name == "nt":
        try:
            import psutil  # noqa: F401
        except ImportError as exc:
            raise SystemExit("缺少 psutil，请双击性能自测.bat 安装自测依赖。") from exc
    client_cpus = affinity()
    if server_cpus is not None:
        if not client_cpus:
            raise SystemExit("当前系统不支持 --server-cpus，请省略此参数。")
        if not 1 <= server_cpus <= len(client_cpus):
            raise SystemExit(f"--server-cpus 应在 1 至 {len(client_cpus)} 之间。")
    with tempfile.TemporaryDirectory(prefix="psi-test-") as name:
        tmp = Path(name).resolve()
        app = tmp / "system"
        app.mkdir()
        # 只复制应用程序和版本号，测试不需要静态文件或用户上传的数据。
        for src in SOURCE.glob("*.py"):
            shutil.copyfile(src, app / src.name)
        shutil.copyfile(SOURCE / "VERSION", app / "VERSION")
        (app / "static").mkdir()
        (app / "native").mkdir()
        for binary in ("manifest.json", "psi_core_windows_x86_64.dll", "psi_core_linux_x86_64.so"):
            src = SOURCE / "native" / binary
            if src.is_file():
                shutil.copyfile(src, app / "native" / binary)
        secret = secrets.token_urlsafe(30)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.upper().startswith(("JXC_", "PG", "REDIS_", "RQ_", "UVICORN_"))
        }
        env.update(
            {
                "JXC_DB_DSN": "",
                "REDIS_URL": "",
                "JXC_DB_LOCK": "1",
                "JXC_SQLITE_REUSE": "1",
                "JXC_SQLITE_SYNC": sync,
                "JXC_LOCAL_MODE": "1",
                "JXC_PROCESS_ROLE": "app",
                "JXC_NATIVE": native,
                "JXC_PERFORMANCE_PROFILE": profile,
                "JXC_GROUP_COMMIT": "1" if batch else "0",
                "JXC_ADMIN_PASSWORD": secret,
                "BACKUP_DIR": str(tmp / "backups"),
                "EXPORT_DIR": str(tmp / "exports"),
            }
        )
        cmd = [sys.executable, "-I", "-B", "-X", "utf8", "-c", _BOOT, str(delay_ms)]
        if server_cpus is not None:
            cmd.append(json.dumps(client_cpus[:server_cpus]))
        with (tmp / "server.log").open("wb") as log:
            proc = subprocess.Popen(
                cmd, cwd=app, env=env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT
            )
            try:
                endpoint = app / "endpoint.json"
                for _ in range(350):
                    if proc.poll() is not None:
                        raise RuntimeError("临时服务启动失败，请先安装应用依赖")
                    if endpoint.is_file():
                        break
                    time.sleep(0.1)
                else:
                    raise TimeoutError("临时服务未能绑定端口")
                data = json.loads(endpoint.read_text(encoding="ascii"))
                base = f"http://127.0.0.1:{data['port']}/api/"
                with httpx.Client(base_url=base, trust_env=False, timeout=5) as client:
                    for _ in range(350):
                        if proc.poll() is not None:
                            raise RuntimeError("临时服务启动失败，请先安装应用依赖")
                        try:
                            info = client.get("health")
                            if info.is_success:
                                break
                        except httpx.ConnectError:
                            pass
                        time.sleep(0.1)
                    else:
                        raise TimeoutError("本机测试服务未就绪")
                    check(info.json()["engine"] == "sqlite", "测试服务必须使用 SQLite")
                    db = app / "jxc_new.db"
                    check(db.is_file(), "临时数据库缺失")
                    actual_cpus = affinity(data["pid"])
                    if server_cpus is not None:
                        check(actual_cpus == client_cpus[:server_cpus], "临时服务 CPU 亲和性设置未生效")
                    output(
                        version=info.json()["version"],
                        client_cpus=client_cpus,
                        server_cpus=actual_cpus,
                        requested_profile=profile,
                        requested_server_cpus=server_cpus,
                        capacity=info.json().get("capacity"),
                        sqlite=sqlite3.sqlite_version,
                        workers=1,
                        users=USERS,
                        products=COUNT,
                        rounds=ROUNDS,
                    )
                    yield base, db, secret, data["pid"]
            finally:
                stop_server(proc)


def fixtures(db):
    with contextlib.closing(sqlite3.connect(db)) as c:
        c.executemany(
            "INSERT INTO users(username,password,realname,is_admin,stop,perms) "
            "SELECT ?,password,?,0,0,'{}' FROM users WHERE username='admin'",
            [(f"qa{i:03}", f"校验员{i}") for i in range(USERS)],
        )
        c.execute("INSERT INTO customers(name) VALUES(?)", (CUSTOMER,))
        c.execute("INSERT INTO suppliers(name) VALUES(?)", (SUPPLIER,))
        c.executemany(
            "INSERT INTO products(id,code,name,pym,sort,unit,price_in,price_sale) "
            "VALUES (?,?,?,?,'耗材','千克',4.25,10.15)",
            [(i, f"QA{i:05}", f"商品{i:05}", f"sp{i:05}") for i in range(1, COUNT + 1)],
        )
        c.executemany(
            "INSERT INTO stock(pid,wid,qty,cost,price) VALUES (?,1,20,4.25,4.25)",
            [(i,) for i in range(4, COUNT + 1)],
        )
        c.executemany(
            "INSERT INTO stock_moves(billnum,btype,pid,wid,qty,price,direction,operator,mdate) "
            "VALUES (?,'期初库存',?,1,20,4.25,1,'admin',?)",
            [(f"QC{i}", i, DAY) for i in range(4, COUNT + 1)],
        )
        c.commit()


def warmup(client, scale=1):
    api(
        client,
        "purchase",
        wid=1,
        supplier=SUPPLIER,
        mdate=DAY,
        items=[
            {"pid": 1, "qty": 240 * scale, "price": 4.2500000005, "batchno": "A"},
            {"pid": 2, "qty": 160 * scale, "price": 2.65, "batchno": "B"},
            {"pid": 3, "qty": 2.5, "price": 4.2000000004, "batchno": "C"},
        ],
    )
    for url in READS:
        api(client, url)


READS = [
    "products?page=1&page_size=50",
    "stock2?kw=QA00001",
    "sale?for_bill=1",
    "report/profit",
    "batches?pid=2",
    "customers_credit",
    "finance/summary2?kind=customer",
    "warehouses",
    "products?kw=QA02000&page=1",
    "dashboard2",
]


def order(index, race):
    items = (
        [{"pid": 3, "qty": 0.25, "price": 8.2000000004, "batchno": "C"}]
        if race
        else [{"pid": 1, "qty": 1.2, "price": 10.1500000005, "batchno": "A"}, {"pid": 2, "qty": 0.8, "price": 6.3500000005}]
    )
    return {
        "customer": CUSTOMER,
        "wid": 1,
        "mdate": DAY,
        "custom_num": index,
        "paid": 0 if race else 1.1200000001,
        "items": items,
    }


def timings(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "median_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2),
        "max_ms": round(ordered[-1], 2),
    }


def burst(pid, pool, clients, label, tasks):
    initial = resources(pid)
    gate = threading.Barrier(len(tasks), timeout=30)

    def send(i):
        url, payload = tasks[i]
        c = clients[i]
        gate.wait()
        start = time.perf_counter()
        try:
            r = c.post(url, json=payload) if payload else c.get(url)
            end = time.perf_counter()
            result = r.content if url.startswith("export/") and r.status_code == 200 else r.json()
            return start, end, r.status_code, result
        except (httpx.HTTPError, ValueError) as e:
            return start, time.perf_counter(), 0, {"error": type(e).__name__}

    rows = list(pool.map(send, range(len(tasks))))
    errors = Counter((url, status, str(data.get("detail", ""))[:120]) for (url,_), (_,_,status,data) in zip(tasks,rows) if status != 200 and label != "race" and isinstance(data,dict))
    if errors:
        output(errors=[list(key) + [n] for key,n in errors.items()])
    secs = max(r[1] for r in rows) - min(r[0] for r in rows)
    ms = [(r[1] - r[0]) * 1000 for r in rows]
    writes = [ms[i] for i, (url, data) in enumerate(tasks) if data and url in ("sale", "purchase")]
    reads = [
        ms[i]
        for i, (url, data) in enumerate(tasks)
        if data is None and not url.startswith(("report2/", "export/"))
    ]
    export_times = [ms[i] for i, (url, _) in enumerate(tasks) if url.startswith("export/")]
    report_times = [ms[i] for i, (url, _) in enumerate(tasks) if url.startswith("report2/")]
    output(
        phase=label,
        **metrics(pid, initial),
        exports=timings(export_times) if export_times else None,
        reports=timings(report_times) if report_times else None,
        http=dict(Counter(r[2] for r in rows)),
        rps=round(len(ms) / secs, 2),
        elapsed_s=round(secs, 3),
        start_span_ms=round((max(r[0] for r in rows) - min(r[0] for r in rows)) * 1000, 2),
        latency=timings(ms),
        writes=timings(writes) if writes else None,
        reads=timings(reads) if reads else None,
    )
    return [(r[2], r[3]) for r in rows]


def validate(client, db, nums, n, race=0, scale=1):
    sales = D("17.260000001") * n + D("2.0500000001") * race
    cost = D("7.2200000006") * n + D("1.0500000001") * race
    owed = sales - D("1.1200000001") * n
    expected = [D(240 * scale) - D("1.2") * n, D(160 * scale) - D(".8") * n, D("2.5") - D(".25") * race]
    check(len(nums) == len(set(nums)) == n + race, "单号重复或返回数量异常")
    with contextlib.closing(sqlite3.connect(db)) as c:
        ids = {r[0] for r in c.execute("SELECT num FROM sale_orders")}
        check(set(nums) == ids, "已返回单号与数据库不一致")
        check(
            c.execute("SELECT COUNT(DISTINCT custom_num) FROM sale_orders").fetchone()[0] == len(ids),
            "提交标记重复",
        )
        head = [sum(D(str(v)) for v in values) for values in zip(*c.execute("SELECT total,paid FROM sale_orders"))]
        check(money(head[0]) == sales and money(head[1]) == sales - owed, "单据金额不符")
        units = {
            1: (D("1.2"), D("4.2500000005"), D("10.1500000005")),
            2: (D(".8"), D("2.65"), D("6.3500000005")),
            3: (D(".25"), D("4.2000000004"), D("8.2000000004")),
        }
        detail = c.execute("SELECT pid,qty,cost,price,total FROM sale_items").fetchall()
        check(len(detail) == 2 * n + race, "明细行数不符")
        for pid, q, v, p, t in detail:
            check(tuple(D(str(x)) for x in (q, v, p)) == units[pid], "单位成本、售价或数量不符")
            check(D(str(t)) == D(str(q)) * D(str(p)), "行金额不符")
        for pid, remain in enumerate(expected, 1):
            stock = c.execute("SELECT qty FROM stock WHERE pid=?", (pid,)).fetchone()[0]
            batch = c.execute("SELECT qty_remain FROM inv_batches WHERE pid=?", (pid,)).fetchone()[0]
            flows = sum(D(str(q))*direction for q,direction in c.execute("SELECT qty,direction FROM stock_moves WHERE pid=?", (pid,)))
            moved = sum(D(str(q)) for q, in c.execute("SELECT qty FROM batch_moves WHERE pid=?", (pid,)))
            qty = units[pid][0] * (n if pid < 3 else race)
            check(min(stock, batch) >= 0, "超卖或批次为负")
            check(
                all(D(str(value)) == remain for value in (stock, batch, flows)),
                "库存、批次、进出流水有差异",
            )
            check(moved == qty, "批次扣减不符")
        check(
            money(c.execute("SELECT money FROM customers WHERE name=?", (CUSTOMER,)).fetchone()[0]) == owed,
            "客户余额有差异",
        )
        check(c.execute("PRAGMA quick_check").fetchone() == ("ok",), "SQLite 文件校验异常")
    d = api(client, "dashboard2")
    check(money(d["gross"]) == sales - cost and money(d["month_sale"]) == sales, "看板销售额或毛利有差异")
    check(money(d["receivable"]) == owed, "看板应收有差异")
    ledger = api(client, "finance/summary2?kind=customer")
    check(money(ledger[0]["total_owed"]) == owed, "对账余额有差异")
    report = api(client, "report/profit")
    check(money(sum((D(str(r["profit"])) for r in report), D(0))) == sales - cost, "利润报表有差异")
    check(api(client, "health")["status"] == "ok", "服务未恢复健康")
    output(
        verified_invoices=n + race,
        lines=2 * n + race,
        revenue=sales,
        cost=cost,
        gross=sales - cost,
        receivable=owed,
        remaining=expected,
        health="ok",
    )


def extra_mix(pid, pool, clients, numbers, cycle=0):
    # 三类报表各 5 人，收发存 Excel 5 人，普通读仅查询商品与库存。
    quick = [
        "products?page=2&page_size=50",
        "stock2?kw=QA00001",
        "products?kw=QA02000&page=1",
        "stock2?kw=QA00002",
    ]
    reports = ["report2/jingying", "report2/inout_summary", "report2/shoufacun"]
    tasks = [(quick[i % len(quick)], None) for i in range(60)]
    tasks.extend(("sale", order(f"M{cycle}-{i}", False)) for i in range(20))
    tasks.extend((reports[i % 3], None) for i in range(15))
    tasks.extend(("export/shoufacun", None) for _ in range(5))
    results = burst(pid, pool, clients, "60read-20sale-15report-5xlsx", tasks)
    check(all(status == 200 for status, _ in results), "商品、库存、销售、报表或 Excel 并发失败")
    for n, ((url, _), (_, data)) in enumerate(zip(tasks, results)):
        if n < 60:
            check(bool(data["rows"] if isinstance(data, dict) else data), "商品或库存查询无结果")
        elif n < 80:
            check(money(data["total"]) == D("17.260000001"), "并发销售金额异常")
            numbers.append(data["num"])
        elif n < 95:
            check(data["rows"] and data["cols"], "报表数据或列标题为空")
            if url.endswith("/jingying"):
                amounts = {r["item"]: money(r["amount"]) for r in data["rows"]}
                check(
                    amounts["销售额"] * D("10.0400000004") == amounts["销售毛利"] * D("17.260000001"), "经营分析同单不同快照"
                )
            else:
                check(len(data["rows"]) == COUNT, "报表行数不符")
        else:
            with contextlib.closing(
                openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
            ) as book:
                header, *lines = book.active.values
                check(
                    header == ("编码", "商品", "单位", "期初", "本期收入", "本期发出", "期末结存"),
                    "Excel 表头不符",
                )
                check(len(lines) == COUNT, "Excel 数据行数不符")
                for i, row in enumerate(lines, 1):
                    check(row[:3] == (f"QA{i:05}", f"商品{i:05}", "千克"), "Excel 商品字段不符")
                    check(money(row[3]) + money(row[4]) - money(row[5]) == money(row[6]), "Excel 库存不平")
                    if i >= 4:
                        check(row[6] == 20, "Excel 期末库存异常")
    output(excel_verified=5, rows_per_excel=COUNT, report_verified=15)


def main():
    parser = argparse.ArgumentParser(description="100 个账户并发测试，仅使用本机临时 SQLite 数据库")
    parser.add_argument("--cycles", type=int, default=1, help="混合报表和导出测试的循环次数（1 至 500）")
    parser.add_argument("--sales100", action="store_true", help="额外测试 100 个账户同时成功开单")
    parser.add_argument("--sync", choices=["NORMAL", "FULL"], default="NORMAL")
    parser.add_argument("--commit-delay-ms", type=int, default=0, help="每次应用层提交额外等待的毫秒数，用于敏感性测试")
    parser.add_argument("--native", choices=["auto", "0", "required"], default="auto")
    parser.add_argument("--profile", choices=["auto", "compact", "balanced", "performance"], default="auto",
                        help="临时服务性能档位，默认自动探测")
    parser.add_argument("--server-cpus", type=int, help="仅限制临时服务可用的逻辑 CPU 数，默认不限制")
    parser.add_argument("--no-batch", action="store_true", help="关闭购销单合并提交，复测逐单提交")
    opts = parser.parse_args()
    if not 0 <= opts.commit_delay_ms <= 100:
        parser.error("--commit-delay-ms 应在 0 至 100 之间")
    if not 1 <= opts.cycles <= 500:
        parser.error("--cycles 应在 1 至 500 之间")
    count = ROUNDS * 20 + 20 * opts.cycles + (100 if opts.sales100 else 0)
    scale = 1 + count // 200
    output(sync=opts.sync, commit_delay_ms=opts.commit_delay_ms, cycles=opts.cycles, sales100=opts.sales100, expected_sales=count + 10)
    started = time.monotonic()
    with temporary_server(opts.sync, opts.commit_delay_ms, native=opts.native, batch=not opts.no_batch,
                          profile=opts.profile, server_cpus=opts.server_cpus) as (base, db, secret, pid), contextlib.ExitStack() as scope:
        fixtures(db)
        clients = [
            scope.enter_context(httpx.Client(base_url=base, trust_env=False, timeout=40)) for _ in range(USERS)
        ]
        pool = scope.enter_context(ThreadPoolExecutor(max_workers=USERS))
        users = [{"username": f"qa{i:03}", "password": secret} for i in range(USERS)]
        login = burst(pid, pool, clients, "login", [("login", u) for u in users])
        check(
            all(
                status == 200 and data.get("username") == users[i]["username"]
                for i, (status, data) in enumerate(login)
            ),
            "登录异常",
        )
        check(len({d["token"] for _, d in login}) == USERS, "登录令牌重复")
        for c, (_, data) in zip(clients, login):
            c.headers["Authorization"] = "Bearer " + data["token"]
        warmup(clients[0], scale)
        numbers = []
        snapshots = 0
        for r in range(1, ROUNDS + 1):
            for writes in (0, 20):
                tasks = [
                    ("sale", order(f"{r}-{i}", False)) if i < writes else (READS[i % 10], None)
                    for i in range(USERS)
                ]
                rows = burst(pid, pool, clients, f"round{r}-read{USERS - writes}-write{writes}", tasks)
                check(all(s == 200 for s, _ in rows), "并发业务请求未全部成功")
                mismatches = 0
                for (url, _), (status, data) in zip(tasks, rows):
                    if url == "sale":
                        check(money(data["total"]) == D("17.260000001"), "销售单金额不符")
                        numbers.append(data["num"])
                    elif url == "dashboard2":
                        k = money(data["month_sale"]) / D("17.260000001")
                        if (
                            money(data["today_sale"]) != money(data["month_sale"])
                            or money(data["gross"]) != k * D("10.0400000004")
                            or money(data["receivable"]) != k * D("16.1400000009")
                        ):
                            mismatches += 1
                if mismatches:
                    snapshots += mismatches
                    output(warning="同一看板内读到了不同提交时点", count=mismatches)
            validate(clients[0], db, numbers, r * 20, scale=scale)
        if opts.sales100:
            rows = burst(pid, pool, clients, "sales100", [("sale", order(f"S{i}", False)) for i in range(USERS)])
            check(all(s == 200 and money(d["total"]) == D("17.260000001") for s, d in rows), "100 笔开单未全部成功")
            numbers.extend(d["num"] for _, d in rows)
            validate(clients[0], db, numbers, ROUNDS * 20 + 100, scale=scale)
        for cycle in range(opts.cycles):
            extra_mix(pid, pool, clients, numbers, cycle)
            validate(clients[0], db, numbers, count - (opts.cycles - cycle - 1) * 20, scale=scale)
        race = burst(pid, pool, clients, "race", [("sale", order(f"R{i}", True)) for i in range(USERS)])
        check(
            sum(s == 200 for s, _ in race) == 10
            and sum(s == 400 and "库存不足" in d.get("detail", "") for s, d in race) == 90,
            "限量竞争异常",
        )
        numbers.extend(d["num"] for s, d in race if s == 200)
        validate(clients[0], db, numbers, count, 10, scale)
        check(snapshots == 0, "看板内存在不同提交时点的数据")
        health = api(clients[0], "health")
        output(native=health.get("native"), bill_writer=health.get("bill_writer"), snapshots=health.get("snapshots"),
               capacity=health.get("capacity"))
        admission = health.get("admission")
        if admission:
            check(not admission["queue_full_total"] and not admission["queue_timeout_total"], "测试出现排队失败")
            output(admission=admission)
        output(complete=True, duration_s=round(time.monotonic() - started, 3), **metrics(pid))


if __name__ == "__main__":
    main()
