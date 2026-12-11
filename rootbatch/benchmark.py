"""资源测量：同一输入与配置下，打包批算 vs 逐条顺序前向。

计时口径（两侧一致，均不含文件解析与 CSV 落盘）：
- ``packed``：去重 + 规范打包 + 逐窗口 Torch 掩码批算 + 结果汇集；
- ``sequential``：对规范唯一序列逐条调用同一 Torch 判别器（每条一次前向）。

每个计时块重复 ``iters`` 次整批处理，报每轮中位数；进程峰值 RSS 取
``resource.getrusage(RUSAGE_SELF).ru_maxrss``（Linux 单位 KiB）。
"""

from __future__ import annotations

import json
import platform
import resource
import time
from pathlib import Path
from typing import Any

from . import FORMATS
from .bundle import load_bundle
from .model import TorchDiscriminator
from .packing import pack_batch
from .schema import load_sequences


def current_rss_mib() -> float:
    """返回本基准进程的峰值常驻内存（MiB）。

    Linux 下优先读 ``/proc/self/status`` 的 ``VmHWM``：它描述当前内存映射
    （``exec`` 后的基准解释器）的峰值 RSS；而 ``getrusage(RUSAGE_SELF)`` 的
    ``ru_maxrss`` 在 ``subprocess`` fork+exec 场景下可能继承父进程 fork 前的
    高水位，导致验收父进程较重时子进程 RSS 被高估。非 Linux 回退到 ru_maxrss。
    """
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                return float(line.split()[1]) / 1024.0  # kB -> MiB
    except OSError:
        pass
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def ru_maxrss_mib() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return 0.5 * (ordered[middle - 1] + ordered[middle])


def run_benchmark(
    sequences_path: str | Path,
    bundle_path: str | Path,
    *,
    budget: int = 192,
    pad_value: float = 0.0,
    rounds: int = 5,
    iters: int = 10,
    warmup: int = 1,
    threads: int = 4,
) -> dict[str, Any]:
    import numpy as np
    import torch

    raw_records = load_sequences(sequences_path)
    bundle = load_bundle(bundle_path)
    discriminator = TorchDiscriminator(bundle, threads=threads)

    def packed_once() -> float:
        started = time.perf_counter()
        plan = pack_batch(raw_records, budget=budget, max_windows=0, pack_order="canonical")
        for window in plan.windows:
            discriminator.discriminate(window.records, pad_value=pad_value)
        deferred = [
            record for record in plan.unique_records
            if plan.assignments[record.sequence_id].status == "DEFERRED_REWINDOW"
        ]
        if deferred:
            discriminator.discriminate(deferred, pad_value=pad_value)
        return time.perf_counter() - started

    canonical_plan = pack_batch(raw_records, budget=budget)
    unique_records = canonical_plan.unique_records

    def sequential_once() -> float:
        started = time.perf_counter()
        for record in unique_records:
            discriminator.discriminate([record], pad_value=pad_value)
        return time.perf_counter() - started

    for _ in range(warmup):
        packed_once()
        sequential_once()

    # 交替测量两种模式的计时块，使它们经历相同的机器负载时段，
    # 避免整机争用时两种模式采样窗口不同导致倍数失真。
    packed_per_call: list[float] = []
    sequential_per_call: list[float] = []
    for round_index in range(rounds):
        if round_index % 2 == 0:
            first, second = packed_once, sequential_once
        else:
            first, second = sequential_once, packed_once
        started = time.perf_counter()
        for _ in range(iters):
            first()
        first_seconds = (time.perf_counter() - started) / iters
        started = time.perf_counter()
        for _ in range(iters):
            second()
        second_seconds = (time.perf_counter() - started) / iters
        if round_index % 2 == 0:
            packed_per_call.append(first_seconds)
            sequential_per_call.append(second_seconds)
        else:
            sequential_per_call.append(first_seconds)
            packed_per_call.append(second_seconds)

    packed_median = _median(packed_per_call)
    sequential_median = _median(sequential_per_call)
    ratio = packed_median / sequential_median if sequential_median > 0 else float("inf")
    rss_mib = current_rss_mib()

    return {
        "format": FORMATS["benchmark"],
        "sequences_path": str(sequences_path),
        "bundle_path": str(bundle_path),
        "config": {
            "budget": budget,
            "pad_value": pad_value,
            "rounds": rounds,
            "iters_per_block": iters,
            "warmup": warmup,
            "threads": threads,
            "unique_sequence_count": len(unique_records),
            "raw_report_count": len(raw_records),
            "window_count_at_budget": len(canonical_plan.windows),
        },
        "packed_seconds_per_call_blocks": packed_per_call,
        "sequential_seconds_per_call_blocks": sequential_per_call,
        "packed_median_seconds": packed_median,
        "sequential_median_seconds": sequential_median,
        "time_ratio_packed_over_sequential": ratio,
        "packed_min_seconds": min(packed_per_call),
        "sequential_min_seconds": min(sequential_per_call),
        "ratio_min_block": min(packed_per_call) / max(min(sequential_per_call), 1e-12),
        "process_max_rss_mib": rss_mib,
        "ru_maxrss_inherited_mib": ru_maxrss_mib(),
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "numpy": np.__version__,
            "machine": platform.machine(),
            "cpu_count": __import__("os").cpu_count(),
        },
    }


def write_benchmark_report(report: dict[str, Any], out_path: str | Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path
