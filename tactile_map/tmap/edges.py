"""像素级边缘候选提取（需求 2）。

高斯平滑 -> 中心差分梯度 -> 沿梯度方向非极大值抑制 -> 双阈值滞后连接。
记录弱边缘被强边缘连通保留的连通关系（weak -> strong 组件编号）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


def gaussian_kernel1d(sigma: float) -> np.ndarray:
    radius = max(1, int(3.0 * sigma + 0.5))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    return k / k.sum()


def _convolve1d(img: np.ndarray, kernel: np.ndarray, axis: int) -> np.ndarray:
    pad = len(kernel) // 2
    pads = [(0, 0), (0, 0)]
    pads[axis] = (pad, pad)
    padded = np.pad(img, pads, mode="reflect")
    out = np.zeros_like(img)
    for i, w in enumerate(kernel):
        idx = np.arange(i, i + img.shape[axis])
        out += w * np.take(padded, idx, axis=axis)
    return out


def gaussian_smooth(img: np.ndarray, sigma: float) -> np.ndarray:
    k = gaussian_kernel1d(sigma)
    return _convolve1d(_convolve1d(img.astype(np.float64), k, axis=0), k, axis=1)


def central_difference(smoothed: np.ndarray):
    """中心差分梯度。返回 (gx, gy, 幅值, 方向弧度)。"""
    gx = np.zeros_like(smoothed)
    gy = np.zeros_like(smoothed)
    gx[:, 1:-1] = (smoothed[:, 2:] - smoothed[:, :-2]) / 2.0
    gy[1:-1, :] = (smoothed[2:, :] - smoothed[:-2, :]) / 2.0
    mag = np.hypot(gx, gy)
    ang = np.arctan2(gy, gx)
    return gx, gy, mag, ang


def nonmax_suppression(mag: np.ndarray, ang: np.ndarray) -> np.ndarray:
    """沿梯度方向的非极大值抑制（4 方向量化）。"""
    deg = np.degrees(ang) % 180.0
    keep = np.zeros_like(mag, dtype=bool)
    interior = np.zeros_like(mag, dtype=bool)
    interior[1:-1, 1:-1] = True

    def cmp(mask, shift_a, shift_b):
        a = np.roll(np.roll(mag, shift_a[0], 0), shift_a[1], 1)
        b = np.roll(np.roll(mag, shift_b[0], 0), shift_b[1], 1)
        keep[mask & (mag >= a) & (mag >= b)] = True

    d0 = interior & ((deg < 22.5) | (deg >= 157.5))
    d45 = interior & (deg >= 22.5) & (deg < 67.5)
    d90 = interior & (deg >= 67.5) & (deg < 112.5)
    d135 = interior & (deg >= 112.5) & (deg < 157.5)
    cmp(d0, (0, 1), (0, -1))
    cmp(d45, (1, 1), (-1, -1))
    cmp(d90, (1, 0), (-1, 0))
    cmp(d135, (1, -1), (-1, 1))
    return keep


def _label_components(mask: np.ndarray):
    """8 连通组件标号（BFS，无 scipy 依赖）。返回 (labels, count)。"""
    labels = np.zeros(mask.shape, dtype=np.int32)
    current = 0
    ys, xs = np.nonzero(mask)
    for sy, sx in zip(ys, xs):
        if labels[sy, sx] != 0:
            continue
        current += 1
        stack = [(sy, sx)]
        labels[sy, sx] = current
        while stack:
            y, x = stack.pop()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = y + dy, x + dx
                    if (
                        0 <= ny < mask.shape[0]
                        and 0 <= nx < mask.shape[1]
                        and mask[ny, nx]
                        and labels[ny, nx] == 0
                    ):
                        labels[ny, nx] = current
                        stack.append((ny, nx))
    return labels, current


@dataclass
class EdgeResult:
    mag: np.ndarray
    ang: np.ndarray
    nms_mask: np.ndarray
    strong_mask: np.ndarray
    weak_mask: np.ndarray          # 所有弱候选（含被丢弃的）
    kept_weak_mask: np.ndarray     # 被强边缘连通保留的弱边缘
    edge_mask: np.ndarray          # 最终像素级候选 = strong | kept_weak
    weak_links: dict = field(default_factory=dict)  # (y,x) -> strong 组件编号


def hysteresis(strong: np.ndarray, weak: np.ndarray):
    """双阈值滞后连接。弱边缘仅在与强边缘 8 连通时保留。

    返回 (kept_weak_mask, weak_links)，weak_links 记录每个被保留弱点
    依附的强边缘组件编号（连通关系）。
    """
    strong_labels, _ = _label_components(strong)
    kept = np.zeros_like(weak)
    links: dict = {}
    ys, xs = np.nonzero(weak)
    weak_set = set(zip(ys.tolist(), xs.tolist()))
    frontier = []
    for (y, x) in list(weak_set):
        attached = None
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                ny, nx = y + dy, x + dx
                if (
                    0 <= ny < strong.shape[0]
                    and 0 <= nx < strong.shape[1]
                    and strong[ny, nx]
                ):
                    attached = int(strong_labels[ny, nx])
                    break
            if attached is not None:
                break
        if attached is not None:
            frontier.append((y, x, attached))
    visited = set()
    while frontier:
        y, x, src = frontier.pop()
        if (y, x) in visited or (y, x) not in weak_set:
            continue
        visited.add((y, x))
        kept[y, x] = True
        links[(y, x)] = src
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny, nx = y + dy, x + dx
                if (ny, nx) in weak_set and (ny, nx) not in visited:
                    frontier.append((ny, nx, src))
    return kept, links


def detect_edges(img: np.ndarray, sigma: float, low: float, high: float) -> EdgeResult:
    smoothed = gaussian_smooth(img, sigma)
    _, _, mag, ang = central_difference(smoothed)
    nms = nonmax_suppression(mag, ang)
    strong = nms & (mag >= high)
    weak = nms & (mag >= low) & ~strong
    kept_weak, links = hysteresis(strong, weak)
    edge_mask = strong | kept_weak
    return EdgeResult(
        mag=mag,
        ang=ang,
        nms_mask=nms,
        strong_mask=strong,
        weak_mask=weak,
        kept_weak_mask=kept_weak,
        edge_mask=edge_mask,
        weak_links=links,
    )
