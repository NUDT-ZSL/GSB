"""Deterministic ridge regression with analytic prediction intervals."""

from __future__ import annotations

from typing import Any

import numpy as np

from .features import COST_FEATURE_NAMES


_T975 = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    12: 2.179,
    15: 2.131,
    20: 2.086,
    25: 2.060,
    30: 2.042,
    40: 2.021,
    60: 2.000,
    120: 1.980,
}


def _t_critical_975(degrees_of_freedom: int) -> float:
    if degrees_of_freedom in _T975:
        return _T975[degrees_of_freedom]
    eligible = [key for key in _T975 if key <= degrees_of_freedom]
    if eligible:
        return _T975[max(eligible)]
    return 1.960


def fit_cost_model(
    features: list[dict[str, float]],
    targets: list[float],
    *,
    ridge_alpha: float = 1.0,
    interval_level: float = 0.95,
) -> dict[str, Any]:
    """Fit a deterministic standardized ridge model.

    The closed-form normal equations are used, so repeated fits on identical
    arrays produce byte-for-byte stable JSON parameters. The reported interval
    is an analytic prediction interval under the usual Gaussian residual
    approximation.
    """

    if len(features) != len(targets):
        raise ValueError("features and targets must have the same length")
    if len(features) < 2:
        raise ValueError("at least two observations are required")
    if ridge_alpha < 0.0:
        raise ValueError("ridge_alpha must be non-negative")
    if not 0.0 < interval_level < 1.0:
        raise ValueError("interval_level must be in (0, 1)")

    matrix = np.asarray(
        [[float(row[name]) for name in COST_FEATURE_NAMES] for row in features],
        dtype=np.float64,
    )
    target = np.asarray(targets, dtype=np.float64)
    if not np.all(np.isfinite(matrix)) or not np.all(np.isfinite(target)):
        raise ValueError("features and targets must be finite")

    means = matrix.mean(axis=0)
    scales = matrix.std(axis=0)
    scales = np.where(scales < 1e-12, 1.0, scales)
    standardized = (matrix - means) / scales

    gram = standardized.T @ standardized + ridge_alpha * np.eye(
        standardized.shape[1], dtype=np.float64
    )
    rhs = standardized.T @ (target - target.mean())
    coefficients = np.linalg.solve(gram, rhs)
    fitted = target.mean() + standardized @ coefficients
    residuals = target - fitted
    residual_sum_squares = float(residuals @ residuals)
    degrees_of_freedom = max(1, len(target) - standardized.shape[1] - 1)
    residual_variance = residual_sum_squares / degrees_of_freedom
    covariance_shape = np.linalg.solve(
        gram, np.eye(standardized.shape[1], dtype=np.float64)
    )
    leverages = np.einsum(
        "ij,jk,ik->i", standardized, covariance_shape, standardized
    )
    t_critical = _t_critical_975(degrees_of_freedom)
    margins = t_critical * np.sqrt(
        residual_variance * np.maximum(0.0, 1.0 + leverages)
    )

    total_sum_squares = float(((target - target.mean()) ** 2).sum())
    r_squared = (
        1.0 - residual_sum_squares / total_sum_squares
        if total_sum_squares > 0.0
        else 1.0
    )
    return {
        "algorithm": "deterministic_standardized_ridge",
        "target": "history_duration_p90_ms",
        "feature_names": list(COST_FEATURE_NAMES),
        "means": [float(value) for value in means],
        "scales": [float(value) for value in scales],
        "standardized_coefficients": [float(value) for value in coefficients],
        "intercept": float(target.mean()),
        "ridge_alpha": float(ridge_alpha),
        "residual_std_ms": float(np.sqrt(residual_variance)),
        "degrees_of_freedom": int(degrees_of_freedom),
        "r_squared": float(r_squared),
        "interval_level": float(interval_level),
        "interval_type": "gaussian_prediction_interval",
        "observations": int(len(target)),
        "parameters_stable": True,
    }


def predict_cost(
    model: dict[str, Any], features: list[dict[str, float]]
) -> list[dict[str, float]]:
    """Predict per-task P90 cost and analytic 95% prediction intervals."""

    names = model["feature_names"]
    means = np.asarray(model["means"], dtype=np.float64)
    scales = np.asarray(model["scales"], dtype=np.float64)
    coefficients = np.asarray(
        model["standardized_coefficients"], dtype=np.float64
    )
    intercept = float(model["intercept"])
    residual_std = float(model["residual_std_ms"])
    degrees_of_freedom = int(model["degrees_of_freedom"])
    t_critical = _t_critical_975(degrees_of_freedom)
    ridge_alpha = float(model["ridge_alpha"])

    matrix = np.asarray(
        [[float(row[name]) for name in names] for row in features],
        dtype=np.float64,
    )
    standardized = (matrix - means) / scales
    predictions = intercept + standardized @ coefficients
    gram = standardized.T @ standardized + ridge_alpha * np.eye(
        standardized.shape[1], dtype=np.float64
    )
    inverse_gram = np.linalg.solve(
        gram, np.eye(standardized.shape[1], dtype=np.float64)
    )
    leverages = np.einsum(
        "ij,jk,ik->i", standardized, inverse_gram, standardized
    )
    margins = t_critical * residual_std * np.sqrt(
        np.maximum(0.0, 1.0 + leverages)
    )

    results: list[dict[str, float]] = []
    for prediction, margin in zip(predictions, margins, strict=True):
        predicted = max(0.0, float(prediction))
        low = max(0.0, float(prediction - margin))
        high = max(low, float(prediction + margin))
        results.append(
            {
                "predicted_cost_ms": predicted,
                "ci95_low_ms": low,
                "ci95_high_ms": high,
                "prediction_margin_ms": high - low,
            }
        )
    return results


def fit_and_predict(
    features: list[dict[str, float]],
) -> tuple[dict[str, Any], list[dict[str, float]]]:
    targets = [row["history_duration_p90_ms"] for row in features]
    model = fit_cost_model(features, targets)
    return model, predict_cost(model, features)
