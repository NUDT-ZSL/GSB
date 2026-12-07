"""独立概率校准：在留出集上拟合等渗回归并输出分箱偏差。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

from .modeling import HIST_BINS


@dataclass
class CalibrationArtifacts:
    calibrator: IsotonicRegression
    calibrated_prob: np.ndarray
    bins: np.ndarray
    raw_table: list[dict]
    cal_table: list[dict]
    raw_ece: float
    calibrated_ece: float
    raw_mce: float
    calibrated_mce: float


def _binned_table(prob: np.ndarray, labels: np.ndarray) -> tuple[list[dict], float, float]:
    bin_idx = np.clip(np.digitize(prob, HIST_BINS[1:-1]), 0, len(HIST_BINS) - 2)
    rows, ece_terms, mce = [], [], 0.0
    for b in range(len(HIST_BINS) - 1):
        mask = bin_idx == b
        count = int(mask.sum())
        if count == 0:
            rows.append({"bin_lo": float(HIST_BINS[b]), "bin_hi": float(HIST_BINS[b + 1]),
                         "count": 0, "mean_pred": float("nan"),
                         "observed_rate": float("nan"), "bias": float("nan"),
                         "abs_bias": float("nan")})
            continue
        mean_pred = float(prob[mask].mean())
        observed = float(labels[mask].mean())
        bias = mean_pred - observed
        rows.append({"bin_lo": float(HIST_BINS[b]), "bin_hi": float(HIST_BINS[b + 1]),
                     "count": count, "mean_pred": mean_pred,
                     "observed_rate": observed, "bias": bias, "abs_bias": abs(bias)})
        ece_terms.append(count * abs(bias))
        mce = max(mce, abs(bias))
    ece = float(sum(ece_terms) / max(labels.size, 1))
    return rows, ece, float(mce)


def fit_isotonic(raw_prob: np.ndarray, labels: np.ndarray,
                 test_idx: np.ndarray) -> CalibrationArtifacts:
    calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    calibrator.fit(raw_prob[test_idx], labels[test_idx])
    calibrated = calibrator.predict(raw_prob)
    cal_table, cal_ece, cal_mce = _binned_table(calibrated[test_idx], labels[test_idx])
    raw_table, raw_ece, raw_mce = _binned_table(raw_prob[test_idx], labels[test_idx])
    return CalibrationArtifacts(
        calibrator=calibrator, calibrated_prob=calibrated, bins=HIST_BINS.copy(),
        raw_table=raw_table, cal_table=cal_table,
        raw_ece=raw_ece, calibrated_ece=cal_ece,
        raw_mce=raw_mce, calibrated_mce=cal_mce,
    )


def isotonic_knots(calibrator: IsotonicRegression) -> np.ndarray:
    """返回 (raw_prob, calibrated_prob) 等渗拐点，供持久化与回查。"""
    mask = np.diff(calibrator.X_thresholds_, prepend=np.nan) != 0
    xs = calibrator.X_thresholds_[mask]
    ys = calibrator.y_thresholds_[mask]
    return np.column_stack([xs, ys])
