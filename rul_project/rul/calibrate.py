"""Quantile calibration (conformal-style additive shifts) and coverage.

For each nominal quantile alpha we fit an additive shift s_alpha on the
*validation* split such that P(y <= pred_alpha + s_alpha) = alpha there,
i.e. s_alpha = Quantile_alpha(y_val - pred_val). Shifts are then applied
to the holdout predictions and coverage is reported before/after.
"""
import numpy as np
import pandas as pd

from .models import enforce_monotonic, quantile_columns


def fit_quantile_shifts(y_val: np.ndarray, val_pred: pd.DataFrame,
                        quantiles) -> dict:
    shifts = {}
    for q, col in zip(quantiles, quantile_columns(quantiles)):
        resid = y_val - val_pred[col].to_numpy()
        shifts[col] = float(np.quantile(resid, q))
    return shifts


def apply_shifts(pred: pd.DataFrame, shifts: dict, quantiles,
                 suffix: str = "_cal") -> pd.DataFrame:
    out = pred.copy()
    for col in quantile_columns(quantiles):
        out[col + suffix] = out[col] + shifts[col]
    cal_cols = [c + suffix for c in quantile_columns(quantiles)]
    arr = np.maximum.accumulate(out[cal_cols].to_numpy(), axis=1)
    out[cal_cols] = arr
    return out


def coverage_table(y: np.ndarray, pred: pd.DataFrame, quantiles,
                   suffix: str, label: str) -> pd.DataFrame:
    rows = []
    cols = [c + suffix for c in quantile_columns(quantiles)]
    for q, col in zip(quantiles, cols):
        rows.append({
            "eval_split": label,
            "kind": "quantile",
            "nominal": q,
            "coverage": float(np.mean(y <= pred[col].to_numpy())),
        })
    lo = pred[cols[0]].to_numpy()
    hi = pred[cols[-1]].to_numpy()
    rows.append({
        "eval_split": label,
        "kind": f"interval_{quantiles[0]}_{quantiles[-1]}",
        "nominal": quantiles[-1] - quantiles[0],
        "coverage": float(np.mean((y >= lo) & (y <= hi))),
    })
    return pd.DataFrame(rows)


def binned_report(y: np.ndarray, point_pred: np.ndarray, age: np.ndarray,
                  pred: pd.DataFrame, quantiles, suffix: str,
                  bin_edges, label: str) -> pd.DataFrame:
    cols = [c + suffix for c in quantile_columns(quantiles)]
    lo = pred[cols[0]].to_numpy()
    hi = pred[cols[-1]].to_numpy()
    covered = (y >= lo) & (y <= hi)
    abs_err = np.abs(point_pred - y)
    rows = []
    edges = list(bin_edges)
    for i in range(len(edges) - 1):
        mask = (age >= edges[i]) & (age < edges[i + 1])
        if not mask.any():
            continue
        rows.append({
            "eval_split": label,
            "age_bin_h": f"[{edges[i]:.0f},{edges[i + 1]:.0f})",
            "n_windows": int(mask.sum()),
            "interval_coverage": float(np.mean(covered[mask])),
            "mae_h": float(np.mean(abs_err[mask])),
        })
    return pd.DataFrame(rows)
