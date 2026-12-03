"""向量、平面投影与射线-多边形行程计算（仅依赖 NumPy 与标准库）。"""
from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

Vec3 = tuple[float, float, float]
Vec2 = tuple[float, float]


def as_array(v: Sequence[float]) -> np.ndarray:
    return np.asarray(v, dtype=np.float64)


def unit_vector(v: Sequence[float], eps: float = 1e-12) -> np.ndarray:
    arr = as_array(v)
    norm = float(np.linalg.norm(arr))
    if norm < eps:
        raise ValueError("零向量不能单位化")
    return arr / norm


def normalize2(x: float, y: float) -> Vec2:
    norm = math.hypot(x, y)
    if norm < 1e-12:
        raise ValueError("二维零方向")
    return (x / norm, y / norm)


def project_onto_plane(direction_w: Vec3, normal_w: Vec3 = (0.0, 0.0, 1.0)) -> np.ndarray:
    """把工件坐标系方向投影到接触面（法向 normal_w）上。"""
    d = as_array(direction_w)
    n = unit_vector(normal_w)
    return d - float(np.dot(d, n)) * n


def quad_map(quad: Sequence[Sequence[float]], s: float, t: float) -> Vec2:
    """双线性插值四边形。quad 顺序为 Q00,Q10,Q11,Q01。"""
    q = [as_array(p) for p in quad]
    p00, p10, p11, p01 = q
    bottom = (1.0 - s) * p00 + s * p10
    top = (1.0 - s) * p01 + s * p11
    p = (1.0 - t) * bottom + t * top
    return (float(p[0]), float(p[1]))


def quad_edge_vectors(quad: Sequence[Sequence[float]]) -> tuple[np.ndarray, np.ndarray]:
    """返回归一化坐标 s 方向、t 方向的完整边向量 Q10-Q00、Q01-Q00。"""
    q = [as_array(p) for p in quad]
    return q[1] - q[0], q[3] - q[0]


def ray_polygon_t(
    origin: Sequence[float],
    direction: Sequence[float],
    polygon: Sequence[Sequence[float]],
    *,
    eps: float = 1e-9,
) -> float | None:
    """射线 origin + t*direction（direction 需为单位向量）与多边形边界的最小正 t。

    起点位于多边形内部时返回穿出边界的距离；位于外部时返回首次命中距离。
    无交点返回 None。
    """
    o = as_array(origin)
    d = as_array(direction)
    best: float | None = None
    n = len(polygon)
    for i in range(n):
        a = as_array(polygon[i])
        b = as_array(polygon[(i + 1) % n])
        e = b - a
        denom = float(d[0] * e[1] - d[1] * e[0])  # cross(d, e)
        if abs(denom) < eps:
            continue
        ao = a - o
        t = float((ao[0] * e[1] - ao[1] * e[0]) / denom)  # cross(a-o, e)/cross(d,e)
        s = float((ao[0] * d[1] - ao[1] * d[0]) / denom)    # cross(a-o, d)/cross(d,e)
        if t >= -1e-6 and -1e-6 <= s <= 1.0 + 1e-6:
            t = max(0.0, t)
            if best is None or t < best:
                best = t
    return best


def point_in_polygon(point: Sequence[float], polygon: Sequence[Sequence[float]]) -> bool:
    """射线法点在多边形内（含边界）。"""
    p = as_array(point)
    inside = False
    n = len(polygon)
    for i in range(n):
        a = as_array(polygon[i])
        b = as_array(polygon[(i + 1) % n])
        if (a[1] > p[1]) != (b[1] > p[1]):
            x_cross = a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
            if p[0] < x_cross:
                inside = not inside
    return inside


def euclidean(a: Sequence[float], b: Sequence[float]) -> float:
    return float(math.hypot(a[0] - b[0], a[1] - b[1]))


def path_length(points: Iterable[Sequence[float]]) -> float:
    pts = [as_array(p) for p in points]
    total = 0.0
    for i in range(1, len(pts)):
        total += float(np.linalg.norm(pts[i] - pts[i - 1]))
    return total


def rdp_simplify(points: Sequence[Sequence[float]], epsilon: float) -> list[list[float]]:
    """Ramer-Douglas-Peucker 多边形简化（纯 Python，点集为有序轮廓）。"""
    pts = [tuple(map(float, p)) for p in points]
    if len(pts) < 3:
        return [list(p) for p in pts]

    def perpendicular_dist(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        if a == b:
            return math.hypot(p[0] - a[0], p[1] - a[1])
        dx, dy = b[0] - a[0], b[1] - a[1]
        return abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / math.hypot(dx, dy)

    keep = [False] * len(pts)
    stack: list[tuple[int, int]] = [(0, len(pts) - 1)]
    keep[0] = keep[-1] = True
    while stack:
        start, end = stack.pop()
        max_dist = -1.0
        idx = start
        for i in range(start + 1, end):
            dist = perpendicular_dist(pts[i], pts[start], pts[end])
            if dist > max_dist:
                max_dist = dist
                idx = i
        if max_dist > epsilon:
            keep[idx] = True
            stack.append((start, idx))
            stack.append((idx, end))
    return [list(pts[i]) for i in range(len(pts)) if keep[i]]


def convex_hull(points: Sequence[Sequence[float]]) -> list[list[float]]:
    """单调链凸包，返回逆时针有序顶点（去重）。"""
    pts = sorted({(float(p[0]), float(p[1])) for p in points})
    if len(pts) <= 1:
        return [list(p) for p in pts]

    def cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[tuple[float, float]] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[tuple[float, float]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    return [list(p) for p in hull]
