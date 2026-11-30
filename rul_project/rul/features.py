"""Causal window feature engineering.

Each channel is resampled onto a unified time grid (linear interpolation)
inside the window before aggregation, which aligns channels with
different native sampling periods. Per channel per window we compute
mean/std/min/max/last, the rolling slope of a linear fit on the grid,
and a degradation-rate feature (slope normalised by the level).

Missing-channel policy: if a channel has fewer than
``cfg.min_channel_samples`` raw samples inside the window (or is absent
for the unit), all of its statistics are NaN and a ``<channel>_missing``
indicator is set to 1. NaNs are later imputed with the *train-split*
median so no validation/test statistics leak into preprocessing.

Short-history policy: windows only start after a full ``cfg.window_h``
of history exists (enforced in ``splitting.make_windows``); units whose
observed lifespan is shorter than one window contribute no samples and
are reported as excluded in the run metadata.
"""
import numpy as np
import pandas as pd

from .config import Config

CHANNELS = ["vibration_rms", "temperature", "speed", "current"]
STAT_NAMES = ["mean", "std", "min", "max", "last", "slope", "rate"]
REGIMES = ["low", "medium", "high"]


def _channel_stats(times: np.ndarray, values: np.ndarray,
                   t0: float, t1: float, cfg: Config):
    mask = (times >= t0) & (times <= t1)
    t = times[mask]
    v = values[mask]
    if t.size < cfg.min_channel_samples:
        return None
    order = np.argsort(t)
    grid = np.arange(t0, t1 + 1e-9, cfg.grid_step_h)
    g = np.interp(grid, t[order], v[order])
    mean = float(g.mean())
    slope = float(np.polyfit(grid, g, 1)[0])
    return {
        "mean": mean,
        "std": float(g.std()),
        "min": float(g.min()),
        "max": float(g.max()),
        "last": float(g[-1]),
        "slope": slope,
        "rate": slope / (abs(mean) + 1e-9),
    }


def feature_columns(cfg: Config = None) -> list:
    cols = [f"{ch}_{s}" for ch in CHANNELS for s in STAT_NAMES]
    cols += [f"{ch}_missing" for ch in CHANNELS]
    cols += ["age_h"] + [f"regime_{r}" for r in REGIMES]
    return cols


def build_features(windows: pd.DataFrame, sensors: pd.DataFrame,
                   cfg: Config) -> pd.DataFrame:
    by_unit = {}
    for unit_id, grp in sensors.groupby("unit_id"):
        by_unit[unit_id] = {
            ch: (sub["time_h"].to_numpy(), sub["value"].to_numpy())
            for ch, sub in grp.groupby("channel")
        }
    rows = []
    for w in windows.itertuples():
        feats = {}
        unit_channels = by_unit.get(w.unit_id, {})
        for ch in CHANNELS:
            series = unit_channels.get(ch)
            stats = None
            if series is not None:
                stats = _channel_stats(series[0], series[1],
                                       w.window_start_h, w.window_end_h, cfg)
            if stats is None:
                for s in STAT_NAMES:
                    feats[f"{ch}_{s}"] = np.nan
                feats[f"{ch}_missing"] = 1
            else:
                for s in STAT_NAMES:
                    feats[f"{ch}_{s}"] = stats[s]
                feats[f"{ch}_missing"] = 0
        feats["age_h"] = w.age_h
        for r in REGIMES:
            feats[f"regime_{r}"] = 1 if w.regime == r else 0
        rows.append(feats)
    return pd.DataFrame(rows, columns=feature_columns())


def impute_with_train_median(features: pd.DataFrame, split: pd.Series):
    """Fill NaN with train-split medians; returns (filled, medians)."""
    train_mask = (split == "train").to_numpy()
    medians = features.iloc[train_mask].median(numeric_only=True)
    medians = medians.fillna(0.0)
    return features.fillna(medians), medians
