"""Gradient boosted trees with holdout-based early stopping and baselines."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from . import config as C


def rmse(y_true, y_pred) -> float:
    return float(np.sqrt(mean_squared_error(y_true, y_pred)))


def mae(y_true, y_pred) -> float:
    return float(mean_absolute_error(y_true, y_pred))


@dataclass
class EarlyStopResult:
    model: GradientBoostingRegressor
    best_n_estimators: int
    train_score_history: list[float]
    holdout_score_history: list[float]
    hyperparameters: dict


def _fresh_gbt(n_estimators: int, seed: int, loss: str = C.GBT_LOSS, alpha: float | None = None):
    kwargs = dict(
        n_estimators=n_estimators,
        learning_rate=C.GBT_LR,
        max_depth=C.GBT_MAX_DEPTH,
        min_samples_leaf=C.GBT_MIN_SAMPLES_LEAF,
        subsample=C.GBT_SUBSAMPLE,
        random_state=seed,
        loss=loss,
    )
    if loss == "quantile" and alpha is not None:
        kwargs["alpha"] = alpha
    return GradientBoostingRegressor(**kwargs)


def train_gbt_with_early_stop(
    X_train: pd.DataFrame,
    y_train: pd.Series,
    X_holdout: pd.DataFrame,
    y_holdout: pd.Series,
    seed: int,
) -> EarlyStopResult:
    """Fit up to GBT_MAX_ITER stages and pick the best holdout RMSE iteration.

    Early stopping uses staged predictions on the holdout window. A patience
    rule stops the scan early; the final model is refit with exactly the
    selected iteration count so artifacts are deterministic and compact.
    """
    probe = _fresh_gbt(C.GBT_MAX_ITER, seed)
    probe.fit(X_train, y_train)

    train_hist: list[float] = []
    holdout_hist: list[float] = []
    best_score = float("inf")
    best_iter = 1
    stale_rounds = 0
    patience = 25
    staged_holdout = probe.staged_predict(X_holdout)
    staged_train = probe.staged_predict(X_train)
    for iteration, (pred_h, pred_t) in enumerate(
        zip(staged_holdout, staged_train), start=1
    ):
        score_h = rmse(y_holdout, pred_h)
        holdout_hist.append(score_h)
        train_hist.append(rmse(y_train, pred_t))
        if score_h < best_score - C.GBT_TOL:
            best_score = score_h
            best_iter = iteration
            stale_rounds = 0
        else:
            stale_rounds += 1
            if stale_rounds >= patience:
                break

    final_model = _fresh_gbt(best_iter, seed)
    final_model.fit(X_train, y_train)
    hyperparameters = {
        "loss": C.GBT_LOSS,
        "learning_rate": C.GBT_LR,
        "max_depth": C.GBT_MAX_DEPTH,
        "min_samples_leaf": C.GBT_MIN_SAMPLES_LEAF,
        "subsample": C.GBT_SUBSAMPLE,
        "max_iterations_probed": min(iteration, C.GBT_MAX_ITER),
        "best_n_estimators": best_iter,
        "early_stop_patience": patience,
        "early_stop_tol": C.GBT_TOL,
        "best_holdout_rmse_probe": best_score,
        "random_state": seed,
    }
    return EarlyStopResult(final_model, best_iter, train_hist, holdout_hist, hyperparameters)


def train_quantile_models(
    X_train: pd.DataFrame,
    y_train: pd.Series,
    n_estimators: int,
    seed: int,
):
    low = _fresh_gbt(n_estimators, seed, loss="quantile", alpha=C.QUANTILE_ALPHA_LOW)
    high = _fresh_gbt(n_estimators, seed, loss="quantile", alpha=C.QUANTILE_ALPHA_HIGH)
    low.fit(X_train, y_train)
    high.fit(X_train, y_train)
    return low, high


def train_linear_baseline(
    X_train: pd.DataFrame, y_train: pd.DataFrame, seed: int
) -> Pipeline:
    """Standardized ridge-regression linear baseline.

    Raw count/proportion columns are strongly collinear (time-bin counts sum to
    the event count, content shares sum to one), so ordinary least squares has
    unstable coefficients on modest samples. A fixed-alpha ridge keeps the
    baseline genuinely linear while remaining comparable across runs.
    """
    model = Pipeline(
        steps=[
            ("scale", StandardScaler()),
            ("linear", Ridge(alpha=1.0, random_state=seed)),
        ]
    )
    model.fit(X_train, y_train)
    return model


def evaluate(name: str, y_true, y_pred) -> dict:
    return {
        "model": name,
        "rmse": rmse(y_true, y_pred),
        "mae": mae(y_true, y_pred),
    }
