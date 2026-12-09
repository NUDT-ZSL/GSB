#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def run_once(kernel: Path, manifest: str, jobs: int, accounts: Path) -> dict[str, float]:
    command = [
        str(kernel), "check", "--manifest", manifest, "--root", str(ROOT),
        "--accounts", str(accounts), "--batch-id", "stability", "--jobs", str(jobs),
    ]
    started = time.perf_counter()
    process = subprocess.run(command, cwd=ROOT, text=True, capture_output=True)
    wall_ms = (time.perf_counter() - started) * 1000.0
    if process.returncode != 0:
        print(process.stdout)
        print(process.stderr, file=sys.stderr)
        raise SystemExit(process.returncode)
    summary = json.loads(process.stdout)
    return {"wall_ms": wall_ms, "kernel_elapsed_ms": float(summary["elapsed_ms"])}


def relative_change(first: float, second: float) -> float:
    return abs(second - first) / (0.5 * (first + second))


def main() -> int:
    parser = argparse.ArgumentParser(description="Check repeated batch duration stability")
    parser.add_argument("--manifest", default="corpus/manifests/main-sorted.jsonl")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--warmup", type=int, default=3)
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--threshold", type=float, default=0.15)
    parser.add_argument("--output", default="results/benchmark/stability.json")
    args = parser.parse_args()

    kernel = ROOT / "build" / "tilecheck"
    if not kernel.exists():
        print("kernel missing; run scripts/build.sh first", file=sys.stderr)
        return 2
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    accounts = output.parent / "process-scratch" / "stability-accounts.jsonl"
    accounts.parent.mkdir(parents=True, exist_ok=True)

    for _ in range(args.warmup):
        run_once(kernel, args.manifest, args.jobs, accounts)

    samples = [run_once(kernel, args.manifest, args.jobs, accounts) for _ in range(args.samples)]
    wall = [sample["wall_ms"] for sample in samples]
    internal = [sample["kernel_elapsed_ms"] for sample in samples]
    first_two_wall = relative_change(wall[0], wall[1])
    first_two_internal = relative_change(internal[0], internal[1])
    adjacent_wall = max(relative_change(left, right) for left, right in zip(wall, wall[1:]))
    adjacent_internal = max(
        relative_change(left, right) for left, right in zip(internal, internal[1:])
    )
    cv_wall = statistics.pstdev(wall) / statistics.fmean(wall)
    report = {
        "configuration": {"manifest": args.manifest, "jobs": args.jobs, "warmup": args.warmup, "samples": args.samples},
        "samples": samples,
        "wall_ms": {"median": statistics.median(wall), "mean": statistics.fmean(wall), "cv": cv_wall},
        "kernel_elapsed_ms": {"median": statistics.median(internal), "mean": statistics.fmean(internal), "cv": statistics.pstdev(internal) / statistics.fmean(internal)},
        "first_two_relative_change_wall": first_two_wall,
        "first_two_relative_change_internal": first_two_internal,
        "max_adjacent_relative_change_wall": adjacent_wall,
        "max_adjacent_relative_change_internal": adjacent_internal,
        "threshold": args.threshold,
        "pass": first_two_wall <= args.threshold
        and first_two_internal <= args.threshold
        and adjacent_wall <= args.threshold
        and adjacent_internal <= args.threshold,
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({
        "first_two_wall": first_two_wall,
        "first_two_internal": first_two_internal,
        "max_adjacent_wall": adjacent_wall,
        "cv_wall": cv_wall,
        "pass": report["pass"],
    }, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"stability report written: {output.relative_to(ROOT)}")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
