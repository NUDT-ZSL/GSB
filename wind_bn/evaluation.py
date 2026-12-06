from __future__ import annotations

from typing import Any

import numpy as np

from .discretization import evidence_from_row
from .inference import BayesianNetwork


def binary_classification_metrics(
    target: str,
    probabilities: np.ndarray,
    labels: np.ndarray,
    calibration_bins: int,
) -> dict[str, Any]:
    probabilities = np.asarray(probabilities, dtype=float)
    labels = np.asarray(labels, dtype=int)
    predictions = (probabilities >= 0.5).astype(int)
    brier = float(np.mean((probabilities - labels) ** 2))
    accuracy = float(np.mean(predictions == labels))
    curve: list[dict[str, Any]] = []
    weighted_gap = 0.0
    calibration_bins = max(1, int(calibration_bins))
    boundaries = np.linspace(0.0, 1.0, calibration_bins + 1)
    for bin_index in range(calibration_bins):
        lower = float(boundaries[bin_index])
        upper = float(boundaries[bin_index + 1])
        if bin_index == calibration_bins - 1:
            mask = (probabilities >= lower) & (probabilities <= upper)
        else:
            mask = (probabilities >= lower) & (probabilities < upper)
        count = int(np.sum(mask))
        if count:
            mean_probability = float(np.mean(probabilities[mask]))
            observed_rate = float(np.mean(labels[mask]))
            gap = abs(mean_probability - observed_rate)
            weighted_gap += (count / probabilities.size) * gap
        else:
            mean_probability = None
            observed_rate = None
            gap = None
        curve.append(
            {
                "bin": bin_index,
                "lower": lower,
                "upper": upper,
                "count": count,
                "mean_predicted_probability": mean_probability,
                "observed_positive_rate": observed_rate,
                "abs_calibration_gap": gap,
            }
        )
    return {
        "target": target,
        "n_samples": int(probabilities.size),
        "brier_score": brier,
        "accuracy": accuracy,
        "expected_calibration_error": float(weighted_gap),
        "calibration_curve": curve,
    }


def evaluate_probability_predictions(
    probabilities: dict[str, np.ndarray],
    labels: dict[str, np.ndarray],
    target_names: list[str],
    calibration_bins: int,
) -> dict[str, Any]:
    by_target = {
        target: binary_classification_metrics(
            target, probabilities[target], labels[target], calibration_bins
        )
        for target in target_names
    }
    return {
        "per_target": by_target,
        "macro_brier_score": float(
            np.mean([by_target[target]["brier_score"] for target in target_names])
        ),
        "macro_accuracy": float(
            np.mean([by_target[target]["accuracy"] for target in target_names])
        ),
        "macro_expected_calibration_error": float(
            np.mean(
                [
                    by_target[target]["expected_calibration_error"]
                    for target in target_names
                ]
            )
        ),
    }


def predict_with_bayesian_network(
    network: BayesianNetwork,
    features: np.ndarray,
    feature_names: list[str],
    discretizers: dict[str, Any],
    target_names: list[str],
) -> dict[str, np.ndarray]:
    probabilities = {
        target: np.zeros(features.shape[0], dtype=float)
        for target in target_names
    }
    for row_index in range(features.shape[0]):
        evidence = {
            variable: value
            for variable, value in evidence_from_row(
                feature_names, features[row_index], discretizers
            ).items()
            if variable in network.nodes
        }
        inferred = network.infer_joint(evidence, target_names)
        for target in target_names:
            probabilities[target][row_index] = float(
                inferred["marginals"][target][1]
            )
    return probabilities


def _sigmoid(values: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(values, -40.0, 40.0)))


def _fit_logistic(
    design: np.ndarray,
    labels: np.ndarray,
    config: dict[str, Any],
) -> dict[str, Any]:
    learning_rate = float(config.get("learning_rate", 0.08))
    iterations = int(config.get("iterations", 1800))
    l2 = float(config.get("l2", 0.02))
    tolerance = float(config.get("tolerance", 1.0e-10))
    weights = np.zeros(design.shape[1], dtype=float)
    history: list[float] = []
    for iteration in range(iterations):
        probabilities = _sigmoid(design @ weights)
        gradient = design.T @ (probabilities - labels) / float(labels.size)
        gradient[1:] += l2 * weights[1:]
        update = learning_rate * gradient
        weights -= update
        max_update = float(np.max(np.abs(update)))
        history.append(max_update)
        if max_update < tolerance:
            break
    return {
        "weights": weights,
        "iterations_completed": len(history),
        "converged": bool(history and history[-1] < tolerance),
        "last_max_update": float(history[-1] if history else 0.0),
    }


def train_logistic_baseline(
    train_features: np.ndarray,
    train_labels: dict[str, np.ndarray],
    validation_features: np.ndarray,
    validation_labels: dict[str, np.ndarray],
    target_names: list[str],
    config: dict[str, Any],
    calibration_bins: int,
) -> dict[str, Any]:
    medians = np.nanmedian(train_features, axis=0)
    medians = np.where(np.isfinite(medians), medians, 0.0)
    filled_train = np.where(np.isnan(train_features), medians, train_features)
    filled_validation = np.where(
        np.isnan(validation_features), medians, validation_features
    )
    means = np.mean(filled_train, axis=0)
    scales = np.std(filled_train, axis=0)
    scales = np.where(scales > 1.0e-12, scales, 1.0)
    standard_train = (filled_train - means) / scales
    standard_validation = (filled_validation - means) / scales
    design_train = np.column_stack(
        [np.ones(standard_train.shape[0]), standard_train]
    )
    design_validation = np.column_stack(
        [np.ones(standard_validation.shape[0]), standard_validation]
    )

    fitted: dict[str, Any] = {}
    probabilities: dict[str, np.ndarray] = {}
    for target in target_names:
        fit = _fit_logistic(
            design_train, train_labels[target].astype(float), config
        )
        fitted[target] = fit
        probabilities[target] = _sigmoid(
            design_validation @ fit["weights"]
        )
    metrics = evaluate_probability_predictions(
        probabilities,
        validation_labels,
        target_names,
        calibration_bins,
    )
    return {
        "method": "NumPy L2 logistic regression baseline",
        "preprocessing": {
            "missing_value_imputation": "training median",
            "standardization": "training mean and standard deviation",
            "intercept": True,
        },
        "config": config,
        "fitted_models": {
            target: {
                "weights": fitted[target]["weights"].tolist(),
                "iterations_completed": fitted[target]["iterations_completed"],
                "converged": fitted[target]["converged"],
                "last_max_update": fitted[target]["last_max_update"],
            }
            for target in target_names
        },
        "validation_probabilities": {
            target: values.tolist()
            for target, values in probabilities.items()
        },
        "metrics": metrics,
    }


def select_candidate(
    candidate_results: list[dict[str, Any]],
    selection_config: dict[str, Any],
) -> dict[str, Any]:
    brier_weight = float(selection_config.get("brier_weight", 1.0))
    ece_weight = float(selection_config.get("ece_weight", 0.35))
    for candidate in candidate_results:
        candidate["selection_score"] = (
            brier_weight * candidate["metrics"]["macro_brier_score"]
            + ece_weight
            * candidate["metrics"]["macro_expected_calibration_error"]
        )
    ranked = sorted(
        candidate_results,
        key=lambda item: (
            item["selection_score"],
            item["metrics"]["macro_brier_score"],
            item["candidate_name"],
        ),
    )
    selected = ranked[0]
    return {
        "selection_formula": (
            f"{brier_weight} * macro_brier + {ece_weight} * macro_ece"
        ),
        "selected_candidate": selected,
        "ranked_candidates": [
            {
                "rank": index + 1,
                "candidate_name": candidate["candidate_name"],
                "bins": candidate["bins"],
                "smoothing": candidate["smoothing"],
                "macro_brier_score": candidate["metrics"]["macro_brier_score"],
                "macro_expected_calibration_error": candidate["metrics"][
                    "macro_expected_calibration_error"
                ],
                "macro_accuracy": candidate["metrics"]["macro_accuracy"],
                "selection_score": candidate["selection_score"],
            }
            for index, candidate in enumerate(ranked)
        ],
    }


def make_selection_conclusion(
    selection: dict[str, Any],
    baseline_metrics: dict[str, Any],
) -> dict[str, Any]:
    selected = selection["selected_candidate"]
    selected_metrics = selected["metrics"]
    brier_delta = (
        selected_metrics["macro_brier_score"]
        - baseline_metrics["macro_brier_score"]
    )
    ece_delta = (
        selected_metrics["macro_expected_calibration_error"]
        - baseline_metrics["macro_expected_calibration_error"]
    )
    if brier_delta <= 0.0:
        brier_relation = "优于"
    else:
        brier_relation = "劣于"
    if ece_delta <= 0.0:
        calibration_relation = "优于"
    else:
        calibration_relation = "劣于"
    return {
        "selected_configuration": {
            "name": selected["candidate_name"],
            "bins": selected["bins"],
            "smoothing": selected["smoothing"],
        },
        "selection_basis": (
            "按独立验证集上的宏平均布里尔分数与校准曲线分档偏差加权评分选择，"
            "避免使用测试集调参。"
        ),
        "bn_vs_logistic_baseline": {
            "bn_macro_brier": selected_metrics["macro_brier_score"],
            "baseline_macro_brier": baseline_metrics["macro_brier_score"],
            "brier_delta_bn_minus_baseline": float(brier_delta),
            "bn_macro_ece": selected_metrics[
                "macro_expected_calibration_error"
            ],
            "baseline_macro_ece": baseline_metrics[
                "macro_expected_calibration_error"
            ],
            "ece_delta_bn_minus_baseline": float(ece_delta),
            "summary": (
                f"选定贝叶斯网络的布里尔分数{_relation_text(brier_relation, brier_delta)}"
                f"逻辑回归基线，校准偏差{_relation_text(calibration_relation, ece_delta)}"
                "逻辑回归基线。"
            ),
        },
        "why_accuracy_is_not_the_sole_criterion": (
            "0.5 阈值准确率只统计硬分类命中数，不能区分“概率接近边界但排序正确”"
            "与“概率高置信但校准很差”的模型，也会掩盖少数类损伤风险。布里尔分数"
            "是概率型严格评分，校准曲线分档偏差直接度量预测概率与真实发生率的偏离；"
            "检修排序需要可解释概率，故以二者联合选择配置，准确率仅作辅助展示。"
        ),
    }


def _relation_text(relation: str, delta: float) -> str:
    return f"{relation}（差值 {delta:+.6f}）"
