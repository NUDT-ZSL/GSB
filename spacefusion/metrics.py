"""局部清晰度、亮度直方图与曝光状态判定。"""

import numpy as np

from .config import (
    EXPOSURE_NAMES,
    EXPOSURE_OK,
    EXPOSURE_OVER,
    EXPOSURE_UNDER,
    GenConfig,
)
from .geometry import convolve2d_same, local_mean, luma


def tenengrad_sharpness(image: np.ndarray, window: int) -> np.ndarray:
    """
    逐像素局部清晰度（Tenengrad：Sobel 梯度平方的局部均值）。
    对亮度图计算，输出非负 float64 图，尺寸与输入一致。
    """
    gray = luma(image)
    sobel_x = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]],
                       dtype=np.float64)
    sobel_y = sobel_x.T
    gx = convolve2d_same(gray, sobel_x)
    gy = convolve2d_same(gray, sobel_y)
    energy = gx * gx + gy * gy
    sharpness = local_mean(energy, window)
    return np.maximum(sharpness, 0.0)


def region_sharpness(sharpness: np.ndarray, masks: dict) -> dict:
    """背景区与前景区（含边缘带）的平均清晰度。"""
    result = {}
    for name, mask in (
        ("background", masks["background_total"]),
        ("foreground", masks["foreground_total"]),
        ("halo", masks["halo"]),
        ("edge", masks["edge"]),
    ):
        vals = sharpness[mask]
        result[name] = float(vals.mean()) if vals.size else 0.0
    return result


def brightness_histograms(image: np.ndarray, halo_mask: np.ndarray,
                          bins: int = 32):
    """全图与光晕区亮度直方图（32 档，0..255）。"""
    gray = luma(image)
    full, edges = np.histogram(gray, bins=bins, range=(0, 255))
    halo, _ = np.histogram(gray[halo_mask], bins=bins, range=(0, 255))
    return full.astype(np.int64), halo.astype(np.int64), edges


def pixel_exposure_flags(image: np.ndarray, cfg: GenConfig) -> np.ndarray:
    """逐像素欠曝/正常/过曝标记。"""
    gray = luma(image)
    flags = np.full(gray.shape, EXPOSURE_OK, dtype=np.uint8)
    flags[gray < cfg.luma_under] = EXPOSURE_UNDER
    flags[gray > cfg.luma_over] = EXPOSURE_OVER
    return flags


def region_exposure_states(pixel_flags: np.ndarray, masks: dict,
                           cfg: GenConfig) -> dict:
    """
    逐区域曝光状态：区域内欠/过曝像素占比超过 region_bad_ratio 即标记。
    同时返回欠曝、过曝像素数与占比作为判定依据。
    """
    states = {}
    for name in ("background", "halo", "foreground", "edge"):
        mask = masks[name]
        total = int(mask.sum())
        under = int(np.count_nonzero(
            pixel_flags[mask] == EXPOSURE_UNDER)) if total else 0
        over = int(np.count_nonzero(
            pixel_flags[mask] == EXPOSURE_OVER)) if total else 0
        under_ratio = under / total if total else 0.0
        over_ratio = over / total if total else 0.0
        if over_ratio >= cfg.region_bad_ratio:
            state = EXPOSURE_OVER
        elif under_ratio >= cfg.region_bad_ratio:
            state = EXPOSURE_UNDER
        else:
            state = EXPOSURE_OK
        states[name] = {
            "state": int(state),
            "state_name": EXPOSURE_NAMES[state],
            "pixels": total,
            "underexposed_pixels": under,
            "overexposed_pixels": over,
            "underexposed_ratio": under_ratio,
            "overexposed_ratio": over_ratio,
        }
    return states


def halo_exposure_markers(image: np.ndarray, halo_mask: np.ndarray,
                          cfg: GenConfig) -> np.ndarray:
    """光晕过曝/欠曝标记图（非光晕区置 0）。"""
    flags = pixel_exposure_flags(image, cfg)
    markers = np.zeros_like(flags)
    markers[halo_mask] = flags[halo_mask]
    return markers
