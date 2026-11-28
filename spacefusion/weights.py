"""
融合权重：逐像素清晰度 × 按区域曝光适宜性衰减，并做窗口内归一化。
"""

import numpy as np

from .config import (
    EXPOSURE_OK,
    EXPOSURE_OVER,
    EXPOSURE_UNDER,
    GenConfig,
    REGION_EDGE,
)
from .metrics import pixel_exposure_flags


def exposure_suitability_map(image: np.ndarray, region_map: np.ndarray,
                             cfg: GenConfig) -> tuple[np.ndarray, np.ndarray]:
    """
    按区域曝光状态对逐像素权重做衰减修正。
    衰减依据：亮度直方图/逐像素亮度与已知曝光阈值比较得到的
    欠曝/过曝标记；返回（适宜性因子图, 逐像素曝光标记图）。
    """
    flags = pixel_exposure_flags(image, cfg)
    suitability = np.ones(region_map.shape, dtype=np.float64)
    under = flags == EXPOSURE_UNDER
    over = flags == EXPOSURE_OVER
    suitability[under] = cfg.penalty_under
    suitability[over] = cfg.penalty_over
    return suitability, flags


def raw_weight_map(sharpness: np.ndarray,
                   suitability: np.ndarray,
                   sharpness_power: float = 1.0) -> np.ndarray:
    """未归一化融合权重 = 局部清晰度^幂 × 曝光适宜性。"""
    safe = np.maximum(sharpness, 0.0)
    return np.power(safe, sharpness_power) * suitability


def normalize_window_weights(raw_stack: np.ndarray,
                             cfg: GenConfig) -> np.ndarray:
    """
    窗口内逐像素归一化。raw_stack 形状 (k, H, W)，输出同形权重，
    每个像素在参与帧上的权重和为 1（全平坦像素回退为均匀权重）。
    """
    denom = raw_stack.sum(axis=0)
    k = raw_stack.shape[0]
    uniform = np.full_like(denom, 1.0 / k)
    safe_denom = np.where(denom > cfg.weight_eps, denom, 1.0)
    weights = raw_stack / safe_denom[None, ...]
    fallback = denom <= cfg.weight_eps
    if fallback.any():
        weights[:, fallback] = 1.0 / k
    return weights


def contribution_summary(weight_stack: np.ndarray,
                         image_stack: np.ndarray,
                         frame_ids: list[int]) -> list[dict]:
    """
    逐输入帧贡献摘要：窗口内权重占比总和、平均占比、
    有效参与像素数（权重大于机器精度下限）。
    """
    summaries = []
    for slot, frame_id in enumerate(frame_ids):
        w = weight_stack[slot]
        effective = int(np.count_nonzero(w > 1e-12))
        total = w.size
        summaries.append({
            "frame": int(frame_id),
            "weight_share_sum": float(w.sum()),
            "weight_share_mean": float(w.mean()),
            "weight_share_percent": float(100.0 * w.sum() / total),
            "effective_pixels": effective,
            "effective_pixel_ratio": effective / total,
            "input_luma_mean": float(image_stack[slot].mean()),
        })
    return summaries
