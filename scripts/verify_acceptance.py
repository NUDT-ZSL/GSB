#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.config import load_config  # noqa: E402
from sorting_pipeline.io_utils import read_csv, read_json, write_json  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify acceptance artifacts")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()
    config = load_config(args.config)
    output_dir = Path(args.output_dir) if args.output_dir else ROOT / config["output_dir"]
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir

    required = [
        "features_normalized.csv",
        "batch_split_manifest.csv",
        "validation_errors.csv",
        "probability_table.csv",
        "divergence.csv",
        "calibration_interval_table.csv",
        "rejection_decisions.csv",
        "batch_summary.csv",
        "overall_metrics.json",
        "acceptance_report.json",
        "ledger.jsonl",
        Path("reference") / "coverage_audit.json",
        Path("reference") / "field_differences.csv",
    ]
    missing = [str(path) for path in required if not (output_dir / path).exists()]
    if missing:
        raise SystemExit(f"Missing acceptance artifacts: {missing}")

    acceptance = read_json(output_dir / "acceptance_report.json")
    thresholds_payload = read_json(output_dir / "rejection_thresholds_used.json")
    thresholds = thresholds_payload["thresholds"]
    decisions = read_csv(output_dir / "rejection_decisions.csv")
    batch_rows = read_csv(output_dir / "batch_summary.csv")
    calibration_rows = read_csv(output_dir / "calibration_interval_table.csv")
    reference_audit = read_json(output_dir / "reference" / "coverage_audit.json")
    overall = read_json(output_dir / "overall_metrics.json")
    errors = read_csv(output_dir / "validation_errors.csv")
    manifest = read_json(output_dir / "synthetic_manifest.json")

    width_code = thresholds["condition_codes"]["width"]
    divergence_code = thresholds["condition_codes"]["divergence"]
    top_code = thresholds["condition_codes"]["top_probability"]
    checks: list[dict[str, object]] = []

    def check(name: str, passed: bool, value: object, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "value": value, "detail": detail})

    check(
        "all_acceptance_report_checks",
        bool(acceptance["all_structural_checks_passed"]),
        acceptance["all_structural_checks_passed"],
    )
    check(
        "validation_errors_have_component_ids",
        all(row["component_id"] for row in errors),
        len(errors),
    )
    check(
        "all_rejection_flags_match_condition_codes",
        all(
            (row["requires_manual_review"].lower() == "true")
            == bool(row["rejection_condition_codes"])
            for row in decisions
        ),
        len(decisions),
    )
    check(
        "width_condition_uses_current_threshold",
        all(
            (row["condition_width"].lower() == "true")
            == (float(row["interval_width"]) > float(thresholds["interval_width_max"]))
            for row in decisions
        ),
        thresholds["interval_width_max"],
    )
    check(
        "divergence_condition_uses_current_threshold",
        all(
            (row["condition_divergence"].lower() == "true")
            == (float(row["divergence_score"]) > float(thresholds["divergence_max"]))
            for row in decisions
        ),
        thresholds["divergence_max"],
    )
    check(
        "all_three_condition_codes_available",
        {width_code, divergence_code, top_code}
        <= {
            code
            for row in decisions
            for code in row["rejection_condition_codes"].split("|")
            if code
        },
        [width_code, divergence_code, top_code],
    )
    check(
        "batch_summary_condition_counts_match_decisions",
        sum(int(row["condition_width_count"]) for row in batch_rows)
        == overall["trigger_code_counts"].get(width_code, 0)
        and sum(int(row["condition_divergence_count"]) for row in batch_rows)
        == overall["trigger_code_counts"].get(divergence_code, 0)
        and sum(int(row["condition_top_probability_count"]) for row in batch_rows)
        == overall["trigger_code_counts"].get(top_code, 0),
        True,
    )
    check(
        "batch_review_flags_match_configured_alert",
        all(
            (
                row["needs_extra_review"].lower() == "true"
            )
            == (
                float(row["trust_rate"]) < float(thresholds["batch_trust_alert"])
                or int(row["n_isolated_components"]) > 0
            )
            for row in batch_rows
        ),
        thresholds["batch_trust_alert"],
    )
    coverage = float(acceptance["interval"]["coverage_all_valid"])
    target = float(acceptance["interval"]["target_coverage"])
    check(
        "empirical_interval_coverage_near_target",
        abs(coverage - target) <= 0.05,
        {"coverage": coverage, "target": target, "absolute_gap": abs(coverage - target)},
    )
    check(
        "reference_recalculation_matches_main_fields",
        bool(reference_audit["all_fields_equal_within_1e-9"]),
        {
            "max_abs_difference": reference_audit[
                "max_absolute_probability_or_interval_difference"
            ],
            "comparisons": reference_audit["field_comparisons"],
        },
    )
    check(
        "reference_recomputes_same_coverage",
        abs(float(reference_audit["coverage_all_valid"]) - coverage) <= 1.0e-9,
        {
            "main": coverage,
            "reference": reference_audit["coverage_all_valid"],
        },
    )
    check(
        "boundary_samples_exercise_rejection",
        float(acceptance["boundary_samples"]["rejection_rate"]) >= 0.50,
        acceptance["boundary_samples"],
    )
    check(
        "rejection_intercepts_known_misclassifications",
        float(overall["misclassification_interception_rate"]) >= 0.50,
        overall["misclassification_interception_rate"],
    )
    check(
        "manual_review_tradeoff_is_not_degenerate",
        0.10 <= float(overall["trust_rate"]) <= 0.90,
        {
            "trust_rate": overall["trust_rate"],
            "rejection_rate": overall["rejection_rate"],
        },
    )
    check(
        "fixed_seed_manifest_available",
        int(manifest["seed"]) == int(config["seed"])
        and manifest["raw_components_sha256"] == acceptance["synthetic_dataset"][
            "raw_components_sha256"
        ],
        {
            "seed": manifest["seed"],
            "raw_sha256": manifest["raw_components_sha256"],
        },
    )
    check(
        "calibration_rows_cover_all_valid_components",
        len(calibration_rows) == int(overall["n_valid_components"]),
        {
            "calibration_rows": len(calibration_rows),
            "valid_components": overall["n_valid_components"],
        },
    )

    report = {
        "status": "PASS" if all(row["passed"] for row in checks) else "FAIL",
        "seed": int(config["seed"]),
        "n_checks": len(checks),
        "n_passed": sum(1 for row in checks if row["passed"]),
        "checks": checks,
    }
    write_json(output_dir / "acceptance_verification.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    if report["status"] != "PASS":
        raise SystemExit("Acceptance verification failed")


if __name__ == "__main__":
    main()
