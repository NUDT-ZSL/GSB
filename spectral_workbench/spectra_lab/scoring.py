"""加权欧氏距离与可行性评分。

评分设计满足验收单调性要求：
  - 改动幅度分量 distance_component = 1 / (1 + D / D_ref)，随加权距离 D 严格递减；
  - 置信度增量分量 confidence_component = clip(Δconf / C_ref, 0, 1)，随置信度增量递增；
  - feasibility_score = w_d * distance_component + w_c * confidence_component。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence

from .config import FEATURE_ORDER


def weighted_distance(
    changes: Sequence[Dict[str, Any]],
    scales: Dict[str, float],
    weights: Dict[str, float],
) -> float:
    """D = sqrt(Σ_i w_i * ((new_i - old_i) / scale_i)^2)。"""
    total = 0.0
    for change in changes:
        feature = change["feature"]
        delta = float(change["new_value"]) - float(change["old_value"])
        scale = float(scales.get(feature, 1.0))
        weight = float(weights.get(feature, 1.0))
        if scale <= 0:
            raise ValueError(f"distance scale for {feature} must be positive")
        total += weight * (delta / scale) ** 2
    return math.sqrt(total)


def distance_from_vectors(
    original: Dict[str, float],
    candidate: Dict[str, float],
    scales: Dict[str, float],
    weights: Dict[str, float],
) -> float:
    changes = [
        {"feature": feature, "old_value": original[feature], "new_value": candidate[feature]}
        for feature in FEATURE_ORDER
        if abs(float(candidate[feature]) - float(original[feature])) > 1e-12
    ]
    return weighted_distance(changes, scales, weights)


def score_counterfactual(
    weighted_dist: float,
    confidence_gain: float,
    scoring_config: Dict[str, Any],
) -> Dict[str, float]:
    d_ref = float(scoring_config["distance_reference"])
    c_ref = float(scoring_config["confidence_reference"])
    w_d = float(scoring_config["weight_distance_component"])
    w_c = float(scoring_config["weight_confidence_component"])

    distance_component = 1.0 / (1.0 + max(weighted_dist, 0.0) / d_ref)
    confidence_component = min(1.0, max(0.0, float(confidence_gain)) / c_ref)
    score = w_d * distance_component + w_c * confidence_component
    return {
        "feasibility_score": round(score, 6),
        "distance_component": round(distance_component, 6),
        "confidence_component": round(confidence_component, 6),
        "weights": {"distance_component": w_d, "confidence_component": w_c},
        "distance_reference": d_ref,
        "confidence_reference": c_ref,
    }
