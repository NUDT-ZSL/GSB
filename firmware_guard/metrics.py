from __future__ import annotations

from typing import Any

import numpy as np

from .model import ModelParams, predict


def per_mode_accuracy(
    predictions: np.ndarray,
    labels: np.ndarray,
    mode_names: list[str],
    label_offset: int = 0,
) -> dict[str, float]:
    result: dict[str, float] = {}
    for mode_index, mode_name in enumerate(mode_names):
        mask = labels == mode_index
        if int(np.sum(mask)) == 0:
            result[mode_name] = 0.0
        else:
            result[mode_name] = float(
                np.mean(predictions[mask] == mode_index + label_offset)
            )
    return result


def evaluate_old_knowledge(
    old_params: ModelParams,
    updated_params: ModelParams,
    baseline_params: ModelParams,
    x_old_eval: np.ndarray,
    y_old_eval: np.ndarray,
    old_mode_names: list[str],
    forgetting_threshold: float,
) -> dict[str, Any]:
    before_predictions = predict(old_params, x_old_eval)
    updated_predictions = predict(updated_params, x_old_eval)
    baseline_predictions = predict(baseline_params, x_old_eval)
    before = per_mode_accuracy(before_predictions, y_old_eval, old_mode_names)
    updated = per_mode_accuracy(updated_predictions, y_old_eval, old_mode_names)
    baseline = per_mode_accuracy(baseline_predictions, y_old_eval, old_mode_names)

    per_mode: dict[str, dict[str, Any]] = {}
    for mode_index, mode_name in enumerate(old_mode_names):
        forgetting = float(before[mode_name] - updated[mode_name])
        baseline_forgetting = float(before[mode_name] - baseline[mode_name])
        retention = float(updated[mode_name] / before[mode_name]) if before[mode_name] > 0.0 else 0.0
        per_mode[mode_name] = {
            "sample_count": int(np.sum(y_old_eval == mode_index)),
            "before_accuracy": before[mode_name],
            "updated_accuracy": updated[mode_name],
            "baseline_accuracy": baseline[mode_name],
            "forgetting_rate": forgetting,
            "retention_rate": retention,
            "baseline_forgetting_rate": baseline_forgetting,
            "capability_degraded": bool(forgetting > forgetting_threshold),
        }

    before_overall = float(np.mean(before_predictions == y_old_eval))
    updated_overall = float(np.mean(updated_predictions == y_old_eval))
    baseline_overall = float(np.mean(baseline_predictions == y_old_eval))
    degraded_modes = [
        mode_name
        for mode_name, record in per_mode.items()
        if bool(record["capability_degraded"])
    ]
    return {
        "forgetting_threshold": float(forgetting_threshold),
        "per_mode": per_mode,
        "overall_before_accuracy": before_overall,
        "overall_updated_accuracy": updated_overall,
        "overall_baseline_accuracy": baseline_overall,
        "overall_retention_rate": float(updated_overall / before_overall) if before_overall > 0.0 else 0.0,
        "mean_forgetting_rate": float(np.mean([record["forgetting_rate"] for record in per_mode.values()])),
        "mean_baseline_forgetting_rate": float(
            np.mean([record["baseline_forgetting_rate"] for record in per_mode.values()])
        ),
        "degraded_modes": degraded_modes,
        "capability_degradation_detected": bool(len(degraded_modes) > 0),
    }


def evaluate_new_modes(
    updated_params: ModelParams,
    baseline_params: ModelParams,
    x_new_eval: np.ndarray,
    y_new_eval: np.ndarray,
    old_class_count: int,
    new_mode_names: list[str],
) -> dict[str, Any]:
    updated_predictions = predict(updated_params, x_new_eval)
    baseline_predictions = predict(baseline_params, x_new_eval)
    updated_accuracy = per_mode_accuracy(
        updated_predictions, y_new_eval, new_mode_names, label_offset=old_class_count
    )
    baseline_accuracy = per_mode_accuracy(
        baseline_predictions, y_new_eval, new_mode_names, label_offset=old_class_count
    )
    per_mode: dict[str, dict[str, float | int]] = {}
    for mode_index, mode_name in enumerate(new_mode_names):
        per_mode[mode_name] = {
            "sample_count": int(np.sum(y_new_eval == mode_index)),
            "updated_accuracy": updated_accuracy[mode_name],
            "baseline_accuracy": baseline_accuracy[mode_name],
            "accuracy_improvement": float(updated_accuracy[mode_name] - baseline_accuracy[mode_name]),
        }
    global_labels = y_new_eval + old_class_count
    updated_overall = float(np.mean(updated_predictions == global_labels))
    baseline_overall = float(np.mean(baseline_predictions == global_labels))
    return {
        "per_mode": per_mode,
        "overall_updated_accuracy": updated_overall,
        "overall_baseline_accuracy": baseline_overall,
        "overall_accuracy_improvement": float(updated_overall - baseline_overall),
        "updated_beats_baseline": bool(updated_overall > baseline_overall),
    }
