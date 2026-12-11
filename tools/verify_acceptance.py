#!/usr/bin/env python3
"""End-to-end acceptance checks for the glacier reachability kernel."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


class Checker:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []
        self.failures = 0

    def check(self, name: str, condition: bool, actual: Any,
              expected: Any) -> bool:
        passed = bool(condition)
        if not passed:
            self.failures += 1
        self.checks.append({
            "name": name,
            "passed": passed,
            "actual": actual,
            "expected": expected,
        })
        marker = "PASS" if passed else "FAIL"
        print(f"[{marker}] {name}: actual={actual!r} expected={expected!r}")
        return passed


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=cwd, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError(
            f"command failed ({result.returncode}): {' '.join(command)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
    return result


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_json_lines(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def read_truth(path: Path) -> dict[tuple[str, int], str]:
    result: dict[tuple[str, int], str] = {}
    with path.open(encoding="utf-8") as source:
        for raw in source:
            fields = raw.rstrip("\r\n").split("\t")
            if len(fields) != 3:
                continue
            result[(os.path.basename(fields[0]), int(fields[1]))] = fields[2]
    return result


def read_ledger(directory: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in sorted(directory.glob("*.ledger.tsv")):
        with path.open(encoding="utf-8", newline="") as source:
            rows.extend(csv.DictReader(source, delimiter="\t"))
    return rows


def pair_set(directory: Path, suffix: str) -> set[tuple[str, str]]:
    result: set[tuple[str, str]] = set()
    global_path = directory / f"{suffix}.tsv"
    paths = [global_path] if global_path.exists() else list(
        directory.glob(f"*.{suffix}.tsv"))
    for path in paths:
        with path.open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source, delimiter="\t"):
                result.add((row["source"], row["target"]))
    return result


def run_build(root: Path, binary: Path, base: Path, query_dir: Path,
              artifacts: Path) -> tuple[list[dict[str, Any]],
                                         list[dict[str, str]]]:
    if artifacts.exists():
        # Python-side cleanup keeps this script portable and avoids shelling out.
        import shutil
        shutil.rmtree(artifacts)
    artifacts.mkdir(parents=True)
    stdout_path = artifacts / "stdout.jsonl"
    with stdout_path.open("w", encoding="utf-8") as output:
        result = subprocess.run(
            [
                str(binary), "build",
                "--segments", str(base / "segments.tsv"),
                "--displacements", str(base / "displacements.tsv"),
                "--cycles", str(base / "cycles.tsv"),
                "--query", str(query_dir),
                "--artifacts", str(artifacts),
            ],
            cwd=root, text=True, stdout=output, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError(f"build failed: {result.stderr}")
    summaries = [
        row for row in read_json_lines(stdout_path)
        if "queries" in row and "label" in row
    ]
    return summaries, read_ledger(artifacts)


def check_cycles(checker: Checker, manifest: dict[str, Any],
                 cycles: dict[str, Any]) -> None:
    detected = [row for row in cycles["records"] if not row["registered"]]
    registered = [row for row in cycles["records"] if row["registered"]]
    expected_count = manifest["registered_cycles"]
    checker.check("cycle registry count", len(registered) == expected_count,
                  len(registered), expected_count)
    checker.check("detected cycle component count",
                  len(detected) == expected_count, len(detected),
                  expected_count)
    checker.check("registered cycle declarations valid",
                  all(row["edges_valid"] for row in registered),
                  sum(not row["edges_valid"] for row in registered), 0)
    checker.check("registered cycle sets match detected components",
                  all(row["set_matches_detected_component"]
                      for row in registered),
                  sum(not row["set_matches_detected_component"]
                      for row in registered), 0)
    detected_union = {
        segment
        for row in detected
        for segment in row["component_segments"]
    }
    registered_union = {
        segment
        for row in registered
        for segment in row["sequence"]
    }
    checker.check("cyclic segment set", detected_union == registered_union,
                  len(detected_union ^ registered_union), 0)
    checker.check("cyclic segment count",
                  cycles["cyclic_segments"] == manifest["cyclic_segments"] ==
                  len(detected_union),
                  [cycles["cyclic_segments"], manifest["cyclic_segments"],
                   len(detected_union)],
                  "all equal")
    checker.check("cycle component count statistic",
                  cycles["cycle_components"] == expected_count,
                  cycles["cycle_components"], expected_count)
    checker.check("registered cycle sequence length",
                  all(len(row["sequence"]) == len(row["segment_lines"])
                      for row in registered), "per-record", "equal")


def run_bench(root: Path, binary: Path, base: Path,
              output: Path) -> dict[str, Any]:
    run([
        str(binary), "bench",
        "--segments", str(base / "segments.tsv"),
        "--displacements", str(base / "displacements.tsv"),
        "--cycles", str(base / "cycles.tsv"),
        "--query", str(base / "queries"),
        "--truth", str(base / "truth.tsv"),
        "--warmup", "1",
        "--passes", "5",
        "--out", str(output),
    ], root)
    return read_json(output)


def check_bench_common(checker: Checker, label: str,
                       report: dict[str, Any],
                       expected_queries: int) -> None:
    checker.check(f"{label} query total", report["total_queries"] ==
                  expected_queries, report["total_queries"], expected_queries)
    checker.check(f"{label} truth coverage",
                  report["truth_records"] == expected_queries,
                  report["truth_records"], expected_queries)
    checker.check(f"{label} zero verdict mismatches",
                  report["mismatches"] == 0, report["mismatches"], 0)
    checker.check(f"{label} zero blocked/cyclic transit leaks",
                  report["blocked_transit_false_reachable"] == 0,
                  report["blocked_transit_false_reachable"], 0)
    checker.check(f"{label} reachable false-unreachable <= 3",
                  report["reachable_false_unreachable"] <= 3,
                  report["reachable_false_unreachable"], "<= 3")
    batch_count_ok = all(
        row["reachable"] + row["unreachable"] + row["invalid"] == row["queries"]
        for row in report["batches"])
    checker.check(f"{label} per-batch count conservation", batch_count_ok,
                  sum(not (
                      row["reachable"] + row["unreachable"] + row["invalid"] ==
                      row["queries"]) for row in report["batches"]), 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--corpus", type=Path,
                        default=Path("artifacts/corpus"))
    parser.add_argument("--edge", type=Path, default=Path("artifacts/edge"))
    parser.add_argument("--out", type=Path,
                        default=Path("artifacts/acceptance"))
    args = parser.parse_args()
    root = args.root.resolve()
    corpus = (root / args.corpus).resolve()
    edge = (root / args.edge).resolve()
    out = (root / args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    binary = root / "build" / "reachctl"
    checker = Checker()

    # Edge oracle comparison.
    edge_artifact = out / "edge-run"
    edge_summaries, edge_ledger = run_build(
        root, binary, edge, edge / "queries", edge_artifact)
    with (edge / "oracle.tsv").open(encoding="utf-8", newline="") as source:
        oracle_rows = {
            (row["batch"], int(row["query_line"])): row
            for row in csv.DictReader(source, delimiter="\t")
        }
    edge_mismatches = 0
    for row in edge_ledger:
        key = (os.path.basename(row["batch"]), int(row["query_line"]))
        expected = oracle_rows.get(key)
        if expected is None or expected["verdict"] != row["verdict"]:
            edge_mismatches += 1
    checker.check("independent oracle edge mismatches", edge_mismatches == 0,
                  edge_mismatches, 0)
    checker.check("edge empty batch present",
                  any(row["queries"] == 0 for row in edge_summaries),
                  sum(row["queries"] == 0 for row in edge_summaries), ">= 1")

    manifests: dict[str, dict[str, Any]] = {}
    reports: dict[str, dict[str, Any]] = {}
    for scale in ("base", "triple"):
        manifest = read_json(corpus / scale / "manifest.json")
        manifests[scale] = manifest
        cycles_path = out / f"{scale}-cycles.json"
        run([
            str(binary), "cycles",
            "--segments", str(corpus / scale / "segments.tsv"),
            "--displacements", str(corpus / scale / "displacements.tsv"),
            "--cycles", str(corpus / scale / "cycles.tsv"),
            "--out", str(cycles_path),
        ], root)
        check_cycles(checker, manifest,
                     read_json(cycles_path))
        reports[scale] = run_bench(
            root, binary, corpus / scale, out / f"{scale}-bench.json")
        check_bench_common(checker, scale, reports[scale],
                           manifest["queries"])
        checker.check(f"{scale} query batches",
                      len(reports[scale]["batches"]) >=
                      manifest["batches"], len(reports[scale]["batches"]),
                      f">= {manifest['batches']}")

    base = reports["base"]
    triple = reports["triple"]
    base_tp = base["throughput_queries_per_second"]
    base_p95 = base["p95_batch_milliseconds"]
    if base_tp >= 4_000_000:
        base_latency_ok = base_p95 <= 10.0
    else:
        base_latency_ok = 2_000_000 <= base_tp < 4_000_000 and base_p95 <= 6.0
    checker.check("base throughput/latency combination",
                  base_tp >= 2_000_000 and base_latency_ok,
                  {"throughput": base_tp, "p95_ms": base_p95},
                  ">=2M with p95<=6ms, or >=4M with p95<=10ms")
    checker.check("base max batch latency <= 50 ms",
                  base["max_batch_milliseconds"] <= 50.0,
                  base["max_batch_milliseconds"], "<= 50")
    checker.check("base peak RSS <= 192 MiB",
                  base["peak_rss_mib"] <= 192.0,
                  base["peak_rss_mib"], "<= 192")
    checker.check("triple peak RSS <= 288 MiB",
                  triple["peak_rss_mib"] <= 288.0,
                  triple["peak_rss_mib"], "<= 288")
    ratio = triple["p95_batch_milliseconds"] / max(base_p95, 1e-9)
    checker.check("triple p95 increase <= 50%", ratio <= 1.5, ratio, "<= 1.5")
    checker.check("triple throughput still >= 2M/s",
                  triple["throughput_queries_per_second"] >= 2_000_000,
                  triple["throughput_queries_per_second"], ">= 2M")
    checker.check("triple max batch latency <= 50 ms",
                  triple["max_batch_milliseconds"] <= 50.0,
                  triple["max_batch_milliseconds"], "<= 50")

    # Re-batching and reordering must not change settlement/resample item sets.
    base_root = corpus / "base"
    canonical_summaries, canonical_ledger = run_build(
        root, binary, base_root, base_root / "queries",
        out / "base-canonical")
    canonical_settlement = pair_set(out / "base-canonical", "settlement")
    canonical_resample = pair_set(out / "base-canonical", "resample")
    canonical_invalid = pair_set(out / "base-canonical", "invalid")
    canonical_run = read_json(out / "base-canonical" / "run-summary.json")
    checker.check("global settlement list size",
                  canonical_run["settlement_items"] ==
                  len(canonical_settlement),
                  [canonical_run["settlement_items"],
                   len(canonical_settlement)], "equal")
    checker.check("global resample list size",
                  canonical_run["resample_items"] == len(canonical_resample),
                  [canonical_run["resample_items"],
                   len(canonical_resample)], "equal")
    checker.check("global invalid list size",
                  canonical_run["invalid_items"] == len(canonical_invalid),
                  [canonical_run["invalid_items"],
                   len(canonical_invalid)], "equal")
    for variant in ("queries_alt", "queries_reverse"):
        summaries, ledger = run_build(
            root, binary, base_root, base_root / variant,
            out / f"base-{variant}")
        settlement = pair_set(out / f"base-{variant}", "settlement")
        resample = pair_set(out / f"base-{variant}", "resample")
        invalid = pair_set(out / f"base-{variant}", "invalid")
        checker.check(f"{variant} settlement set invariant",
                      settlement == canonical_settlement,
                      len(settlement ^ canonical_settlement), 0)
        checker.check(f"{variant} resample set invariant",
                      resample == canonical_resample,
                      len(resample ^ canonical_resample), 0)
        checker.check(f"{variant} invalid set invariant",
                      invalid == canonical_invalid,
                      len(invalid ^ canonical_invalid), 0)
        checker.check(f"{variant} query counts",
                      sum(row["queries"] for row in summaries) ==
                      manifests["base"]["queries"],
                      sum(row["queries"] for row in summaries),
                      manifests["base"]["queries"])

    truth = read_truth(base_root / "truth.tsv")
    ledger_by_batch: dict[str, Counter[str]] = defaultdict(Counter)
    evidence_failures = 0
    blocked_evidence_failures = 0
    for row in canonical_ledger:
        batch_name = os.path.basename(row["batch"])
        ledger_by_batch[batch_name][row["verdict"]] += 1
        if row["verdict"] in {"reachable", "unreachable"}:
            if int(row["source_segment_line"] or 0) <= 0:
                evidence_failures += 1
            if int(row["target_segment_line"] or 0) <= 0:
                evidence_failures += 1
        if row["verdict"] == "unreachable" and not row["first_break_segment"]:
            evidence_failures += 1
        code = truth.get((batch_name, int(row["query_line"])), "")
        if code in {"U_BLOCK_TRANSIT", "U_BLOCK_ENDPOINT"}:
            if not row["first_break_segment"]:
                blocked_evidence_failures += 1
        if code == "I_CYCLE":
            if not row["cycle_component"] or not row["first_break_segment"]:
                blocked_evidence_failures += 1
    checker.check("segment/query/break evidence locators",
                  evidence_failures == 0, evidence_failures, 0)
    checker.check("blocked and cyclic evidence locators",
                  blocked_evidence_failures == 0,
                  blocked_evidence_failures, 0)
    summary_count_mismatches = 0
    for summary in canonical_summaries:
        batch_name = summary["label"]
        counts = ledger_by_batch.get(batch_name, Counter())
        if (counts["reachable"] != summary["reachable"] or
                counts["unreachable"] != summary["unreachable"] or
                counts["invalid"] != summary["invalid"] or
                sum(counts.values()) != summary["queries"]):
            summary_count_mismatches += 1
    checker.check("batch summary matches ledger",
                  summary_count_mismatches == 0,
                  summary_count_mismatches, 0)
    checker.check("empty query batches supported",
                  any(summary["queries"] == 0 for summary in canonical_summaries),
                  sum(summary["queries"] == 0
                      for summary in canonical_summaries), ">= 1")

    report = {
        "checks_total": len(checker.checks),
        "checks_passed": len(checker.checks) - checker.failures,
        "checks_failed": checker.failures,
        "checks": checker.checks,
        "manifests": manifests,
        "bench": {name: {key: value for key, value in bench.items()
                         if key != "batches"}
                  for name, bench in reports.items()},
    }
    (out / "acceptance-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    lines = [
        f"checks: {report['checks_passed']}/{report['checks_total']} passed",
        f"base: {base['throughput_queries_per_second']:.0f} q/s, "
        f"p95={base_p95:.3f} ms, max={base['max_batch_milliseconds']:.3f} ms, "
        f"rss={base['peak_rss_mib']:.1f} MiB",
        f"triple: {triple['throughput_queries_per_second']:.0f} q/s, "
        f"p95={triple['p95_batch_milliseconds']:.3f} ms, "
        f"rss={triple['peak_rss_mib']:.1f} MiB, p95 ratio={ratio:.3f}",
    ]
    (out / "summary.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    if checker.failures:
        return 1
    print("ACCEPTANCE ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:  # noqa: BLE001 - command-line acceptance boundary.
        print(f"ACCEPTANCE ERROR: {error}", file=sys.stderr)
        raise
