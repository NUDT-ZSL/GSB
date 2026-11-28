"""
独立权重推导与逐像素核对。

本模块不 import weights.py，而是从帧原始数据（RGB、解析区域图、
曝光参数）出发，用独立实现的清晰度与曝光适宜性公式重新推导期望
权重，再与流水线落盘的融合权重逐像素核对。
"""

import numpy as np

from .config import (
    EXPOSURE_OVER,
    EXPOSURE_UNDER,
    GenConfig,
    LUMA_B,
    LUMA_G,
    LUMA_R,
    REGION_NAMES,
)
from .regions import load_frame_assets


def _luma(img: np.ndarray) -> np.ndarray:
    a = img.astype(np.float64)
    return LUMA_R * a[..., 0] + LUMA_G * a[..., 1] + LUMA_B * a[..., 2]


def _box_mean(arr: np.ndarray, window: int) -> np.ndarray:
    h, w = arr.shape
    integral = np.zeros((h + 1, w + 1), dtype=np.float64)
    integral[1:, 1:] = np.cumsum(np.cumsum(arr, axis=0), axis=1)
    half = window // 2
    # 独立编码的中心对齐盒均值（边界裁剪），与 geometry.local_mean 同一定义
    y0 = np.clip(np.arange(h) - half, 0, h)
    y1 = np.clip(np.arange(h) - half + window, 1, h)
    x0 = np.clip(np.arange(w) - half, 0, w)
    x1 = np.clip(np.arange(w) - half + window, 1, w)
    sums = (
        integral[np.ix_(y1, x1)]
        - integral[np.ix_(y0, x1)]
        - integral[np.ix_(y1, x0)]
        + integral[np.ix_(y0, x0)]
    )
    counts = (y1 - y0)[:, None] * (x1 - x0)[None, :]
    return sums / counts


def _conv3(arr: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """独立编码的 3x3 相关运算（与主管线 convolve2d_same 同一定义）。"""
    padded = np.pad(arr, 1, mode="edge")
    out = np.zeros_like(arr)
    for i in range(3):
        for j in range(3):
            out += kernel[2 - i, 2 - j] * padded[
                i:i + arr.shape[0], j:j + arr.shape[1]]
    return out


def expected_raw_weight(image: np.ndarray, cfg: GenConfig) -> np.ndarray:
    """独立推导的未归一化权重（清晰度 × 曝光适宜性）。"""
    gray = _luma(image)
    sx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64)
    sy = sx.T
    grad = _conv3(gray, sx) ** 2 + _conv3(gray, sy) ** 2
    sharp = _box_mean(grad, cfg.sharpness_window)

    suit = np.ones(gray.shape, dtype=np.float64)
    suit[gray < cfg.luma_under] = cfg.penalty_under
    suit[gray > cfg.luma_over] = cfg.penalty_over
    return np.power(np.maximum(sharp, 0.0), cfg.sharpness_power) * suit


def normalize_expected(raw_stack: np.ndarray, cfg: GenConfig,
                       valid_stack: np.ndarray | None = None) -> np.ndarray:
    """独立归一化：与融合窗口同一分母定义和均匀回退规则。"""
    denom = raw_stack.sum(axis=0)
    k = raw_stack.shape[0]
    safe = np.where(denom > cfg.weight_eps, denom, 1.0)
    weights = raw_stack / safe[None, ...]
    fallback = denom <= cfg.weight_eps
    if fallback.any():
        if valid_stack is None:
            weights[:, fallback] = 1.0 / k
        else:
            valid_count = np.maximum(valid_stack.sum(axis=0), 1)
            uniform = valid_stack / valid_count[None, ...]
            weights[:, fallback] = uniform[:, fallback]
    return weights


def audit_window(workdir: str, frame_ids: list[int],
                 actual_weights: np.ndarray, warped_raw_stack: np.ndarray,
                 cfg: GenConfig,
                 warped_valid_stack: np.ndarray,
                 warped_region_stack: np.ndarray | None = None) -> dict:
    """
    逐像素核对融合权重与独立期望权重。

    期望权重来源：从各帧 RGB/区域图独立推导清晰度×曝光适宜性，
    经与融合完全相同的位姿配准后，在本函数内独立重新归一化。
    actual_weights 为融合时实际使用的归一化权重。
    """
    expected = normalize_expected(np.asarray(warped_raw_stack,
                                             dtype=np.float64), cfg,
                                  warped_valid_stack)
    diff = np.abs(actual_weights - expected)
    over_tol = diff > cfg.weight_tol
    mismatch_count = int(over_tol.sum())
    if warped_region_stack is None:
        region_maps = np.stack([
            load_frame_assets(workdir, fid)["region_map"]
            for fid in frame_ids
        ], axis=0)
    else:
        region_maps = np.asarray(warped_region_stack)

    samples = []
    if mismatch_count:
        slots, ys, xs = np.nonzero(over_tol)
        for idx in range(min(40, len(slots))):
            s, y, x = int(slots[idx]), int(ys[idx]), int(xs[idx])
            samples.append({
                "frame": int(frame_ids[s]),
                "pixel": [x, y],
                "region_id": int(region_maps[s, y, x]),
                "region": REGION_NAMES[int(region_maps[s, y, x])],
                "pipeline_weight": float(actual_weights[s, y, x]),
                "independent_expected_weight": float(expected[s, y, x]),
                "abs_diff": float(diff[s, y, x]),
                "weight_source_pipeline": (
                    "metrics.tenengrad_sharpness * "
                    "weights.exposure_suitability_map, window normalized"
                ),
                "weight_source_independent": (
                    "weight_audit.expected_raw_weight, separately coded "
                    "luma/sobel/box-mean and exposure penalties, "
                    "window normalized"
                ),
            })

    by_region = {}
    for region_id, region_name in REGION_NAMES.items():
        mask = region_maps == region_id
        total = int(mask.sum())
        bad = int((over_tol & mask).sum())
        by_region[region_name] = {
            "pixels_checked": total,
            "mismatch_pixels": bad,
            "max_abs_diff": float(diff[mask].max()) if total else 0.0,
        }
    return {
        "frame_window": [int(f) for f in frame_ids],
        "tolerance": cfg.weight_tol,
        "pixels_checked": int(actual_weights.size),
        "mismatch_pixels": mismatch_count,
        "max_abs_diff": float(diff.max()),
        "mismatch_by_region": by_region,
        "mismatch_samples": samples,
        "passed": mismatch_count == 0,
    }
