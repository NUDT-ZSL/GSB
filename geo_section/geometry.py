"""Planar geometry helpers implemented with the Python standard library."""

from __future__ import annotations

from typing import Iterable, Sequence

Point = tuple[float, float]


def polygon_signed_area(vertices: Sequence[Sequence[float]]) -> float:
    area = 0.0
    count = len(vertices)
    if count < 3:
        return 0.0
    for index, point in enumerate(vertices):
        nxt = vertices[(index + 1) % count]
        area += float(point[0]) * float(nxt[1]) - float(nxt[0]) * float(point[1])
    return area / 2.0


def polygon_area(vertices: Sequence[Sequence[float]]) -> float:
    return abs(polygon_signed_area(vertices))


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point, b: Point, p: Point, eps: float = 1e-9) -> bool:
    return (
        abs(_orientation(a, b, p)) <= eps
        and min(a[0], b[0]) - eps <= p[0] <= max(a[0], b[0]) + eps
        and min(a[1], b[1]) - eps <= p[1] <= max(a[1], b[1]) + eps
    )


def segments_intersect(a: Point, b: Point, c: Point, d: Point, eps: float = 1e-9) -> bool:
    """Return True for a proper crossing or collinear overlap."""

    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True
    if abs(o1) <= eps and _on_segment(a, b, c, eps):
        return True
    if abs(o2) <= eps and _on_segment(a, b, d, eps):
        return True
    if abs(o3) <= eps and _on_segment(c, d, a, eps):
        return True
    if abs(o4) <= eps and _on_segment(c, d, b, eps):
        return True
    return False


def is_self_intersecting(vertices: Sequence[Sequence[float]], eps: float = 1e-8) -> bool:
    count = len(vertices)
    if count < 4:
        return False
    points = [(float(p[0]), float(p[1])) for p in vertices]
    if len({(round(p[0], 10), round(p[1], 10)) for p in points}) != count:
        return True
    edges = [(points[i], points[(i + 1) % count]) for i in range(count)]
    for i in range(count):
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if segments_intersect(edges[i][0], edges[i][1], edges[j][0], edges[j][1], eps):
                return True
    return False


def point_in_polygon(point: Point, vertices: Sequence[Sequence[float]], eps: float = 1e-9) -> bool:
    """Even-odd point-in-polygon test, including points on edges."""

    x, y = point
    inside = False
    count = len(vertices)
    if count < 3:
        return False
    for index in range(count):
        x1, y1 = float(vertices[index][0]), float(vertices[index][1])
        x2, y2 = float(vertices[(index + 1) % count][0]), float(vertices[(index + 1) % count][1])
        if _on_segment((x1, y1), (x2, y2), (x, y), eps):
            return True
        if (y1 > y) != (y2 > y):
            crossing_x = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < crossing_x:
                inside = not inside
    return inside


def bounds(vertices: Iterable[Sequence[float]]) -> tuple[float, float, float, float]:
    points = list(vertices)
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


__all__ = [
    "bounds",
    "is_self_intersecting",
    "point_in_polygon",
    "polygon_area",
    "polygon_signed_area",
    "segments_intersect",
]
