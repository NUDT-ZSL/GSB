#!/usr/bin/env python3
"""Check the generated acceptance and performance records against the task limits."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    failures: list[str] = []

    acceptance_path = ROOT / "artifacts/reports/acceptance.json"
    if not acceptance_path.exists():
        failures.append(f"missing {acceptance_path}")
        acceptance = {}
    else:
        acceptance = load(acceptance_path)
        if not acceptance.get("all_pass"):
            failures.append("artifacts/reports/acceptance.json all_pass is false")

    correctness_path = ROOT / "artifacts/ledger/acceptance/correctness_report.json"
    if not correctness_path.exists():
        failures.append(f"missing {correctness_path}")
        correctness = {}
    else:
        correctness = load(correctness_path)
        if not correctness.get("all_correctness_pass"):
            failures.append("correctness report failed")
        for scheme, count in correctness.get("scheme_difference_counts", {}).items():
            if count != 0:
                failures.append(f"scheme {scheme} has {count} differences")
        coordinate = correctness.get("reference_coordinate_check", {})
        if coordinate.get("mapping_error_count") != 0:
            failures.append("byte/char mapping errors are non-zero")
        ratio = float(correctness.get("unanchored_error_ratio", 1.0))
        if ratio > 0.02:
            failures.append(f"unanchored error ratio {ratio} > 0.02")

    boundary_path = ROOT / "artifacts/reports/boundary_report.json"
    if boundary_path.exists():
        boundary = load(boundary_path)
        if not boundary.get("all_pass"):
            failures.append("boundary suite failed")
    else:
        failures.append(f"missing {boundary_path}")

    perf_path = ROOT / "artifacts/bench/performance_report.json"
    if not perf_path.exists():
        failures.append(f"missing {perf_path}")
    else:
        perf = load(perf_path)
        evaluation = perf.get("evaluation", {})
        for key in ("bytes_at_least_100mb", "docs_at_least_5000", "throughput_pass", "memory_pass", "all_pass"):
            if not evaluation.get(key):
                failures.append(f"performance evaluation {key} is false: {evaluation}")
        ratio = evaluation.get("acceptance_byte_calls_ratio")
        if ratio is None or ratio < 0.70:
            failures.append(f"byte throughput ratio {ratio} < 0.70")
        rss = evaluation.get("peak_byte_rss_mb")
        if rss is None or rss > 128.0:
            failures.append(f"peak RSS {rss} > 128 MB")

    generated_100mib_path = ROOT / "artifacts/bench/generated/large_parser_check.json"
    if generated_100mib_path.exists():
        generated_check = load(generated_100mib_path)
        if not generated_check.get("all_pass"):
            failures.append("generator-produced 100 MiB batch check failed")
        if generated_check.get("whole", {}).get("total_bytes", 0) < 100 * 1024 * 1024:
            failures.append("generator-produced large batch is below 100 MiB")
        if generated_check.get("whole", {}).get("docs", 0) < 5000:
            failures.append("generator-produced large batch has fewer than 5000 docs")

    print(json.dumps({"failures": failures, "ok": not failures}, ensure_ascii=False, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
