from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from .config import class_order
from .io_utils import read_csv, write_csv, write_json, write_jsonl


def _normalized_thresholds(
    config: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    thresholds = dict(config["rejection"])
    if overrides:
        thresholds.update(overrides)
    width_max = float(thresholds["interval_width_max"])
    divergence_max = float(thresholds["divergence_max"])
    trust_alert = float(thresholds["batch_trust_alert"])
    if width_max <= 0:
        raise ValueError("interval_width_max must be positive")
    if divergence_max <= 0:
        raise ValueError("divergence_max must be positive")
    if not 0.0 <= trust_alert <= 1.0:
        raise ValueError("batch_trust_alert must be in [0, 1]")
    codes = dict(thresholds["condition_codes"])
    thresholds["interval_width_max"] = width_max
    thresholds["divergence_max"] = divergence_max
    thresholds["batch_trust_alert"] = trust_alert
    thresholds["condition_codes"] = codes
    return thresholds


def apply_rejection(
    config: dict[str, Any],
    output_dir: Path,
    probability_rows: list[dict[str, Any]],
    divergence_rows: list[dict[str, Any]],
    calibration_rows: list[dict[str, Any]],
    threshold_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    thresholds = _normalized_thresholds(config, threshold_overrides)
    width_max = float(thresholds["interval_width_max"])
    divergence_max = float(thresholds["divergence_max"])
    trust_alert = float(thresholds["batch_trust_alert"])
    codes = thresholds["condition_codes"]
    width_code = str(codes["width"])
    divergence_code = str(codes["divergence"])
    top_probability_code = str(codes["top_probability"])

    divergence_by_id = {row["component_id"]: row for row in divergence_rows}
    calibration_by_id = {row["component_id"]: row for row in calibration_rows}
    decision_rows: list[dict[str, Any]] = []

    for probability_row in probability_rows:
        component_id = probability_row["component_id"]
        divergence_row = divergence_by_id[component_id]
        calibration_row = calibration_by_id[component_id]
        trigger_codes: list[str] = []
        if float(calibration_row["interval_width"]) > width_max:
            trigger_codes.append(width_code)
        if float(divergence_row["divergence_score"]) > divergence_max:
            trigger_codes.append(divergence_code)
        if bool(calibration_row["top_probability_inside_interval"]):
            trigger_codes.append(top_probability_code)

        rejected = bool(trigger_codes)
        predicted_label = calibration_row["pred_after"]
        true_label = probability_row["true_label"]
        true_error = predicted_label != true_label
        decision_rows.append(
            {
                "component_id": component_id,
                "source_batch": probability_row["source_batch"],
                "split_role": probability_row["split_role"],
                "scenario": probability_row["scenario"],
                "case_type": probability_row["case_type"],
                "boundary_flag": bool(probability_row["boundary_flag"]),
                "true_label": true_label,
                "pred_label_before": calibration_row["pred_before"],
                "pred_label_after": predicted_label,
                "prob_before": float(calibration_row["prob_before"]),
                "prob_after": float(calibration_row["prob_after"]),
                "lower_bound": float(calibration_row["lower_bound"]),
                "upper_bound": float(calibration_row["upper_bound"]),
                "interval_width": float(calibration_row["interval_width"]),
                "max_prob_spread": float(divergence_row["max_prob_spread"]),
                "label_disagreement_count": int(divergence_row["label_disagreement_count"]),
                "divergence_score": float(divergence_row["divergence_score"]),
                "is_trusted": not rejected,
                "requires_manual_review": rejected,
                "rejection_condition_codes": "|".join(trigger_codes),
                "condition_width": width_code in trigger_codes,
                "condition_divergence": divergence_code in trigger_codes,
                "condition_top_probability": top_probability_code in trigger_codes,
                "auto_sort_label": predicted_label if not rejected else "",
                "manual_review_label": predicted_label if rejected else "",
                "true_misclassification": bool(true_error),
                "misclassification_intercepted": bool(rejected and true_error),
                "trusted_misclassification": bool((not rejected) and true_error),
                "false_rejection": bool(rejected and not true_error),
            }
        )

    write_csv(output_dir / "rejection_decisions.csv", decision_rows)
    write_json(
        output_dir / "rejection_thresholds_used.json",
        {
            "thresholds": thresholds,
            "condition_rule": {
                width_code: "interval_width > interval_width_max",
                divergence_code: "divergence_score > divergence_max",
                top_probability_code: (
                    "top calibrated probability lies inside the runner-up class interval"
                ),
            },
            "note": "All conditions are OR-combined; changing thresholds and rerunning recomputes both flags and codes.",
        },
    )

    split_manifest_by_batch: dict[str, dict[str, str]] = {}
    split_manifest_path = output_dir / "batch_split_manifest.csv"
    if split_manifest_path.exists():
        split_manifest_by_batch = {
            row["batch_id"]: row for row in read_csv(split_manifest_path)
        }

    batch_rows: list[dict[str, Any]] = []
    batch_ids = sorted(
        set(split_manifest_by_batch)
        | {row["source_batch"] for row in decision_rows}
        | {
            row.get("source_batch", "")
            for row in read_csv(output_dir / "validation_errors.csv")
            if row.get("source_batch", "")
        }
    )
    for batch_id in batch_ids:
        rows = [row for row in decision_rows if row["source_batch"] == batch_id]
        n_valid = len(rows)
        n_trusted = sum(1 for row in rows if row["is_trusted"])
        n_rejected = n_valid - n_trusted
        trust_rate = float(n_trusted / n_valid) if n_valid else 0.0
        manifest_row = split_manifest_by_batch.get(batch_id, {})
        n_isolated = int(manifest_row.get("n_isolated_samples", 0))
        true_errors = sum(1 for row in rows if row["true_misclassification"])
        intercepted = sum(1 for row in rows if row["misclassification_intercepted"])
        missed = sum(1 for row in rows if row["trusted_misclassification"])
        false_rejections = sum(1 for row in rows if row["false_rejection"])
        trust_below_alert = bool(trust_rate < trust_alert)
        isolated_present = bool(n_isolated > 0)
        review_reasons = []
        if trust_below_alert:
            review_reasons.append("LOW_TRUST_RATE")
        if isolated_present:
            review_reasons.append("ISOLATED_COMPONENTS")
        needs_extra_review = bool(review_reasons)
        batch_rows.append(
            {
                "batch_id": batch_id,
                "scenario": manifest_row.get("scenario", ""),
                "split_role": manifest_row.get("split_role", "unknown"),
                "n_valid_components": n_valid,
                "n_isolated_components": n_isolated,
                "n_trusted": n_trusted,
                "n_rejected": n_rejected,
                "trust_rate": trust_rate,
                "rejection_rate": float(n_rejected / n_valid) if n_valid else 0.0,
                "condition_width_count": sum(1 for row in rows if row["condition_width"]),
                "condition_divergence_count": sum(
                    1 for row in rows if row["condition_divergence"]
                ),
                "condition_top_probability_count": sum(
                    1 for row in rows if row["condition_top_probability"]
                ),
                "true_misclassification_count": true_errors,
                "misclassification_intercepted_count": intercepted,
                "trusted_misclassification_count": missed,
                "false_rejection_count": false_rejections,
                "manual_review_load": n_rejected,
                "trust_alert": trust_alert,
                "trust_below_alert": trust_below_alert,
                "isolated_components_present": isolated_present,
                "needs_extra_review": needs_extra_review,
                "review_reason": "|".join(review_reasons) if review_reasons else "NONE",
                "review_staffing_flag": (
                    "ADD_REVIEW_STAFF" if needs_extra_review else "CURRENT_STAFFING_OK"
                ),
            }
        )

    write_csv(output_dir / "batch_summary.csv", batch_rows)
    trigger_count = Counter(
        code for row in decision_rows for code in row["rejection_condition_codes"].split("|") if code
    )
    n_total = len(decision_rows)
    n_trusted = sum(1 for row in decision_rows if row["is_trusted"])
    n_rejected = n_total - n_trusted
    n_true_errors = sum(1 for row in decision_rows if row["true_misclassification"])
    n_intercepted = sum(1 for row in decision_rows if row["misclassification_intercepted"])
    n_false_rejections = sum(1 for row in decision_rows if row["false_rejection"])
    n_trusted_errors = sum(1 for row in decision_rows if row["trusted_misclassification"])
    n_boundary = sum(1 for row in decision_rows if row["boundary_flag"])
    n_boundary_rejected = sum(
        1 for row in decision_rows if row["boundary_flag"] and row["requires_manual_review"]
    )
    interception_rate = float(n_intercepted / n_true_errors) if n_true_errors else 0.0
    overall = {
        "n_valid_components": n_total,
        "n_trusted": n_trusted,
        "n_rejected": n_rejected,
        "trust_rate": float(n_trusted / n_total) if n_total else 0.0,
        "rejection_rate": float(n_rejected / n_total) if n_total else 0.0,
        "trigger_code_counts": dict(sorted(trigger_count.items())),
        "true_misclassification_count": n_true_errors,
        "misclassification_intercepted_count": n_intercepted,
        "misclassification_interception_rate": interception_rate,
        "trusted_misclassification_count": n_trusted_errors,
        "false_rejection_count": n_false_rejections,
        "false_rejection_rate": float(n_false_rejections / n_total) if n_total else 0.0,
        "rejection_precision_for_errors": (
            float(n_intercepted / n_rejected) if n_rejected else 0.0
        ),
        "boundary_components": n_boundary,
        "boundary_components_rejected": n_boundary_rejected,
        "boundary_rejection_rate": (
            float(n_boundary_rejected / n_boundary) if n_boundary else 0.0
        ),
        "batches_flagged_for_extra_review": sorted(
            row["batch_id"] for row in batch_rows if row["needs_extra_review"]
        ),
        "thresholds": thresholds,
        "condition_codes": [width_code, divergence_code, top_probability_code],
    }
    write_json(output_dir / "overall_metrics.json", overall)
    return {
        "decision_rows": decision_rows,
        "batch_rows": batch_rows,
        "overall": overall,
        "thresholds": thresholds,
    }
