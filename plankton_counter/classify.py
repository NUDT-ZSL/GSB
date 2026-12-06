"""形态证据分类与检测置信度打分。

类别判定同时使用：
- 检测得分：对比度、面积先验、形态完整度合成的 objectness 置信度；
- 形状证据：PCA 伸长率、圆形度、充满度、凸性、细边比例与面积先验的
  加权高斯似然，输出各类别匹配概率；
最终类别联合得分为 ``det_confidence * shape_prob``，并保留全部候选排序，
用于桡足类/枝角类相近形态的复核判定。
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from . import CLASS_KEYS
from .config import Config

# 各类别在形状特征空间中的先验原型 (均值, 标准差)，由固定生成参数与
# 干净候选的离线特征统计标定；运行时不读取真值。
SHAPE_PROTOTYPES: dict[str, dict[str, tuple[float, float]]] = {
    "copepod": {
        "elongation": (3.80, 0.45),
        "circularity": (0.22, 0.06),
        "extent": (0.21, 0.05),
        "solidity": (0.48, 0.05),
        "thin_ratio": (0.25, 0.03),
        "log_area": (6.86, 0.12),
    },
    "cladoceran": {
        "elongation": (1.50, 0.12),
        "circularity": (0.70, 0.06),
        "extent": (0.48, 0.05),
        "solidity": (0.84, 0.04),
        "thin_ratio": (0.15, 0.02),
        "log_area": (6.85, 0.12),
    },
    "rotifer": {
        "elongation": (1.60, 0.06),
        "circularity": (0.33, 0.05),
        "extent": (0.52, 0.04),
        "solidity": (0.76, 0.05),
        "thin_ratio": (0.21, 0.02),
        "log_area": (6.78, 0.10),
    },
    "diatom": {
        "elongation": (3.72, 0.12),
        "circularity": (0.72, 0.08),
        "extent": (0.48, 0.08),
        "solidity": (0.99, 0.02),
        "thin_ratio": (0.19, 0.03),
        "log_area": (6.21, 0.08),
    },
}

FEATURE_WEIGHTS = {
    "elongation": 2.0,
    "circularity": 2.2,
    "extent": 0.8,
    "solidity": 1.6,
    "thin_ratio": 0.8,
    "log_area": 1.2,
}

SOFTMAX_TEMPERATURE = 2.2
FEATURE_TEMPERATURE = 3.0
HU_TEMPERATURE = 1.6
FUSION_FEATURE_WEIGHT = 0.65
FUSION_HU_WEIGHT = 0.35
HU_MOMENT_WEIGHTS = np.array([1.2, 1.0, 0.8, 0.8, 0.5, 0.5, 0.5])


@lru_cache(maxsize=1)
def hu_template_library() -> dict[str, np.ndarray]:
    """用内置生成器的标准形态渲染各类别原型，提取多尺度 Hu 矩模板。"""
    from .cvops import hu_moments
    from .generator import CLASS_BASE_TONE, ObjectSpec, _draw_sprite

    library: dict[str, np.ndarray] = {}
    for cls in CLASS_KEYS:
        vectors: list[list[float]] = []
        for scale in (0.8, 1.0, 1.2):
            sprite = _draw_sprite(
                ObjectSpec(cls, 80.0, 80.0, scale=scale, angle=0.0),
                CLASS_BASE_TONE[cls],
            )
            ink = np.asarray(sprite) < 248
            ys, xs = np.nonzero(ink)
            if len(xs) == 0:
                continue
            crop = ink[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            hu = hu_moments(crop)
            if hu is not None:
                vectors.append(hu)
        library[cls] = np.asarray(vectors, dtype=np.float64)
    return library


def hu_distance_scores(hu_vector: list[float] | None) -> dict[str, float]:
    """候选 Hu 矩到各类别模板的最小加权距离（越小越匹配）。"""
    if hu_vector is None:
        return {cls: 0.0 for cls in CLASS_KEYS}
    candidate = np.asarray(hu_vector, dtype=np.float64)
    distances: dict[str, float] = {}
    for cls in CLASS_KEYS:
        templates = hu_template_library()[cls]
        diff = templates - candidate[None, :]
        weighted = np.sqrt((diff * diff * HU_MOMENT_WEIGHTS[None, :]).sum(axis=1))
        distances[cls] = float(weighted.min())
    return distances


def _softmax(logits: dict[str, float], temperature: float) -> dict[str, float]:
    values = np.asarray([logits[cls] for cls in CLASS_KEYS], dtype=np.float64) / temperature
    values -= values.max()
    exp_values = np.exp(values)
    probability = exp_values / exp_values.sum()
    return {cls: float(probability[index]) for index, cls in enumerate(CLASS_KEYS)}


def _feature_value(name: str, features: dict) -> float:
    if name == "log_area":
        return math.log(max(1.0, float(features["area_px"])))
    return float(features[name])


def shape_classification(features: dict) -> tuple[dict[str, float], dict[str, float]]:
    """融合几何特征似然与 Hu 矩模板距离，返回 (形状概率, 匹配度)。"""
    log_likelihood: dict[str, float] = {}
    match: dict[str, float] = {}
    for cls in CLASS_KEYS:
        total_weight = 0.0
        squared = 0.0
        for name, weight in FEATURE_WEIGHTS.items():
            mean, sigma = SHAPE_PROTOTYPES[cls][name]
            value = _feature_value(name, features)
            z = (value - mean) / max(1e-6, sigma)
            squared += weight * z * z
            total_weight += weight
        mean_squared = squared / total_weight
        log_likelihood[cls] = -0.5 * squared
        match[cls] = math.exp(-0.5 * mean_squared)

    feature_prob = _softmax(log_likelihood, FEATURE_TEMPERATURE)
    hu_distances = hu_distance_scores(features.get("hu"))
    hu_prob = _softmax({cls: -distance for cls, distance in hu_distances.items()}, HU_TEMPERATURE)

    prob = {
        cls: (
            FUSION_FEATURE_WEIGHT * feature_prob[cls]
            + FUSION_HU_WEIGHT * hu_prob[cls]
        )
        for cls in CLASS_KEYS
    }
    total = sum(prob.values())
    prob = {cls: value / total for cls, value in prob.items()}
    fused_match = {
        cls: float(
            0.5 * match[cls]
            + 0.5 * math.exp(-min(hu_distances[cls] / 2.0, 6.0))
        )
        for cls in CLASS_KEYS
    }
    return prob, fused_match


def detection_confidence(features: dict, config: Config) -> tuple[float, dict[str, float]]:
    """合成候选框的检测置信度（类无关 objectness）与各证据分量。

    置信度衡量“这里是否存在一个清晰的显微个体”，不惩罚某一类的典型
    形态（如桡足类附肢导致的低圆形度/低凸性）；类别由形状证据另行判定。
    """
    contrast = float(features.get("contrast", 0.0))
    contrast_score = min(1.0, max(0.0, (contrast - 25.0) / 90.0))

    area = int(features["area_px"])
    if area < config.candidate_area_min:
        area_score = min(1.0, max(0.0, (area - 30.0) / max(1, config.candidate_area_min - 30)))
    elif area <= config.candidate_area_max:
        area_score = 1.0
    else:
        area_score = max(0.4, 1.0 - (area - config.candidate_area_max) / 1200.0)

    extent = float(features.get("extent", 0.0))
    area_stability = min(1.0, area / 400.0)
    extent_stability = min(1.0, extent / 0.30)
    stability_score = min(1.0, 0.6 * area_stability + 0.4 * extent_stability)

    confidence = 0.55 * contrast_score + 0.30 * area_score + 0.15 * stability_score
    confidence = min(0.985, max(0.05, confidence))
    parts = {
        "contrast_score": round(contrast_score, 4),
        "area_score": round(area_score, 4),
        "stability_score": round(stability_score, 4),
    }
    return float(confidence), parts


def joint_classification(
    features: dict,
    det_confidence: float,
    config: Config,
) -> dict:
    """汇总检测得分与形状证据，给出类别排序、联合得分与复核触发信息。"""
    shape_prob, shape_match = shape_classification(features)
    joint_scores = {
        cls: float(det_confidence * shape_prob[cls]) for cls in CLASS_KEYS
    }
    ranked = sorted(CLASS_KEYS, key=lambda cls: joint_scores[cls], reverse=True)
    top_class = ranked[0]
    margin = float(shape_prob[ranked[0]] - shape_prob[ranked[1]])
    ambiguous_pair = {ranked[0], ranked[1]} <= {"copepod", "cladoceran"} or (
        ranked[0] in ("copepod", "cladoceran")
        and shape_prob[ranked[1]] >= 0.25
    )
    return {
        "top_class": top_class,
        "ranked_classes": ranked,
        "shape_prob": shape_prob,
        "shape_match": shape_match,
        "joint_scores": joint_scores,
        "class_margin": margin,
        "ambiguous_copepod_cladoceran": bool(
            margin < config.class_margin_min and ambiguous_pair
        ),
        "top_joint": joint_scores[top_class],
    }
