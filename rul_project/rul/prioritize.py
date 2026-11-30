"""Maintenance prioritisation from point estimate + interval lower bound.

Priority score combines the calibrated median (point estimate) and the
calibrated lower quantile (pessimistic bound); lower score = more
urgent. Units with both low point RUL and low lower bound rank first.
"""
import numpy as np
import pandas as pd

from .models import quantile_columns

W_POINT = 0.5
W_LOWER = 0.5


def build_priority_list(pred: pd.DataFrame, quantiles) -> pd.DataFrame:
    cols = quantile_columns(quantiles)
    q_lo, q_med, q_hi = [c + "_cal" for c in cols]
    latest = (pred.sort_values("window_end_h")
                  .groupby("unit_id", as_index=False)
                  .tail(1)
                  .copy())
    latest["priority_score"] = (W_POINT * latest[q_med]
                                + W_LOWER * latest[q_lo])
    latest = latest.sort_values(["priority_score", "unit_id"]).reset_index(drop=True)
    latest["rank"] = np.arange(1, len(latest) + 1)
    # reported RUL values are clipped at 0 (a machine cannot have negative
    # remaining life); the raw score is kept for tie-free ranking
    for col in (q_lo, q_med, q_hi):
        latest[col] = latest[col].clip(lower=0.0)

    def reason(row):
        censor_note = "censored(true RUL unknown)" if row["censored"] else "failed unit"
        return (f"{censor_note}; regime={row['regime']}; "
                f"point RUL={row[q_med]:.0f}h; "
                f"lower bound={row[q_lo]:.0f}h; "
                f"interval width={row[q_hi] - row[q_lo]:.0f}h; "
                f"score=0.5*point+0.5*lower")

    latest["reason"] = latest.apply(reason, axis=1)
    keep = ["rank", "unit_id", "regime", "censored", "age_h",
            q_lo, q_med, q_hi, "priority_score", "reason"]
    return latest[keep].rename(columns={
        q_lo: "rul_lower_h", q_med: "rul_point_h", q_hi: "rul_upper_h"})
