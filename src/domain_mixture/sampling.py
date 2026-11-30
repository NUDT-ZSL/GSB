"""采样概率的经验频次校验（确定性入口）。"""

from __future__ import annotations

import numpy as np


def empirical_source_frequency(
    source_ids: list[str],
    weights: np.ndarray,
    draws: int,
    seed: int,
) -> dict:
    """按权重重复抽取，返回经验频次与理论概率的最大绝对偏差。"""
    rng = np.random.default_rng(seed)
    picked = rng.choice(len(source_ids), size=draws, p=weights)
    counts = np.bincount(picked, minlength=len(source_ids))
    empirical = counts / draws
    max_abs_error = float(np.max(np.abs(empirical - weights)))
    return {
        "draws": int(draws),
        "seed": seed,
        "weight_sum": float(weights.sum()),
        "per_source": [
            {
                "source_id": source_ids[index],
                "theoretical_weight": float(weights[index]),
                "empirical_frequency": float(empirical[index]),
                "draw_count": int(counts[index]),
                "abs_error": float(abs(empirical[index] - weights[index])),
            }
            for index in range(len(source_ids))
        ],
        "max_abs_error": max_abs_error,
    }


def aggregate_domain_frequency(source_report: list[dict], source_to_domain: dict) -> dict:
    """把来源级经验频次聚合为领域级，用于核对领域目标分布。"""
    domain_freq: dict[str, float] = {}
    for row in source_report:
        domain = source_to_domain[row["source_id"]]
        domain_freq[domain] = domain_freq.get(domain, 0.0) + row["empirical_frequency"]
    return domain_freq
