"""大尺度灰度形态学闭运算与精确欧氏距离变换（纯 NumPy）。"""

from __future__ import annotations

import numpy as np


def disk_offsets(radius: int) -> np.ndarray:
    """圆盘结构元内的 (dy,dx) 偏移。"""
    yy, xx = np.mgrid[-radius:radius + 1, -radius:radius + 1]
    return np.argwhere(np.hypot(xx, yy) <= radius) - radius


def _gray_dilate_2d(arr: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    h, w = arr.shape
    out = np.full_like(arr, -np.inf, dtype=np.float64)
    for dy, dx in offsets:
        ys = slice(max(0, dy), min(h, h + dy))
        xs = slice(max(0, dx), min(w, w + dx))
        tys = slice(max(0, -dy), min(h, h - dy))
        txs = slice(max(0, -dx), min(w, w - dx))
        out[ys, xs] = np.maximum(out[ys, xs], arr[tys, txs])
    return out


def _gray_erode_2d(arr: np.ndarray, offsets: np.ndarray) -> np.ndarray:
    h, w = arr.shape
    out = np.full_like(arr, np.inf, dtype=np.float64)
    for dy, dx in offsets:
        ys = slice(max(0, dy), min(h, h + dy))
        xs = slice(max(0, dx), min(w, w + dx))
        tys = slice(max(0, -dy), min(h, h - dy))
        txs = slice(max(0, -dx), min(w, w - dx))
        out[ys, xs] = np.minimum(out[ys, xs], arr[tys, txs])
    return out


def gray_closing(image: np.ndarray, radius: int) -> np.ndarray:
    """灰度闭运算 = 先膨胀后腐蚀，用于提取低频照明背景。

    支持二维 (H,W) 或三维 (H,W,C) 图像。
    """
    offsets = disk_offsets(radius)
    if image.ndim == 2:
        dilated = _gray_dilate_2d(image.astype(np.float64), offsets)
        return _gray_erode_2d(dilated, offsets)
    channels = [
        _gray_erode_2d(_gray_dilate_2d(image[..., c].astype(np.float64), offsets), offsets)
        for c in range(image.shape[-1])
    ]
    return np.stack(channels, axis=-1)


def _edt_1d(f: np.ndarray) -> np.ndarray:
    """一维二次距离变换（Felzenszwalb & Huttenlocher）。"""
    n = f.shape[0]
    d = np.empty(n, dtype=np.float64)
    v = np.zeros(n, dtype=np.int64)
    z = np.empty(n + 1, dtype=np.float64)
    k = 0
    v[0] = 0
    z[0] = -np.inf
    z[1] = np.inf
    for q in range(1, n):
        s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * (q - v[k]))
        while s <= z[k]:
            k -= 1
            s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * (q - v[k]))
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = np.inf
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        d[q] = (q - v[k]) ** 2 + f[v[k]]
    return d


def edt(mask: np.ndarray) -> np.ndarray:
    """真实像素到最近背景（False）像素的欧氏距离。背景处为 0。"""
    m = mask.astype(bool)
    h, w = m.shape
    inf = float(h * h + w * w)
    # 前景（物体内部）距离种子为 0，背景为无穷大，输出内部到最近背景的距离
    f = np.where(m, 0.0, inf)
    # 沿列做一维变换
    vertical = np.empty_like(f)
    for x in range(w):
        vertical[:, x] = _edt_1d(f[:, x])
    # 再沿行
    out = np.empty_like(f)
    for y in range(h):
        out[y, :] = _edt_1d(vertical[y, :])
    return np.sqrt(out)


def distance_to_foreground(mask: np.ndarray) -> np.ndarray:
    """每个像素到最近前景（True）像素的欧氏距离。前景处为 0。"""
    m = mask.astype(bool)
    h, w = m.shape
    inf = float(h * h + w * w)
    f = np.where(m, 0.0, inf)
    vertical = np.empty_like(f)
    for x in range(w):
        vertical[:, x] = _edt_1d(f[:, x])
    out = np.empty_like(f)
    for y in range(h):
        out[y, :] = _edt_1d(vertical[y, :])
    return np.sqrt(out)
