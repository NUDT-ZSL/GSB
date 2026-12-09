from __future__ import annotations

import shutil
import platform
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import torch

from . import __version__
from .accounting import barcode_set, load_reference, load_result_records
from .gates import evaluate_performance, evaluate_scaling
from .report import render_markdown
from .sharding import assert_snapshot_compatible, load_shard_declaration
from .utils import read_json, write_json
from .verification import verify_run_directory


def _aggregate_performance(reports: list[dict[str, Any]]) -> dict[str, Any]:
    walls = [float(report["wall_seconds"]) for report in reports]
    return {
        "wall_seconds": statistics.median(walls),
        "repeat_wall_seconds": walls,
        "memory": {
            "tree_pss_peak_bytes": max(int(report["memory"]["tree_pss_peak_bytes"]) for report in reports),
            "tree_rss_peak_bytes": max(int(report["memory"]["tree_rss_peak_bytes"]) for report in reports),
            "max_process_peak_rss_bytes": max(
                int(report["memory"]["max_process_peak_rss_bytes"]) for report in reports
            ),
        },
    }


def check_batch_consistency(root: Path, summary: dict[str, Any]) -> dict[str, Any]:
    batch = summary["batch"]
    manifest = read_json(root / "data" / batch / "manifest.json")
    input_barcodes = barcode_set(manifest)
    reference_by_id = load_reference(root / "runs" / "reference" / batch)

    samples_compared = 0
    exact_field_mismatches = 0
    barcode_set_mismatches = 0
    max_confidence_abs_diff = 0.0
    first_mismatches: list[dict[str, Any]] = []
    baseline_by_case: dict[str, dict[str, dict[str, Any]]] = {}

    for case in summary["cases"]:
        run_dir = Path(case["run_dir"])
        measured_by_id = load_result_records(run_dir)
        baseline_by_case[case["case_id"]] = measured_by_id
        if set(measured_by_id) != set(reference_by_id):
            exact_field_mismatches += 1
            first_mismatches.append({"case_id": case["case_id"], "issue": "sample_id_set"})

        output_barcodes = {record["barcode"] for record in measured_by_id.values()}
        if output_barcodes != input_barcodes:
            barcode_set_mismatches += 1

        baseline = next(iter(baseline_by_case.values()))
        for sample_id, measured in measured_by_id.items():
            reference = reference_by_id.get(sample_id)
            if reference is None:
                continue
            samples_compared += 1
            confidence_diff = abs(float(measured["confidence"]) - float(reference["confidence"]))
            max_confidence_abs_diff = max(max_confidence_abs_diff, confidence_diff)
            if (
                int(measured["route_label"]) != int(reference["reference_route_label"])
                or float(measured["confidence"]) != float(reference["confidence"])
                or [float(value) for value in measured["probabilities"]]
                != [float(value) for value in reference["probabilities"]]
            ):
                exact_field_mismatches += 1
                if len(first_mismatches) < 20:
                    first_mismatches.append(
                        {
                            "case_id": case["case_id"],
                            "sample_id": sample_id,
                            "issue": "reference_field_mismatch",
                        }
                    )

            baseline_record = baseline.get(sample_id)
            if baseline_record is not None and case["case_id"] != summary["cases"][0]["case_id"]:
                if (
                    int(measured["route_label"]) != int(baseline_record["route_label"])
                    or float(measured["confidence"]) != float(baseline_record["confidence"])
                    or measured["barcode"] != baseline_record["barcode"]
                    or [float(value) for value in measured["probabilities"]]
                    != [float(value) for value in baseline_record["probabilities"]]
                ):
                    exact_field_mismatches += 1
                    if len(first_mismatches) < 20:
                        first_mismatches.append(
                            {
                                "case_id": case["case_id"],
                                "sample_id": sample_id,
                                "issue": "cross_split_field_mismatch",
                            }
                        )

    return {
        "pass": exact_field_mismatches == 0 and barcode_set_mismatches == 0,
        "samples_compared": samples_compared,
        "exact_field_mismatches": exact_field_mismatches,
        "barcode_set_mismatches": barcode_set_mismatches,
        "max_confidence_abs_diff": max_confidence_abs_diff,
        "first_mismatches": first_mismatches,
    }


def check_snapshots_and_accounts(root: Path, summary: dict[str, Any]) -> dict[str, Any]:
    snapshots_checked = 0
    accounts_recomputed = 0
    errors: list[dict[str, Any]] = []
    for case in summary["cases"]:
        run_dir = Path(case["run_dir"])
        try:
            snapshot = read_json(run_dir / "snapshot.json")
            report = read_json(run_dir / "run_report.json")
            batch = report["batch"]
            manifest = read_json(root / "data" / batch / "manifest.json")
            declaration = load_shard_declaration(root, int(report["config"]["shard_count"]))
            assert_snapshot_compatible(snapshot, manifest, declaration)
            snapshots_checked += 1
            verification = verify_run_directory(root, run_dir)
            accounts_recomputed += 1
            if not verification["account_recomputation_pass"]:
                errors.append({"case_id": case["case_id"], "issue": "account recomputation mismatch"})
        except Exception as exc:  # noqa: BLE001 - aggregate all verification failures
            errors.append({"case_id": case["case_id"], "issue": repr(exc)})
    return {
        "pass": not errors,
        "snapshots_checked": snapshots_checked,
        "accounts_recomputed": accounts_recomputed,
        "errors": errors,
    }


def evaluate_matrix(root: str | Path, matrix_id: str, output_dir: str | Path) -> dict[str, Any]:
    root = Path(root)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    batch_data: dict[str, Any] = {}
    global_label_mismatches = 0
    global_ownership_mismatches = 0
    global_max_rel = 0.0
    global_max_p99 = 0.0
    total_cases = 0
    all_case_pass = True
    consistency_results: dict[str, Any] = {}
    snapshot_results: dict[str, Any] = {}

    for batch in ("base", "scaled"):
        summary_path = root / "runs" / batch / matrix_id / "matrix_summary.json"
        summary = read_json(summary_path)
        consistency = check_batch_consistency(root, summary)
        snapshot_check = check_snapshots_and_accounts(root, summary)
        consistency_results[batch] = consistency
        snapshot_results[batch] = snapshot_check

        case_results = []
        for case in summary["cases"]:
            case_results.append(
                {
                    "case_id": case["case_id"],
                    "config": case["config"],
                    "run_dir": case["run_dir"],
                    "pass": case["pass"],
                    "wall_seconds": case["wall_seconds"],
                    "label_mismatches": case["label_mismatches"],
                    "ownership_mismatches": case["ownership_mismatches"],
                    "max_relative_error": case["max_relative_confidence_error"],
                    "p99_relative_error": case["p99_relative_confidence_error"],
                }
            )
            global_label_mismatches += int(case["label_mismatches"])
            global_ownership_mismatches += int(case["ownership_mismatches"])
            global_max_rel = max(global_max_rel, float(case["max_relative_confidence_error"]))
            global_max_p99 = max(global_max_p99, float(case["p99_relative_confidence_error"]))
            total_cases += 1
            all_case_pass = all_case_pass and bool(case["pass"])

        batch_data[batch] = {
            "matrix_dir": summary["matrix_dir"],
            "production_shards": summary["production_shards"],
            "performance_repeat_count": len(summary["performance_reports"]),
            "all_cases_pass": summary["all_cases_pass"],
            "case_results": case_results,
            "performance_case_ids": summary["performance_case_ids"],
            "performance_reports": summary["performance_reports"],
            "consistency": consistency,
            "snapshot_check": snapshot_check,
        }
        all_case_pass = all_case_pass and consistency["pass"] and snapshot_check["pass"]

    base_reference_metrics = read_json(root / "runs" / "reference" / "base" / "reference_metrics.json")
    scaled_reference_metrics = read_json(root / "runs" / "reference" / "scaled" / "reference_metrics.json")

    base_perf_reports = batch_data["base"]["performance_reports"]
    scaled_perf_reports = batch_data["scaled"]["performance_reports"]
    base_aggregate = _aggregate_performance(base_perf_reports)
    scaled_aggregate = _aggregate_performance(scaled_perf_reports)
    performance = evaluate_performance(base_reference_metrics, base_aggregate)
    scaling = evaluate_scaling(base_aggregate, scaled_aggregate)

    correctness_gate = {
        "pass": all_case_pass and global_label_mismatches == 0 and global_ownership_mismatches == 0,
        "case_count": total_cases,
        "label_mismatches": global_label_mismatches,
        "ownership_mismatches": global_ownership_mismatches,
        "global_max_rel_error": global_max_rel,
        "global_max_p99": global_max_p99,
    }
    consistency_gate = {
        "pass": all(item["pass"] for item in consistency_results.values()),
        "samples_compared": sum(item["samples_compared"] for item in consistency_results.values()),
        "exact_field_mismatches": sum(item["exact_field_mismatches"] for item in consistency_results.values()),
        "barcode_set_mismatches": sum(item["barcode_set_mismatches"] for item in consistency_results.values()),
        "by_batch": consistency_results,
    }
    snapshot_gate = {
        "pass": all(item["pass"] for item in snapshot_results.values()),
        "snapshots_checked": sum(item["snapshots_checked"] for item in snapshot_results.values()),
        "accounts_recomputed": sum(item["accounts_recomputed"] for item in snapshot_results.values()),
        "errors": [error for item in snapshot_results.values() for error in item["errors"]],
    }
    scaling_gate = {
        **scaling,
        "scaled_correctness_pass": batch_data["scaled"]["all_cases_pass"],
        "scaled_ownership_mismatches": global_ownership_mismatches,
    }
    scaling_gate["pass"] = scaling["pass"] and batch_data["scaled"]["all_cases_pass"]

    go_live = (
        correctness_gate["pass"]
        and consistency_gate["pass"]
        and snapshot_gate["pass"]
        and performance["pass"]
        and scaling_gate["pass"]
    )
    verdict = {
        "decision": "GO_LIVE" if go_live else "CONTINUE_CONVERGENCE",
        "go_live": go_live,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "kernel_version": __version__,
        "matrix_id": matrix_id,
        "root": str(root),
        "environment": {
            "python": sys.version.split()[0],
            "executable": sys.executable,
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": int(__import__("os").cpu_count() or 1),
            "torch": torch.__version__,
            "numpy": np.__version__,
        },
        "gates": {
            "required_matrix_correctness": correctness_gate,
            "ownership_and_cross_split_consistency": consistency_gate,
            "snapshot_version_compatibility": snapshot_gate,
            "performance_time_memory_tradeoff": performance,
            "fourfold_scaling": scaling_gate,
        },
        "batches": {
            batch: {
                "matrix_dir": data["matrix_dir"],
                "all_cases_pass": data["all_cases_pass"],
                "case_results": data["case_results"],
                "performance_case_ids": data["performance_case_ids"],
                "base_reference_metrics": base_reference_metrics if batch == "base" else None,
                "scaled_reference_metrics": scaled_reference_metrics if batch == "scaled" else None,
            }
            for batch, data in batch_data.items()
        },
        "artifacts": {
            "final_verdict_json": str(output_dir / "final_verdict.json"),
            "acceptance_report_markdown": str(output_dir / "ACCEPTANCE_REPORT.md"),
            "stable_final_verdict_json": str(root / "final_verdict.json"),
            "stable_acceptance_report_markdown": str(root / "ACCEPTANCE_REPORT.md"),
            "latest_acceptance_symlink": str(root / "latest-acceptance"),
            "base_matrix_summary": str(root / "runs" / "base" / matrix_id / "matrix_summary.json"),
            "scaled_matrix_summary": str(root / "runs" / "scaled" / matrix_id / "matrix_summary.json"),
            "base_reference_account": str(root / "runs" / "reference" / "base" / "reference.jsonl"),
            "scaled_reference_account": str(root / "runs" / "reference" / "scaled" / "reference.jsonl"),
        },
        "reproduction_command": (
            "python3 -m parcel_shard_kernel.cli acceptance "
            f"--root {root} --base-samples 256 --scale-factor 4 "
            f"--production-shards {batch_data['base']['production_shards']} "
            f"--performance-repeats {batch_data['base']['performance_repeat_count']} "
            "--reference-threads 1 --reference-timing-repeats 5"
        ),
    }
    write_json(output_dir / "final_verdict.json", verdict)
    markdown = render_markdown(verdict)
    (output_dir / "ACCEPTANCE_REPORT.md").write_text(markdown, encoding="utf-8")
    shutil.copy2(output_dir / "ACCEPTANCE_REPORT.md", root / "ACCEPTANCE_REPORT.md")
    shutil.copy2(output_dir / "final_verdict.json", root / "final_verdict.json")
    latest_link = root / "latest-acceptance"
    if latest_link.is_symlink() or latest_link.exists():
        latest_link.unlink()
    latest_link.symlink_to(Path("acceptance") / matrix_id)
    return verdict
