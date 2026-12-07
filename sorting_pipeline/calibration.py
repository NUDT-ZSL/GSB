from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from sklearn.isotonic import IsotonicRegression

from .config import class_order
from .io_utils import write_csv, write_json


def _fit_isotonic_registry(
    probabilities: np.ndarray,
    true_codes: np.ndarray,
    n_classes: int,
    out_of_bounds: str,
) -> dict[int, IsotonicRegression]:
    registry: dict[int, IsotonicRegression] = {}
    for class_index in range(n_classes):
        target = (true_codes == class_index).astype(float)
        calibration = IsotonicRegression(
            y_min=0.0,
            y_max=1.0,
            increasing=True,
            out_of_bounds=out_of_bounds,
        )
        calibration.fit(probabilities[:, class_index], target)
        registry[class_index] = calibration
    return registry


def _apply_isotonic_registry(
    probabilities: np.ndarray,
    registry: dict[int, IsotonicRegression],
) -> np.ndarray:
    calibrated = np.column_stack(
        [
            registry[class_index].predict(probabilities[:, class_index])
            for class_index in range(probabilities.shape[1])
        ]
    )
    calibrated = np.clip(calibrated, 0.0, 1.0)
    row_sums = calibrated.sum(axis=1, keepdims=True)
    empty_rows = row_sums[:, 0] <= 1e-15
    if np.any(empty_rows):
        calibrated[empty_rows, :] = 1.0 / calibrated.shape[1]
        row_sums[empty_rows, 0] = 1.0
    return calibrated / row_sums


def _loo_calibrated_probabilities(
    probabilities: np.ndarray,
    true_codes: np.ndarray,
    calibration_indices: list[int],
    out_of_bounds: str,
) -> dict[int, np.ndarray]:
    """Calibrate each calibration sample without using that sample's own label."""
    n_classes = probabilities.shape[1]
    result: dict[int, np.ndarray] = {}
    for held_out_index in calibration_indices:
        keep_indices = np.asarray(
            [index for index in calibration_indices if index != held_out_index],
            dtype=int,
        )
        registry = _fit_isotonic_registry(
            probabilities[keep_indices],
            true_codes[keep_indices],
            n_classes,
            out_of_bounds,
        )
        result[held_out_index] = _apply_isotonic_registry(
            probabilities[[held_out_index]], registry
        )[0]
    return result


def _quantile_higher(values: np.ndarray, coverage: float) -> float:
    if values.size == 0:
        raise ValueError("Cannot construct a conformal interval from an empty calibration score set")
    return float(np.quantile(values, coverage, method="higher"))


def calibrate_and_interval(
    config: dict[str, Any],
    output_dir: Path,
    probability_rows: list[dict[str, Any]],
    divergence_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    labels = class_order(config)
    calibration_config = config["calibration"]
    target_coverage = float(calibration_config["target_coverage"])
    out_of_bounds = str(calibration_config.get("isotonic_out_of_bounds", "clip"))
    mondrian_bins = [float(value) for value in calibration_config.get("mondrian_divergence_bins", [])]
    minimum_group_samples = int(calibration_config.get("minimum_mondrian_group_samples", 8))
    if not 0.5 < target_coverage <= 1.0:
        raise ValueError("calibration.target_coverage must be in (0.5, 1.0]")

    class_columns = [f"p_ensemble_{label}" for label in labels]
    probabilities = np.asarray(
        [[float(row[column]) for column in class_columns] for row in probability_rows],
        dtype=float,
    )
    true_codes = np.asarray([int(row["material_code"]) for row in probability_rows], dtype=int)
    calibration_indices = [
        index for index, row in enumerate(probability_rows) if row["split_role"] == "calibration"
    ]
    if len(calibration_indices) < 2:
        raise ValueError("At least two independent calibration samples are required")

    full_registry = _fit_isotonic_registry(
        probabilities[calibration_indices],
        true_codes[calibration_indices],
        len(labels),
        out_of_bounds,
    )
    full_calibrated = _apply_isotonic_registry(probabilities, full_registry)
    loo_calibrated = _loo_calibrated_probabilities(
        probabilities,
        true_codes,
        calibration_indices,
        out_of_bounds,
    )

    p_after = full_calibrated.copy()
    calibration_scope: dict[int, str] = {}
    for index in range(len(probability_rows)):
        calibration_scope[index] = "full_independent_calibration_batches"
    for index, calibrated_row in loo_calibrated.items():
        p_after[index] = calibrated_row
        calibration_scope[index] = "leave_one_out_calibration_batch"

    pred_before = np.argmax(probabilities, axis=1)
    prob_before = np.max(probabilities, axis=1)
    pred_after = np.argmax(p_after, axis=1)
    prob_after = np.max(p_after, axis=1)
    correct_before = pred_before == true_codes
    correct_after = pred_after == true_codes

    calibration_residuals = {
        index: float(abs(prob_after[index] - float(correct_after[index])))
        for index in calibration_indices
    }
    divergence_by_id = {row["component_id"]: row for row in divergence_rows}

    def mondrian_bin(divergence_value: float) -> int:
        for bin_index, edge in enumerate(mondrian_bins):
            if divergence_value <= edge:
                return bin_index
        return len(mondrian_bins)

    divergence_values = np.asarray(
        [
            float(divergence_by_id[source_row["component_id"]]["divergence_score"])
            for source_row in probability_rows
        ],
        dtype=float,
    )
    bins_by_index = {
        index: mondrian_bin(float(divergence_values[index]))
        for index in range(len(probability_rows))
    }

    def scores_for_target(index: int, same_bin: bool) -> tuple[np.ndarray, int]:
        target_bin = bins_by_index[index]
        same_bin_indices = [
            other_index
            for other_index in calibration_indices
            if other_index != index and bins_by_index[other_index] == target_bin
        ]
        if len(same_bin_indices) >= minimum_group_samples:
            return (
                np.asarray(
                    [calibration_residuals[other_index] for other_index in same_bin_indices],
                    dtype=float,
                ),
                target_bin,
            )
        return (
            np.asarray(
                [
                    calibration_residuals[other_index]
                    for other_index in calibration_indices
                    if other_index != index
                ],
                dtype=float,
            ),
            -1,
        )

    calibration_rows: list[dict[str, Any]] = []
    conformal_q_by_index: dict[int, float] = {}
    for index, source_row in enumerate(probability_rows):
        scores, used_bin = scores_for_target(
            index, same_bin=source_row["split_role"] == "calibration"
        )
        q_value = _quantile_higher(scores, target_coverage)
        center = float(prob_after[index])
        lower = max(0.0, center - q_value)
        upper = min(1.0, center + q_value)
        width = upper - lower
        conformal_q_by_index[index] = q_value
        sorted_after = np.sort(p_after[index])[::-1]
        second_probability = float(sorted_after[1])
        competitor_lower = max(0.0, second_probability - q_value)
        competitor_upper = min(1.0, second_probability + q_value)
        # The top class is not separated from the runner-up when the top
        # probability falls inside the runner-up class uncertainty interval.
        top_inside_competitor_interval = bool(
            competitor_lower <= center <= competitor_upper
        )
        outcome = float(correct_after[index])
        outcome_in_interval = bool(lower <= outcome <= upper)

        row: dict[str, Any] = {
            "component_id": source_row["component_id"],
            "source_batch": source_row["source_batch"],
            "split_role": source_row["split_role"],
            "true_label": labels[int(true_codes[index])],
            "pred_before": labels[int(pred_before[index])],
            "prob_before": float(prob_before[index]),
            "pred_after": labels[int(pred_after[index])],
            "prob_after": float(prob_after[index]),
            "interval_center": center,
            "conformal_q": float(q_value),
            "lower_bound": float(lower),
            "upper_bound": float(upper),
            "interval_width": float(width),
            "second_probability": second_probability,
            "competitor_lower_bound": float(competitor_lower),
            "competitor_upper_bound": float(competitor_upper),
            "top_to_second_gap": float(center - second_probability),
            "top_probability_inside_interval": top_inside_competitor_interval,
            "mondrian_bin": int(used_bin),
            "correct_before": bool(correct_before[index]),
            "correct_after": bool(correct_after[index]),
            "outcome_for_coverage": outcome,
            "interval_contains_outcome": outcome_in_interval,
            "calibration_scope": calibration_scope[index],
            "target_coverage": target_coverage,
        }
        for label_index, label in enumerate(labels):
            row[f"p_before_{label}"] = float(probabilities[index, label_index])
        for label_index, label in enumerate(labels):
            row[f"p_after_{label}"] = float(p_after[index, label_index])
        calibration_rows.append(row)

    fieldnames = list(calibration_rows[0].keys())
    write_csv(output_dir / "calibration_interval_table.csv", calibration_rows, fieldnames=fieldnames)

    role_indices = {
        role: [index for index, row in enumerate(probability_rows) if row["split_role"] == role]
        for role in ["calibration", "evaluation"]
    }
    coverage_by_role: dict[str, Any] = {}
    for role, indices in role_indices.items():
        if not indices:
            continue
        coverage_by_role[role] = {
            "n_samples": len(indices),
            "coverage": float(np.mean([calibration_rows[index]["interval_contains_outcome"] for index in indices]),
            ),
            "mean_interval_width": float(np.mean([calibration_rows[index]["interval_width"] for index in indices])),
            "accuracy_before": float(np.mean([correct_before[index] for index in indices])),
            "accuracy_after": float(np.mean([correct_after[index] for index in indices])),
            "brier_before": float(
                np.mean(
                    [
                        (prob_before[index] - float(correct_before[index])) ** 2
                        for index in indices
                    ]
                )
            ),
            "brier_after": float(
                np.mean(
                    [
                        (prob_after[index] - float(correct_after[index])) ** 2
                        for index in indices
                    ]
                )
            ),
        }
    all_coverage = {
        "n_samples": len(calibration_rows),
        "coverage": float(np.mean([row["interval_contains_outcome"] for row in calibration_rows])),
        "mean_interval_width": float(np.mean([row["interval_width"] for row in calibration_rows])),
        "target_coverage": target_coverage,
    }
    metrics = {
        "target_coverage": target_coverage,
        "method": "classwise isotonic calibration + split-conformal correctness interval",
        "calibration_batches_disjoint_from_base_training": True,
        "calibration_sample_uses_own_label_for_interval": False,
        "calibration_sample_probability_is_leave_one_out": True,
        "coverage_by_role": coverage_by_role,
        "all_valid_components": all_coverage,
        "residual_quantile_method": "numpy.method=higher",
        "mondrian_divergence_bins": mondrian_bins,
        "minimum_mondrian_group_samples": minimum_group_samples,
        "interval_rule": "top class probability lies inside the runner-up class conformal interval",
        "calibration_batches": sorted(
            {row["source_batch"] for row in probability_rows if row["split_role"] == "calibration"}
        ),
    }
    write_json(output_dir / "calibration_metrics.json", metrics)
    return {
        "calibration_rows": calibration_rows,
        "metrics": metrics,
        "conformal_q_by_index": conformal_q_by_index,
    }
