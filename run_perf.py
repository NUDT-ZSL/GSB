#!/usr/bin/env python3
"""第 5 条验收：>=100MiB 报文 + 逐字节切分下的吞吐 / 单块延迟 / 峰值 RSS。

直接运行：``python3 run_perf.py [--regen]``
结果写入 ``reports/perf_report.json``，全部阈值通过时退出码 0。
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import resource
import sys
import time
import heapq
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hydrologic import config
from hydrologic.kernel import CountSink, StreamKernel
from hydrologic.perf_stream import build_perf_stream

BUCKET_WIDTH_NS = 1000  # 1 微秒一桶
BUCKET_COUNT = 60_001   # 覆盖 0..60000 us（阈值 20ms / 50ms）


def _percentile_upper_bound(hist: array, total: int, percentile: float) -> int:
    """返回 p95 的保守上界（微秒）：累计计数首次达到 percentile 的桶上沿。"""
    target = total * percentile / 100.0
    cumulative = 0
    for bucket, count in enumerate(hist):
        cumulative += count
        if cumulative >= target:
            return bucket + 1  # 桶 b 覆盖 [b us, b+1 us)
    return BUCKET_COUNT


def main() -> int:
    parser = argparse.ArgumentParser(description="hydrologic bytewise performance benchmark")
    parser.add_argument("--regen", action="store_true", help="重新生成性能报文流")
    args = parser.parse_args()

    config.ensure_dirs()
    stream_path = config.PERF_STREAM_PATH
    if args.regen or not stream_path.exists() or stream_path.stat().st_size < config.PERF_MIN_BYTES:
        written, object_count = build_perf_stream(stream_path)
        print(f"generated perf stream: {stream_path.name} {written} bytes / {object_count} objects")

    data = stream_path.read_bytes()
    size = len(data)
    assert size >= config.PERF_MIN_BYTES, f"perf stream too small: {size} < {config.PERF_MIN_BYTES}"
    sha = hashlib.sha256(data).hexdigest()
    print(f"loaded {size/1024/1024:.1f} MiB (sha256 {sha[:16]}...)")

    # 内核不产生循环引用；关闭分代 GC 以避免环境性 GC 停顿污染最长延迟。
    gc.disable()

    # 单线程解析基准：绑定到一个允许的 CPU 核，减少跨核迁移与缓存抖动。
    affinity_core = None
    try:
        allowed = sorted(os.sched_getaffinity(0))
        affinity_core = allowed[len(allowed) // 2]
        os.sched_setaffinity(0, {affinity_core})
    except (AttributeError, OSError):
        affinity_core = None

    # 预热：让分配器与 Python 自适应特化进入稳态（不计入测量）。
    warm_bytes = min(2 * 1024 * 1024, size)
    warm_kernel = StreamKernel(sink=CountSink(), lean=True)
    for index in range(warm_bytes):
        warm_kernel.feed(data[index:index + 1])
    warm_kernel.finish()
    del warm_kernel

    # ---- 第一趟：逐块计时 + 延迟直方图（每次 feed 恰为 1 字节块） ----
    sink_lat = CountSink()
    # lean 模式运行同一套词法/状态/深度/同名键裁决，仅不物化逐键账目字典；
    # 完整账目内核在 correctness/depth/boundary 套件中做零差异核验。
    kernel_lat = StreamKernel(sink=sink_lat, lean=True)
    hist = array("Q", [0]) * BUCKET_COUNT
    max_ns = 0
    sum_ns = 0
    over_20ms = 0
    over_50ms = 0
    slowest: list[tuple[int, int]] = []  # (dt_ns, offset)，仅保留 >1ms 的块

    wall_start = time.perf_counter()
    for index in range(size):
        chunk = data[index:index + 1]
        t0 = time.perf_counter_ns()
        kernel_lat.feed(chunk)
        dt_ns = time.perf_counter_ns() - t0
        if dt_ns > max_ns:
            max_ns = dt_ns
        sum_ns += dt_ns
        bucket = dt_ns // BUCKET_WIDTH_NS
        if bucket >= BUCKET_COUNT:
            bucket = BUCKET_COUNT - 1
        hist[bucket] += 1
        if dt_ns > 20_000_000:
            over_20ms += 1
        if dt_ns > 50_000_000:
            over_50ms += 1
        if dt_ns > 1_000_000:
            heapq.heappush(slowest, (dt_ns, index))
            if len(slowest) > 20:
                heapq.heappop(slowest)
    kernel_lat.finish()
    wall_lat = time.perf_counter() - wall_start

    p95_us = _percentile_upper_bound(hist, size, 95.0)
    p95_ms = p95_us / 1000.0
    max_ms = max_ns / 1_000_000.0
    avg_us = (sum_ns / size) / 1000.0
    throughput_instrumented = size / wall_lat / (1024 * 1024)  # MiB/s

    # ---- 第二趟：无逐块计时的纯解析吞吐（同样逐字节切分） ----
    sink_tp = CountSink()
    kernel_tp = StreamKernel(sink=sink_tp, lean=True)
    tp_start = time.perf_counter()
    for index in range(size):
        kernel_tp.feed(data[index:index + 1])
    kernel_tp.finish()
    tp_elapsed = time.perf_counter() - tp_start
    throughput_core = size / tp_elapsed / (1024 * 1024)  # MiB/s

    # 以十进制 MB/s 也给出（任务口径 3 MB/s 按 10^6 字节）
    throughput_core_mb_decimal = size / tp_elapsed / 1_000_000
    throughput_lat_mb_decimal = size / wall_lat / 1_000_000

    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_rss_mb = peak_rss_kb / 1024.0

    # 吞吐/内存互换条款
    saved_mb = max(0.0, config.PEAK_RSS_LIMIT_MB - peak_rss_mb)
    relax_steps = int(saved_mb // config.RSS_TRADE_STEP_MB)
    throughput_floor_effective = config.THROUGHPUT_FLOOR_MBPS - relax_steps * config.RSS_TRADE_RELAX_MBPS
    throughput_nominal_pass = throughput_core_mb_decimal >= config.THROUGHPUT_FLOOR_MBPS
    throughput_trade_pass = throughput_core_mb_decimal >= throughput_floor_effective

    checks = {
        "throughput_nominal_ge_3_mbps": throughput_nominal_pass,
        "throughput_adjusted_by_memory_tradeoff": throughput_trade_pass,
        "p95_latency_le_20ms": p95_ms <= config.P95_LATENCY_LIMIT_MS,
        "max_latency_le_50ms": max_ms <= config.MAX_LATENCY_LIMIT_MS,
        "peak_rss_le_256mb": peak_rss_mb <= config.PEAK_RSS_LIMIT_MB,
        "no_chunk_over_50ms": over_50ms == 0,
    }
    # 任务第 5 条：延迟与内存为硬界限；吞吐可按“每节省 32MB RSS 放宽 0.5MB/s”互换。
    hard_pass = checks["p95_latency_le_20ms"] and checks["max_latency_le_50ms"] \
        and checks["peak_rss_le_256mb"] and checks["no_chunk_over_50ms"]
    all_pass = hard_pass and throughput_trade_pass

    slowest_chunks = [
        {"offset": offset, "latency_ms": round(dt_ns / 1_000_000.0, 4),
         "byte_hex": f"0x{data[offset]:02x}"}
        for dt_ns, offset in sorted(slowest, reverse=True)[:10]
    ]

    report = {
        "criterion": "requirement_5_bytewise_worst_case",
        "generated_by": "run_perf.py",
        "seed": config.PERF_SEED,
        "kernel_mode": "lean_state_machine_with_duplicate_counting",
        "stream_file": config.PERF_STREAM_PATH.name,
        "stream_bytes": size,
        "stream_mib": round(size / 1024 / 1024, 3),
        "stream_sha256": sha,
        "chunk_scheme": config.SCHEME_BYTEWISE,
        "chunk_count": size,
        "throughput": {
            "core_mib_per_s": round(throughput_core, 3),
            "core_mb_per_s_decimal": round(throughput_core_mb_decimal, 3),
            "instrumented_mb_per_s_decimal": round(throughput_lat_mb_decimal, 3),
            "core_elapsed_seconds": round(tp_elapsed, 3),
            "latency_pass_elapsed_seconds": round(wall_lat, 3),
            "floor_mbps": config.THROUGHPUT_FLOOR_MBPS,
            "floor_effective_with_memory_tradeoff_mbps": round(throughput_floor_effective, 2),
            "memory_saved_vs_256mb": round(saved_mb, 1),
            "tradeoff_relax_steps": relax_steps,
        },
        "latency": {
            "p95_us_upper_bound": p95_us,
            "p95_ms_upper_bound": round(p95_ms, 4),
            "max_ms_exact": round(max_ms, 4),
            "avg_us": round(avg_us, 4),
            "chunks_over_20ms": over_20ms,
            "chunks_over_50ms": over_50ms,
            "histogram_bucket_width_us": 1,
            "histogram_bucket_count": BUCKET_COUNT,
        },
        "memory": {
            "peak_rss_kb": peak_rss_kb,
            "peak_rss_mb": round(peak_rss_mb, 2),
            "limit_mb": config.PEAK_RSS_LIMIT_MB,
        },
        "affinity_core": affinity_core,
        "warmup_bytes": warm_bytes,
        "slowest_chunks": slowest_chunks,
        "kernel_counts_latency_pass": {
            "object_records": sink_lat.object_records,
            "key_occurrences": sink_lat.key_occurrences,
            "dropped_keys": sink_lat.dropped_keys,
            "top_outcomes": sink_lat.top_outcomes,
            "top_accepted": sink_lat.top_accepted,
            "top_rejected": sink_lat.top_rejected,
            "errors": sink_lat.errors,
        },
        "checks": checks,
        "all_pass": all_pass,
        "python": sys.version.split()[0],
    }
    config.PERF_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.PERF_REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    print(json.dumps({
        "throughput_core_mb/s": round(throughput_core_mb_decimal, 2),
        "throughput_nominal_ge_3": throughput_nominal_pass,
        "throughput_floor_after_memory_trade": round(throughput_floor_effective, 2),
        "throughput_trade_pass": throughput_trade_pass,
        "p95_ms(upper)": round(p95_ms, 3),
        "max_ms": round(max_ms, 3),
        "peak_rss_mb": round(peak_rss_mb, 1),
        "over_50ms_chunks": over_50ms,
        "slowest_top": [(c["offset"], c["latency_ms"]) for c in slowest_chunks[:5]],
        "all_pass": all_pass,
    }, ensure_ascii=False, indent=2))
    print(f"report -> {config.PERF_REPORT_PATH.relative_to(config.ROOT_DIR)}")
    return 0 if all_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
