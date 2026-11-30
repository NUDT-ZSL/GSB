"""Error attribution for the worst holdout units.

For each of the top-k highest-MAE holdout units we report:
  * driver features: largest |z-score| of the unit's mean feature value
    versus the train-split distribution (unusual operating conditions);
  * the unit's regime and censoring context;
  * the signed error evolution along the unit's time axis.
"""
import numpy as np
import pandas as pd


def unit_error_table(pred: pd.DataFrame) -> pd.DataFrame:
    df = pred.dropna(subset=["rul_h"]).copy()
    df["abs_err_h"] = (df["point_pred_h"] - df["rul_h"]).abs()
    tbl = (df.groupby(["unit_id", "regime"], as_index=False)
             .agg(n_windows=("abs_err_h", "size"),
                  mae_h=("abs_err_h", "mean"),
                  max_abs_err_h=("abs_err_h", "max")))
    return tbl.sort_values("mae_h", ascending=False).reset_index(drop=True)


def driver_features(unit_id: str, features: pd.DataFrame,
                    window_units: np.ndarray,
                    train_mask: np.ndarray,
                    n_drivers: int) -> pd.DataFrame:
    unit_rows = window_units == unit_id
    train_mean = features.iloc[train_mask].mean()
    train_std = features.iloc[train_mask].std().replace(0.0, np.nan)
    unit_mean = features.iloc[unit_rows].mean()
    z = ((unit_mean - train_mean) / (train_std + 1e-9)).fillna(0.0)
    top = z.abs().sort_values(ascending=False).head(n_drivers)
    return pd.DataFrame({
        "unit_id": unit_id,
        "feature": top.index,
        "z_score": [z[f] for f in top.index],
        "unit_mean": [unit_mean[f] for f in top.index],
        "train_mean": [train_mean[f] for f in top.index],
    })


def error_evolution(pred: pd.DataFrame, unit_id: str) -> pd.DataFrame:
    df = pred[pred["unit_id"] == unit_id].sort_values("window_end_h").copy()
    df["signed_err_h"] = df["point_pred_h"] - df["rul_h"]
    df["abs_err_h"] = df["signed_err_h"].abs()
    return df[["unit_id", "window_end_h", "age_h", "rul_h",
               "point_pred_h", "signed_err_h", "abs_err_h"]]
