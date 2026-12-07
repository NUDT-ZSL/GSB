from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

import numpy as np

from .features import FEATURE_NAMES
from .util import round_float, sha256_json


FEATURE_VECTOR = tuple(FEATURE_NAMES)


def bindings_to_matrix(
    samples: Iterable[Mapping[str, Any]],
    bindings: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], np.ndarray]:
    sample_rows = sorted(samples, key=lambda row: row["sample_id"])
    sample_ids = {row["sample_id"] for row in sample_rows}
    values: dict[tuple[str, str], float] = {}
    for binding in bindings:
        sample_id = str(binding["sample_id"])
        feature_name = str(binding["feature_name"])
        if sample_id in sample_ids and feature_name in FEATURE_VECTOR:
            values[(sample_id, feature_name)] = float(binding["value"])
    matrix = []
    for sample in sample_rows:
        missing = [
            feature
            for feature in FEATURE_VECTOR
            if (sample["sample_id"], feature) not in values
        ]
        if missing:
            raise ValueError(f"{sample['sample_id']} is missing active bindings: {missing}")
        matrix.append([values[(sample["sample_id"], feature)] for feature in FEATURE_VECTOR])
    return sample_rows, np.asarray(matrix, dtype=float)


def _sigmoid(logit: np.ndarray | float) -> np.ndarray | float:
    return 1.0 / (1.0 + np.exp(-logit))


def fit_logistic(
    features: np.ndarray,
    labels: np.ndarray,
    *,
    iterations: int = 4000,
    learning_rate: float = 0.15,
    l2: float = 1e-3,
) -> dict[str, Any]:
    if features.ndim != 2 or features.shape[1] != len(FEATURE_VECTOR):
        raise ValueError("feature matrix shape is invalid")
    if len(features) != len(labels):
        raise ValueError("feature/label length mismatch")
    classes = sorted(set(int(value) for value in labels.tolist()))
    if classes != [0, 1]:
        raise ValueError(f"classification requires both classes, got {classes}")

    mean = features.mean(axis=0)
    scale = features.std(axis=0)
    scale[scale == 0.0] = 1.0
    standardized = (features - mean) / scale
    count, dimension = standardized.shape
    weights = np.zeros(dimension, dtype=float)
    intercept = 0.0

    for _ in range(iterations):
        logits = standardized @ weights + intercept
        probabilities = _sigmoid(logits)
        gradient = standardized.T @ (probabilities - labels) / count + l2 * weights
        gradient_intercept = float(np.mean(probabilities - labels))
        weights -= learning_rate * gradient
        intercept -= learning_rate * gradient_intercept

    return {
        "feature_names": list(FEATURE_VECTOR),
        "mean": [round_float(float(value), 10) for value in mean],
        "scale": [round_float(float(value), 10) for value in scale],
        "coefficients": [round_float(float(value), 10) for value in weights],
        "intercept": round_float(float(intercept), 10),
        "threshold": 0.5,
        "iterations": iterations,
        "learning_rate": learning_rate,
        "l2": l2,
    }


def _score_rows(
    sample_rows: list[dict[str, Any]],
    matrix: np.ndarray,
    model: Mapping[str, Any],
) -> list[dict[str, Any]]:
    mean = np.asarray(model["mean"], dtype=float)
    scale = np.asarray(model["scale"], dtype=float)
    coefficients = np.asarray(model["coefficients"], dtype=float)
    intercept = float(model["intercept"])
    metric_threshold = float(model["threshold"])

    rows: list[dict[str, Any]] = []
    for sample, raw_values in zip(sample_rows, matrix):
        standardized = (raw_values - mean) / scale
        contributions = standardized * coefficients
        logit = float(intercept + contributions.sum())
        probability = float(_sigmoid(logit))
        prediction = int(probability >= metric_threshold)
        contributions_by_feature = {
            feature: round_float(float(value), 10)
            for feature, value in zip(FEATURE_VECTOR, contributions)
        }
        rows.append(
            {
                "sample_id": sample["sample_id"],
                "workpiece_id": sample["workpiece_id"],
                "process_stage": sample["process_stage"],
                "label": int(sample["label"]),
                "prediction": prediction,
                "correct": bool(prediction == int(sample["label"])),
                "logit": round_float(logit, 10),
                "probability": round_float(probability, 10),
                "intercept": round_float(intercept, 10),
                "contributions": contributions_by_feature,
                "feature_values": {
                    feature: round_float(float(value), 10)
                    for feature, value in zip(FEATURE_VECTOR, raw_values)
                },
                "standardized_values": {
                    feature: round_float(float(value), 10)
                    for feature, value in zip(FEATURE_VECTOR, standardized)
                },
                "coefficients": {
                    feature: round_float(float(value), 10)
                    for feature, value in zip(FEATURE_VECTOR, coefficients)
                },
                "split": "test",
            }
        )
    return rows


def _metrics(score_rows: list[dict[str, Any]]) -> dict[str, Any]:
    true_positive = sum(1 for row in score_rows if row["label"] == 1 and row["prediction"] == 1)
    true_negative = sum(1 for row in score_rows if row["label"] == 0 and row["prediction"] == 0)
    false_positive = sum(1 for row in score_rows if row["label"] == 0 and row["prediction"] == 1)
    false_negative = sum(1 for row in score_rows if row["label"] == 1 and row["prediction"] == 0)
    total = len(score_rows)
    accuracy = (true_positive + true_negative) / total if total else 0.0
    precision = (
        true_positive / (true_positive + false_positive)
        if (true_positive + false_positive)
        else 0.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if (true_positive + false_negative)
        else 0.0
    )
    f1 = 2.0 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {
        "accuracy": round_float(accuracy, 10),
        "precision": round_float(precision, 10),
        "recall": round_float(recall, 10),
        "f1": round_float(f1, 10),
        "confusion_matrix": {
            "true_positive": true_positive,
            "true_negative": true_negative,
            "false_positive": false_positive,
            "false_negative": false_negative,
        },
        "test_sample_count": total,
        "positive_label_count": sum(1 for row in score_rows if row["label"] == 1),
        "positive_prediction_count": sum(1 for row in score_rows if row["prediction"] == 1),
    }


def evaluate_dataset(
    *,
    mode: str,
    dataset_mode: str,
    samples: Iterable[Mapping[str, Any]],
    bindings: Iterable[Mapping[str, Any]],
    holdout_workpieces: Iterable[str],
    analysis_at: str,
) -> dict[str, Any]:
    all_samples, matrix = bindings_to_matrix(samples, bindings)
    holdout = set(holdout_workpieces)
    labels = np.asarray([int(row["label"]) for row in all_samples], dtype=float)
    train_mask = np.asarray([row["workpiece_id"] not in holdout for row in all_samples])
    test_mask = ~train_mask
    if not np.any(train_mask) or not np.any(test_mask):
        raise ValueError("train/test split is empty")

    model = fit_logistic(matrix[train_mask], labels[train_mask])
    all_scores = _score_rows(all_samples, matrix, model)
    test_scores = [row for row, is_test in zip(all_scores, test_mask.tolist()) if is_test]
    train_scores = [row for row, is_train in zip(all_scores, train_mask.tolist()) if is_train]
    for row in train_scores:
        row["split"] = "train"
    test_metrics = _metrics(test_scores)

    misclassified = [row for row in test_scores if not row["correct"]]
    misclassified_by_workpiece: dict[str, list[str]] = defaultdict(list)
    for row in misclassified:
        misclassified_by_workpiece[row["workpiece_id"]].append(row["sample_id"])

    train_workpieces = sorted({row["workpiece_id"] for row in all_samples if row["workpiece_id"] not in holdout})
    payload = {
        "schema_version": "1.0",
        "mode": mode,
        "dataset_mode": dataset_mode,
        "analysis_at": analysis_at,
        "feature_names": list(FEATURE_VECTOR),
        "train_workpieces": train_workpieces,
        "holdout_workpieces": sorted(holdout),
        "train_sample_count": int(train_mask.sum()),
        "test_sample_count": int(test_mask.sum()),
        "model": model,
        "metrics": test_metrics,
        "misclassified_samples": misclassified,
        "misclassified_workpieces": [
            {"workpiece_id": workpiece_id, "sample_ids": sorted(sample_ids)}
            for workpiece_id, sample_ids in sorted(misclassified_by_workpiece.items())
        ],
        "scores": all_scores,
    }
    payload["evaluation_hash"] = sha256_json(
        {
            "mode": mode,
            "metrics": test_metrics,
            "misclassified_sample_ids": [row["sample_id"] for row in misclassified],
            "scores": [
                {
                    "sample_id": row["sample_id"],
                    "logit": row["logit"],
                    "probability": row["probability"],
                    "prediction": row["prediction"],
                }
                for row in all_scores
            ],
        }
    )
    return payload


def align_evaluations(
    *,
    old_evaluation: Mapping[str, Any],
    new_evaluation: Mapping[str, Any],
    affected_sample_ids: Iterable[str],
) -> dict[str, Any]:
    affected = set(affected_sample_ids)
    old_scores = {row["sample_id"]: row for row in old_evaluation["scores"] if row["split"] == "test"}
    new_scores = {row["sample_id"]: row for row in new_evaluation["scores"] if row["split"] == "test"}
    sample_ids = sorted(old_scores)
    affected_test_samples = sorted(sample_id for sample_id in sample_ids if sample_id in affected)
    improved: list[str] = []
    degraded: list[str] = []
    unchanged_correct: list[str] = []
    unchanged_wrong: list[str] = []
    for sample_id in sample_ids:
        old = old_scores[sample_id]
        new = new_scores[sample_id]
        if not old["correct"] and new["correct"]:
            improved.append(sample_id)
        elif old["correct"] and not new["correct"]:
            degraded.append(sample_id)
        elif old["correct"] and new["correct"]:
            unchanged_correct.append(sample_id)
        else:
            unchanged_wrong.append(sample_id)

    accuracy_delta = round_float(
        float(new_evaluation["metrics"]["accuracy"]) - float(old_evaluation["metrics"]["accuracy"]),
        10,
    )
    affected_improved = sorted(sample_id for sample_id in improved if sample_id in affected)
    affected_degraded = sorted(sample_id for sample_id in degraded if sample_id in affected)
    affected_flip_contribution = round_float(
        (len(affected_improved) - len(affected_degraded)) / len(sample_ids)
        if sample_ids
        else 0.0,
        10,
    )
    return {
        "schema_version": "1.0",
        "accuracy_old": round_float(float(old_evaluation["metrics"]["accuracy"]), 10),
        "accuracy_new": round_float(float(new_evaluation["metrics"]["accuracy"]), 10),
        "accuracy_delta": accuracy_delta,
        "affected_test_sample_count": len(affected_test_samples),
        "affected_test_samples": affected_test_samples,
        "improved_samples": improved,
        "degraded_samples": degraded,
        "unchanged_correct_count": len(unchanged_correct),
        "unchanged_wrong_count": len(unchanged_wrong),
        "affected_improved_samples": affected_improved,
        "affected_degraded_samples": affected_degraded,
        "affected_flip_contribution_to_accuracy_delta": affected_flip_contribution,
        "metric_change_attribution": (
            "The accuracy change is driven by the affected holdout samples whose local-slope "
            "feature was recomputed under the partial calibration upgrade."
            if affected_improved or affected_degraded
            else "No holdout prediction flipped; accuracy change is not attributable to upgraded samples."
        ),
        "evaluation_hashes": {
            "old": old_evaluation.get("evaluation_hash", ""),
            "new": new_evaluation.get("evaluation_hash", ""),
        },
    }

