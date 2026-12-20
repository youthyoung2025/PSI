"""Reproducible Linux x86-64 benchmark. Requires g++, Go, Python 3.11+ and taskset."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
from statistics import median
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
SCALE = 10**10
SEED = 280


def execute(*args):
    return subprocess.check_output(args, cwd=HERE, timeout=120)


def generate(path, count):
    rng = random.Random(SEED)
    packed = bytearray(count * 16)
    expected = bytearray(count * 16)
    total_amount = total_qty = negatives = 0
    low, high = -(1 << 63), (1 << 63) - 1
    edges = [low, high, -1, 1, 0, SCALE, -SCALE, SCALE - 1, SCALE + 1]
    for i in range(count):
        if i < len(edges)**2:
            qty, price = edges[i // len(edges)], edges[i % len(edges)]
        else:
            qty = rng.randrange(1, 100 * SCALE)
            if rng.randrange(8) == 0:
                qty = -qty
            price = rng.randrange(1, 500 * SCALE)
        struct.pack_into("<qq", packed, i * 16, qty, price)
        product = qty * price
        amount = abs(product) // SCALE
        if product < 0:
            amount = -amount
            negatives += 1
        total_qty += qty
        total_amount += amount
        expected[i*16:i*16+16] = amount.to_bytes(16, "little", signed=True)
    path.write_bytes(packed)
    return expected, dict(rows=count, negative_products=negatives, seed=SEED,
                          input_sha256=hashlib.sha256(packed).hexdigest(),
                          output_sha256=hashlib.sha256(expected).hexdigest(),
                          scaled_qty=total_qty, scaled_amount=total_amount)


def run(folder, count, cpus):
    bins = {"C++20": folder / "batch_cpp", "Go": folder / "batch_go"}
    data = folder / "input"
    os.environ.update(CGO_ENABLED="0", GOAMD64="v1", GOTOOLCHAIN="local", GOPROXY="off")
    mask = ",".join(map(str, cpus))
    execute("taskset", "-c", mask, "g++", "-O3", "-std=c++20", "-static", "-pthread", "-s",
            "batch.cpp", "-o", bins["C++20"])
    execute("taskset", "-c", mask, "go", "build", "-trimpath", "-buildvcs=false", "-ldflags=-s -w",
            "-o", bins["Go"], "batch.go")
    expected, info = generate(data, count)
    totals = [info["scaled_qty"], info["scaled_amount"]]
    cpu = next((s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                if s.startswith("model name")), "")
    info.update(system=platform.system(), arch=platform.machine(), cpu=cpu, cpus=cpus,
                cpp=execute("g++", "--version").decode().splitlines()[0],
                go=execute("go", "version").decode().strip(),
                static_bytes={k: path.stat().st_size for k, path in bins.items()}, timings={})
    for name, binary in bins.items():
        if execute("taskset", "-c", mask, binary, data, "1", "0") != expected:
            raise ValueError(name + " per-line mismatch")
    for k in (1, 4):
        times = {name: [] for name in bins}
        # Eight paired starts, alternating order. Two warm-ups followed by
        # five recorded runs per binary. Include dispatch and final reduction.
        for pair in range(8):
            for name in (list(bins) if pair % 2 == 0 else list(reversed(bins))):
                result = execute("taskset", "-c", ",".join(map(str, cpus[:k])), bins[name],
                                 data, str(k), "5").decode().splitlines()
                if len(result) != 7:
                    raise ValueError("missing rounds")
                for index, line in enumerate(result):
                    ns, qty, amount = line.split()
                    actual = [int.from_bytes(bytes.fromhex(x), "big", signed=True) for x in (qty, amount)]
                    if actual != totals:
                        raise ValueError((name, actual, totals))
                    if index >= 2:
                        times[name].append(int(ns))
        info["timings"][k] = {name: dict(median_ms=median(ns) / 1e6, million_rows_s=count * 1000 / median(ns),
                                         rounds_ns=ns) for name, ns in times.items()}
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1_000_000)
    parser.add_argument("--cpus", default=",".join(map(str, sorted(os.sched_getaffinity(0))[:4])))
    args = parser.parse_args()
    cpus = [int(c) for c in args.cpus.split(",")]
    if not 81 <= args.rows <= 10_000_000 or len(cpus) != 4 or len(set(cpus)) != 4:
        parser.error("pass four distinct CPU IDs and between 81 and 10000000 rows")
    os.sched_setaffinity(0, cpus)
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp), args.rows, cpus), indent=2))
