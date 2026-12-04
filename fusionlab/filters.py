"""纯 NumPy 的一维可分离卷积与常用窗口统计 / 采样工具。

所有卷积统一采用 ``mode='edge'`` 的边缘复制填充，保证金字塔在不同级别
使用同一套边界假设；尺寸均为偶数时逐级 2 倍下采样不产生尺寸歧义。
"""
from __future__ import annotations

from typing import Tuple

import numpy as np


def conv1d_same(a: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    """沿 ``axis`` 做同尺寸一维卷积（边缘复制填充）。

    ``kernel`` 长度必须为奇数，中心抽头与原像素对齐。
    """
    kernel = np.asarray(kernel, dtype=np.float64)
    radius = kernel.size // 2
    pad_width = [(0, 0)] * a.ndim
    pad_width[axis] = (radius, radius)
    padded = np.pad(a.astype(np.float64, copy=False), pad_width, mode="edge")

    moved = np.moveaxis(padded, axis, -1)
    out_moved = np.zeros(a.shape, dtype=np.float64)
    out_moved = np.moveaxis(out_moved, axis, -1)
    n = a.shape[axis]
    for tap, weight in enumerate(kernel):
        out_moved += weight * moved[..., tap:tap + n]
    return np.moveaxis(out_moved, -1, axis)


def gaussian_kernel1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if radius is None:
        radius = max(1, int(round(3.0 * sigma)))
    coords = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(coords ** 2) / (2.0 * max(sigma, 1e-6) ** 2))
    kernel /= kernel.sum()
    return kernel


def gaussian_blur(a: np.ndarray, sigma: float) -> np.ndarray:
    """可分离高斯模糊，支持二维或 HxWxC 数组。"""
    if sigma <= 0:
        return a.astype(np.float64, copy=False)
    kernel = gaussian_kernel1d(sigma)
    out = conv1d_same(a, kernel, axis=0)
    out = conv1d_same(out, kernel, axis=1)
    return out


def box_window_mean(a: np.ndarray, radius: int) -> np.ndarray:
    """半径 ``radius`` 的方形窗口均值（可分离盒式滤波）。"""
    radius = int(max(0, radius))
    if radius == 0:
        return a.astype(np.float64, copy=False)
    width = 2 * radius + 1
    kernel = np.full(width, 1.0 / width, dtype=np.float64)
    out = conv1d_same(a, kernel, axis=0)
    out = conv1d_same(out, kernel, axis=1)
    return out


def sobel_gradient(a: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """返回 (gx, gy)，坐标约定为 gx 沿列(x)、gy 沿行(y)。"""
    smooth = np.array([1.0, 2.0, 1.0], dtype=np.float64) / 4.0
    derivative = np.array([-1.0, 0.0, 1.0], dtype=np.float64)
    gx = conv1d_same(conv1d_same(a, smooth, axis=0), derivative, axis=1)
    gy = conv1d_same(conv1d_same(a, smooth, axis=1), derivative, axis=0)
    return gx, gy


def gradient_magnitude(a: np.ndarray, blur_sigma: float = 0.0) -> np.ndarray:
    """Sobel 梯度幅值，可选先做轻度高斯平滑。"""
    base = gaussian_blur(a, blur_sigma) if blur_sigma > 0 else a.astype(np.float64)
    gx, gy = sobel_gradient(base)
    return np.hypot(gx, gy)


def sample_bilinear(img: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """在浮点坐标 (xs=列, ys=行) 处双线性采样，越界裁剪到边缘。"""
    img = np.asarray(img, dtype=np.float64)
    height, width = img.shape[:2]
    xs = np.asarray(xs, dtype=np.float64)
    ys = np.asarray(ys, dtype=np.float64)
    x0 = np.floor(xs).astype(np.int64)
    y0 = np.floor(ys).astype(np.int64)
    fx = xs - x0
    fy = ys - y0
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x0 + 1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y0 + 1, 0, height - 1)

    def _gather(yy: np.ndarray, xx: np.ndarray) -> np.ndarray:
        if img.ndim == 2:
            return img[yy, xx]
        return img[yy, xx, :]

    top = _gather(y0c, x0c) * (1.0 - fx)[..., None] if img.ndim == 3 else _gather(y0c, x0c) * (1.0 - fx)
    top = top + (_gather(y0c, x1c) * fx[..., None] if img.ndim == 3 else _gather(y0c, x1c) * fx)
    bottom = _gather(y1c, x0c) * (1.0 - fx)[..., None] if img.ndim == 3 else _gather(y1c, x0c) * (1.0 - fx)
    bottom = bottom + (_gather(y1c, x1c) * fx[..., None] if img.ndim == 3 else _gather(y1c, x1c) * fx)
    fy_b = fy[..., None] if img.ndim == 3 else fy
    return top * (1.0 - fy_b) + bottom * fy_b


def dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """圆盘近似膨胀（枚举半径内位移取或），用于背景环与邻域带。"""
    mask = np.asarray(mask, dtype=bool)
    radius = int(max(0, radius))
    if radius == 0:
        return mask.copy()
    result = mask.copy()
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy > radius * radius:
                continue
            shifted = np.zeros_like(mask)
            ys_src0, ys_dst0 = max(0, dy), max(0, -dy)
            ys_src1, ys_dst1 = min(mask.shape[0], mask.shape[0] + dy), min(mask.shape[0], mask.shape[0] - dy)
            xs_src0, xs_dst0 = max(0, dx), max(0, -dx)
            xs_src1, xs_dst1 = min(mask.shape[1], mask.shape[1] + dx), min(mask.shape[1], mask.shape[1] - dx)
            if ys_src1 <= ys_src0 or xs_src1 <= xs_src0:
                continue
            shifted[ys_dst0:ys_dst1, xs_dst0:xs_dst1] = mask[ys_src0:ys_src1, xs_src0:xs_src1]
            result |= shifted
    return result


def luminance(rgb: np.ndarray) -> np.ndarray:
    """RGB[0,1] -> 亮度标量。"""
    rgb = np.asarray(rgb, dtype=np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def apply_colormap(values: np.ndarray, stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    """按分段颜色停止点把 [0,1] 标量映射为 uint8 RGB。"""
    values = np.clip(np.asarray(values, dtype=np.float64), 0.0, 1.0)
    positions = np.array([s[0] for s in stops], dtype=np.float64)
    colors = np.array([s[1] for s in stops], dtype=np.float64)
    channels = [np.interp(values, positions, colors[:, c]) for c in range(3)]
    return np.stack(channels, axis=-1).astype(np.uint8)


ACOUSTIC_COLORMAP = [
    (0.00, (6, 10, 58)),
    (0.18, (18, 64, 158)),
    (0.38, (0, 176, 205)),
    (0.55, (38, 198, 96)),
    (0.70, (238, 222, 46)),
    (0.85, (240, 108, 28)),
    (1.00, (214, 28, 62)),
]

WEIGHT_COLORMAP = [
    (0.00, (36, 78, 190)),    # 偏可见光（蓝）
    (0.50, (228, 228, 228)),  # 等权（灰）
    (1.00, (214, 40, 48)),     # 偏声学（红）
]
