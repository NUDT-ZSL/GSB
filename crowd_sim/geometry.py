"""二维几何工具：向量运算、点到多边形/圆的最近点与有符号间隙。

约定：
- 多边形点序列按数学坐标（y 向上）定义；通过有符号面积统一判定顺/逆时针。
- ``clearance`` 为点到不可通行区域外边界的有符号距离：外部为正，内部为负。
- 全部运算仅依赖 NumPy，纯函数、无随机数，保证可复现。
"""

from __future__ import annotations

import numpy as np

EPS = 1.0e-9


def as_vec(point) -> np.ndarray:
    vec = np.asarray(point, dtype=float)
    if vec.shape != (2,):
        raise ValueError(f"坐标必须为长度 2 的序列，实际形状 {vec.shape}")
    if not np.isfinite(vec).all():
        raise ValueError(f"坐标包含非有限数值: {point!r}")
    return vec


def unit_vector(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm < EPS:
        return np.zeros(2, dtype=float)
    return vec / norm


def polygon_signed_area(polygon: np.ndarray) -> float:
    poly = np.asarray(polygon, dtype=float)
    if poly.ndim != 2 or poly.shape[1] != 2 or len(poly) < 3:
        raise ValueError("多边形至少需要 3 个二维顶点")
    x = poly[:, 0]
    y = poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def point_in_polygon(point: np.ndarray, polygon: np.ndarray) -> bool:
    """射线法判定点是否位于多边形内部（边界点视为内部）。"""
    point = as_vec(point)
    poly = np.asarray(polygon, dtype=float)
    px, py = point
    inside = False
    count = len(poly)
    j = count - 1
    for i in range(count):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (xi - px) * (xj - px) <= 0 and (yi - py) * (yj - py) <= 0:
            cross = (xj - xi) * (py - yi) - (yj - yi) * (px - xi)
            if abs(cross) <= EPS * max(1.0, abs(xj - xi) + abs(yj - yi)):
                return True
        if ((yi > py) != (yj > py)) and (
            px < (xj - xi) * (py - yi) / (yj - yi + EPS) + xi
        ):
            inside = not inside
        j = i
    return inside


def point_segment_closest(
    point: np.ndarray, start: np.ndarray, end: np.ndarray
) -> tuple[np.ndarray, float, np.ndarray]:
    """返回点到线段的最近点、参数 t 与由最近点指向点的单位外法向。"""
    point = as_vec(point)
    start = as_vec(start)
    end = as_vec(end)
    edge = end - start
    edge_len2 = float(edge @ edge)
    if edge_len2 < EPS:
        closest = start
    else:
        t = float(np.clip((point - start) @ edge / edge_len2, 0.0, 1.0))
        closest = start + t * edge
    outward = point - closest
    normal = unit_vector(outward)
    return closest, float(np.linalg.norm(outward)), normal


def polygon_outward_normal(
    start: np.ndarray, end: np.ndarray, polygon: np.ndarray
) -> np.ndarray:
    """根据多边形环绕方向给出边 start->end 的外侧法向。"""
    edge = as_vec(end) - as_vec(start)
    right_normal = np.array([edge[1], -edge[0]])
    right_normal = unit_vector(right_normal)
    if polygon_signed_area(polygon) >= 0:
        # 逆时针：左侧法向朝外。
        return -right_normal
    return right_normal


def point_polygon_clearance(
    point: np.ndarray, polygon: np.ndarray
) -> tuple[float, np.ndarray, np.ndarray]:
    """返回到多边形边界的有符号间隙、外法向、边界最近点。

    点在内部时间隙为负，法向取距其最近边的外法向，用于把点推出区域。
    """
    point = as_vec(point)
    poly = np.asarray(polygon, dtype=float)
    best_dist = float("inf")
    best_closest = None
    best_start = poly[0]
    best_end = poly[1]
    count = len(poly)
    for i in range(count):
        start = poly[i]
        end = poly[(i + 1) % count]
        closest, dist, _ = point_segment_closest(point, start, end)
        if dist < best_dist:
            best_dist = dist
            best_closest = closest
            best_start, best_end = start, end
    if point_in_polygon(point, poly):
        normal = polygon_outward_normal(best_start, best_end, poly)
        return -best_dist, normal, best_closest
    _, _, normal = point_segment_closest(point, best_start, best_end)
    if float(np.linalg.norm(normal)) < EPS:
        normal = polygon_outward_normal(best_start, best_end, poly)
    return best_dist, normal, best_closest


def point_circle_clearance(
    point: np.ndarray, center: np.ndarray, radius: float
) -> tuple[float, np.ndarray, np.ndarray]:
    """返回到圆障碍的有符号间隙、外法向、圆周最近点。"""
    point = as_vec(point)
    center = as_vec(center)
    delta = point - center
    dist = float(np.linalg.norm(delta))
    if dist < EPS:
        angle = np.arctan2(delta[1], delta[0])
        normal = np.array([np.cos(angle), np.sin(angle)])
        if float(np.linalg.norm(normal)) < EPS:
            normal = np.array([1.0, 0.0])
        closest = center + normal * radius
        return -float(radius), normal, closest
    normal = delta / dist
    closest = center + normal * radius
    return dist - float(radius), normal, closest
