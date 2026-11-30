"""分布漂移检测: 特征 PSI 与标签先验漂移。"""

from __future__ import annotations

import numpy as np

from .config import Config


def psi(baseline: np.ndarray, target: np.ndarray, n_bins: int = 10) -> float:
    """以基线分位数分桶的群体稳定性指数 PSI。"""

    baseline = np.asarray(baseline, dtype=float)
    target = np.asarray(target, dtype=float)
    if len(baseline) == 0 or len(target) == 0:
        return 0.0
    qs = np.unique(np.quantile(baseline, np.linspace(0, 1, n_bins + 1)))
    if len(qs) < 3:
        return 0.0
    qs[0] = -np.inf
    qs[-1] = np.inf
    base_counts = np.histogram(baseline, bins=qs)[0] / len(baseline)
    tgt_counts = np.histogram(target, bins=qs)[0] / len(target)
    eps = 1e-6
    base_counts = np.clip(base_counts, eps, None)
    tgt_counts = np.clip(tgt_counts, eps, None)
    return float(np.sum((tgt_counts - base_counts) * np.log(tgt_counts / base_counts)))


def detect_drift(
    *,
    baseline_events: list[dict],
    target_events: list[dict],
    config: Config,
) -> dict:
    """对比基线 (训练段) 与目标 (新增/评估段) 的特征 PSI 与点击先验漂移。"""

    feature_psi = {}
    for col in config.feature_columns:
        base = np.array([e["extra"][col] for e in baseline_events], dtype=float)
        tgt = np.array([e["extra"][col] for e in target_events], dtype=float)
        feature_psi[col] = psi(base, tgt)
    max_psi = max(feature_psi.values(), default=0.0)

    base_prior = (
        float(np.mean([e["clicked"] for e in baseline_events]))
        if baseline_events
        else 0.0
    )
    tgt_prior = (
        float(np.mean([e["clicked"] for e in target_events]))
        if target_events
        else 0.0
    )
    prior_delta = abs(tgt_prior - base_prior)

    drifted = bool(
        max_psi > config.drift_psi_threshold
        or prior_delta > config.drift_prior_threshold
    )
    return {
        "feature_psi": feature_psi,
        "max_psi": max_psi,
        "psi_threshold": config.drift_psi_threshold,
        "baseline_click_prior": base_prior,
        "target_click_prior": tgt_prior,
        "prior_abs_delta": prior_delta,
        "prior_threshold": config.drift_prior_threshold,
        "drifted": drifted,
        "reasons": [
            name
            for name, v in feature_psi.items()
            if v > config.drift_psi_threshold
        ]
        + (["click_prior"] if prior_delta > config.drift_prior_threshold else []),
    }
