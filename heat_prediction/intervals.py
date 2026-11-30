"""Prediction intervals and empirical coverage evaluation."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config as C


def quantile_interval(low_model, high_model, X: pd.DataFrame) -> pd.DataFrame:
    lower = low_model.predict(X)
    upper = high_model.predict(X)
    # Enforce a coherent ordering even though models are fit independently.
    lower, upper = np.minimum(lower, upper), np.maximum(lower, upper)
    return pd.DataFrame(
        {
            "interval_low": np.clip(lower, 0.0, 1.0),
            "interval_high": np.clip(upper, 0.0, 1.0),
            "interval_method": "quantile_regression_gbt",
            "nominal_coverage": 1.0
            - C.QUANTILE_ALPHA_LOW
            - (1.0 - C.QUANTILE_ALPHA_HIGH),
        }
    )


def residual_normal_interval(
    y_train_residual: np.ndarray, y_pred: np.ndarray
) -> pd.DataFrame:
    """Comparison interval: point estimate +/- 1.28 * training residual SD."""
    sd = float(np.std(y_train_residual, ddof=1))
    z = 1.2815515655446004  # 80% two-sided normal quantile
    lower = np.clip(y_pred - z * sd, 0.0, 1.0)
    upper = np.clip(y_pred + z * sd, 0.0, 1.0)
    return pd.DataFrame(
        {
            "resid_interval_low": lower,
            "resid_interval_high": upper,
            "resid_interval_sd": sd,
        }
    )


def coverage_report(
    y_true: pd.Series,
    intervals: pd.DataFrame,
    low_col: str,
    high_col: str,
    method: str,
) -> dict:
    covered = (y_true >= intervals[low_col]) & (y_true <= intervals[high_col])
    width = (intervals[high_col] - intervals[low_col]).mean()
    return {
        "interval_method": method,
        "nominal_coverage": 0.8,
        "empirical_coverage": float(covered.mean()),
        "mean_interval_width": float(width),
        "n_outside": int((~covered).sum()),
    }
