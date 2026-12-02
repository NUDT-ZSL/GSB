"""岸线变化评估推理服务（确定性版本化模型）。

影像/潮位/卫星融合特征向量为 8 维归一化分量；每个模型版本持有独立的
权重与偏置，评分经固定阈值映射为 0..3 变化等级。生成器、缓存内核的
逐请求直接推理与验收复算共用本模块，保证基准唯一。
"""

from __future__ import annotations

import numpy as np

from .spec import FEATURE_DIM, LEVEL_LABELS, MODEL_VERSIONS

# 8 个特征分量的业务含义（仅用于诊断与报告，顺序即向量分量顺序）。
FEATURE_NAMES = [
    "shoreline_displacement_norm",  # 岸线位移（归一化）
    "tide_anomaly_norm",            # 潮位异常
    "satellite_ndwi_delta",         # 卫星水体指数变化
    "wave_energy_norm",             # 波能
    "sediment_index",               # 泥沙指数
    "urban_pressure_score",         # 岸线开发压力
    "cloud_free_fraction",          # 影像无云率（反向贡献）
    "survey_confidence",            # 观测置信度
]

# 版本化线性模型权重（确定性常量）。
MODEL_WEIGHTS: dict[str, np.ndarray] = {
    "mv-2025-01": np.array([0.30, 0.24, 0.22, 0.16, 0.12, 0.06, -0.06, 0.04], dtype=float),
    "mv-2025-07": np.array([0.34, 0.20, 0.26, 0.18, 0.10, 0.05, -0.04, 0.06], dtype=float),
    "mv-2025-11": np.array([0.28, 0.28, 0.24, 0.20, 0.14, 0.08, -0.03, 0.05], dtype=float),
}

MODEL_BIAS: dict[str, float] = {
    "mv-2025-01": -0.55,
    "mv-2025-07": -0.62,
    "mv-2025-11": -0.70,
}

# 评分 -> 等级阈值：score < T0 -> 0；T0 <= score < T1 -> 1；
# T1 <= score < T2 -> 2；score >= T2 -> 3。
LEVEL_THRESHOLDS = (-0.35, 0.05, 0.45)


def supported_versions() -> list[str]:
    return list(MODEL_VERSIONS)


def score_for(model_version: str, feature_vector: list[float] | np.ndarray) -> float:
    if model_version not in MODEL_WEIGHTS:
        raise ValueError(f"未知模型版本: {model_version!r}")
    vector = np.asarray(feature_vector, dtype=float)
    if vector.shape != (FEATURE_DIM,):
        raise ValueError(f"特征向量维度应为 {FEATURE_DIM}，实际 {vector.shape}")
    return float(vector @ MODEL_WEIGHTS[model_version] + MODEL_BIAS[model_version])


def level_for_score(score: float) -> int:
    return int(np.searchsorted(np.asarray(LEVEL_THRESHOLDS, dtype=float), score, side="right"))


def infer_level(model_version: str, feature_vector: list[float] | np.ndarray) -> tuple[int, float]:
    """直接调用推理服务：返回 (变化等级, 连续评分)。"""
    score = score_for(model_version, feature_vector)
    return level_for_score(score), score


def level_label(level: int) -> str:
    return LEVEL_LABELS[level]


def clip_vector(vector: np.ndarray) -> list[float]:
    clipped = np.clip(np.asarray(vector, dtype=float), 0.0, 1.0)
    return [round(float(component), 6) for component in clipped]


def craft_flip_vector(
    model_version: str,
    canonical_vector: list[float] | np.ndarray,
    want_different_from: int | None = None,
) -> tuple[list[float], int, float] | None:
    """构造一个越过等级阈值的边界观测向量。

    沿模型权重方向搜索扰动幅度并裁剪到 [0,1]，使直接推理等级与
    `want_different_from`（默认取 canonical 的等级）不同。用于生成
    确定性的 E_DIVERGE 边界探针；找不到则返回 None。
    """
    canonical = np.asarray(canonical_vector, dtype=float)
    base_level, base_score = infer_level(model_version, canonical)
    target_level = base_level if want_different_from is None else want_different_from

    weight = MODEL_WEIGHTS[model_version]
    best: tuple[float, list[float], int, float] | None = None

    # 先做粗网格，再在命中区间内二分细化。
    alphas = [round(0.05 * step, 4) for step in range(0, 61)]  # 0 .. 3.0
    candidates: list[tuple[float, list[float], int, float]] = []
    for alpha in alphas:
        vector = clip_vector(canonical + alpha * weight)
        level, score = infer_level(model_version, vector)
        if level != target_level:
            candidates.append((alpha, vector, level, score))
            if best is None or abs(score - base_score) < abs(best[3] - base_score):
                best = (alpha, vector, level, score)

    if best is None:
        # 反方向再试一次（权重含负分量时也可能跨过另一侧阈值）。
        for alpha in alphas:
            vector = clip_vector(canonical - alpha * weight)
            level, score = infer_level(model_version, vector)
            if level != target_level:
                candidates.append((-alpha, vector, level, score))
                if best is None or abs(score - base_score) < abs(best[3] - base_score):
                    best = (-alpha, vector, level, score)

    if best is None:
        return None
    _, vector, level, score = best
    return vector, level, round(score, 6)
