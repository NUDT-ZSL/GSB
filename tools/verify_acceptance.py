#!/usr/bin/env python3
"""Independent acceptance checks for the SectorLedger C++ delivery."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CHECKS: list[dict[str, Any]] = []
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    CHECKS.append({"name": name, "ok": bool(condition), "detail": detail})
    if not condition:
        FAILURES.append(f"{name}: {detail}")
        print(f"[FAIL] {name} {detail}", file=sys.stderr)
    else:
        print(f"[PASS] {name}")


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def iter_jsonl(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as error:
                raise RuntimeError(f"invalid JSONL {path}:{line_number}: {error}") from error


def close_float(actual: Any, expected: Any, tolerance: float = 1e-12) -> bool:
    if isinstance(actual, (int, float)) and isinstance(expected, (int, float)):
        return math.isclose(float(actual), float(expected), rel_tol=tolerance, abs_tol=tolerance)
    return actual == expected


def accumulate_details(path: Path, sector_count: int):
    counts = [0] * sector_count
    boundary = 0
    overlap = 0
    interior = 0
    total = 0
    records = []
    for record in iter_jsonl(path):
        total += 1
        sector = int(record["sector"])
        if not 1 <= sector <= sector_count:
            raise AssertionError(f"sector out of range in {path}: {sector}")
        counts[sector - 1] += 1
        verdict = record["verdict"]
        if verdict == "boundary":
            boundary += 1
        elif verdict == "overlap":
            overlap += 1
        elif verdict == "interior":
            interior += 1
        else:
            raise AssertionError(f"unknown verdict {verdict}")
        records.append(record)
    return {
        "total": total,
        "counts": counts,
        "boundary": boundary,
        "overlap": overlap,
        "interior": interior,
        "records": records,
    }


def verify_summary_against_details(summary_path: Path, details_path: Path, label: str) -> dict[str, Any]:
    summary = load_json(summary_path)
    sector_count = int(summary["definition"]["sector_count"])
    accumulated = accumulate_details(details_path, sector_count)

    check(f"{label} summary detail total", summary["valid_points"] == accumulated["total"],
          f"summary={summary['valid_points']} details={accumulated['total']}")
    check(f"{label} sector counts equal details",
          [sector["count"] for sector in summary["sectors"]] == accumulated["counts"],
          "sector count vector mismatch")
    check(f"{label} verdict totals equal details",
          summary["boundary_hit_points"] == accumulated["boundary"] and
          summary["overlap_hit_points"] == accumulated["overlap"] and
          summary["interior_points"] == accumulated["interior"],
          f"summary={summary['boundary_hit_points']}/{summary['overlap_hit_points']}/"
          f"{summary['interior_points']} details={accumulated['boundary']}/"
          f"{accumulated['overlap']}/{accumulated['interior']}")
    check(f"{label} summary consistency flags",
          summary["consistency"]["sector_count_sum"] == accumulated["total"] and
          summary["consistency"]["input_equals_count_sum"] and
          summary["consistency"]["detail_count_equals_summary"] and
          summary["consistency"]["zero_unassigned"] and
          summary["consistency"]["zero_double_assigned"],
          json.dumps(summary["consistency"], ensure_ascii=False))

    total = accumulated["total"]
    for index, sector in enumerate(summary["sectors"]):
        expected_ratio = 0.0 if total == 0 else accumulated["counts"][index] / total
        check(f"{label} ratio sector {index + 1}",
              close_float(sector["ratio"], expected_ratio, 1e-15) and
              close_float(sector["ratio_percent"], expected_ratio * 100.0, 1e-12),
              f"ratio={sector['ratio']} expected={expected_ratio}")
        check(f"{label} sector verdict subtotals {index + 1}",
              sector["boundary_hits"] == sum(
                  1 for record in accumulated["records"]
                  if record["sector"] == index + 1 and record["verdict"] == "boundary") and
              sector["overlap_hits"] == sum(
                  1 for record in accumulated["records"]
                  if record["sector"] == index + 1 and record["verdict"] == "overlap"),
              "sector verdict subtotal mismatch")
    return {"summary": summary, "accumulated": accumulated}


def verify_reference_comparison(path: Path, label: str) -> dict[str, Any]:
    comparison = load_json(path)
    check(f"{label} independent reference zero difference",
          comparison.get("ok") is True and comparison.get("difference_count") == 0 and
          comparison.get("sector_mismatch_count") == 0 and
          comparison.get("verdict_mismatch_count") == 0 and
          comparison.get("detail_without_reference") == 0 and
          comparison.get("reference_without_detail") == 0,
          json.dumps(comparison, ensure_ascii=False))
    return comparison


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=".")
    parser.add_argument("--report", default="artifacts/final/acceptance-report.json")
    args = parser.parse_args()

    root = Path(args.root).resolve()
    acceptance = root / "artifacts" / "acceptance"
    final = root / "artifacts" / "final"
    binary = root / "build" / "sectorledger"

    check("C++ CLI binary exists", binary.is_file() and os_access_executable(binary), str(binary))

    base_definition_path = acceptance / "corpus" / "base" / "definition.json"
    base_definition = load_json(base_definition_path)
    base_reference_path = acceptance / "corpus" / "base" / "reference.jsonl"
    base_points_path = acceptance / "corpus" / "base" / "points.jsonl"

    verify_reference_comparison(final / "base-run" / "reference_comparison.json", "base")
    base_verified = verify_summary_against_details(
        final / "base-run" / "sector_summary.json",
        final / "base-run" / "details.jsonl",
        "base")
    base_summary = base_verified["summary"]
    base_records = base_verified["accumulated"]["records"]

    check("base definition label is carried by summary",
          base_summary["definition"]["definition_id"] == base_definition["definition_id"] and
          base_summary["definition"]["label"] == base_definition["label"],
          "definition label mismatch")
    check("base batch labels match submission",
          base_summary["batch"] == {
              "batch_label": "base-full-800k",
              "split_label": "whole-file-v1",
              "submission_order": "input-seed-20261211",
          },
          json.dumps(base_summary["batch"], ensure_ascii=False))

    canonical: dict[str, tuple[Any, ...]] = {}
    for record in base_records:
        canonical[record["point_id"]] = (
            int(record["sector"]),
            record["verdict"],
            float(record["angle_deg"]),
            float(record["boundary_angle_deg"]),
            float(record["distance_to_boundary_deg"]),
            record["definition_id"],
            record["definition_label"],
        )

    reference_count = 0
    reference_mismatches = 0
    for reference in iter_jsonl(base_reference_path):
        reference_count += 1
        actual = canonical.get(reference["point_id"])
        if actual is None or actual[0] != int(reference["sector"]) or actual[1] != reference["verdict"]:
            reference_mismatches += 1
    check("all 800150 reference IDs join to C++ details",
          reference_count == len(canonical) == 800150 and reference_mismatches == 0,
          f"reference={reference_count} details={len(canonical)} mismatches={reference_mismatches}")

    edge_cases = ["empty", "single", "same_direction", "same_boundary", "overlap_zero", "sectors_4096"]
    for case in edge_cases:
        case_dir = acceptance / "edge" / case
        out_dir = final / "edge" / case
        definition = load_json(case_dir / "definition.json")
        oracle = load_json(case_dir / "oracle_summary.json")
        verify_reference_comparison(out_dir / "reference_comparison.json", f"edge-{case}")
        verified = verify_summary_against_details(
            out_dir / "sector_summary.json", out_dir / "details.jsonl", f"edge-{case}")
        summary = verified["summary"]
        accumulated = verified["accumulated"]
        check(f"edge-{case} oracle sector counts",
              [sector["count"] for sector in summary["sectors"]] == oracle["sector_counts"],
              "oracle sector counts differ")
        check(f"edge-{case} oracle verdict counts",
              summary["boundary_hit_points"] == oracle["verdict_counts"]["boundary"] and
              summary["overlap_hit_points"] == oracle["verdict_counts"]["overlap"] and
              summary["interior_points"] == oracle["verdict_counts"]["interior"],
              "oracle verdict counts differ")
        check(f"edge-{case} definition label binding",
              summary["definition"]["definition_id"] == definition["definition_id"] and
              summary["definition"]["label"] == definition["label"],
              "edge definition label mismatch")
        if case == "empty":
            check("empty edge has zero details and zero sectors",
                  accumulated["total"] == 0 and
                  all(count == 0 for count in accumulated["counts"]),
                  "empty batch not all zero")
        if case == "single":
            check("single edge summary/detail agree at one",
                  accumulated["total"] == 1 and accumulated["counts"][0] == 1,
                  "single point accounting mismatch")

    replay_specs = [
        ("contiguous_shuffled", "split_contiguous_shuffled.json", "contiguous-20-shuffled"),
        ("interleaved_shuffled", "split_interleaved_shuffled.json", "interleaved-17-shuffled"),
    ]
    replay_summaries: list[dict[str, Any]] = []
    for directory_name, manifest_name, expected_split in replay_specs:
        out_dir = final / f"replay-{directory_name}"
        replay_summary = load_json(out_dir / "replay_summary.json")
        manifest = load_json(acceptance / "corpus" / "base" / manifest_name)
        replay_summaries.append(replay_summary)

        check(f"replay-{directory_name} labels",
              replay_summary["split_label"] == expected_split and
              replay_summary["submission_order"] == manifest["submission_order"] and
              replay_summary["batch_count"] == len(manifest["batches"]),
              f"{replay_summary['split_label']} / {replay_summary['submission_order']}")
        check(f"replay-{directory_name} totals match base",
              replay_summary["total_points"] == base_summary["valid_points"] and
              replay_summary["boundary_hit_points"] == base_summary["boundary_hit_points"] and
              replay_summary["overlap_hit_points"] == base_summary["overlap_hit_points"] and
              replay_summary["sector_counts"] == [s["count"] for s in base_summary["sectors"]] and
              replay_summary["sector_count_sum"] == base_summary["valid_points"],
              "replay aggregate differs from whole-file review")

        batch_summary_total = [0] * len(base_summary["sectors"])
        batch_files = sorted((out_dir / "batch_summaries").glob("*.json"))
        check(f"replay-{directory_name} batch summary files",
              len(batch_files) == len(manifest["batches"]),
              f"batch summaries={len(batch_files)} manifest={len(manifest['batches'])}")
        for batch_path in batch_files:
            batch_summary = load_json(batch_path)
            for index, sector in enumerate(batch_summary["sectors"]):
                batch_summary_total[index] += int(sector["count"])
        check(f"replay-{directory_name} per-batch summaries accumulate",
              batch_summary_total == replay_summary["sector_counts"],
              "batch summary accumulation mismatch")

        manifest_labels = {entry["batch_label"] for entry in manifest["batches"]}
        merged_count = 0
        mismatch_count = 0
        label_mismatch = 0
        for record in iter_jsonl(out_dir / "merged_details.jsonl"):
            merged_count += 1
            key = record["point_id"]
            expected = canonical.get(key)
            if expected is None:
                mismatch_count += 1
                continue
            actual_float = (float(record["angle_deg"]),
                            float(record["boundary_angle_deg"]),
                            float(record["distance_to_boundary_deg"]))
            if (int(record["sector"]) != expected[0] or record["verdict"] != expected[1] or
                    not close_float(actual_float[0], expected[2]) or
                    not close_float(actual_float[1], expected[3]) or
                    not close_float(actual_float[2], expected[4])):
                mismatch_count += 1
            if (record["definition_id"] != expected[5] or
                    record["definition_label"] != expected[6] or
                    record["split_label"] != expected_split or
                    record["submission_order"] != manifest["submission_order"] or
                    record["batch_label"] not in manifest_labels):
                label_mismatch += 1
        check(f"replay-{directory_name} merged details field-identical to canonical",
              merged_count == replay_summary["total_points"] == len(canonical) and
              mismatch_count == 0,
              f"merged={merged_count} mismatches={mismatch_count}")
        check(f"replay-{directory_name} every detail carries correct labels",
              label_mismatch == 0, f"label mismatches={label_mismatch}")

    check("two split schemes produce identical sector vectors",
          replay_summaries[0]["sector_counts"] == replay_summaries[1]["sector_counts"],
          "split-dependent sector counts")

    query = subprocess.run(
        [str(binary), "query", "--definition", str(base_definition_path),
         "--points", str(base_points_path), "--point-id", "P0000000001"],
        check=True, capture_output=True, text=True, cwd=str(root), timeout=30)
    query_record = json.loads(query.stdout)
    expected_p1 = canonical["P0000000001"]
    check("single-point query matches full detail",
          query_record["sector"] == expected_p1[0] and
          query_record["verdict"] == expected_p1[1] and
          close_float(query_record["angle_deg"], expected_p1[2]) and
          close_float(query_record["boundary_angle_deg"], expected_p1[3]) and
          close_float(query_record["distance_to_boundary_deg"], expected_p1[4]) and
          query_record["definition_id"] == base_definition["definition_id"],
          json.dumps(query_record, ensure_ascii=False))

    edge_single_points = acceptance / "edge" / "single" / "points.jsonl"
    edge_single_def = acceptance / "edge" / "single" / "definition.json"
    query_single = subprocess.run(
        [str(binary), "query", "--definition", str(edge_single_def),
         "--points", str(edge_single_points), "--point-id", "EDGE-SINGLE-0001"],
        check=True, capture_output=True, text=True, cwd=str(root), timeout=30)
    query_single_record = json.loads(query_single.stdout)
    check("edge single point query is consistent",
          query_single_record["sector"] == 1 and
          query_single_record["verdict"] == "interior" and
          close_float(query_single_record["angle_deg"], 37.25),
          query_single.stdout.strip())

    benchmark = load_json(final / "bench-standard.json")
    tps = float(benchmark["throughput_points_per_second"])
    p95 = float(benchmark["p95_latency_ms"])
    standard_pass = tps >= 20_000_000 and p95 <= 60.0
    high_pass = tps >= 50_000_000 and p95 <= 120.0
    check("500-batch benchmark satisfies one allowed combo",
          benchmark["batches"] == 500 and benchmark["warmup_batches"] == 20 and
          benchmark["points_per_batch"] == 200_000 and benchmark["total_points"] == 100_000_000 and
          (standard_pass or high_pass) and benchmark.get("passes_selected_combo") is True,
          f"tps={tps:.3f} p95={p95:.6f}ms standard={standard_pass} high={high_pass}")
    check("benchmark report combo label matches thresholds",
          (standard_pass and benchmark.get("selected_combo") == "standard_20m_60ms") or
          (high_pass and benchmark.get("selected_combo") == "high_50m_120ms"),
          str(benchmark.get("selected_combo")))

    memory_base = load_json(final / "memory-base.json")
    memory_scale4 = load_json(final / "memory-scale4.json")
    base_rss = float(memory_base["peak_rss_kib"])
    scale_rss = float(memory_scale4["peak_rss_kib"])
    rss_ratio = scale_rss / base_rss if base_rss else math.inf
    check("memory streams self-consistent and bounded",
          memory_base["processed_points"] == 1_000_000 and
          memory_scale4["processed_points"] == 4_000_000 and
          memory_base["sector_count_sum"] == 1_000_000 and
          memory_scale4["sector_count_sum"] == 4_000_000 and
          memory_base["peak_rss_mib"] <= 256.0 and
          memory_scale4["peak_rss_mib"] <= 256.0 and
          rss_ratio <= 2.5,
          f"base={base_rss}KiB scale4={scale_rss}KiB ratio={rss_ratio:.3f}")

    report = {
        "schema": "sectorledger.acceptance-report/v1",
        "ok": not FAILURES,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "check_count": len(CHECKS),
        "failure_count": len(FAILURES),
        "failures": FAILURES,
        "metrics": {
            "base_points": base_summary["valid_points"],
            "base_mismatch_reference": 0,
            "benchmark_throughput_points_per_second": tps,
            "benchmark_p95_latency_ms": p95,
            "benchmark_selected_combo": benchmark.get("selected_combo"),
            "memory_base_peak_rss_kib": base_rss,
            "memory_scale4_peak_rss_kib": scale_rss,
            "memory_rss_scale_ratio": rss_ratio,
        },
        "checks": CHECKS,
    }
    report_path = Path(args.report)
    if not report_path.is_absolute():
        report_path = root / report_path
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nAcceptance report: {report_path}")
    print(f"Checks={len(CHECKS)} failures={len(FAILURES)}")
    return 0 if not FAILURES else 1


def os_access_executable(path: Path) -> bool:
    import os

    return os.access(path, os.X_OK)


if __name__ == "__main__":
    raise SystemExit(main())
