#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from benchmark import run_process, repository_root


def peak_rss(command: list[str], cwd: Path, repeats: int) -> dict[str, int | list[int]]:
    samples = []
    for _ in range(repeats):
        sample = run_process(command, cwd)
        samples.append(int(sample["max_rss_kb"]))
    return {"peak_rss_kb_max": max(samples), "peak_rss_kb_median": sorted(samples)[len(samples) // 2], "samples_kb": samples}


def main() -> int:
    root = repository_root()
    parser = argparse.ArgumentParser(description="Measure bounded peak RSS and 128-to-512 scaling")
    parser.add_argument("--root", default=str(root))
    parser.add_argument("--kernel", default="build/tilecheck")
    parser.add_argument("--baseline", default="build/tilecheck-baseline")
    parser.add_argument("--jobs", type=int, default=12)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--output", default="results/benchmark/memory.json")
    args = parser.parse_args()

    root_path = Path(args.root).resolve()
    kernel = Path(args.kernel)
    baseline = Path(args.baseline)
    if not kernel.is_absolute():
        kernel = root_path / kernel
    if not baseline.is_absolute():
        baseline = root_path / baseline
    output = Path(args.output)
    if not output.is_absolute():
        output = root_path / output
    output.parent.mkdir(parents=True, exist_ok=True)
    scratch = output.parent / "process-scratch"
    scratch.mkdir(parents=True, exist_ok=True)

    def kernel_cmd(manifest: str, name: str) -> list[str]:
        return [
            str(kernel), "check", "--manifest", str(root_path / manifest), "--root", str(root_path),
            "--accounts", str(scratch / f"{name}-accounts.jsonl"),
            "--run-log", str(output.parent / f"{name}-runs.jsonl"),
            "--batch-id", name, "--jobs", str(args.jobs),
        ]

    def baseline_cmd(manifest: str, name: str) -> list[str]:
        return [
            str(baseline), "--manifest", str(root_path / manifest), "--root", str(root_path),
            "--accounts", str(scratch / f"{name}-baseline-accounts.jsonl"),
        ]

    main_kernel = peak_rss(kernel_cmd("corpus/manifests/main-sorted.jsonl", "memory-main-kernel"), root_path, args.repeats)
    main_baseline = peak_rss(baseline_cmd("corpus/manifests/main-sorted.jsonl", "memory-main-baseline"), root_path, args.repeats)
    mem128_kernel = peak_rss(kernel_cmd("corpus/manifests/memory-128.jsonl", "memory-128"), root_path, args.repeats)
    mem512_kernel = peak_rss(kernel_cmd("corpus/manifests/memory-512.jsonl", "memory-512"), root_path, args.repeats)
    mem512_baseline = peak_rss(baseline_cmd("corpus/manifests/memory-512.jsonl", "memory-512-baseline"), root_path, args.repeats)

    main_ratio = int(main_kernel["peak_rss_kb_max"]) / int(main_baseline["peak_rss_kb_max"])
    scale_ratio = int(mem512_kernel["peak_rss_kb_max"]) / int(mem128_kernel["peak_rss_kb_max"])
    memory_512_baseline_ratio = int(mem512_kernel["peak_rss_kb_max"]) / int(mem512_baseline["peak_rss_kb_max"])
    evaluation = {
        "main_kernel_to_baseline_ratio": main_ratio,
        "memory_512_kernel_to_baseline_ratio": memory_512_baseline_ratio,
        "block_128_to_512_growth_ratio": scale_ratio,
        "main_memory_pass": main_ratio <= 1.5,
        "scaling_pass": scale_ratio <= 1.3,
        "memory_512_baseline_pass": memory_512_baseline_ratio <= 1.5,
        "pass": main_ratio <= 1.5 and scale_ratio <= 1.3 and memory_512_baseline_ratio <= 1.5,
    }
    report = {
        "configuration": {"jobs": args.jobs, "repeats": args.repeats},
        "main_kernel": main_kernel,
        "main_baseline": main_baseline,
        "memory_128_kernel": mem128_kernel,
        "memory_512_kernel": mem512_kernel,
        "memory_512_baseline": mem512_baseline,
        "evaluation": evaluation,
    }
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(evaluation, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"memory report written: {output}")
    return 0 if evaluation["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
