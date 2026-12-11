#!/usr/bin/env python3
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def run(cmd):
    return subprocess.run(cmd, text=True, capture_output=True, check=True)


def jsonl_last(path):
    last = None
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                last = json.loads(line)
    return last


def generate(binary, corpus, report, blocks, target_mib, min_channels, seed):
    cmd = [
        binary,
        "generate",
        "--out",
        str(corpus),
        "--report",
        str(report),
        "--blocks",
        str(blocks),
        "--target-mib",
        str(target_mib),
        "--min-channels",
        str(min_channels),
        "--seed",
        str(seed),
    ]
    proc = run(cmd)
    return proc.stderr.strip()


def analyze(binary, corpus, summary, workdir, tag):
    output = workdir / f"{tag}.blocks.jsonl"
    resend = workdir / f"{tag}.resend.jsonl"
    start = time.perf_counter()
    proc = run(
        [
            binary,
            "analyze",
            "--output",
            os.devnull,
            "--resend-output",
            str(resend),
            "--summary-output",
            str(summary),
            "--quiet",
            str(corpus),
        ]
    )
    elapsed = time.perf_counter() - start
    return jsonl_last(summary), elapsed, proc.stderr.strip()


def metric(report, label):
    throughput = report["throughput_mib_s"]
    if throughput >= 120.0:
        p95_limit = 25.0
    else:
        p95_limit = 15.0
    return {
        "label": label,
        "blocks": report["blocks"],
        "bytes": report["bytes"],
        "mib": report["bytes"] / (1024.0 * 1024.0),
        "throughput_mib_s": throughput,
        "p95_ms": report["p95_ns"] / 1_000_000.0,
        "max_ms": report["max_ns"] / 1_000_000.0,
        "peak_rss_mib": report["peak_rss_kib"] / 1024.0,
        "p95_limit_ms": p95_limit,
        "accepted_blocks": report["accepted_blocks"],
        "rejected_blocks": report["rejected_blocks"],
        "valid_channels": report["participating_valid_channels"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default="./gsb")
    parser.add_argument("--workdir", default="build/bench")
    parser.add_argument("--blocks", type=int, default=24000)
    parser.add_argument("--target-mib", type=int, default=96)
    parser.add_argument("--min-channels", type=int, default=10_000_000)
    parser.add_argument("--scale", action="store_true")
    args = parser.parse_args()

    binary = os.path.abspath(args.binary)
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    base_corpus = workdir / "baseline.tsv"
    base_report = workdir / "baseline-generate.json"
    base_summary = workdir / "baseline-summary.jsonl"
    generate(
        binary,
        base_corpus,
        base_report,
        args.blocks,
        args.target_mib,
        args.min_channels,
        42,
    )
    base_run, wall, _ = analyze(binary, base_corpus, base_summary, workdir, "baseline")
    base_metric = metric(base_run, "baseline")
    base_gen = json.loads(base_report.read_text(encoding="utf-8"))

    failures = []
    if base_gen["blocks"] < 24_000:
        failures.append("baseline has fewer than 24000 blocks")
    if base_gen["bytes"] < 96 * 1024 * 1024:
        failures.append("baseline is smaller than 96 MiB")
    if base_gen["declared_channels"] < 10_000_000:
        failures.append("baseline has fewer than 10M declared channels")
    if base_gen["empty_masks"] + base_gen["length_mismatches"] < 0.08 * base_gen["blocks"]:
        failures.append("baseline has less than 8% empty/length-mismatch blocks")
    if base_metric["throughput_mib_s"] < 60.0:
        failures.append("baseline throughput below 60 MiB/s")
    if base_metric["p95_ms"] > base_metric["p95_limit_ms"]:
        failures.append("baseline p95 exceeds its throughput-dependent limit")
    if base_metric["max_ms"] > 100.0:
        failures.append("baseline maximum block latency above 100 ms")
    if base_metric["peak_rss_mib"] > 96.0:
        failures.append("baseline peak RSS above 96 MiB")

    result = {"baseline": base_metric, "external_wall_s": wall}
    if args.scale:
        scale_corpus = workdir / "scale3.tsv"
        scale_report = workdir / "scale3-generate.json"
        scale_summary = workdir / "scale3-summary.jsonl"
        generate(
            binary,
            scale_corpus,
            scale_report,
            args.blocks * 3,
            args.target_mib * 3,
            args.min_channels * 3,
            43,
        )
        scale_run, scale_wall, _ = analyze(
            binary, scale_corpus, scale_summary, workdir, "scale3"
        )
        scale_metric = metric(scale_run, "scale3")
        scale_gen = json.loads(scale_report.read_text(encoding="utf-8"))
        result["scale3"] = scale_metric
        result["scale3_external_wall_s"] = scale_wall

        if scale_gen["blocks"] < 72_000:
            failures.append("3x corpus has fewer than 72000 blocks")
        if scale_gen["bytes"] < 288 * 1024 * 1024:
            failures.append("3x corpus is smaller than 288 MiB")
        if scale_gen["declared_channels"] < 30_000_000:
            failures.append("3x corpus has fewer than 30M declared channels")
        if scale_metric["peak_rss_mib"] > 160.0:
            failures.append("3x peak RSS above 160 MiB")
        if scale_metric["throughput_mib_s"] < 0.75 * base_metric["throughput_mib_s"]:
            failures.append("3x throughput below 75% of baseline")
        if scale_metric["p95_ms"] > 1.6 * base_metric["p95_ms"]:
            failures.append("3x p95 increased by more than 60%")
        if scale_metric["max_ms"] > 100.0:
            failures.append("3x maximum block latency above 100 ms")

    result["failures"] = failures
    result_path = workdir / "benchmark-result.json"
    result_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if failures:
        print("benchmark failures:", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
