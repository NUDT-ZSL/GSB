"""高度场坡度（正向/反向坡度差）与平行光晕渲计算。"""
from __future__ import annotations

import math

import numpy as np


def slope_differences(height: np.ndarray, cell: float) -> dict:
    """计算 y/x 两个方向的正向与反向坡度差及其平均（中心差分）坡度分量。

    返回 dict：fwd_y/bwd_y/fwd_x/bwd_x 为正反向坡度差，dzdy/dzdx 为两者平均。
    边界处退化为单侧差分。
    """
    h = np.asarray(height, dtype=np.float64)
    fwd_y = np.zeros_like(h)
    bwd_y = np.zeros_like(h)
    fwd_x = np.zeros_like(h)
    bwd_x = np.zeros_like(h)

    fwd_y[:-1, :] = (h[1:, :] - h[:-1, :]) / cell
    fwd_y[-1, :] = fwd_y[-2, :]
    bwd_y[1:, :] = (h[1:, :] - h[:-1, :]) / cell
    bwd_y[0, :] = bwd_y[1, :]
    fwd_x[:, :-1] = (h[:, 1:] - h[:, :-1]) / cell
    fwd_x[:, -1] = fwd_x[:, -2]
    bwd_x[:, 1:] = (h[:, 1:] - h[:, :-1]) / cell
    bwd_x[:, 0] = bwd_x[:, 1]

    return {
        "fwd_y": fwd_y,
        "bwd_y": bwd_y,
        "fwd_x": fwd_x,
        "bwd_x": bwd_x,
        "dzdy": 0.5 * (fwd_y + bwd_y),
        "dzdx": 0.5 * (fwd_x + bwd_x),
    }


def hillshade(height: np.ndarray, cell: float, azimuth_deg: float, altitude_deg: float) -> dict:
    """逐像素晕渲亮度与地形自阴影掩膜。

    方位角自 +y（北）顺时针计，高度角自地平面起算。
    受光/背光由坡向与光线方向夹角决定：cos_i = n . s，
    cos_i > 0 为受光面，cos_i <= 0 为背光面（自阴影）。
    """
    diffs = slope_differences(height, cell)
    dzdx = diffs["dzdx"]
    dzdy = diffs["dzdy"]

    slope = np.arctan(np.hypot(dzdx, dzdy))
    # 坡向：下坡方向方位角（自 +y 顺时针）
    aspect = np.arctan2(-dzdx, -dzdy)

    az = math.radians(azimuth_deg)
    alt = math.radians(altitude_deg)
    norm = np.sqrt(1.0 + dzdx * dzdx + dzdy * dzdy)
    # 指向太阳的单位向量 (x, y, z)
    sx = math.sin(az) * math.cos(alt)
    sy = math.cos(az) * math.cos(alt)
    sz = math.sin(alt)
    cos_i = (-dzdx * sx - dzdy * sy + sz) / norm

    brightness = np.clip(cos_i, 0.0, 1.0)
    shadow = cos_i <= 0.0
    return {
        "hillshade": brightness,
        "shadow_mask": shadow,
        "slope": slope,
        "aspect": aspect,
        "cos_i": cos_i,
    }


def make_plane(shape: tuple[int, int], cell: float, slope_deg: float, aspect_deg: float) -> np.ndarray:
    """构造固定坡向坡角的平面高度场（用于晕渲方向核对）。

    aspect_deg 为下坡方向方位角（自 +y 顺时针，90 即 +x 方向）。
    """
    rows, cols = shape
    y, x = np.mgrid[0:rows, 0:cols].astype(np.float64) * cell
    asp = math.radians(aspect_deg)
    return -math.tan(math.radians(slope_deg)) * (x * math.sin(asp) + y * math.cos(asp))
