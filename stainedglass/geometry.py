"""纯几何工具：多边形面积、自交校验、栅格化、共享边检测。

本模块只依赖 NumPy 与标准库，不引入任何外部几何库，便于在 WSL 本机
直接集成。坐标约定为窗口平面 ``x/y``，厚度方向由调用方在 ``z`` 轴处理。
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence

import numpy as np

EPS = 1e-9


def polygon_area(polygon: Sequence[tuple[float, float]]) -> float:
    """鞋带公式计算有向面积绝对值。"""
    n = len(polygon)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) * 0.5


def bbox(polygons: Iterable[Sequence[tuple[float, float]]]) -> tuple[float, float, float, float]:
    """多个多边形的整体包围盒 ``(minx, miny, maxx, maxy)``。"""
    min_x = math.inf
    min_y = math.inf
    max_x = -math.inf
    max_y = -math.inf
    found = False
    for polygon in polygons:
        for x, y in polygon:
            found = True
            min_x = min(min_x, x)
            min_y = min(min_y, y)
            max_x = max(max_x, x)
            max_y = max(max_y, y)
    if not found:
        raise ValueError("bbox 需要至少一个多边形")
    return min_x, min_y, max_x, max_y


def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a, b, p, eps: float = EPS) -> bool:
    if abs(_orient(a, b, p)) > eps:
        return False
    return (
        min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def segments_intersect(a, b, c, d, eps: float = EPS) -> bool:
    """判断开区间意义的线段相交（端点相接/共线重叠单独处理）。"""
    o1 = _orient(a, b, c)
    o2 = _orient(a, b, d)
    o3 = _orient(c, d, a)
    o4 = _orient(c, d, b)
    if o1 == 0.0 and _on_segment(a, b, c, eps):
        return True
    if o2 == 0.0 and _on_segment(a, b, d, eps):
        return True
    if o3 == 0.0 and _on_segment(c, d, a, eps):
        return True
    if o4 == 0.0 and _on_segment(c, d, b, eps):
        return True
    return ((o1 > 0.0) != (o2 > 0.0)) and ((o3 > 0.0) != (o4 > 0.0))


def is_simple_polygon(polygon: Sequence[tuple[float, float]], eps: float = EPS) -> bool:
    """判断多边形是否简单（无自交）。

    相邻边仅在公共顶点处相接；非相邻边若在非端点处相交，或出现共线
    重叠，均判定为自交。顶点重合的退化情形同样判为不简单。
    """
    n = len(polygon)
    if n < 3:
        return False
    pts = [(float(x), float(y)) for x, y in polygon]
    # 重复顶点属于退化/自交。
    unique = {(round(x, 10), round(y, 10)) for x, y in pts}
    if len(unique) != n:
        return False
    edges = [(pts[i], pts[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        a, b = edges[i]
        for j in range(i + 1, n):
            c, d = edges[j]
            adjacent = (j == i + 1) or (i == 0 and j == n - 1)
            if adjacent:
                shared = b if j == i + 1 else a
                other_c = c if shared is not c else d
                other_a = a if shared is not a else b
                # 相邻边在公共顶点之外出现相交即为自交。
                if _on_segment(a, b, other_c, eps) and other_c != shared:
                    return False
                if _on_segment(c, d, other_a, eps) and other_a != shared:
                    return False
                if segments_intersect(a, b, c, d, eps) and not (
                    _on_segment(a, b, shared, eps) and _on_segment(c, d, shared, eps)
                ):
                    return False
                continue
            if segments_intersect(a, b, c, d, eps):
                return False
    return True


def point_in_polygon(x: float, y: float, polygon: Sequence[tuple[float, float]]) -> bool:
    """射线法点在多边形内判定（边界点算在内）。"""
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (xi == x and yi == y) or (xj == x and yj == y):
            return True
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x_cross == x:
                return True
            if x_cross > x:
                inside = not inside
        j = i
    return inside


def grid_origin_and_shape(
    bounds: tuple[float, float, float, float], cell_size: float, pad: int = 1
) -> tuple[tuple[float, float], int, int]:
    """根据包围盒与栅格尺寸返回原点与网格行列数（四周留 ``pad`` 格）。"""
    min_x, min_y, max_x, max_y = bounds
    cols = int(math.ceil((max_x - min_x) / cell_size)) + 2 * pad
    rows = int(math.ceil((max_y - min_y) / cell_size)) + 2 * pad
    origin = (min_x - pad * cell_size, min_y - pad * cell_size)
    return origin, rows, cols


def rasterize(
    polygon: Sequence[tuple[float, float]],
    origin: tuple[float, float],
    rows: int,
    cols: int,
    cell_size: float,
) -> np.ndarray:
    """将多边形栅格化为布尔掩码，单元格中心落在多边形内即计入。"""
    min_x, min_y, max_x, max_y = bbox([polygon])
    c0 = max(0, int(math.floor((min_x - origin[0]) / cell_size)))
    c1 = min(cols, int(math.ceil((max_x - origin[0]) / cell_size)) + 1)
    r0 = max(0, int(math.floor((min_y - origin[1]) / cell_size)))
    r1 = min(rows, int(math.ceil((max_y - origin[1]) / cell_size)) + 1)
    mask = np.zeros((rows, cols), dtype=bool)
    for r in range(r0, r1):
        y = origin[1] + (r + 0.5) * cell_size
        for c in range(c0, c1):
            x = origin[0] + (c + 0.5) * cell_size
            if point_in_polygon(x, y, polygon):
                mask[r, c] = True
    return mask


def point_segment_distance(px: float, py: float, a, b) -> float:
    """点到线段的欧氏距离。"""
    ax, ay = a
    bx, by = b
    vx = bx - ax
    vy = by - ay
    wx = px - ax
    wy = py - ay
    denom = vx * vx + vy * vy
    if denom <= EPS:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    qx = ax + t * vx
    qy = ay + t * vy
    return math.hypot(px - qx, py - qy)


def _collinear_overlap(a, b, c, d, eps: float = EPS):
    """共线线段 ``ab`` 与 ``cd`` 的重叠段，无重叠返回 ``None``。"""
    if abs(_orient(a, b, c)) > eps or abs(_orient(a, b, d)) > eps:
        return None
    vec = (b[0] - a[0], b[1] - a[1])
    norm = math.hypot(*vec)
    if norm <= eps:
        return None
    ux, uy = vec[0] / norm, vec[1] / norm

    def proj(p):
        return (p[0] - a[0]) * ux + (p[1] - a[1]) * uy

    lo = max(0.0, min(proj(c), proj(d)))
    hi = min(norm, max(proj(c), proj(d)))
    if hi < lo - eps:
        return None
    lo = max(lo, 0.0)
    hi = min(hi, norm)
    if hi - lo <= eps:
        return None
    p_lo = (a[0] + ux * lo, a[1] + uy * lo)
    p_hi = (a[0] + ux * hi, a[1] + uy * hi)
    return p_lo, p_hi


def shared_seams(
    piece_polygons: dict[str, Sequence[tuple[float, float]]],
    min_length: float = 1e-6,
) -> list:
    """检测两两色片之间的共线重叠共享边。

    返回 :class:`SharedSeam` 列表；同一对色片的多条重叠段分别保留，
    由拓扑阶段负责统一的铅条占位核算。
    """
    from .models import SharedSeam

    ids = sorted(piece_polygons)
    seams: list[SharedSeam] = []
    counter = 0
    for ii in range(len(ids)):
        id_a = ids[ii]
        pa = piece_polygons[id_a]
        edges_a = [(pa[k], pa[(k + 1) % len(pa)]) for k in range(len(pa))]
        for jj in range(ii + 1, len(ids)):
            id_b = ids[jj]
            pb = piece_polygons[id_b]
            edges_b = [(pb[k], pb[(k + 1) % len(pb)]) for k in range(len(pb))]
            for a, b in edges_a:
                for c, d in edges_b:
                    overlap = _collinear_overlap(a, b, c, d)
                    if overlap is None:
                        continue
                    p_lo, p_hi = overlap
                    length = math.hypot(p_hi[0] - p_lo[0], p_hi[1] - p_lo[1])
                    if length < min_length:
                        continue
                    counter += 1
                    seams.append(
                        SharedSeam(
                            seam_id=f"S{counter:04d}",
                            piece_a=id_a,
                            piece_b=id_b,
                            segment=(p_lo, p_hi),
                            length=length,
                        )
                    )
    return seams


def merge_collinear(segments: list, eps: float = 1e-6) -> list:
    """合并同一直线上首尾相接/重叠的线段，用于汇总共享缝长度。"""
    if not segments:
        return []
    ordered = sorted(segments, key=lambda s: (round(s[0][1], 8), round(s[0][0], 8)))
    merged: list = []
    for seg in ordered:
        a, b = seg
        if not merged:
            merged.append([a, b])
            continue
        la, lb = merged[-1]
        if _collinear_overlap(la, lb, a, b, eps) is not None or point_segment_distance(a[0], a[1], la, lb) <= eps:
            vec = (lb[0] - la[0], lb[1] - la[1])
            norm = math.hypot(*vec)
            ux, uy = vec[0] / norm, vec[1] / norm

            def proj(p):
                return (p[0] - la[0]) * ux + (p[1] - la[1]) * uy

            t0 = min(0.0, proj(a), proj(b))
            t1 = max(norm, proj(a), proj(b))
            merged[-1] = (
                (la[0] + ux * t0, la[1] + uy * t0),
                (la[0] + ux * t1, la[1] + uy * t1),
            )
        else:
            merged.append([a, b])
    return [(tuple(a), tuple(b)) for a, b in merged]
