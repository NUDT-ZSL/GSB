#!/usr/bin/env python3
"""End-to-end acceptance for the embroidery review kernel."""
from __future__ import annotations

import argparse
import json
import os
import resource
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle


class Reporter:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, requirement: str, name: str, condition: bool, detail: str = "") -> bool:
        item = {"requirement": requirement, "name": name, "pass": bool(condition),
                "detail": detail}
        self.checks.append(item)
        print(f"[{'PASS' if condition else 'FAIL'}] {requirement} {name}" +
              (f" -- {detail}" if detail and not condition else ""))
        return bool(condition)

    @property
    def passed(self) -> bool:
        return all(item["pass"] for item in self.checks)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_oracle_process(dataset: Path, reference_path: Path) -> dict[str, Any]:
    oracle_script = Path(__file__).resolve().with_name("oracle.py")
    process = subprocess.run(
        [sys.executable, str(oracle_script), "--dataset", str(dataset),
         "--out", str(reference_path)],
        text=True, capture_output=True, check=False, timeout=120.0)
    if process.returncode != 0:
        raise AssertionError(
            f"oracle failed for {dataset}\nSTDOUT:\n{process.stdout[-4000:]}\n"
            f"STDERR:\n{process.stderr[-4000:]}")
    return load_json(reference_path)


def run_cli(exe: Path, arguments: list[str], timeout: float = 60.0) -> subprocess.CompletedProcess[str]:
    process = subprocess.run([str(exe), *arguments], cwd=exe.parent.parent,
                            text=True, capture_output=True, check=False, timeout=timeout)
    if process.returncode != 0:
        raise AssertionError(
            f"CLI failed rc={process.returncode}\nCMD: {exe} {' '.join(arguments)}\n"
            f"STDOUT:\n{process.stdout[-4000:]}\nSTDERR:\n{process.stderr[-4000:]}")
    return process


def cell_key(cell: dict[str, Any]) -> tuple[int, int]:
    return int(cell["station_id"]), int(cell["color_segment_id"])


def percentile_nearest_rank(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math_ceil(percentile * len(ordered)) - 1)
    return ordered[min(index, len(ordered) - 1)]


def math_ceil(value: float) -> int:
    import math
    return math.ceil(value)


def compare_report(reporter: Reporter, label: str, report: dict[str, Any],
                   reference: dict[str, Any], requirement: str = "r1/r2/r6/r7") -> dict[str, Any]:
    actual_cells = [cell for cell in report["units"]]
    expected_cells = reference["units"]
    reporter.check(requirement, f"{label}: unit count",
                   len(actual_cells) == len(expected_cells),
                   f"actual={len(actual_cells)} expected={len(expected_cells)}")

    actual_by_key = {cell_key(cell): cell for cell in actual_cells}
    expected_by_key = {cell_key(cell): cell for cell in expected_cells}
    reporter.check(requirement, f"{label}: exact legal unit set",
                   set(actual_by_key) == set(expected_by_key),
                   f"missing={sorted(set(expected_by_key) - set(actual_by_key))[:10]} "
                   f"extra={sorted(set(actual_by_key) - set(expected_by_key))[:10]}")

    integer_fields = ["stitch_count", "out_of_bounds_count", "color_segment_count",
                      "distance_gap_count"]
    integer_mismatches: list[dict[str, Any]] = []
    relative_errors: list[float] = []
    max_error = 0.0
    for expected in expected_cells:
        key = cell_key(expected)
        actual = actual_by_key.get(key)
        if actual is None:
            integer_mismatches.append({"unit": key, "reason": "missing"})
            continue
        for field in integer_fields:
            if int(actual[field]) != int(expected[field]):
                integer_mismatches.append({"unit": key, "field": field,
                                           "actual": actual[field], "expected": expected[field]})
        if bool(actual["blocked"]) != (int(expected["out_of_bounds_count"]) > 0):
            integer_mismatches.append({"unit": key, "field": "blocked"})
        expected_average = expected["average_stitch_distance_mm"]
        actual_average = actual["average_stitch_distance_mm"]
        if expected_average is None:
            if actual_average is not None or actual["average_distance_status"] != expected[
                    "average_distance_status"]:
                integer_mismatches.append({"unit": key, "field": "average_null_status",
                                           "actual": actual_average,
                                           "actual_status": actual["average_distance_status"],
                                           "expected_status": expected["average_distance_status"]})
        else:
            if actual_average is None:
                integer_mismatches.append({"unit": key, "field": "average_missing",
                                           "expected": expected_average})
            else:
                denominator = max(abs(expected_average), 1e-300)
                error = abs(float(actual_average) - float(expected_average)) / denominator
                relative_errors.append(error)
                max_error = max(max_error, error)

    reporter.check(requirement, f"{label}: all integer statistics zero difference",
                   not integer_mismatches, json.dumps(integer_mismatches[:8], ensure_ascii=False))

    actual_totals = report["totals"]
    expected_totals = reference["totals"]
    total_mismatches = []
    for field, expected_value in expected_totals.items():
        if field not in actual_totals or int(actual_totals[field]) != int(expected_value):
            total_mismatches.append({"field": field, "actual": actual_totals.get(field),
                                     "expected": expected_value})
    reporter.check(requirement, f"{label}: batch totals exact", not total_mismatches,
                   json.dumps(total_mismatches, ensure_ascii=False))

    actual_verdict = report["verdict"]
    expected_verdict = reference["verdict"]
    verdict_ok = (actual_verdict["decision_code"] == expected_verdict["decision_code"] and
                  actual_verdict["reason_codes"] == expected_verdict["reason_codes"] and
                  len(actual_verdict["return_scope"]) == len(expected_verdict["return_scope"]))
    for actual_unit, expected_unit in zip(actual_verdict["return_scope"],
                                          expected_verdict["return_scope"]):
        for field in ["station_id", "color_segment_id", "stitch_count",
                      "out_of_bounds_count", "color_segment_count"]:
            if int(actual_unit[field]) != int(expected_unit[field]):
                verdict_ok = False
        if expected_unit["average_stitch_distance_mm"] is not None and \
                actual_unit["average_stitch_distance_mm"] is not None:
            error = abs(float(actual_unit["average_stitch_distance_mm"]) -
                        float(expected_unit["average_stitch_distance_mm"])) / max(
                abs(expected_unit["average_stitch_distance_mm"]), 1e-300)
            max_error = max(max_error, error)
            relative_errors.append(error)
    reporter.check("r6", f"{label}: verdict and return scope match reference", verdict_ok,
                   f"actual={actual_verdict['decision_code']} "
                   f"expected={expected_verdict['decision_code']}")

    metrics = {
        "compared_average_units": len(relative_errors),
        "median_relative_error": statistics.median(relative_errors) if relative_errors else 0.0,
        "p99_relative_error": percentile_nearest_rank(relative_errors, 0.99),
        "max_relative_error": max_error,
    }
    reporter.check("r2", f"{label}: median relative distance error <= 1e-9",
                   metrics["median_relative_error"] <= 1e-9,
                   f"median={metrics['median_relative_error']:.3e}")
    reporter.check("r2", f"{label}: p99 relative distance error <= 1e-7",
                   metrics["p99_relative_error"] <= 1e-7,
                   f"p99={metrics['p99_relative_error']:.3e}")
    reporter.check("r2", f"{label}: max unit relative distance error <= 1e-7",
                   metrics["max_relative_error"] <= 1e-7,
                   f"max={metrics['max_relative_error']:.3e}")
    return {"metrics": metrics, "integer_mismatch_count": len(integer_mismatches),
            "total_mismatch_count": len(total_mismatches)}


def cli_args(dataset: Path, records: list[Path] | None = None, out: Path | None = None,
             csv_path: Path | None = None, batch_id: str = "verify") -> list[str]:
    records = records or [dataset / "records.bin"]
    arguments = ["analyze"]
    for record in records:
        arguments.extend(["--records", str(record)])
    arguments.extend([
        "--stations", str(dataset / "stations.txt"),
        "--colors", str(dataset / "colors.txt"),
        "--boundary", str(dataset / "boundary.properties"),
        "--scales", str(dataset / "scales.properties"),
        "--batch-id", batch_id,
    ])
    if out is not None:
        arguments.extend(["--out", str(out)])
    if csv_path is not None:
        arguments.extend(["--cells-csv", str(csv_path)])
    return arguments


def check_csv(reporter: Reporter, label: str, csv_path: Path, report: dict[str, Any]) -> None:
    lines = csv_path.read_text(encoding="utf-8").strip().splitlines()
    reporter.check("r7", f"{label}: CSV has header and one row per legal unit",
                   len(lines) == len(report["units"]) + 1,
                   f"csv_rows={len(lines) - 1} units={len(report['units'])}")
    by_key = {}
    for line in lines[1:]:
        parts = line.split(",")
        by_key[(int(parts[0]), int(parts[1]))] = parts
    mismatches = []
    for cell in report["units"]:
        parts = by_key.get(cell_key(cell))
        if parts is None:
            mismatches.append((cell_key(cell), "missing"))
            continue
        if int(parts[2]) != int(cell["stitch_count"]) or \
                int(parts[3]) != int(cell["out_of_bounds_count"]) or \
                int(parts[4]) != int(cell["color_segment_count"]):
            mismatches.append((cell_key(cell), "value"))
    reporter.check("r7", f"{label}: CSV values are directly queryable", not mismatches,
                   json.dumps(mismatches[:5], ensure_ascii=False))


def shuffle_record_file(source: Path, destination: Path, seed: int) -> int:
    data = source.read_bytes()
    if len(data) % oracle.RECORD_SIZE:
        raise AssertionError(f"cannot shuffle truncated file {source}")
    records = [data[index:index + oracle.RECORD_SIZE]
               for index in range(0, len(data), oracle.RECORD_SIZE)]
    import random
    random.Random(seed).shuffle(records)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(b"".join(records))
    return len(records)


def split_record_file(source: Path, directory: Path, chunk_count: int) -> list[Path]:
    data = source.read_bytes()
    record_count = len(data) // oracle.RECORD_SIZE
    boundaries = [round(index * record_count / chunk_count) for index in range(chunk_count + 1)]
    paths = []
    directory.mkdir(parents=True, exist_ok=True)
    for index in range(chunk_count):
        start = boundaries[index] * oracle.RECORD_SIZE
        end = boundaries[index + 1] * oracle.RECORD_SIZE
        path = directory / f"chunk-{index:02d}.bin"
        path.write_bytes(data[start:end])
        paths.append(path)
    return paths


def canonical_signature(report: dict[str, Any]) -> list[list[Any]]:
    return [[cell["station_id"], cell["color_segment_id"], cell["stitch_count"],
             cell["out_of_bounds_count"], cell["color_segment_count"],
             cell["distance_gap_count"], cell["average_stitch_distance_mm"],
             cell["average_distance_status"]] for cell in report["units"]]


def run_performance_round(exe: Path, dataset: Path, work: Path, label: str,
                          round_index: int) -> dict[str, Any]:
    out = work / "perf" / f"{label}-{round_index}.json"
    arguments = cli_args(dataset, out=out, batch_id=f"perf-{label}-{round_index}")
    started = time.perf_counter()
    run_cli(exe, arguments, timeout=30.0)
    elapsed = time.perf_counter() - started
    report = load_json(out)
    return {
        "round": round_index,
        "wall_seconds": elapsed,
        "wall_ms": elapsed * 1000.0,
        "analysis_elapsed_ms": report["timing"]["analysis_elapsed_ms"],
        "peak_rss_kib": report["timing"]["peak_rss_kib"],
        "peak_rss_mib": report["timing"]["peak_rss_mib"],
        "input_records": report["totals"]["input_records"],
    }


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math_ceil(fraction * len(ordered)) - 1)
    return ordered[min(index, len(ordered) - 1)]


def resource_combo_ok(elapsed_seconds: float, rss_mib: float) -> tuple[bool, str]:
    if elapsed_seconds <= 3.0 and rss_mib <= 256.0:
        return True, "<=3.0s with <=256MiB"
    if elapsed_seconds <= 1.8 and rss_mib <= 512.0:
        return True, "<=1.8s with <=512MiB"
    return False, "outside allowed time/memory combinations"


DATASET_NAMES = ["edge-single", "edge-mixed", "edge-boundary", "base", "large"]


def run_correctness_suite(reporter: Reporter, root: Path, corpus: Path,
                           exe: Path, work: Path) -> dict[str, Any]:
    summaries: dict[str, Any] = {}
    for name in DATASET_NAMES:
        dataset = corpus / name
        if not dataset.is_dir():
            raise FileNotFoundError(f"missing generated dataset {dataset}")
        reference_path = work / "reference" / f"{name}.reference.json"
        reference = run_oracle_process(dataset, reference_path)

        report_path = work / "reports" / f"{name}.json"
        csv_path = work / "reports" / f"{name}.cells.csv"
        run_cli(exe, cli_args(dataset, out=report_path, csv_path=csv_path, batch_id=name))
        report = load_json(report_path)
        comparison = compare_report(reporter, name, report, reference)
        check_csv(reporter, name, csv_path, report)
        summaries[name] = {
            "report": str(report_path),
            "reference": str(reference_path),
            "totals": report["totals"],
            "verdict": report["verdict"]["decision_code"],
            "precision": comparison["metrics"],
            "timing": report["timing"],
        }

    mixed = load_json(work / "reports" / "edge-mixed.json")
    mixed_cells = {cell_key(cell): cell for cell in mixed["units"]}
    reporter.check("r1/r4", "edge-mixed retains zero station 3 all colors",
                   all(mixed_cells[(3, color)]["stitch_count"] == 0 for color in (1, 2, 3)),
                   json.dumps({str(k): v["stitch_count"] for k, v in mixed_cells.items() if k[0] == 3}))
    reporter.check("r1", "edge-mixed long same-color run has 24 stitches and one segment",
                   mixed_cells[(1, 1)]["stitch_count"] == 24 and
                   mixed_cells[(1, 1)]["color_segment_count"] == 1 and
                   mixed_cells[(1, 1)]["distance_gap_count"] == 23 and
                   abs(mixed_cells[(1, 1)]["average_stitch_distance_mm"] - 0.04) < 1e-12,
                   json.dumps(mixed_cells[(1, 1)], ensure_ascii=False))
    reporter.check("r1", "edge-mixed dense switching creates nine singleton color-2 segments",
                   mixed_cells[(1, 2)]["stitch_count"] == 9 and
                   mixed_cells[(1, 2)]["color_segment_count"] == 9 and
                   mixed_cells[(1, 2)]["out_of_bounds_count"] == 1,
                   json.dumps(mixed_cells[(1, 2)], ensure_ascii=False))
    reporter.check("r6/r7", "edge-mixed return scope is exactly station 1 color 2",
                   mixed["verdict"]["decision_code"] == "RETURN_REQUIRED" and
                   [(u["station_id"], u["color_segment_id"]) for u in mixed["verdict"]["return_scope"]] == [(1, 2)],
                   json.dumps(mixed["verdict"], ensure_ascii=False))

    single = load_json(work / "reports" / "edge-single.json")
    reporter.check("r1", "edge-single keeps one stitch batch and undefined average",
                    single["totals"]["unique_stitches"] == 1 and
                    single["units"][0]["average_stitch_distance_mm"] is None and
                    single["units"][0]["average_distance_status"] == "single_point_runs_without_internal_gap",
                    json.dumps(single["units"][0], ensure_ascii=False))

    boundary = load_json(work / "reports" / "edge-boundary.json")
    boundary_oob = sum(cell["out_of_bounds_count"] for cell in boundary["units"])
    reporter.check("r2", "int32 boundary cases classify exactly three outside points",
                    boundary_oob == 3 and boundary["totals"]["out_of_bounds_stitches"] == 3,
                    f"oob={boundary_oob}")
    return summaries


def run_determinism_suite(reporter: Reporter, corpus: Path, exe: Path,
                           work: Path) -> dict[str, Any]:
    base = corpus / "base"
    det = work / "determinism"
    shuffled_path = det / "base-shuffled.bin"
    shuffled_count = shuffle_record_file(base / "records.bin", shuffled_path, 424242)
    shuffled_report_path = det / "report-shuffled.json"
    run_cli(exe, cli_args(base, records=[shuffled_path], out=shuffled_report_path,
                         batch_id="determinism-shuffled"))

    chunks = split_record_file(base / "records.bin", det / "chunks", 8)
    chunks_report_path = det / "report-chunks.json"
    run_cli(exe, cli_args(base, records=chunks, out=chunks_report_path,
                         batch_id="determinism-chunks"))
    reversed_report_path = det / "report-chunks-reversed.json"
    run_cli(exe, cli_args(base, records=list(reversed(chunks)), out=reversed_report_path,
                         batch_id="determinism-reversed"))

    baseline = load_json(work / "reports" / "base.json")
    shuffled = load_json(shuffled_report_path)
    chunked = load_json(chunks_report_path)
    reversed_chunks = load_json(reversed_report_path)
    signatures = {
        "baseline": canonical_signature(baseline),
        "shuffled": canonical_signature(shuffled),
        "chunks": canonical_signature(chunked),
        "chunks_reversed_order": canonical_signature(reversed_chunks),
    }
    same = signatures["baseline"] == signatures["shuffled"] == signatures["chunks"] == signatures[
        "chunks_reversed_order"]
    reporter.check("r8", "shuffle, eight-way split and reversed chunk order preserve every unit",
                    same, "canonical unit signatures differ")
    verdict_same = (baseline["verdict"]["decision_code"] == shuffled["verdict"]["decision_code"] ==
                    chunked["verdict"]["decision_code"] == reversed_chunks["verdict"]["decision_code"] and
                    [cell_key(u) for u in baseline["verdict"]["return_scope"]] ==
                    [cell_key(u) for u in chunked["verdict"]["return_scope"]])
    reporter.check("r8", "conclusion and return scope are order/partition invariant", verdict_same)
    reporter.check("r8", "transformed record counts are preserved",
                    shuffled["totals"]["input_records"] == baseline["totals"]["input_records"] ==
                    chunked["totals"]["input_records"] == shuffled_count,
                    f"shuffled_records={shuffled_count}")
    return {"shuffled_records": shuffled_count, "chunk_count": len(chunks), "signature_equal": same}


def run_performance_suite(reporter: Reporter, corpus: Path, exe: Path,
                          work: Path, rounds: int) -> dict[str, Any]:
    performance: dict[str, Any] = {}
    for name in ("base", "large"):
        dataset = corpus / name
        run_performance_round(exe, dataset, work, name, "warmup")
        samples = [run_performance_round(exe, dataset, work, name, index)
                   for index in range(rounds)]
        walls = [sample["wall_seconds"] for sample in samples]
        rss_values = [sample["peak_rss_mib"] for sample in samples]
        worst_wall = max(walls)
        best_wall = min(walls)
        median_wall = statistics.median(walls)
        peak_rss = max(rss_values)
        combo_ok, combo_name = resource_combo_ok(worst_wall, peak_rss)
        reporter.check("r3", f"{name}: worst measured round fits allowed time/memory combo",
                        combo_ok, f"worst={worst_wall:.3f}s peak_rss={peak_rss:.1f}MiB {combo_name}")
        reporter.check("r3", f"{name}: median whole-batch wall time <= 3.0s",
                        median_wall <= 3.0, f"median={median_wall:.3f}s")
        performance[name] = {
            "samples": samples,
            "best_wall_seconds": best_wall,
            "median_wall_seconds": median_wall,
            "worst_wall_seconds": worst_wall,
            "peak_rss_mib": peak_rss,
            "allowed_combo": combo_name if combo_ok else "NONE",
        }

    base_records = performance["base"]["samples"][0]["input_records"]
    large_records = performance["large"]["samples"][0]["input_records"]
    record_ratio = large_records / base_records
    time_ratio = performance["large"]["median_wall_seconds"] / max(
        performance["base"]["median_wall_seconds"], 1e-9)
    allowed_time_ratio = 1.0 + 1.3 * (record_ratio - 1.0)
    rss_growth_mib = performance["large"]["peak_rss_mib"] - performance["base"]["peak_rss_mib"]
    reporter.check("r5", "fourfold record ratio is approximately four",
                    3.8 <= record_ratio <= 4.2, f"ratio={record_ratio:.3f}")
    reporter.check("r5", "time growth <= 1 + 1.3 * scale growth",
                    time_ratio <= allowed_time_ratio,
                    f"time_ratio={time_ratio:.3f} allowed<={allowed_time_ratio:.3f}")
    reporter.check("r5", "peak RSS growth <= 192 MiB", rss_growth_mib <= 192.0,
                    f"growth={rss_growth_mib:.1f}MiB")
    performance["scale"] = {
        "base_records": base_records,
        "large_records": large_records,
        "record_ratio": record_ratio,
        "median_time_ratio": time_ratio,
        "allowed_time_ratio": allowed_time_ratio,
        "rss_growth_mib": rss_growth_mib,
    }
    return performance


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify embroidery review acceptance")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--corpus", type=Path, default=None)
    parser.add_argument("--exe", type=Path, default=None)
    parser.add_argument("--work", type=Path, default=None)
    parser.add_argument("--perf-rounds", type=int, default=3)
    parser.add_argument("--skip-performance", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    corpus = (args.corpus or root / "artifacts" / "corpus").resolve()
    exe = (args.exe or root / "build" / "embroidery_review").resolve()
    work = (args.work or root / "artifacts" / "acceptance").resolve()
    work.mkdir(parents=True, exist_ok=True)
    (work / "reference").mkdir(exist_ok=True)
    (work / "reports").mkdir(exist_ok=True)
    (work / "perf").mkdir(exist_ok=True)

    if not exe.is_file():
        print(f"missing executable {exe}; run ./build.sh first", file=sys.stderr)
        return 4

    reporter = Reporter()
    summaries = run_correctness_suite(reporter, root, corpus, exe, work)
    performance = {} if args.skip_performance else run_performance_suite(
        reporter, corpus, exe, work, args.perf_rounds)
    determinism = run_determinism_suite(reporter, corpus, exe, work)

    report = {
        "tool": "embroidery-review-acceptance",
        "overall_pass": reporter.passed,
        "check_count": len(reporter.checks),
        "failed_count": sum(1 for check in reporter.checks if not check["pass"]),
        "datasets": summaries,
        "determinism": determinism,
        "performance": performance,
        "checks": reporter.checks,
    }
    report_path = work / "acceptance-report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    summary_path = work / "summary.txt"
    precision_lines = []
    for name, summary in summaries.items():
        precision = summary["precision"]
        precision_lines.append(
            f"{name}: units={summary['totals']['legal_units']} "
            f"verdict={summary['verdict']} median_rel={precision['median_relative_error']:.3e} "
            f"p99_rel={precision['p99_relative_error']:.3e} max_rel={precision['max_relative_error']:.3e}")
    perf_lines = []
    if performance:
        for name in ("base", "large"):
            item = performance[name]
            perf_lines.append(
                f"{name}: best={item['best_wall_seconds']:.3f}s median={item['median_wall_seconds']:.3f}s "
                f"worst={item['worst_wall_seconds']:.3f}s rss={item['peak_rss_mib']:.1f}MiB "
                f"combo={item['allowed_combo']}")
        scale = performance["scale"]
        perf_lines.append(
            f"scale: records_ratio={scale['record_ratio']:.3f} time_ratio="
            f"{scale['median_time_ratio']:.3f}/{scale['allowed_time_ratio']:.3f} "
            f"rss_growth={scale['rss_growth_mib']:.1f}MiB")
    summary_text = "\n".join([
        "Embroidery review acceptance summary",
        f"overall_pass={reporter.passed}",
        f"checks={len(reporter.checks)} passed={len(reporter.checks) - report['failed_count']} "
        f"failed={report['failed_count']}",
        *precision_lines,
        *perf_lines,
        f"report={report_path}",
        "ACCEPTANCE_OK" if reporter.passed else "ACCEPTANCE_FAILED",
    ]) + "\n"
    summary_path.write_text(summary_text, encoding="utf-8")
    print("\n" + summary_text)
    return 0 if reporter.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
