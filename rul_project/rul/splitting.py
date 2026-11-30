"""Windowing and leakage-safe grouped splitting.

Windows are causal by construction: a window ending at t only contains
readings with time_h <= t, so no future information can leak into its
features. Units (not windows) are assigned to train/val/test, because
consecutive windows of the same unit are highly correlated; a naive
random window split would leak unit-specific degradation patterns.
"""
import numpy as np
import pandas as pd

from .config import Config


def make_windows(events: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    rows = []
    for ev in events.itertuples():
        t_last = cfg.t_obs_h if ev.censored else ev.failure_h
        end = ev.commission_h + cfg.window_h
        while end <= t_last + 1e-9:
            rows.append({
                "unit_id": ev.unit_id,
                "regime": ev.regime,
                "censored": int(ev.censored),
                "window_start_h": end - cfg.window_h,
                "window_end_h": end,
                "age_h": end - ev.commission_h,
                "rul_h": np.nan if ev.censored else ev.failure_h - end,
            })
            end += cfg.stride_h
    return pd.DataFrame(rows)


def assign_splits(events: pd.DataFrame, cfg: Config) -> dict:
    """Assign each unit to train/val/test (failed units) or 'censored'."""
    rng = np.random.default_rng(cfg.seed + 1)
    failed = events.loc[events["censored"] == 0, "unit_id"].to_numpy()
    perm = rng.permutation(failed)
    n_train = int(len(perm) * cfg.train_frac)
    n_val = int(len(perm) * cfg.val_frac)
    split_of = {}
    for unit in perm[:n_train]:
        split_of[unit] = "train"
    for unit in perm[n_train:n_train + n_val]:
        split_of[unit] = "val"
    for unit in perm[n_train + n_val:]:
        split_of[unit] = "test"
    for unit in events.loc[events["censored"] == 1, "unit_id"]:
        split_of[unit] = "censored"
    return split_of


def build_manifest(windows: pd.DataFrame, split_of: dict):
    """Per-unit and per-split slice summaries for manual audit."""
    df = windows.copy()
    df["split"] = df["unit_id"].map(split_of)
    per_unit = (df.groupby(["split", "unit_id"], as_index=False)
                  .agg(n_windows=("window_end_h", "size"),
                       window_end_min_h=("window_end_h", "min"),
                       window_end_max_h=("window_end_h", "max")))
    per_split = (df.groupby("split", as_index=False)
                   .agg(n_units=("unit_id", "nunique"),
                        n_windows=("window_end_h", "size"),
                        window_end_min_h=("window_end_h", "min"),
                        window_end_max_h=("window_end_h", "max")))
    units = (df.groupby("split")["unit_id"]
               .apply(lambda s: ";".join(sorted(s.unique())))
               .reset_index(name="unit_ids"))
    per_split = per_split.merge(units, on="split")
    return df, per_unit, per_split
