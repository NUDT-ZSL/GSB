#!/usr/bin/env python3
"""End-to-end acceptance for the fish short-track review kernel."""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterable


POOLS = [f"P{index:02d}" for index in range(1, 25)]
SLOTS = [f"T{index:02d}" for index in range(1, 7)]
BAD_CELLS = [
    ("P02", "T06"),
    ("P03", "T02"),
    ("P08", "T06"),
    ("P11", "T01"),
    ("P12", "T05"),
    ("P14", "T04"),
    ("P17", "T03"),
    ("P19", "T02"),
    ("P20", "T05"),
    ("P22", "T02"),
]


def run(command: list[str], cwd: Path) -> None:
    subprocess.run(command, cwd=cwd, check=True)


def generate(root: Path, profile: str, seed: int, destination: Path) -> None:
    if (destination / "ledger.txt").exists() and (destination / "facts.csv").exists():
        return
    run(
        [
            sys.executable,
            "tools/generate_dataset.py",
            "--out",
            str(destination),
            "--profile",
            profile,
            "--seed",
            str(seed),
        ],
        root,
    )


def review(root: Path, binary: Path, dataset: Path, output: Path, threads: int = 8) -> dict:
    run(
        [
            str(binary),
            str(dataset),
            "--out-dir",
            str(output),
            "--threads",
            str(threads),
            "--format",
            "none",
        ],
        root,
    )
    return json.loads((output / "result.json").read_text(encoding="utf-8"))


def benchmark(
    root: Path,
    binary: Path,
    dataset: Path,
    output: Path,
    repeats: int,
    threads: int,
) -> dict:
    run(
        [
            str(binary),
            str(dataset),
            "--out-dir",
            str(output),
            "--threads",
            str(threads),
            "--repeat",
            str(repeats),
            "--format",
            "none",
        ],
        root,
    )
    return json.loads((output / "result.json").read_text(encoding="utf-8"))["timing"]


def add_check(
    checks: list[dict], identifier: str, title: str, passed: bool, detail: str, metrics=None
) -> None:
    checks.append(
        {
            "id": identifier,
            "title": title,
            "passed": bool(passed),
            "detail": detail,
            "metrics": metrics or {},
        }
    )


def cell_signature(cell: dict) -> tuple[str, str]:
    return str(cell["pool_id"]), str(cell["slot_id"])


def ratio_spread(result: dict) -> float:
    ratios = [
        float(cell["canonical"]["ratio"])
        for cell in result["cells"]
        if cell["admissible"] and int(cell["canonical"]["total_fish"]) > 0
    ]
    return max(ratios) - min(ratios) if ratios else 0.0


def validate_common(checks: list[dict], name: str, result: dict, truth: dict) -> None:
    validation = result["validation"]
    rows_match = int(result["timing"]["rows"]) == int(truth["rows"])
    counts_match = (
        int(validation["fact_active_difference"]) == 0
        and int(validation["fact_total_difference"]) == 0
        and int(validation["cells_count_mismatch"]) == 0
    )
    add_check(
        checks,
        f"R1-{name}",
        f"[{name}] independent facts and full-grid counts match",
        rows_match and counts_match,
        "rows={} truth_rows={} active_diff={} total_diff={} mismatch_cells={}".format(
            result["timing"]["rows"],
            truth["rows"],
            validation["fact_active_difference"],
            validation["fact_total_difference"],
            validation["cells_count_mismatch"],
        ),
    )
    zero_ok = int(validation["zero_active_fish"]) == int(truth["zero_active_fish"])
    single_ok = int(validation["single_segment_fish"]) == int(truth["single_segment_fish"])
    retained = int(validation["retained_fish_total"])
    total_expected = sum(
        int(cell["total_fish"]) for cell in truth["cells"].values()
    )
    add_check(
        checks,
        f"R2-{name}",
        f"[{name}] zero-active and single-track fish remain in denominator",
        zero_ok and single_ok and retained == total_expected and zero_ok,
        "zero={} truth_zero={} single={} truth_single={} retained={} expected={}".format(
            validation["zero_active_fish"],
            truth["zero_active_fish"],
            validation["single_segment_fish"],
            truth["single_segment_fish"],
            retained,
            total_expected,
        ),
    )
    spread = ratio_spread(result)
    modes_ok = (
        float(validation["max_grouping_delta_pp"]) <= 1.5
        and int(validation["order_inversions_cell"]) == 0
        and int(validation["order_inversions_pool"]) == 0
        and bool(validation["modes_not_flattened"])
        and spread > 0.02
    )
    add_check(
        checks,
        f"R3-{name}",
        f"[{name}] grouping/missing modes keep order and stay within 1.5pp",
        modes_ok,
        "max_delta={:.4f}pp inv_cell={} inv_pool={} spread={:.4f}".format(
            validation["max_grouping_delta_pp"],
            validation["order_inversions_cell"],
            validation["order_inversions_pool"],
            spread,
        ),
    )
    expected_bad = {tuple(cell) for cell in BAD_CELLS}
    actual_bad = {
        cell_signature(cell)
        for cell in result["cells"]
        if cell["verdict"] == "INADMISSIBLE"
    }
    share_ok = float(validation["inadmissible_share"]) <= 0.20
    bad_count_ok = int(validation["bad_completeness_segments"]) == int(
        truth["bad_segments"]
    )
    add_check(
        checks,
        f"R7-{name}",
        f"[{name}] planted integrity gaps are explicit and bounded",
        expected_bad == actual_bad and share_ok and bad_count_ok,
        "expected={} actual={} share={:.4f} bad_segments={}".format(
            sorted(expected_bad),
            sorted(actual_bad),
            validation["inadmissible_share"],
            validation["bad_completeness_segments"],
        ),
    )
    grounded = True
    recheck_cells = 0
    for cell in result["cells"]:
        if cell["verdict"] == "ARCHIVE_OK":
            continue
        recheck_cells += 1
        if not cell["basis"]:
            grounded = False
        if cell["verdict"] in {"INADMISSIBLE", "DRIFT_REVIEW", "DISPUTED_BOUNDARY", "DISPUTED_METHOD"}:
            if int(cell["review_seg_range"][0]) > int(cell["review_seg_range"][1]) and cell["verdict"] != "DRIFT_REVIEW":
                grounded = False
    add_check(
        checks,
        f"R8-{name}",
        f"[{name}] recheck list is grounded and scoped to dispute cells",
        grounded and recheck_cells > 0,
        "recheck_cells={} recheck_pools={} archive_pools={}".format(
            recheck_cells, len(result["recheck_pools"]), len(result["archive_pools"])
        ),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--binary", default="build/fish_review")
    parser.add_argument("--regenerate", action="store_true")
    parser.add_argument("--skip-scale", action="store_true")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    binary = (root / args.binary).resolve()
    work = root / "work"
    runs = root / "artifacts" / "acceptance" / "runs"
    checks: list[dict] = []
    started = time.time()

    datasets = {
        "base": (work / "base", "base", 1356),
        "nodrift": (work / "nodrift", "nodrift", 1356),
        "scale": (work / "scale", "scale", 1356),
    }
    for name, (path, profile, seed) in datasets.items():
        if args.regenerate and path.exists():
            import shutil

            shutil.rmtree(path)
        generate(root, profile, seed, path)

    results: dict[str, dict] = {}
    truths: dict[str, dict] = {}
    for name, (path, _, _) in datasets.items():
        if name == "scale" and args.skip_scale:
            continue
        output = runs / name
        results[name] = review(root, binary, path, output)
        truths[name] = json.loads((path / "truth.json").read_text(encoding="utf-8"))
        validate_common(checks, name, results[name], truths[name])

    base = results["base"]
    drift_ok = (
        base["drift"]["first_pool"] == truths["base"]["drift"]["pool"]
        and int(base["drift"]["start_seg"])
        == int(truths["base"]["drift"]["start_segment"])
    )
    add_check(
        checks,
        "R4-drift-main",
        "base drift first pool and start segment match planted truth",
        drift_ok,
        "kernel=({},{}) truth=({},{})".format(
            base["drift"]["first_pool"],
            base["drift"]["start_seg"],
            truths["base"]["drift"]["pool"],
            truths["base"]["drift"]["start_segment"],
        ),
    )
    nodrift = results["nodrift"]
    no_drift_ok = not bool(nodrift["drift"]["any_detected"]) and not any(
        pool["detected"] for pool in nodrift["drift"]["pools"]
    )
    add_check(
        checks,
        "R4-nodrift-fp",
        "no-drift archive has zero false-positive pools",
        no_drift_ok,
        "any_detected={} first={!r}".format(
            nodrift["drift"]["any_detected"], nodrift["drift"]["first_pool"]
        ),
    )

    drift_details = []
    pool_hits = 0
    segment_hits = 0
    for seed in range(1, 21):
        dataset = work / "drift-suite" / f"seed-{seed:03d}"
        if args.regenerate and dataset.exists():
            import shutil

            shutil.rmtree(dataset)
        generate(root, "drift-suite", seed, dataset)
        truth = json.loads((dataset / "truth.json").read_text(encoding="utf-8"))
        result = review(
            root, binary, dataset, runs / "drift-suite" / f"seed-{seed:03d}"
        )
        truth_pool = truth["drift"]["pool"]
        truth_segment = int(truth["drift"]["start_segment"])
        found_pool = result["drift"]["first_pool"]
        found_segment = int(result["drift"]["start_seg"])
        pool_hit = found_pool == truth_pool
        segment_hit = found_segment == truth_segment
        pool_hits += int(pool_hit)
        segment_hits += int(segment_hit)
        drift_details.append(
            {
                "seed": seed,
                "truth_pool": truth_pool,
                "truth_seg": truth_segment,
                "found_pool": found_pool,
                "found_seg": found_segment,
                "pool_ok": pool_hit,
                "seg_ok": segment_hit,
            }
        )
        if int(result["validation"]["fact_active_difference"]) != 0:
            raise SystemExit(f"drift seed {seed}: fact mismatch")
    pool_accuracy = pool_hits / 20.0
    segment_rate = segment_hits / 20.0
    add_check(
        checks,
        "R4-drift-suite",
        "drift attribution across 20 seeds (pool>=0.95, segment>=0.90)",
        pool_accuracy >= 0.95 and segment_rate >= 0.90,
        "pool_acc={:.3f} ({}/20) segment_hit={:.3f} ({}/20)".format(
            pool_accuracy, pool_hits, segment_rate, segment_hits
        ),
        {
            "pool_accuracy": pool_accuracy,
            "segment_hit_rate": segment_rate,
            "details": drift_details,
        },
    )

    base_bench = benchmark(
        root,
        binary,
        work / "base",
        runs / "base-bench",
        repeats=31,
        threads=8,
    )
    throughput_ok = (
        float(base_bench["avg_rows_per_second"]) >= 2_500_000
        and float(base_bench["p95_batch_ms"]) <= 300.0
        and float(base_bench["max_batch_ms"]) <= 1500.0
    )
    add_check(
        checks,
        "R5-throughput-base",
        "base batch avg>=2.5M rows/s; p95<=300ms; max<=1.5s",
        throughput_ok,
        "rps={:.0f} mean={:.1f}ms p95={:.1f}ms max={:.1f}ms threads={}".format(
            base_bench["avg_rows_per_second"],
            base_bench["mean_batch_ms"],
            base_bench["p95_batch_ms"],
            base_bench["max_batch_ms"],
            base_bench["threads"],
        ),
        {"bench": base_bench},
    )

    low_bench = benchmark(
        root,
        binary,
        work / "base",
        runs / "rss-probe" / "base",
        repeats=11,
        threads=4,
    )
    low_ok = (
        float(low_bench["peak_rss_mib"]) <= 160.0
        and float(low_bench["avg_rows_per_second"]) >= 1_500_000
        and float(low_bench["p95_batch_ms"]) <= 200.0
    )
    add_check(
        checks,
        "R6-tier-lowmem",
        "Tier L: RSS<=160MiB, >=1.5M rows/s, p95<=200ms",
        low_ok,
        "rss={:.1f}MiB rps={:.0f} p95={:.1f}ms".format(
            low_bench["peak_rss_mib"],
            low_bench["avg_rows_per_second"],
            low_bench["p95_batch_ms"],
        ),
        {"bench": low_bench},
    )
    if not args.skip_scale:
        high_bench = benchmark(
            root,
            binary,
            work / "scale",
            runs / "rss-probe" / "scale",
            repeats=11,
            threads=8,
        )
        high_ok = (
            float(high_bench["peak_rss_mib"]) <= 512.0
            and float(high_bench["avg_rows_per_second"]) >= 4_500_000
            and float(high_bench["max_batch_ms"]) <= 1200.0
        )
        add_check(
            checks,
            "R6-tier-highthroughput",
            "Tier H: RSS<=512MiB, >=4.5M rows/s, max<=1.2s",
            high_ok,
            "rss={:.1f}MiB rps={:.0f} max={:.1f}ms p95={:.1f}ms".format(
                high_bench["peak_rss_mib"],
                high_bench["avg_rows_per_second"],
                high_bench["max_batch_ms"],
                high_bench["p95_batch_ms"],
            ),
            {"bench": high_bench},
        )
        tier_choice = low_ok or high_ok
    else:
        tier_choice = low_ok
    add_check(
        checks,
        "R6-tier-choice",
        "at least one cost tier satisfies all conclusions",
        tier_choice,
        f"tier_L={low_ok}",
    )

    single_bench = benchmark(
        root,
        binary,
        work / "base",
        runs / "base-single",
        repeats=5,
        threads=1,
    )
    add_check(
        checks,
        "PERF-single-thread-reference",
        "single-thread kernel reference (informational)",
        True,
        "rps={:.0f} p95={:.1f}ms max={:.1f}ms rss={:.1f}MiB".format(
            single_bench["avg_rows_per_second"],
            single_bench["p95_batch_ms"],
            single_bench["max_batch_ms"],
            single_bench["peak_rss_mib"],
        ),
        {"bench": single_bench},
    )

    overall = all(check["passed"] for check in checks)
    report = {
        "overall_passed": overall,
        "checks": checks,
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
            "cwd": str(root),
        },
        "elapsed_sec": round(time.time() - started, 1),
        "thresholds": {
            "R1_count_diff": 0,
            "R3_delta_pp": 1.5,
            "R3_inversions": 0,
            "R4_pool_acc": 0.95,
            "R4_segment_hit": 0.9,
            "R7_inadmissible_share": 0.2,
            "R5_rps": 2_500_000,
            "R5_p95_ms": 300,
            "R5_max_ms": 1500,
            "R6L_rss_mib": 160,
            "R6L_rps": 1_500_000,
            "R6L_p95_ms": 200,
            "R6H_rss_mib": 512,
            "R6H_rps": 4_500_000,
            "R6H_max_ms": 1200,
        },
        "datasets": {name: str(path) for name, (path, _, _) in datasets.items()},
    }
    report_path = root / "artifacts" / "acceptance" / "acceptance_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    summary_lines = [
        "# 验收摘要",
        "",
        f"- 总结果：{'PASS' if overall else 'FAIL'}",
        f"- 通过项：{sum(1 for check in checks if check['passed'])}/{len(checks)}",
        f"- 耗时：{report['elapsed_sec']} 秒",
        "",
    ]
    for check in checks:
        summary_lines.append(
            f"- [{'PASS' if check['passed'] else 'FAIL'}] {check['id']}：{check['detail']}"
        )
    (root / "artifacts" / "acceptance" / "acceptance_summary.md").write_text(
        "\n".join(summary_lines) + "\n", encoding="utf-8"
    )
    print("\n".join(summary_lines))
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())

