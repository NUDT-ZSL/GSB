"""仅依赖 NumPy 的灰度形态学：可分离滑动窗口最大/最小滤波与闭运算。"""
from __future__ import annotations

import numpy as np


def _sliding_extreme_1d(values: np.ndarray, radius: int, take_max: bool) -> np.ndarray:
    """单调队列实现 O(n) 滑动窗口极值，values 为一维数组。"""
    n = values.shape[0]
    out = np.empty(n, dtype=values.dtype)
    queue = np.empty(n, dtype=np.int64)
    head, tail = 0, 0
    for i in range(n):
        lo = i - radius
        while head < tail and queue[head] < lo:
            head += 1
        while head < tail:
            back = values[queue[tail - 1]]
            current = values[i]
            worse = (back <= current) if take_max else (back >= current)
            if not worse:
                break
            tail -= 1
        queue[tail] = i
        tail += 1
        out[i] = values[queue[head]]
    return out


def max_filter(image: np.ndarray, radius: int) -> np.ndarray:
    """半径 radius 的方形窗口最大滤波（可分离，边界反射填充）。"""
    if radius <= 0:
        return image.copy()
    padded = np.pad(image, ((radius, radius), (radius, radius)), mode="reflect")
    horizontal = np.empty_like(padded)
    for row in range(padded.shape[0]):
        horizontal[row] = _sliding_extreme_1d(padded[row], radius, take_max=True)
    vertical = np.empty_like(image)
    for col in range(image.shape[1]):
        line = _sliding_extreme_1d(horizontal[:, col + radius], radius, take_max=True)
        vertical[:, col] = line[radius:radius + image.shape[0]]
    return vertical


def min_filter(image: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return image.copy()
    padded = np.pad(image, ((radius, radius), (radius, radius)), mode="reflect")
    horizontal = np.empty_like(padded)
    for row in range(padded.shape[0]):
        horizontal[row] = _sliding_extreme_1d(padded[row], radius, take_max=False)
    vertical = np.empty_like(image)
    for col in range(image.shape[1]):
        line = _sliding_extreme_1d(horizontal[:, col + radius], radius, take_max=False)
        vertical[:, col] = line[radius:radius + image.shape[0]]
    return vertical


def grayscale_closing(image: np.ndarray, radius: int) -> np.ndarray:
    """大尺度灰度闭运算 = 先膨胀（max）后腐蚀（min），提取低频照明背景。"""
    return min_filter(max_filter(image, radius), radius)
