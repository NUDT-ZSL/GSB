"""纯 NumPy 的几何、栅格化与边界工具。"""

from __future__ import annotations

import numpy as np


def coordinate_grid(width: int, height: int):
    """返回像素中心坐标网格 Y, X（形状 H,W）。"""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    xx += 0.5
    yy += 0.5
    return yy, xx


def disk_mask(width, height, cx, cy, r_inner, r_outer) -> np.ndarray:
    """栅格化圆环（r_inner<=半径<r_outer），返回布尔掩码。"""
    yy, xx = coordinate_grid(width, height)
    rr = np.hypot(xx - cx, yy - cy)
    return (rr >= r_inner) & (rr < r_outer)


def circle_mask(width, height, cx, cy, radius) -> np.ndarray:
    return disk_mask(width, height, cx, cy, 0.0, radius)


def disk_supercover_coverage(width, height, cx, cy, radius, sub=8) -> np.ndarray:
    """超采样圆盘的次像素覆盖率，取值 [0,1]。"""
    offsets = (np.arange(sub) + 0.5) / sub
    cov = np.zeros((height, width), dtype=np.float64)
    yy0, xx0 = np.mgrid[0:height, 0:width]
    for dy in offsets:
        for dx in offsets:
            sx = xx0.astype(np.float64) + dx
            sy = yy0.astype(np.float64) + dy
            cov += (np.hypot(sx - cx, sy - cy) <= radius).astype(np.float64)
    return cov / (sub * sub)


def boundary_pixels(mask: np.ndarray) -> np.ndarray:
    """掩码边界像素：自身为 True 且至少有一个 4 邻域为 False。返回 (N,2) 的 (y,x)。"""
    m = mask.astype(bool)
    eroded = m.copy()
    eroded[1:, :] &= m[:-1, :]
    eroded[:-1, :] &= m[1:, :]
    eroded[:, 1:] &= m[:, :-1]
    eroded[:, :-1] &= m[:, 1:]
    edge = m & ~eroded
    return np.argwhere(edge)


def bbox_of(mask: np.ndarray):
    """返回掩码包围盒 (y0,y1,x0,x1)，空掩码返回 None。"""
    ys, xs = np.where(mask)
    if ys.size == 0:
        return None
    return (int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1)


def dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """用圆盘结构元做布尔膨胀（半径 0 原样返回）。"""
    if radius <= 0:
        return mask.astype(bool).copy()
    out = np.zeros_like(mask, dtype=bool)
    yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    offsets = np.argwhere(np.hypot(xx, yy) <= radius) - radius
    h, w = mask.shape
    for dy, dx in offsets:
        ys = slice(max(0, dy), min(h, h + dy))
        xs = slice(max(0, dx), min(w, w + dx))
        tys = slice(max(0, -dy), min(h, h - dy))
        txs = slice(max(0, -dx), min(w, w - dx))
        out[ys, xs] |= mask[tys, txs]
    return out


def gaussian_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    """对图像最后两轴做可分离高斯模糊，边界反射。sigma<=0 原样返回。"""
    if sigma <= 1e-6:
        return image.copy()
    radius = max(1, int(round(3.0 * sigma)))
    t = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(t * t) / (2.0 * sigma * sigma))
    kernel /= kernel.sum()

    def conv1d(arr, axis):
        pad = [(0, 0)] * arr.ndim
        pad[axis] = (radius, radius)
        padded = np.pad(arr, pad, mode="reflect")
        out = np.zeros_like(arr, dtype=np.float64)
        for k, w in enumerate(kernel):
            sl = [slice(None)] * arr.ndim
            sl[axis] = slice(k, k + arr.shape[axis])
            out += w * padded[tuple(sl)]
        return out

    return conv1d(conv1d(image.astype(np.float64), -1), -2)
