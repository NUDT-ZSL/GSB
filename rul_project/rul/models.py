"""Point and quantile regression models with grouped evaluation."""
import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .config import Config


def point_model_factories(cfg: Config) -> dict:
    return {
        "ridge": lambda: make_pipeline(StandardScaler(), Ridge(alpha=1.0)),
        "gbr": lambda: GradientBoostingRegressor(
            n_estimators=cfg.n_estimators,
            learning_rate=cfg.learning_rate,
            max_depth=cfg.max_depth,
            random_state=cfg.seed,
        ),
    }


def make_quantile_model(cfg: Config, alpha: float):
    return GradientBoostingRegressor(
        loss="quantile", alpha=alpha,
        n_estimators=cfg.n_estimators,
        learning_rate=cfg.learning_rate,
        max_depth=cfg.max_depth,
        random_state=cfg.seed,
    )


def error_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    err = y_pred - y_true
    return {
        "mae_h": float(np.mean(np.abs(err))),
        "rmse_h": float(np.sqrt(np.mean(err ** 2))),
        "medae_h": float(np.median(np.abs(err))),
        "bias_h": float(np.mean(err)),
    }


def evaluate_point_models(X_train, y_train, X_eval, y_eval, cfg: Config,
                          split_label: str):
    """Train each point model on the given train set, evaluate on eval."""
    rows = []
    fitted = {}
    for name, factory in point_model_factories(cfg).items():
        model = factory()
        model.fit(X_train, y_train)
        pred = model.predict(X_eval)
        row = {"model": name, "eval_split": split_label,
               "n_eval": int(len(y_eval))}
        row.update(error_metrics(y_eval, pred))
        rows.append(row)
        fitted[name] = model
    return pd.DataFrame(rows), fitted


def quantile_columns(quantiles) -> list:
    return [f"q{int(round(q * 100)):02d}" for q in quantiles]


def enforce_monotonic(pred: pd.DataFrame, quantiles) -> pd.DataFrame:
    """Clip quantile predictions so they never cross (ascending order)."""
    cols = quantile_columns(quantiles)
    arr = np.maximum.accumulate(pred[cols].to_numpy(), axis=1)
    out = pred.copy()
    out[cols] = arr
    return out
