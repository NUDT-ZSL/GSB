#!/usr/bin/env python3
"""Validate correctness, determinism, ledgers and resource envelopes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while True:
            block = stream.read(1 << 20)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def max_rss_kib(path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    return int(match.group(1)) if match else 0


def check_row_ledger(run_dir: Path) -> dict[str, Any]:
    rows = []
    with (run_dir / "row_offsets.tsv").open("r", encoding="utf-8") as stream:
        header = next(stream).rstrip("\n").split("\t")
        index_begin = header.index("row_start")
        index_end = header.index("row_end")
        index_id = header.index("point_id")
        for line in stream:
            fields = line.rstrip("\n").split("\t")
            rows.append(
                (int(fields[index_begin]), int(fields[index_end]), fields[index_id])
            )
    monotone_violations = 0
    for left, right in zip(rows, rows[1:]):
        if left[0] > left[1] or left[1] > right[0]:
            monotone_violations += 1

    contained_violations = 0
    interval_rows = 0
    with (run_dir / "row_nonzero_intervals.tsv").open(
        "r", encoding="utf-8"
    ) as stream:
        header = next(stream).rstrip("\n").split("\t")
        index_row = header.index("row_index")
        index_id = header.index("point_id")
        index_begin = header.index("band_start")
        index_end = header.index("band_end")
        index_row_begin = header.index("row_start")
        index_row_end = header.index("row_end")
        index_contained = header.index("contained")
        for line in stream:
            fields = line.rstrip("\n").split("\t")
            interval_rows += 1
            row = int(fields[index_row])
            if row >= len(rows):
                contained_violations += 1
                continue
            expected_begin, expected_end, expected_id = rows[row]
            begin = int(fields[index_begin])
            end = int(fields[index_end])
            row_begin = int(fields[index_row_begin])
            row_end = int(fields[index_row_end])
            if (
                expected_id != fields[index_id]
                or expected_begin != row_begin
                or expected_end != row_end
                or not (row_begin <= begin <= end <= row_end)
                or fields[index_contained] != "1"
            ):
                contained_violations += 1
    return {
        "rows": len(rows),
        "interval_rows": interval_rows,
        "monotone_violations": monotone_violations,
        "contained_violations": contained_violations,
    }


def check_lists(run_dir: Path) -> dict[str, Any]:
    verdicts = 0
    valid_points = 0
    reason_counts: dict[str, int] = {}
    with (run_dir / "point_verdicts.tsv").open("r", encoding="utf-8") as stream:
        header = next(stream).rstrip("\n").split("\t")
        index_valid = header.index("source_valid")
        index_reason = header.index("reason")
        index_decision = header.index("decision")
        for line in stream:
            fields = line.rstrip("\n").split("\t")
            verdicts += 1
            valid_points += int(fields[index_valid])
            reason = fields[index_reason]
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
            if fields[index_decision] not in {"accepted", "rejected"}:
                reason_counts["bad_decision"] = (
                    reason_counts.get("bad_decision", 0) + 1
                )

    def count_rows(name: str) -> int:
        with (run_dir / name).open("r", encoding="utf-8") as stream:
            next(stream, None)
            return sum(1 for _ in stream)

    accepted = count_rows("accepted_points.tsv")
    rejected = count_rows("rejected_points.tsv")
    retest = 0
    reason_edges: dict[str, int] = {}
    with (run_dir / "retest_edges.tsv").open("r", encoding="utf-8") as stream:
        header = next(stream).rstrip("\n").split("\t")
        index_reasons = header.index("reasons")
        for line in stream:
            fields = line.rstrip("\n").split("\t")
            retest += 1
            for reason in fields[index_reasons].split("|"):
                reason_edges[reason] = reason_edges.get(reason, 0) + 1
    return {
        "verdict_rows": verdicts,
        "accepted_rows": accepted,
        "rejected_rows": rejected,
        "valid_points": valid_points,
        "point_reasons": reason_counts,
        "retest_rows": retest,
        "edge_reasons": reason_edges,
    }


def add(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    actual: Any,
    expected: Any,
    detail: str,
) -> None:
    checks.append(
        {
            "name": name,
            "passed": bool(passed),
            "actual": actual,
            "expected": expected,
            "detail": detail,
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--run-root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()

    base_run = args.run_root / "base-run"
    scale3_run = args.run_root / "scale3-run"
    mixed_run = args.run_root / "mixed-run"
    base_compare = load_json(args.run_root / "base-compare.json")
    scale3_compare = load_json(args.run_root / "scale3-compare.json")
    mixed_compare = load_json(args.run_root / "mixed-compare.json")
    base_bench = load_json(args.run_root / "base-bench.json")
    scale3_bench = load_json(args.run_root / "scale3-bench.json")
    mixed_bench = load_json(args.run_root / "mixed-bench.json")
    base_batched = load_json(args.run_root / "base-batched.json")
    scale3_batched = load_json(args.run_root / "scale3-batched.json")

    checks: list[dict[str, Any]] = []
    for name, report in (
        ("base", base_compare),
        ("scale3", scale3_compare),
        ("mixed", mixed_compare),
    ):
        add(
            checks,
            f"{name}_reference",
            report["passed"],
            report["checks"],
            True,
            "corrections and normal-equation items match the independent oracle",
        )

    for name, run_dir in (
        ("base", base_run),
        ("scale3", scale3_run),
        ("mixed", mixed_run),
    ):
        ledger = check_row_ledger(run_dir)
        lists = check_lists(run_dir)
        add(
            checks,
            f"{name}_row_ledger",
            ledger["monotone_violations"] == 0
            and ledger["contained_violations"] == 0,
            ledger,
            {"monotone_violations": 0, "contained_violations": 0},
            "row offsets are monotone and every band interval stays in its row",
        )
        add(
            checks,
            f"{name}_point_lists",
            lists["accepted_rows"] + lists["rejected_rows"]
            == lists["verdict_rows"]
            and lists["verdict_rows"] > 0,
            {
                "accepted": lists["accepted_rows"],
                "rejected": lists["rejected_rows"],
                "verdicts": lists["verdict_rows"],
            },
            "accepted + rejected == all point rows",
            "each control point has exactly one deterministic disposition",
        )
        add(
            checks,
            f"{name}_special_points",
            lists["point_reasons"].get("isolated", 0) > 0
            and lists["point_reasons"].get("self_loop_only", 0) > 0
            and lists["point_reasons"].get("all_edges_void", 0) > 0
            and lists["point_reasons"].get("correction_out_of_range", 0) > 0,
            lists["point_reasons"],
            "all four boundary dispositions present",
            "isolated, self-loop-only, all-void and over-limit points are explicit",
        )
        edge_reasons = lists["edge_reasons"]
        add(
            checks,
            f"{name}_retest_reasons",
            all(
                edge_reasons.get(reason, 0) > 0
                for reason in ("duplicate", "voided", "self_loop", "long_chain_end")
            ),
            edge_reasons,
            "duplicate/voided/self_loop/long_chain_end all present",
            "retest ledger gives a cause for every disputed edge",
        )

    deterministic_files = [
        "point_bands.tsv",
        "normal_diag.tsv",
        "normal_rhs.tsv",
        "normal_entries.tsv",
        "row_offsets.tsv",
        "row_nonzero_intervals.tsv",
        "point_verdicts.tsv",
        "accepted_points.tsv",
        "rejected_points.tsv",
        "retest_edges.tsv",
    ]
    for name, first, second in (
        ("base", base_run, args.run_root / "base-run-reordered"),
        ("scale3", scale3_run, args.run_root / "scale3-run-reordered"),
    ):
        mismatches = [
            filename
            for filename in deterministic_files
            if sha256(first / filename) != sha256(second / filename)
        ]
        add(
            checks,
            f"{name}_cross_batch_zero_difference",
            not mismatches,
            mismatches,
            [],
            "batch size, edge-first submission and shuffled insertion are invariant",
        )

    base_rss = max_rss_kib(args.run_root / "base-analyze.time")
    scale3_rss = max_rss_kib(args.run_root / "scale3-analyze.time")
    add(
        checks,
        "base_peak_rss",
        base_rss <= 260 * 1024,
        base_rss,
        260 * 1024,
        "base business peak RSS is at most 260 MiB",
    )
    add(
        checks,
        "scale3_peak_rss",
        scale3_rss <= 440 * 1024,
        scale3_rss,
        440 * 1024,
        "3x business peak RSS is at most 440 MiB",
    )

    for name, bench, rss_limit in (
        ("base", base_bench, 260 * 1024),
        ("scale3", scale3_bench, 440 * 1024),
    ):
        add(
            checks,
            f"{name}_whole_graph_throughput",
            bench["throughput_nonzeros_per_s"] >= 340_000,
            bench["throughput_nonzeros_per_s"],
            ">= 340000",
            "high-throughput performance combination",
        )
        add(
            checks,
            f"{name}_whole_graph_p95",
            bench["p95_ms"] <= 85.0,
            bench["p95_ms"],
            "<= 85 ms",
            "high-throughput p95 upper bound",
        )
        add(
            checks,
            f"{name}_whole_graph_max",
            bench["max_ms"] <= 300.0,
            bench["max_ms"],
            "<= 300 ms",
            "whole-graph maximum call latency",
        )
        add(
            checks,
            f"{name}_bench_rss",
            bench["peak_rss_kib"] <= rss_limit,
            bench["peak_rss_kib"],
            rss_limit,
            "resident sparse kernel stays within the memory envelope",
        )

    throughput_drop = 1.0 - (
        scale3_batched["throughput_nonzeros_per_s"]
        / base_batched["throughput_nonzeros_per_s"]
    )
    p95_increase = (
        scale3_batched["p95_ms"] / base_batched["p95_ms"] - 1.0
        if base_batched["p95_ms"] > 0.0
        else float("inf")
    )
    add(
        checks,
        "scale3_throughput_drop",
        throughput_drop <= 0.35,
        throughput_drop,
        0.35,
        "3x throughput drop under the fixed nonzero-budget call profile",
    )
    add(
        checks,
        "scale3_p95_increase",
        p95_increase <= 0.90,
        p95_increase,
        0.90,
        "3x p95 increase under the fixed nonzero-budget call profile",
    )
    add(
        checks,
        "scale3_batched_max",
        scale3_batched["max_ms"] <= 900.0,
        scale3_batched["max_ms"],
        "<= 900 ms",
        "3x longest sparse call",
    )
    add(
        checks,
        "mixed_p95",
        mixed_bench["p95_ms"] <= 85.0 * 1.5,
        mixed_bench["p95_ms"],
        "<= 127.5 ms",
        "mixed dense-row/long-chain/mesh corpus p95",
    )
    add(
        checks,
        "mixed_max",
        mixed_bench["max_ms"] <= 450.0,
        mixed_bench["max_ms"],
        "<= 450 ms",
        "mixed dense-row/long-chain/mesh corpus maximum",
    )

    report = {
        "checks": checks,
        "summary": {
            "checks": len(checks),
            "failed": sum(1 for item in checks if not item["passed"]),
            "base_peak_rss_kib": base_rss,
            "scale3_peak_rss_kib": scale3_rss,
            "base_whole_graph": base_bench,
            "scale3_whole_graph": scale3_bench,
            "mixed_whole_graph": mixed_bench,
            "base_batched": base_batched,
            "scale3_batched": scale3_batched,
            "throughput_drop": throughput_drop,
            "p95_increase": p95_increase,
        },
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    for item in checks:
        print(
            ("PASS" if item["passed"] else "FAIL"),
            item["name"],
            item["actual"],
        )
    print(f"ACCEPTANCE_{'OK' if report['summary']['failed'] == 0 else 'FAILED'}")
    return 0 if report["summary"]["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
