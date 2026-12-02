"""逐像素焦点择取、置信度、离焦标注与软权重边界融合（要求 3/4）。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .metrics import focus_measure
from .utils import to_uint8


@dataclass
class FocusStackResult:
    measure_radii: list[int]
    measures: dict[int, np.ndarray]            # radius -> [K,H,W] 度量栈
    primary_measures: np.ndarray               # 主半径度量栈
    index_map: np.ndarray                      # 逐像素清晰焦面索引
    confidence: np.ndarray                     # 焦点置信度 0-1
    defocus_mask: np.ndarray                   # 度量低于像素峰值 40%
    defocus_by_focus: np.ndarray               # 逐焦面离焦掩码
    fused: np.ndarray                          # 软权重融合浮点图
    fused_uint8: np.ndarray
    hard_fused: np.ndarray                     # 硬择取对照图
    weights: np.ndarray                        # 融合软权重 [K,H,W]


def _softmax_weights(measures: np.ndarray, temperature: float) -> np.ndarray:
    temperature = np.maximum(temperature, 1e-6)
    scaled = measures / temperature
    scaled -= scaled.max(axis=0, keepdims=True)
    expo = np.exp(scaled)
    return expo / expo.sum(axis=0, keepdims=True)


def _otsu_threshold(values: np.ndarray) -> float:
    """一维 Otsu 阈值，用于在焦点度量双峰间分割离焦区。"""
    hist, edges = np.histogram(values, bins=256)
    centers = (edges[:-1] + edges[1:]) * 0.5
    weight1 = np.cumsum(hist)
    weight2 = np.cumsum(hist[::-1])[::-1]
    mean1 = np.cumsum(hist * centers) / np.maximum(weight1, 1)
    mean2 = (np.cumsum((hist * centers)[::-1]) / np.maximum(weight2, 1))[::-1]
    between = weight1 * weight2 * (mean1 - mean2) ** 2
    return float(centers[int(np.argmax(between))])


def analyze_and_fuse(
    corrected_stack: np.ndarray,
    radii: tuple[int, ...] = (1, 3, 5),
    primary_radius: int = 5,
    defocus_ratio: float = 0.40,
    temperature: float = 0.04,
) -> FocusStackResult:
    n_focus = corrected_stack.shape[0]
    measures: dict[int, np.ndarray] = {}
    for radius in radii:
        stack = np.stack([focus_measure(corrected_stack[k], radius) for k in range(n_focus)], axis=0)
        measures[radius] = stack

    primary = measures[primary_radius]
    index_map = np.argmax(primary, axis=0).astype(np.uint8)
    peak_per_pixel = primary.max(axis=0)

    # 置信度：峰值相对全图高分位的强度 × 与次优焦面的差距
    global_high = float(np.percentile(peak_per_pixel, 95.0)) + 1e-8
    strength = np.clip(peak_per_pixel / global_high, 0.0, 1.0)
    sorted_measures = np.sort(primary, axis=0)
    margin = (sorted_measures[-1] - sorted_measures[-2]) / (sorted_measures[-1] + 1e-8)
    confidence = np.clip(0.6 * strength + 0.4 * margin, 0.0, 1.0)

    # 逐焦面离焦：该焦面度量低于该像素峰值的 40%（要求 3）
    defocus_by_focus = primary < (defocus_ratio * peak_per_pixel[None, :, :])
    # 像素级离焦区：在像素峰值分布上用 Otsu 自适应分割，
    # 对应“所有焦面都没有可靠焦点”的构造离焦位置
    otsu_threshold = _otsu_threshold(peak_per_pixel)
    # Otsu 分割点偏保守，按实测放宽 1.2 倍以提升离焦召回
    rule_threshold = defocus_ratio * global_high
    defocus_threshold = float(max(otsu_threshold * 1.2, rule_threshold * 0.5))
    defocus_mask = peak_per_pixel < defocus_threshold

    # 软权重融合：softmax 形成焦面切换点周围的软权重，天然在边界邻域加权混合
    weights = _softmax_weights(primary, temperature)
    # 仅在置信度低的边界邻域适度软化，抑制亮度断层而不整体损失锐度
    softened = _softmax_weights(primary, temperature * (1.0 + 1.5 * (1.0 - confidence)))
    weights = 0.7 * weights + 0.3 * softened
    weights /= weights.sum(axis=0, keepdims=True)

    fused = np.sum(weights * corrected_stack, axis=0)
    hard_fused = np.choose(index_map, corrected_stack)

    return FocusStackResult(
        measure_radii=list(radii),
        measures=measures,
        primary_measures=primary,
        index_map=index_map,
        confidence=confidence,
        defocus_mask=defocus_mask,
        defocus_by_focus=defocus_by_focus,
        fused=fused,
        fused_uint8=to_uint8(fused),
        hard_fused=hard_fused,
        weights=weights,
    )
