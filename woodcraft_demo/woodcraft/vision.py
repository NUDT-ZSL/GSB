"""NumPy + Pillow 图像分割与端点定位原语。"""
from __future__ import annotations

from collections import deque
from typing import Optional

import numpy as np
from PIL import Image

from .config import TIP_MARKER_RGB


def load_rgb(path: str) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def marker_mask(arr: np.ndarray) -> np.ndarray:
    """高对比洋红端点标记掩膜。"""
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    mr, mg, mb = TIP_MARKER_RGB
    return (np.abs(r - mr) <= 60) & (np.abs(g - mg) <= 120) & (np.abs(b - mb) <= 60)


def marker_centroid(arr: np.ndarray) -> Optional[tuple[float, float, int]]:
    """返回标记质心 (x=u, y=v, 像素数)；未找到返回 None。"""
    mask = marker_mask(arr)
    count = int(mask.sum())
    if count < 3:
        return None
    ys, xs = np.nonzero(mask)
    return float(xs.mean()), float(ys.mean()), count


def background_distance_mask(arr: np.ndarray, bg_rgb: tuple[int, int, int], tol: int = 30) -> np.ndarray:
    bg = np.asarray(bg_rgb, dtype=np.int32)
    diff = arr.astype(np.int32) - bg
    dist = np.sqrt((diff * diff).sum(axis=2).astype(np.float64))
    return dist > tol


def largest_component(mask: np.ndarray) -> np.ndarray:
    """返回最大连通域掩膜（4 邻接，BFS）。"""
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    best_label = 0
    best_size = 0
    current = 0
    neighbors = ((1, 0), (-1, 0), (0, 1), (0, -1))
    for start_y in range(h):
        for start_x in range(w):
            if not mask[start_y, start_x] or labels[start_y, start_x] != 0:
                continue
            current += 1
            queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
            labels[start_y, start_x] = current
            size = 0
            while queue:
                y, x = queue.popleft()
                size += 1
                for dy, dx in neighbors:
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and labels[ny, nx] == 0:
                        labels[ny, nx] = current
                        queue.append((ny, nx))
            if size > best_size:
                best_size = size
                best_label = current
    if best_label == 0:
        return np.zeros_like(mask)
    return labels == best_label


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """填充被掩膜包围的孔洞（从边界泛洪背景）。"""
    h, w = mask.shape
    outside = np.zeros_like(mask, dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if not mask[y, x] and not outside[y, x]:
                outside[y, x] = True
                queue.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not mask[y, x] and not outside[y, x]:
                outside[y, x] = True
                queue.append((y, x))
    while queue:
        y, x = queue.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and not mask[ny, nx] and not outside[ny, nx]:
                outside[ny, nx] = True
                queue.append((ny, nx))
    holes = (~mask) & (~outside)
    return mask | holes


def contour_pixels(mask: np.ndarray) -> np.ndarray:
    """掩膜边界像素坐标，返回 shape (N,2) 的 (x=u, y=v) 数组。"""
    h, w = mask.shape
    padded = np.pad(mask.astype(np.uint8), 1, mode="constant", constant_values=0)
    center = padded[1:-1, 1:-1]
    neighbor_sum = (
        padded[:-2, 1:-1] + padded[2:, 1:-1] + padded[1:-1, :-2] + padded[1:-1, 2:]
    )
    boundary = (center == 1) & (neighbor_sum < 4)
    ys, xs = np.nonzero(boundary)
    return np.stack([xs.astype(np.float64), ys.astype(np.float64)], axis=1)


def pca_axis(points_xy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """对点集做 PCA，返回 (质心 (2,), 主方向单位向量 (2,))。"""
    centroid = points_xy.mean(axis=0)
    centered = points_xy - centroid
    cov = np.cov(centered.T)
    eigenvalues, eigenvectors = np.linalg.eigh(cov)
    axis = eigenvectors[:, int(np.argmax(eigenvalues))]
    norm = float(np.linalg.norm(axis))
    return centroid, axis / norm


def extreme_tip(mask: np.ndarray, centroid_xy: np.ndarray, axis: np.ndarray,
                sign: int = 1, band_px: float = 2.0) -> tuple[tuple[float, float], float]:
    """沿主轴 sign 方向取极端端点：投影极值附近 band 内像素的均值。"""
    ys, xs = np.nonzero(mask)
    pts = np.stack([xs.astype(np.float64), ys.astype(np.float64)], axis=1)
    projections = (pts - centroid_xy) @ axis
    target = sign * float(projections.max() if sign > 0 else -projections.min())
    band = pts[np.abs(projections - target) <= band_px]
    tip = band.mean(axis=0) if len(band) else pts[np.argmax(sign * projections)]
    return (float(tip[0]), float(tip[1])), float(target)


def locate_endpoint(arr: np.ndarray) -> dict:
    """在演示帧上定位工具端点。

    优先用端点标定圆点的亚像素质心（渲染器在工具端点绘制的高对比标记）；
    标记缺失时退化为工具主体分割 + PCA 极端点定位。
    返回 {x, y, method, marker_count, body_pixels, geometric_x, geometric_y}。
    """
    marker = marker_centroid(arr)
    if marker is not None:
        mx, my, count = marker
        return {
            "x": mx, "y": my, "method": "tip_marker_centroid",
            "marker_count": count, "body_pixels": 0,
            "geometric_x": None, "geometric_y": None,
        }
    tool_mask = background_distance_mask(arr, (236, 239, 241), tol=26) | marker_mask(arr)
    # 帧背景是工件照片（含木板），这里再用高饱和/深色工具色收紧：保留标记与
    # 钢/木工具像素；主体 PCA 仅作交叉验证，不参与主定位。
    body = largest_component(tool_mask)
    body_pixels = int(body.sum())
    geo_x = geo_y = None
    if body_pixels >= 50:
        contour = contour_pixels(body)
        if len(contour) >= 8:
            centroid, axis = pca_axis(contour)
            (gx, gy), _ = extreme_tip(body, centroid, axis, sign=1)
            (gx2, gy2), _ = extreme_tip(body, centroid, axis, sign=-1)
            geo_x, geo_y = gx, gy
    if geo_x is not None:
        return {
            "x": geo_x, "y": geo_y, "method": "body_pca_extreme",
            "marker_count": 0, "body_pixels": body_pixels,
            "geometric_x": geo_x, "geometric_y": geo_y,
        }
    raise ValueError("帧上未定位到工具端点（无标记且主体过小）")


def math_hypot(dx: float, dy: float) -> float:
    return float(np.hypot(dx, dy))
