"""基于校准概率的高/中/低三档曝光预算阈值建议。

约束:
  1. 高档平均期望点击收益 > 中档 > 低档 (概率均值单调);
  2. 各档样本占比落在配置区间内;
  3. 两阈值 t_low < t_high, 高档 p >= t_high, 低档 p < t_low。
在候选阈值网格上搜索同时满足约束、且高档期望收益最大的方案。
"""

from __future__ import annotations

import numpy as np

from .config import Config


def recommend_tiers(probs: np.ndarray, config: Config) -> dict:
    probs = np.asarray(probs, dtype=float)
    n = len(probs)
    if n == 0:
        return {"feasible": False, "reason": "评估段为空"}

    grid = np.unique(np.quantile(probs, np.linspace(0.05, 0.95, 19)))
    ranges = config.tier_share_ranges
    best = None
    sorted_p = np.sort(probs)

    for t_high in grid:
        for t_low in grid:
            if t_low >= t_high:
                continue
            high_mask = probs >= t_high
            low_mask = probs < t_low
            mid_mask = ~(high_mask | low_mask)
            shares = {
                "high": high_mask.sum() / n,
                "mid": mid_mask.sum() / n,
                "low": low_mask.sum() / n,
            }
            share_ok = all(
                ranges[t][0] <= shares[t] <= ranges[t][1] for t in shares
            )
            if not share_ok:
                continue
            means = {
                "high": float(probs[high_mask].mean()),
                "mid": float(probs[mid_mask].mean()),
                "low": float(probs[low_mask].mean()),
            }
            monotonic = means["high"] > means["mid"] > means["low"]
            if not monotonic:
                continue
            candidate = {
                "thresholds": {"t_high": float(t_high), "t_low": float(t_low)},
                "shares": {k: float(v) for k, v in shares.items()},
                "expected_ctr": means,
                "expected_clicks": {
                    k: float(probs[mask].sum())
                    for k, mask in (
                        ("high", high_mask),
                        ("mid", mid_mask),
                        ("low", low_mask),
                    )
                },
                "feasible": True,
            }
            score = means["high"]
            if best is None or score > best["_score"]:
                candidate["_score"] = score
                best = candidate

    if best is None:
        # 宽松兜底: 按分位数切三档并标记未满足约束, 仍给出可运营的参考值
        q1, q2 = np.quantile(sorted_p, [ranges["low"][1], 1 - ranges["high"][0]])
        t_low, t_high = float(q1), float(q2)
        if t_low >= t_high:
            t_low, t_high = float(np.quantile(sorted_p, 0.33)), float(
                np.quantile(sorted_p, 0.67)
            )
        return {
            "feasible": False,
            "reason": "配置区间内无满足单调收益的阈值组合, 返回分位数兜底方案",
            "thresholds": {"t_high": t_high, "t_low": t_low},
        }

    best.pop("_score", None)
    best["share_ranges"] = ranges
    best["monotonic_expected_ctr"] = True
    return best
