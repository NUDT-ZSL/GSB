"""Small dependency-free 2-D geometry helpers used by placement checks."""

from __future__ import annotations

import math
from typing import Iterable, Sequence

Point = tuple[float, float]
Polygon = list[Point]

EPS = 1e-9


def as_point(value: Sequence[float], location: str = "") -> Point:
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 2
        or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in value)
    ):
        raise ValueError(f"{location}: expected [x, z] finite numbers")
    return float(value[0]), float(value[1])


def polygon_area(poly: Sequence[Sequence[float]]) -> float:
    if len(poly) < 3:
        return 0.0
    total = 0.0
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        total += float(p[0]) * float(q[1]) - float(q[0]) * float(p[1])
    return abs(total) * 0.5


def signed_polygon_area(poly: Sequence[Sequence[float]]) -> float:
    if len(poly) < 3:
        return 0.0
    total = 0.0
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        total += float(p[0]) * float(q[1]) - float(q[0]) * float(p[1])
    return total * 0.5


def polygon_centroid(poly: Sequence[Sequence[float]]) -> Point:
    area = signed_polygon_area(poly)
    if abs(area) <= EPS:
        n = max(1, len(poly))
        return (
            sum(float(p[0]) for p in poly) / n,
            sum(float(p[1]) for p in poly) / n,
        )
    cx = 0.0
    cz = 0.0
    for i, p in enumerate(poly):
        q = poly[(i + 1) % len(poly)]
        cross = float(p[0]) * float(q[1]) - float(q[0]) * float(p[1])
        cx += (float(p[0]) + float(q[0])) * cross
        cz += (float(p[1]) + float(q[1])) * cross
    factor = 1.0 / (6.0 * area)
    return cx * factor, cz * factor


def point_in_polygon(point: Sequence[float], poly: Sequence[Sequence[float]]) -> bool:
    x, z = float(point[0]), float(point[1])
    inside = False
    n = len(poly)
    if n < 3:
        return False
    for i in range(n):
        x1, z1 = float(poly[i][0]), float(poly[i][1])
        x2, z2 = float(poly[(i + 1) % n][0]), float(poly[(i + 1) % n][1])
        # Boundary points are considered inside so shared cell edges are stable.
        cross = (x2 - x1) * (z - z1) - (z2 - z1) * (x - x1)
        if abs(cross) <= 1e-10:
            if (
                min(x1, x2) - EPS <= x <= max(x1, x2) + EPS
                and min(z1, z2) - EPS <= z <= max(z1, z2) + EPS
            ):
                return True
        if (z1 > z) != (z2 > z):
            x_at_z = (x2 - x1) * (z - z1) / (z2 - z1) + x1
            if x < x_at_z:
                inside = not inside
    return inside


def _clip_half_plane(poly: list[Point], axis: int, bound: float, keep_greater: bool) -> list[Point]:
    if not poly:
        return []
    result: list[Point] = []
    prev = poly[-1]
    prev_inside = (prev[axis] >= bound - EPS) if keep_greater else (prev[axis] <= bound + EPS)
    for current in poly:
        cur_inside = (
            (current[axis] >= bound - EPS)
            if keep_greater
            else (current[axis] <= bound + EPS)
        )
        if cur_inside != prev_inside:
            d0 = prev[axis] - bound
            d1 = current[axis] - bound
            denom = d0 - d1
            t = 0.0 if abs(denom) <= 1e-15 else d0 / denom
            result.append(
                (
                    prev[0] + (current[0] - prev[0]) * t,
                    prev[1] + (current[1] - prev[1]) * t,
                )
            )
        if cur_inside:
            result.append(current)
        prev, prev_inside = current, cur_inside
    return result


def polygon_rectangle_intersection_area(
    poly: Sequence[Sequence[float]],
    rect: tuple[float, float, float, float],
) -> float:
    """Clip a polygon against an axis-aligned x/z rectangle and return area."""
    minx, minz, maxx, maxz = rect
    clipped: list[Point] = [(float(p[0]), float(p[1])) for p in poly]
    clipped = _clip_half_plane(clipped, 0, minx, True)
    clipped = _clip_half_plane(clipped, 0, maxx, False)
    clipped = _clip_half_plane(clipped, 1, minz, True)
    clipped = _clip_half_plane(clipped, 1, maxz, False)
    if len(clipped) < 3:
        return 0.0
    return polygon_area(clipped)


def rectangles_intersect(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (a[2] < b[0] - EPS or b[2] < a[0] - EPS or a[3] < b[1] - EPS or b[3] < a[1] - EPS)


def bbox_of_polygons(polys: Iterable[Sequence[Sequence[float]]]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    zs: list[float] = []
    for poly in polys:
        for p in poly:
            xs.append(float(p[0]))
            zs.append(float(p[1]))
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(zs), max(xs), max(zs))
