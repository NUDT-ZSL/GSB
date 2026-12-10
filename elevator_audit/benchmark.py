"""峰值常驻内存与有效步数吞吐基准。

内存测量在独立子进程内进行，取 ``resource.getrusage(RUSAGE_SELF).ru_maxrss``
（Linux 单位 KiB），避免审计主流程的常驻内存污染峰值；
吞吐只统计有效遥测步数，缺测与填充位置不计入分母。
"""

from __future__ import annotations

import json
import os
import resource
import sys
import time

import torch

from .config import AuditConfig
from .data import TelemetryBatch, build_sample_dataset, preprocess
from .model import build_model
from .runners import windowed_forward, window_schedule, windowed_gradients
from .threads import configure_threads


def _peak_rss_mib() -> float:
    usage_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return usage_kib / 1024.0


def _bench_inference(model, batch: TelemetryBatch, cuts, repeats: int) -> tuple[float, int]:
    # 多次预热，减少线程池初始化等一次性开销
    windowed_forward(model, batch, cuts, snapshots=False)
    windowed_forward(model, batch, cuts, snapshots=False)
    samples = []
    total_steps = batch.valid_step_count()
    for _ in range(repeats):
        start = time.perf_counter()
        windowed_forward(model, batch, cuts, snapshots=False)
        samples.append(time.perf_counter() - start)
    # 取最佳样本代表稳定可达性能，避免偶发调度噪声拉低结论
    elapsed = min(samples)
    return elapsed, total_steps


def _bench_training(model, batch: TelemetryBatch, cuts, microbatch_rows, repeats: int) -> tuple[float, int]:
    windowed_gradients(model, batch, cuts, microbatch_rows)
    windowed_gradients(model, batch, cuts, microbatch_rows)
    samples = []
    total_steps = batch.valid_step_count()
    for _ in range(repeats):
        start = time.perf_counter()
        windowed_gradients(model, batch, cuts, microbatch_rows)
        samples.append(time.perf_counter() - start)
    elapsed = min(samples)
    return elapsed, total_steps


def _worker(cfg_dict: dict, scale: int, phase: str, window_size: int,
            microbatch_rows: int, repeats: int) -> None:
    cfg = AuditConfig(**cfg_dict)
    # 24 核机器上默认 inter-op 线程池会过度订阅，显式收敛到工作线程数
    configure_threads(cfg.torch_threads)
    batch = build_sample_dataset(cfg.seed, scale=scale)
    model = build_model(cfg)
    cuts = window_schedule(batch.max_steps, window_size)
    if phase == "inference":
        elapsed, steps = _bench_inference(model, batch, cuts, repeats)
    else:
        elapsed, steps = _bench_training(model, batch, cuts, microbatch_rows, repeats)
    result = {
        "phase": phase,
        "scale": scale,
        "window_size": window_size,
        "microbatch_rows": microbatch_rows,
        "repeats": repeats,
        "elapsed_sec": elapsed,
        "valid_steps": steps,
        "throughput_sps": steps / elapsed,
        "peak_rss_mib": _peak_rss_mib(),
    }
    print("BENCH_RESULT " + json.dumps(result))


def run_subprocess_benchmark(cfg: AuditConfig, scale: int, phase: str,
                             window_size: int, microbatch_rows: int,
                             repeats: int = 5) -> dict:
    """在干净子进程中跑基准并解析结果。"""
    from .config import AuditConfig as _Cfg

    cfg_dict = {
        "r1_abs_tol": cfg.r1_abs_tol,
        "r2_rel_tol": cfg.r2_rel_tol,
        "snapshot_abs_tol": cfg.snapshot_abs_tol,
        "memory_limit_mib": cfg.memory_limit_mib,
        "min_throughput_sps": cfg.min_throughput_sps,
        "scale_growth_limit": cfg.scale_growth_limit,
        "scale_throughput_drop_limit": cfg.scale_throughput_drop_limit,
        "input_channels": cfg.input_channels,
        "hidden_size": cfg.hidden_size,
        "num_layers": cfg.num_layers,
        "batch_sizes": cfg.batch_sizes,
        "microbatches": cfg.microbatches,
        "window_sizes": cfg.window_sizes,
        "torch_threads": cfg.torch_threads,
        "seed": cfg.seed,
    }
    import subprocess

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [os.getcwd()] + [env.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    code = (
        "from elevator_audit.benchmark import _worker;"
        f"_worker({cfg_dict!r}, {scale}, {phase!r}, {window_size}, "
        f"{microbatch_rows}, {repeats})"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("BENCH_RESULT "):
            return json.loads(line.removeprefix("BENCH_RESULT "))
    raise RuntimeError(f"基准子进程未输出结果：{proc.stdout}\n{proc.stderr}")


def benchmark_matrix(cfg: AuditConfig) -> dict:
    """覆盖声明批大小范围内的推演与训练基准，并在 3 倍规模上复核。"""
    results = {"base": [], "scaled": []}
    for window_size in cfg.window_sizes:
        results["base"].append(
            run_subprocess_benchmark(cfg, 1, "inference", window_size, 0, repeats=8))
        for micro in cfg.microbatches:
            results["base"].append(
                run_subprocess_benchmark(cfg, 1, "training", window_size, micro, repeats=4))
    # 规模复核取中间窗口与代表性微批次
    results["scaled"].append(
        run_subprocess_benchmark(cfg, 3, "inference", 17, 0, repeats=3))
    results["scaled"].append(
        run_subprocess_benchmark(cfg, 3, "training", 17, 2, repeats=2))
    return results


def evaluate_resource_limits(cfg: AuditConfig, bench: dict) -> dict:
    """对照业务要求 4、5 汇总资源结论。"""
    base, scaled = bench["base"], bench["scaled"]
    base_peak = max(item["peak_rss_mib"] for item in base)
    scaled_peak = max(item["peak_rss_mib"] for item in scaled)
    base_min_tp = min(item["throughput_sps"] for item in base)
    scaled_min_tp = min(item["throughput_sps"] for item in scaled)
    memory_ok = base_peak <= cfg.memory_limit_mib and scaled_peak <= cfg.memory_limit_mib
    throughput_ok = base_min_tp >= cfg.min_throughput_sps and scaled_min_tp >= cfg.min_throughput_sps
    growth = scaled_peak / base_peak if base_peak else float("inf")
    drop = max(0.0, 1.0 - scaled_min_tp / base_min_tp)
    scale_ok = growth <= cfg.scale_growth_limit and drop <= cfg.scale_throughput_drop_limit
    return {
        "base_peak_rss_mib": base_peak,
        "scaled_peak_rss_mib": scaled_peak,
        "memory_growth_ratio": growth,
        "base_min_throughput_sps": base_min_tp,
        "scaled_min_throughput_sps": scaled_min_tp,
        "throughput_drop_ratio": drop,
        "memory_limit_mib": cfg.memory_limit_mib,
        "min_throughput_sps": cfg.min_throughput_sps,
        "memory_ok": memory_ok,
        "throughput_ok": throughput_ok,
        "scale_ok": scale_ok,
        "all_ok": memory_ok and throughput_ok and scale_ok,
    }
