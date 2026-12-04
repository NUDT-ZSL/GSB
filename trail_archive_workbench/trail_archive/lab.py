"""sRGB <-> CIE Lab(D65) 转换与 Lab 色相/饱和度特征。

仅依赖 NumPy，向量化实现；色相取 Lab 色度平面 atan2(b*, a*)，
饱和度取色度 C*=sqrt(a*^2+b*^2) 相对明度 L* 的比值。
"""
from __future__ import annotations

import numpy as np

D65_X = 0.95047
D65_Y = 1.00000
D65_Z = 1.08883


def _srgb_to_linear(rgb01: np.ndarray) -> np.ndarray:
    return np.where(
        rgb01 <= 0.04045,
        rgb01 / 12.92,
        ((rgb01 + 0.055) / 1.055) ** 2.4,
    )


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """rgb: uint8 HxWx3 或 float 0..255/0..1；返回 Lab float32 HxWx3。"""
    arr = np.asarray(rgb)
    if arr.dtype == np.uint8:
        rgb01 = arr.astype(np.float64) / 255.0
    elif arr.max() > 1.5:
        rgb01 = arr.astype(np.float64) / 255.0
    else:
        rgb01 = arr.astype(np.float64)
    lin = _srgb_to_linear(np.clip(rgb01, 0.0, 1.0))
    r = lin[..., 0]
    g = lin[..., 1]
    b = lin[..., 2]
    x = (r * 0.4124564 + g * 0.3575761 + b * 0.1804375) / D65_X
    y = (r * 0.2126729 + g * 0.7151522 + b * 0.0721750) / D65_Y
    z = (r * 0.0193339 + g * 0.1191920 + b * 0.9503041) / D65_Z

    def f(t: np.ndarray) -> np.ndarray:
        delta = 6.0 / 29.0
        return np.where(t > delta**3, np.cbrt(np.maximum(t, 1e-12)), t / (3 * delta**2) + 16.0 / 116.0)

    fx, fy, fz = f(x), f(y), f(z)
    lab = np.empty(arr.shape[:2] + (3,), dtype=np.float32)
    lab[..., 0] = 116.0 * fy - 16.0
    lab[..., 1] = 500.0 * (fx - fy)
    lab[..., 2] = 200.0 * (fy - fz)
    return lab


def lab_features(lab: np.ndarray) -> dict[str, np.ndarray]:
    """返回 hue(度,0..360)、chroma C*、sat=C*/(L+eps)、L。"""
    L = lab[..., 0].astype(np.float32)
    a = lab[..., 1].astype(np.float32)
    b = lab[..., 2].astype(np.float32)
    chroma = np.hypot(a, b).astype(np.float32)
    hue = (np.degrees(np.arctan2(b, a)) + 360.0) % 360.0
    sat = chroma / (L + 8.0)
    return {"L": L, "a": a, "b": b, "chroma": chroma, "hue": hue.astype(np.float32), "sat": sat.astype(np.float32)}


def rgb_hsv_saturation(rgb: np.ndarray) -> np.ndarray:
    """标准 RGB->HSV 饱和度 (0..1)，用于梯度细化。"""
    arr = rgb.astype(np.float32) / 255.0
    mx = arr.max(axis=2)
    mn = arr.min(axis=2)
    diff = mx - mn
    sat = np.where(mx > 1e-6, diff / np.maximum(mx, 1e-6), 0.0)
    return sat.astype(np.float32)


def circular_angle_diff_deg(a: np.ndarray | float, b: np.ndarray | float) -> np.ndarray:
    """无向/有向角度差，结果在 [-180,180]。"""
    d = (np.asarray(a, dtype=np.float32) - np.asarray(b, dtype=np.float32) + 180.0) % 360.0 - 180.0
    return d


def line_angle_diff(a: np.ndarray | float, b: np.ndarray | float) -> np.ndarray:
    """无向直线方向角差（模 180），结果在 [0,90]。"""
    d = np.abs((np.asarray(a, dtype=np.float32) - np.asarray(b, dtype=np.float32) + 90.0) % 180.0 - 90.0)
    return d
