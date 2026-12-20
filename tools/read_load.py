"""Read aggregate results emitted by load_100.py. The file never contains session tokens."""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import median


def show_runtime(info, gate):
    capacity = info.get("capacity") or {}
    requested = info.get("requested_profile")
    if requested or capacity:
        profile = capacity.get("profile", "未报告")
        print(f"性能档位 {profile}，请求档位 {requested or '未记录'}。")
    cpus = info.get("server_cpus")
    if isinstance(cpus, list):
        print(f"临时服务可使用 {len(cpus)} 个逻辑 CPU。")
    if "cpus" in capacity and "memory_mib" in capacity:
        print(f"服务探测到 {capacity['cpus']} 个可用逻辑 CPU、{capacity['memory_mib']} MiB 内存。")
    ordinary = gate.get("ordinary_limit", capacity.get("ordinary_limit"))
    large = gate.get("large_limit", capacity.get("large_limit"))
    if ordinary is not None or large is not None:
        print(f"普通请求并发上限 {ordinary or '未记录'}，大型任务并发上限 {large or '未记录'}。")
    native = info.get("native") or {}
    if native:
        print(f"原生库{'已启用' if native.get('library') else '未启用'}，"
              f"SQLite 原生计算{'已启用' if native.get('sqlite') else '未启用'}。")
    writer = info.get("bill_writer") or {}
    if writer.get("enabled"):
        print(f"购销合批已启用，共提交 {writer.get('commits_total', 0)} 次，"
              f"成功 {writer.get('committed_total', 0)} 单（含预热采购），单批最多 {writer.get('largest_batch', 0)} 单。")
    elif writer:
        print("购销合批未启用。")
    cache = info.get("snapshots") or {}
    if cache:
        print(f"查询缓存命中 {cache.get('hits_total', 0)} 次，合并等待 {cache.get('joined_total', 0)} 次，"
              f"未命中 {cache.get('misses_total', 0)} 次，当前保留 {cache.get('entries', 0)} 条。")


def report(path):
    labels = {
        "login": "100 人登录",
        "read100-write0": "100 人查询",
        "read80-write20": "80 人查询、20 人销售",
        "sales100": "100 人开单（库存充足）",
        "60read-20sale-15report-5xlsx": "查询、销售、报表和 Excel 混合",
        "race": "100 人争抢 10 份库存",
    }
    times = defaultdict(list)
    result, last, gate, info = {}, {}, {}, {}
    total = accepted = refused = 0
    with Path(path).open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue  # 安装依赖时 pip 的输出也会写入日志。
            if not isinstance(row, dict):
                continue
            for key in ("requested_profile", "server_cpus", "capacity", "native", "bill_writer", "snapshots"):
                if isinstance(row.get(key), dict) or (key in ("requested_profile", "server_cpus") and row.get(key)):
                    info[key] = row[key]
            if "phase" in row:
                key = re.sub(r"^round[0-9]+-", "", row["phase"])
                times[key].append(row["latency"]["p95_ms"])
                accepted += row["http"].get("200", 0)
                if key == "race":
                    refused += row["http"].get("400", 0)
                total += sum(row["http"].values())
            if "verified_invoices" in row:
                last = row
            if isinstance(row.get("admission"), dict):
                gate = row["admission"]
            result = row
    if not (result.get("complete") and last.get("health") == "ok" and total == accepted + refused and refused == 90):
        raise SystemExit("本次测试未完整通过，请查看日志中的错误。")
    print(f"自测通过。共 {total} 次计时请求，成功 {accepted} 次，库存不足正常拦截 {refused} 次。")
    print(f"已对账 {last['verified_invoices']} 笔销售单、{last['lines']} 行明细。")
    show_runtime(info, gate)
    print("\n各场景 P95 耗时（每批 100 个请求，第 95 个完成所需的时长，多批取中位数）")
    for key, values in times.items():
        print(f"  {labels.get(key, key)}    {median(values):,.0f} 毫秒")
    if gate:
        print(f"\n同时执行峰值 {gate['peak_active']}，排队峰值 {gate['peak_waiting']}，"
              f"排队超时 {gate['queue_timeout_total']}，队列满 {gate['queue_full_total']}。")
    if result.get("peak_rss_mib"):
        print(f"服务进程峰值内存 {result['peak_rss_mib']:.1f} MiB，不含操作系统及测试客户端。")
    print("临时库测试只反映短时表现。正式上线前还要用业务副本验证真实负载。")


if __name__ == "__main__":
    report(sys.argv[1])
