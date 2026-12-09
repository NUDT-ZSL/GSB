#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def repository_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_manifest_bytes(manifest: Path, root: Path) -> int:
    total = 0
    with manifest.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            row = json.loads(line)
            path = Path(row["path"])
            if not path.is_absolute():
                path = root / path
            total += path.stat().st_size
    return total


def run_process(command: list[str], cwd: Path) -> dict[str, float | int]:
    started = time.perf_counter()
    runner = repository_root() / "build" / "measure-runner"
    process = subprocess.run(
        [str(runner), *command],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    elapsed = time.perf_counter() - started
    if process.returncode != 0:
        raise RuntimeError(
            f"measurement runner failed rc={process.returncode}: {' '.join(command)}\n"
            f"stdout={process.stdout}\nstderr={process.stderr}"
        )
    measured = json.loads(process.stdout.strip().splitlines()[-1])
    return {
        "elapsed_s": float(measured["elapsed_ms"]) / 1000.0,
        "max_rss_kb": int(measured["max_rss_kb"]),
        "python_wrapper_wall_s": elapsed,
    }


def nearest_rank_percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile * len(ordered)))
    return ordered[rank - 1]


def summarize_samples(samples: list[dict[str, float | int]], total_bytes: int, runs: int) -> dict[str, Any]:
    latencies = [float(sample["elapsed_s"]) for sample in samples]
    rss = [int(sample["max_rss_kb"]) for sample in samples]
    throughputs = [total_bytes / latency for latency in latencies]
    total_latency = sum(latencies)
    return {
        "runs": len(samples),
        "total_bytes": total_bytes,
        "latency_s": {
            "min": min(latencies),
            "median": statistics.median(latencies),
            "mean": statistics.fmean(latencies),
            "p95_nearest_rank": nearest_rank_percentile(latencies, 0.95),
            "max": max(latencies),
            "stdev": statistics.pstdev(latencies),
            "cv": statistics.pstdev(latencies) / statistics.fmean(latencies),
            "first_two_fluctuation": (
                abs(latencies[0] - latencies[1]) / (0.5 * (latencies[0] + latencies[1]))
                if len(latencies) >= 2
                else None
            ),
        },
        "throughput_bytes_per_s": {
            "median": statistics.median(throughputs),
            "aggregate": total_bytes * len(latencies) / total_latency,
            "min": min(throughputs),
            "max": max(throughputs),
        },
        "peak_rss_kb": {
            "max": max(rss),
            "median": statistics.median(rss),
            "samples": rss,
        },
        "samples": samples,
    }


def evaluate(kernel: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    speedup = kernel["throughput_bytes_per_s"]["aggregate"] / baseline["throughput_bytes_per_s"]["aggregate"]
    tail_ratio = kernel["latency_s"]["p95_nearest_rank"] / baseline["latency_s"]["median"]
    memory_ratio = kernel["peak_rss_kb"]["max"] / baseline["peak_rss_kb"]["max"]
    extra_speedup = max(0.0, speedup - 3.0)
    allowed_tail_ratio = min(1.6, 1.3 + 0.1 * (extra_speedup / 0.5))
    throughput_pass = speedup >= 3.0
    tail_pass = tail_ratio <= allowed_tail_ratio and tail_ratio <= 1.6
    memory_pass = memory_ratio <= 1.5
    fluctuation = kernel["latency_s"]["first_two_fluctuation"]
    latency_cv = kernel["latency_s"]["cv"]
    repeated_cv_pass = latency_cv <= 0.15
    return {
        "speedup_aggregate": speedup,
        "speedup_median_throughput": (
            kernel["throughput_bytes_per_s"]["median"] / baseline["throughput_bytes_per_s"]["median"]
        ),
        "tail_p95_to_baseline_median": tail_ratio,
        "allowed_tail_ratio": allowed_tail_ratio,
        "memory_peak_ratio": memory_ratio,
        "kernel_first_two_fluctuation": fluctuation,
        "kernel_latency_cv": latency_cv,
        "repeated_cv_pass": repeated_cv_pass,
        "dedicated_two_run_check": "tools/check_stability.py",
        "throughput_pass": throughput_pass,
        "tail_pass": tail_pass,
        "memory_pass": memory_pass,
        "pass": throughput_pass and tail_pass and memory_pass,
        "thresholds": {
            "minimum_speedup": 3.0,
            "base_tail_ratio": 1.3,
            "maximum_tail_ratio": 1.6,
            "memory_ratio_max": 1.5,
            "first_two_fluctuation_max": 0.15,
        },
    }


def main() -> int:
    root = repository_root()
    parser = argparse.ArgumentParser(description="Benchmark tilecheck kernel against sequential baseline")
    parser.add_argument("--root", default=str(root))
    parser.add_argument("--manifest", default="corpus/manifests/main-sorted.jsonl")
    parser.add_argument("--kernel", default="build/tilecheck")
    parser.add_argument("--baseline", default="build/tilecheck-baseline")
    parser.add_argument("--jobs", type=int, default=12)
    parser.add_argument("--runs", type=int, default=21)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--output", default="results/benchmark/benchmark.json")
    args = parser.parse_args()

    root_path = Path(args.root).resolve()
    manifest = Path(args.manifest)
    if not manifest.is_absolute():
        manifest = root_path / manifest
    kernel = Path(args.kernel)
    if not kernel.is_absolute():
        kernel = root_path / kernel
    baseline = Path(args.baseline)
    if not baseline.is_absolute():
        baseline = root_path / baseline
    output = Path(args.output)
    if not output.is_absolute():
        output = root_path / output
    output.parent.mkdir(parents=True, exist_ok=True)
    scratch = output.parent / "process-scratch"
    scratch.mkdir(parents=True, exist_ok=True)

    total_bytes = load_manifest_bytes(manifest, root_path)
    kernel_accounts = scratch / "kernel-accounts.jsonl"
    baseline_accounts = scratch / "baseline-accounts.jsonl"
    kernel_run_log = output.parent / "kernel-benchmark-runs.jsonl"

    kernel_command = [
        str(kernel), "check", "--manifest", str(manifest), "--root", str(root_path),
        "--accounts", str(kernel_accounts), "--run-log", str(kernel_run_log),
        "--batch-id", "benchmark-main", "--jobs", str(args.jobs),
    ]
    baseline_command = [
        str(baseline), "--manifest", str(manifest), "--root", str(root_path),
        "--accounts", str(baseline_accounts),
    ]

    for _ in range(args.warmup):
        run_process(kernel_command, root_path)
        run_process(baseline_command, root_path)

    kernel_samples: list[dict[str, float | int]] = []
    baseline_samples: list[dict[str, float | int]] = []
    for index in range(args.runs):
        kernel_samples.append(run_process(kernel_command, root_path))
        baseline_samples.append(run_process(baseline_command, root_path))
        print(
            f"run {index + 1:02d}/{args.runs}: "
            f"kernel={kernel_samples[-1]['elapsed_s']*1000:.3f}ms "
            f"rss={kernel_samples[-1]['max_rss_kb']}kB "
            f"baseline={baseline_samples[-1]['elapsed_s']*1000:.3f}ms "
            f"rss={baseline_samples[-1]['max_rss_kb']}kB",
            flush=True,
        )

    kernel_summary = summarize_samples(kernel_samples, total_bytes, args.runs)
    baseline_summary = summarize_samples(baseline_samples, total_bytes, args.runs)
    evaluation = evaluate(kernel_summary, baseline_summary)
    report = {
        "configuration": {
            "root": str(root_path),
            "manifest": str(manifest),
            "kernel": str(kernel),
            "baseline": str(baseline),
            "jobs": args.jobs,
            "runs_per_process": args.runs,
            "warmup": args.warmup,
            "submission_order": "manifest order; kernel and baseline use identical manifest",
        },
        "kernel": kernel_summary,
        "baseline": baseline_summary,
        "evaluation": evaluation,
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(evaluation, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"report written: {output}")
    return 0 if evaluation["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
