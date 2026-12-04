"""用（平滑后）逐像素权重逐级融合拉普拉斯金字塔并重构融合底图。

同一份权重同时驱动两条融合表示，保证可视化底图与数值核验同源：
- RGB 底图：可见光灰度复制为 3 通道，与声学伪彩 RGB 在金字塔域融合，
  得到工程师判读用的综合底图；
- 标量响应：可见光灰度与声学强度场在金字塔域融合，用于异常保留率等
  定量核验。

另提供工程师原始做法（两图单尺度 0.5 加权平均）作为晕圈对照基线，
以及未平滑权重的融合结果，用于平滑前后边缘偏移对照。
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

import numpy as np

from .config import FusionConfig
from .pyramid import reconstruct_from_top


def _gray_to_rgb(gray: np.ndarray) -> np.ndarray:
    return np.repeat(np.asarray(gray, dtype=np.float64)[..., None], 3, axis=2)


def fuse_rgb_pyramid(
    visible_approx: Sequence[np.ndarray],
    visible_details: Sequence[np.ndarray],
    acoustic_rgb_approx: Sequence[np.ndarray],
    acoustic_rgb_details: Sequence[np.ndarray],
    weights: Sequence[np.ndarray],
) -> Tuple[np.ndarray, List[np.ndarray], np.ndarray]:
    """按级融合 RGB 金字塔，返回 (融合底图[0,1] HxWx3, 融合细节列表, 融合顶层近似)。"""
    levels = len(visible_details)
    vis_rgb_approx = [_gray_to_rgb(a) for a in visible_approx]
    vis_rgb_details = [_gray_to_rgb(d) for d in visible_details]

    fused_details: List[np.ndarray] = []
    for level in range(levels):
        w = np.asarray(weights[level], dtype=np.float64)[..., None]
        fused_detail = w * acoustic_rgb_details[level] + (1.0 - w) * vis_rgb_details[level]
        fused_details.append(fused_detail)

    top_weight = np.asarray(weights[levels], dtype=np.float64)[..., None]
    fused_top = (
        top_weight * acoustic_rgb_approx[levels]
        + (1.0 - top_weight) * vis_rgb_approx[levels]
    )
    fused_base = reconstruct_from_top(fused_top, fused_details)
    return np.clip(fused_base, 0.0, 1.0), fused_details, fused_top


def fuse_scalar_pyramid(
    visible_approx: Sequence[np.ndarray],
    visible_details: Sequence[np.ndarray],
    acoustic_approx: Sequence[np.ndarray],
    acoustic_details: Sequence[np.ndarray],
    weights: Sequence[np.ndarray],
) -> Tuple[np.ndarray, List[np.ndarray], np.ndarray]:
    """标量（可见光灰度 + 声学强度场）金字塔融合，返回融合响应场。"""
    levels = len(visible_details)
    fused_details: List[np.ndarray] = []
    for level in range(levels):
        w = np.asarray(weights[level], dtype=np.float64)
        fused_details.append(
            w * acoustic_details[level] + (1.0 - w) * visible_details[level]
        )
    top_weight = np.asarray(weights[levels], dtype=np.float64)
    fused_top = top_weight * acoustic_approx[levels] + (1.0 - top_weight) * visible_approx[levels]
    fused = reconstruct_from_top(fused_top, fused_details)
    return np.clip(fused, 0.0, 1.0), fused_details, fused_top


def naive_average_base(visible: np.ndarray, acoustic_rgb: np.ndarray) -> np.ndarray:
    """工程师原始简单加权平均（等权）基线，复现彩色晕圈问题。"""
    vis_rgb = _gray_to_rgb(np.asarray(visible, dtype=np.float64))
    ac_rgb = np.asarray(acoustic_rgb, dtype=np.float64) / 255.0
    return np.clip(0.5 * vis_rgb + 0.5 * ac_rgb, 0.0, 1.0)


def gated_acoustic_response(
    acoustic_approx: Sequence[np.ndarray],
    acoustic_details: Sequence[np.ndarray],
    weights: Sequence[np.ndarray],
) -> np.ndarray:
    """用同一套逐级权重对声学金字塔做门控重构。

    得到融合策略中声学波段自身的响应通道（与强度场同量纲），用于在
    声学域内逐区域核验异常响应保留与权重压制，避免可见光/声学量纲
    差异污染保留率。它与 RGB 底图融合使用完全相同的权重与金字塔。
    """
    levels = len(acoustic_details)
    gated_details = [
        np.asarray(weights[level], dtype=np.float64) * acoustic_details[level]
        for level in range(levels)
    ]
    gated_top = np.asarray(weights[levels], dtype=np.float64) * acoustic_approx[levels]
    return np.clip(reconstruct_from_top(gated_top, gated_details), 0.0, 1.0)


def to_uint8(rgb01: np.ndarray) -> np.ndarray:
    return (np.clip(rgb01, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
