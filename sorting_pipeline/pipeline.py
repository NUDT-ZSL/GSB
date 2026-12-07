from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .calibration import calibrate_and_interval
from .config import class_order, load_config, resolve_output_dir
from .data_generation import generate_dataset
from .io_utils import read_csv, read_json, write_json
from .ledger import write_ledger
from .modeling import train_and_predict
from .rejection import apply_rejection
from .validation import validate_and_split


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _role_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        role: sum(1 for row in rows if row["split_role"] == role)
        for role in ["train", "calibration", "evaluation"]
    }


def build_acceptance_report(
    config: dict[str, Any],
    output_dir: Path,
    partition_result: dict[str, Any],
    calibration_result: dict[str, Any],
    rejection_result: dict[str, Any],
    probability_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    synthetic_manifest = read_json(output_dir / "synthetic_manifest.json")
    errors = read_csv(output_dir / "validation_errors.csv")
    calibration_metrics = calibration_result["metrics"]
    overall = rejection_result["overall"]
    boundary_decisions = [
        row for row in rejection_result["decision_rows"] if row["boundary_flag"]
    ]
    evaluation_decisions = [
        row
        for row in rejection_result["decision_rows"]
        if row["split_role"] == "evaluation"
    ]
    evaluation_correct = [
        row for row in evaluation_decisions if not row["true_misclassification"]
    ]
    evaluation_false_rejections = [
        row for row in evaluation_correct if row["requires_manual_review"]
    ]
    checks = [
        {
            "name": "synthetic_truth_present",
            "passed": bool(probability_rows)
            and all("true_label" in row and row["true_label"] for row in probability_rows),
            "value": True,
        },
        {
            "name": "invalid_components_retained_with_ids",
            "passed": all(row.get("component_id") for row in errors),
            "value": [row["component_id"] for row in errors],
        },
        {
            "name": "batch_roles_disjoint",
            "passed": bool(partition_result["partition_manifest"]["batch_role_disjoint"]),
            "value": partition_result["partition_manifest"]["batch_role_disjoint"],
        },
        {
            "name": "calibration_batches_disjoint_from_training",
            "passed": bool(
                calibration_metrics["calibration_batches_disjoint_from_base_training"]
            ),
            "value": calibration_metrics["calibration_batches"],
        },
        {
            "name": "interval_construction_does_not_use_target_label",
            "passed": not bool(
                calibration_metrics["calibration_sample_uses_own_label_for_interval"]
            ),
            "value": False,
        },
        {
            "name": "rejection_conditions_synchronized",
            "passed": all(
                bool(row["requires_manual_review"]) == bool(row["rejection_condition_codes"])
                for row in rejection_result["decision_rows"]
            ),
            "value": True,
        },
        {
            "name": "interval_coverage_available",
            "passed": calibration_metrics["all_valid_components"]["n_samples"] > 0,
            "value": calibration_metrics["all_valid_components"]["coverage"],
        },
    ]
    report = {
        "seed": int(config["seed"]),
        "synthetic_dataset": {
            "n_total_components": synthetic_manifest["n_total_components"],
            "n_valid_components": synthetic_manifest["n_valid_components"],
            "n_invalid_components": synthetic_manifest["n_invalid_components"],
            "boundary_count": synthetic_manifest["boundary_count"],
            "scenario_counts": synthetic_manifest["scenario_counts"],
            "raw_components_sha256": synthetic_manifest["raw_components_sha256"],
        },
        "role_counts": _role_counts(probability_rows),
        "validation": {
            "n_isolated": len(errors),
            "error_code_counts": partition_result["partition_manifest"]["error_code_counts"],
        },
        "interval": {
            "target_coverage": calibration_metrics["target_coverage"],
            "coverage_all_valid": calibration_metrics["all_valid_components"]["coverage"],
            "coverage_by_role": calibration_metrics["coverage_by_role"],
            "mean_width_all_valid": calibration_metrics["all_valid_components"][
                "mean_interval_width"
            ],
        },
        "rejection": overall,
        "evaluation_holdout": {
            "n_components": len(evaluation_decisions),
            "n_correct_predictions": len(evaluation_correct),
            "false_rejection_count": len(evaluation_false_rejections),
            "false_rejection_rate_among_correct": (
                float(len(evaluation_false_rejections) / len(evaluation_correct))
                if evaluation_correct
                else 0.0
            ),
        },
        "boundary_samples": {
            "n_components": len(boundary_decisions),
            "n_rejected": sum(
                1 for row in boundary_decisions if row["requires_manual_review"]
            ),
            "rejection_rate": (
                float(
                    sum(1 for row in boundary_decisions if row["requires_manual_review"])
                    / len(boundary_decisions)
                )
                if boundary_decisions
                else 0.0
            ),
        },
        "acceptance_checks": checks,
        "all_structural_checks_passed": all(check["passed"] for check in checks),
    }
    write_json(output_dir / "acceptance_report.json", report)
    return report


def run_main(
    config_path: str | Path | None = None,
    output_override: str | Path | None = None,
    threshold_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = load_config(config_path)
    output_dir = resolve_output_dir(config, output_override)
    if not (output_dir / "raw_components.csv").exists():
        generate_dataset(config, output_dir)
    partition_result = validate_and_split(config, output_dir)
    model_result = train_and_predict(
        config, output_dir, partition_result["valid_rows"]
    )
    calibration_result = calibrate_and_interval(
        config,
        output_dir,
        model_result["probability_rows"],
        model_result["divergence_rows"],
    )
    rejection_result = apply_rejection(
        config,
        output_dir,
        model_result["probability_rows"],
        model_result["divergence_rows"],
        calibration_result["calibration_rows"],
        threshold_overrides,
    )
    ledger_manifest = write_ledger(
        config,
        output_dir,
        model_result["probability_rows"],
        model_result["divergence_rows"],
        calibration_result["calibration_rows"],
        rejection_result["decision_rows"],
        rejection_result["batch_rows"],
        rejection_result["thresholds"],
    )
    acceptance = build_acceptance_report(
        config,
        output_dir,
        partition_result,
        calibration_result,
        rejection_result,
        model_result["probability_rows"],
    )

    output_files = [
        "features_normalized.csv",
        "batch_standardization.csv",
        "batch_split_manifest.csv",
        "sample_fold_assignments.csv",
        "validation_errors.csv",
        "probability_table.csv",
        "divergence.csv",
        "calibration_interval_table.csv",
        "calibration_metrics.json",
        "rejection_decisions.csv",
        "rejection_thresholds_used.json",
        "batch_summary.csv",
        "overall_metrics.json",
        "acceptance_report.json",
        "ledger.jsonl",
        "ledger_batch_summary.json",
        "ledger_manifest.json",
    ]
    output_hashes = {
        name: _sha256(output_dir / name) for name in output_files if (output_dir / name).exists()
    }
    run_manifest = {
        "pipeline_version": "1.0.0",
        "seed": int(config["seed"]),
        "config_path": str(config.get("_config_path", config_path or "")),
        "output_dir": str(output_dir),
        "input_files": {
            "raw_components.csv": _sha256(output_dir / "raw_components.csv"),
            "partition_manifest.json": _sha256(output_dir / "partition_manifest.json"),
        },
        "output_sha256": output_hashes,
        "class_order": class_order(config),
        "thresholds_used": rejection_result["thresholds"],
        "ledger_manifest": ledger_manifest,
    }
    write_json(output_dir / "run_manifest.json", run_manifest)
    return {
        "config": config,
        "output_dir": output_dir,
        "partition": partition_result,
        "models": model_result,
        "calibration": calibration_result,
        "rejection": rejection_result,
        "acceptance": acceptance,
        "run_manifest": run_manifest,
    }


def run_generate(
    config_path: str | Path | None = None,
    output_override: str | Path | None = None,
) -> dict[str, Any]:
    config = load_config(config_path)
    output_dir = resolve_output_dir(config, output_override)
    return generate_dataset(config, output_dir)
