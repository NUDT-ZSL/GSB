"""框位交并比、连通域与合成渲染所需的 NumPy 几何工具。"""

from __future__ import annotations

from collections import deque
from typing import List, Sequence, Tuple

import numpy as np


Box = Sequence[float]  # [x1, y1, x2, y2]，像素坐标，x/y 分别为列/行


def iou_xyxy(box_a: Box, box_b: Box) -> float:
    """两个 xyxy 框的交并比。"""
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = inter_w * inter_h
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    if union <= 0:
        return 0.0
    return float(inter / union)


def intersection_over_min_area(box_a: Box, box_b: Box) -> float:
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    inter_w = max(0.0, min(ax2, bx2) - max(ax1, bx1))
    inter_h = max(0.0, min(ay2, by2) - max(ay1, by1))
    inter = inter_w * inter_h
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = min(area_a, area_b)
    return float(inter / denom) if denom > 0 else 0.0


def box_gap_px(box_a: Box, box_b: Box) -> float:
    """两个轴对齐框之间的最小间距（相交/相触时为 0）。"""
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    dx = max(0.0, max(ax1, bx1) - min(ax2, bx2))
    dy = max(0.0, max(ay1, by1) - min(ay2, by2))
    return float(np.hypot(dx, dy))


def box_center(box: Box) -> Tuple[float, float]:
    x1, y1, x2, y2 = box
    return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)


def center_distance_px(box_a: Box, box_b: Box) -> float:
    ax, ay = box_center(box_a)
    bx, by = box_center(box_b)
    return float(np.hypot(ax - bx, ay - by))


def center_in_box(point: Tuple[float, float], box: Box) -> bool:
    px, py = point
    x1, y1, x2, y2 = box
    return x1 <= px <= x2 and y1 <= py <= y2


def boxes_link(box_a: Box, box_b: Box, cfg_group: dict, image_size: int) -> bool:
    """候选框是否属于同一物理缺陷位置的空间链接条件。

    满足任一即链接：IoU 达到 ``iou_link``；中心距小于
    ``center_link_fraction * 图像边长``；框间距小于 ``gap_link_px``；
    或尺度相近（面积比 >= ``contain_area_ratio_min``）时小框被大框高度包含
    （交叠面积占小框 >= ``contain_min_iom``）。尺度悬殊的包含（如横跨整图的
    棱线网络外包框）不链接，避免把同图所有候选串成一组。
    """
    grouping = cfg_group
    if iou_xyxy(box_a, box_b) >= float(grouping["iou_link"]):
        return True
    if center_distance_px(box_a, box_b) <= float(grouping["center_link_fraction"]) * image_size:
        return True
    if box_gap_px(box_a, box_b) <= float(grouping["gap_link_px"]):
        return True
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    area_ratio = min(area_a, area_b) / max(area_a, area_b) if max(area_a, area_b) > 0 else 0.0
    if (
        intersection_over_min_area(box_a, box_b) >= float(grouping.get("contain_min_iom", 0.80))
        and area_ratio >= float(grouping.get("contain_area_ratio_min", 0.35))
    ):
        return True
    return False


def connected_components(mask: np.ndarray, connectivity: int = 8) -> List[dict]:
    """对布尔掩码做连通域标注（BFS），返回每个组件的像素坐标与包围框。"""
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    if connectivity == 4:
        neighbors = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    components: List[dict] = []
    ys, xs = np.nonzero(mask)
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x]:
            continue
        visited[start_y, start_x] = True
        queue = deque([(start_y, start_x)])
        pixels_y: List[int] = []
        pixels_x: List[int] = []
        while queue:
            y, x = queue.popleft()
            pixels_y.append(y)
            pixels_x.append(x)
            for dy, dx in neighbors:
                ny, nx = y + dy, x + dx
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        py = np.asarray(pixels_y, dtype=np.int64)
        px = np.asarray(pixels_x, dtype=np.int64)
        components.append(
            {
                "pixels_y": py,
                "pixels_x": px,
                "area": int(len(pixels_y)),
                "bbox": [int(px.min()), int(py.min()), int(px.max()) + 1, int(py.max()) + 1],
            }
        )
    return components


def binary_erode(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """方形结构元二值腐蚀（radius=1 即 3x3）。"""
    if radius <= 0:
        return mask.copy()
    padded = np.pad(mask.astype(bool), radius, mode="constant", constant_values=False)
    height, width = mask.shape
    result = np.ones((height, width), dtype=bool)
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            result &= padded[dy : dy + height, dx : dx + width]
    return result


def binary_dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """方形结构元二值膨胀（radius=1 即 3x3）。"""
    if radius <= 0:
        return mask.copy()
    padded = np.pad(mask.astype(bool), radius, mode="constant", constant_values=False)
    height, width = mask.shape
    result = np.zeros((height, width), dtype=bool)
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            result |= padded[dy : dy + height, dx : dx + width]
    return result


def binary_open(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """二值开运算：先腐蚀后膨胀，用于去除 1-3px 的细线（如刻面棱线网络），
    保留紧凑缺陷簇（崩边缺口、表面瑕疵云斑、反光核）。"""
    if radius <= 0:
        return mask.copy()
    return binary_dilate(binary_erode(mask, radius), radius)


def box_blur(image: np.ndarray, radius: int) -> np.ndarray:
    """基于积分图的盒式模糊，支持二维或三维（逐通道）数组。"""
    if radius <= 0:
        return image.astype(np.float64, copy=False)
    pad = radius
    if image.ndim == 2:
        original = image.astype(np.float64)
        height, width = original.shape
        padded = np.pad(original, pad, mode="edge")
        integral = np.cumsum(np.cumsum(padded, axis=0), axis=1)
        # 前置零行/列，使 I0[i, j] = padded[0:i, 0:j] 的和
        integral0 = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.float64)
        integral0[1:, 1:] = integral
        h, w = image.shape
        r = radius
        row_lo = np.arange(h)
        row_hi = np.arange(h) + 2 * r + 1
        col_lo = np.arange(w)
        col_hi = np.arange(w) + 2 * r + 1
        total = (
            integral0[np.ix_(row_hi, col_hi)]
            - integral0[np.ix_(row_lo, col_hi)]
            - integral0[np.ix_(row_hi, col_lo)]
            + integral0[np.ix_(row_lo, col_lo)]
        )
        count = (2 * r + 1) ** 2
        return total / count
    channels = []
    for c in range(image.shape[2]):
        channels.append(box_blur(image[:, :, c], radius))
    return np.stack(channels, axis=2)


def polygon_mask(shape: Tuple[int, int], points: Sequence[Sequence[float]]) -> np.ndarray:
    """向量射线法生成多边形布尔掩码（points 为 [x, y] 序列）。"""
    height, width = shape
    grid_y, grid_x = np.mgrid[0:height, 0:width]
    x = grid_x.astype(np.float64) + 0.5
    y = grid_y.astype(np.float64) + 0.5
    inside = np.zeros((height, width), dtype=bool)
    count = len(points)
    for i in range(count):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % count]
        crosses = ((y1 > y) != (y2 > y))
        x_intersect = (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1
        inside ^= crosses & (x < x_intersect)
    return inside


def segment_distance_mask(shape: Tuple[int, int], p1: Sequence[float], p2: Sequence[float], width: float) -> np.ndarray:
    """生成到线段距离 <= width/2 的像素掩码（抗锯齿由调用方自行加权）。"""
    height, width_px = shape
    grid_y, grid_x = np.mgrid[0:height, 0:width_px]
    px = grid_x.astype(np.float64) + 0.5
    py = grid_y.astype(np.float64) + 0.5
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    length_sq = dx * dx + dy * dy + 1e-12
    t = np.clip(((px - x1) * dx + (py - y1) * dy) / length_sq, 0.0, 1.0)
    nearest_x = x1 + t * dx
    nearest_y = y1 + t * dy
    dist = np.hypot(px - nearest_x, py - nearest_y)
    return dist <= width / 2.0 + 0.5


def ellipse_mask(shape: Tuple[int, int], center: Sequence[float], radius_x: float, radius_y: float) -> np.ndarray:
    height, width = shape
    grid_y, grid_x = np.mgrid[0:height, 0:width]
    dx = (grid_x + 0.5 - center[0]) / max(radius_x, 0.5)
    dy = (grid_y + 0.5 - center[1]) / max(radius_y, 0.5)
    return dx * dx + dy * dy <= 1.0


def bbox_from_points(points: Sequence[Sequence[float]], pad: int = 0, image_size: int | None = None) -> List[int]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x1 = int(np.floor(min(xs) - pad))
    y1 = int(np.floor(min(ys) - pad))
    x2 = int(np.ceil(max(xs) + pad)) + 1
    y2 = int(np.ceil(max(ys) + pad)) + 1
    if image_size is not None:
        x1 = max(0, x1)
        y1 = max(0, y1)
        x2 = min(image_size, x2)
        y2 = min(image_size, y2)
    return [x1, y1, x2, y2]


def clamp_box(box: Box, size: int) -> List[int]:
    x1, y1, x2, y2 = box
    return [
        max(0, int(round(x1))),
        max(0, int(round(y1))),
        min(size, int(round(x2))),
        min(size, int(round(y2))),
    ]
