"""Small, deterministic 2-D geometry helpers using only the standard library."""

from __future__ import annotations

import math
from typing import Iterable, Sequence

from .models import Point


EPS = 1e-9


def distance(a: Point, b: Point) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def polyline_length(points: Sequence[Point]) -> float:
    return sum(distance(points[index], points[index + 1]) for index in range(len(points) - 1))


def point_at_polyline_distance(points: Sequence[Point], mileage: float) -> tuple[Point, Point, float]:
    """Return (point, unit tangent, clamped mileage) along a polyline."""
    if len(points) < 2:
        raise ValueError("polyline requires at least two points")
    total = polyline_length(points)
    remaining = min(max(mileage, 0.0), total)
    if remaining <= EPS:
        tangent = _unit((points[1][0] - points[0][0], points[1][1] - points[0][1]))
        return points[0], tangent, 0.0
    walked = 0.0
    for index in range(len(points) - 1):
        start = points[index]
        end = points[index + 1]
        segment_length = distance(start, end)
        if segment_length <= EPS:
            continue
        if remaining <= walked + segment_length + EPS:
            ratio = min(max((remaining - walked) / segment_length, 0.0), 1.0)
            point = (
                start[0] + (end[0] - start[0]) * ratio,
                start[1] + (end[1] - start[1]) * ratio,
            )
            return point, _unit((end[0] - start[0], end[1] - start[1])), remaining
        walked += segment_length
    tangent = _unit(
        (
            points[-1][0] - points[-2][0],
            points[-1][1] - points[-2][1],
        )
    )
    return points[-1], tangent, total


def _unit(vector: Point) -> Point:
    length = math.hypot(vector[0], vector[1])
    if length <= EPS:
        return (1.0, 0.0)
    return (vector[0] / length, vector[1] / length)


def left_normal(tangent: Point) -> Point:
    return (-tangent[1], tangent[0])


def rectangle_from_local_frame(
    center: Point,
    tangent: Point,
    normal: Point,
    half_length: float,
    half_width: float,
) -> list[Point]:
    tx = tangent[0] * half_length
    ty = tangent[1] * half_length
    nx = normal[0] * half_width
    ny = normal[1] * half_width
    return [
        (center[0] - tx - nx, center[1] - ty - ny),
        (center[0] + tx - nx, center[1] + ty - ny),
        (center[0] + tx + nx, center[1] + ty + ny),
        (center[0] - tx + nx, center[1] - ty + ny),
    ]


def regular_polygon(center: Point, radius: float, vertices: int = 32) -> list[Point]:
    return [
        (
            center[0] + radius * math.cos(2.0 * math.pi * index / vertices),
            center[1] + radius * math.sin(2.0 * math.pi * index / vertices),
        )
        for index in range(vertices)
    ]


def signed_area(polygon: Sequence[Point]) -> float:
    if len(polygon) < 3:
        return 0.0
    total = 0.0
    for index, point in enumerate(polygon):
        next_point = polygon[(index + 1) % len(polygon)]
        total += point[0] * next_point[1] - next_point[0] * point[1]
    return total * 0.5


def polygon_area(polygon: Sequence[Point]) -> float:
    return abs(signed_area(polygon))


def polygon_centroid(polygon: Sequence[Point]) -> Point:
    area_signed = signed_area(polygon)
    if abs(area_signed) <= EPS:
        if not polygon:
            return (0.0, 0.0)
        return (
            sum(point[0] for point in polygon) / len(polygon),
            sum(point[1] for point in polygon) / len(polygon),
        )
    factor = 1.0 / (6.0 * area_signed)
    cx = 0.0
    cy = 0.0
    for index, point in enumerate(polygon):
        next_point = polygon[(index + 1) % len(polygon)]
        cross = point[0] * next_point[1] - next_point[0] * point[1]
        cx += (point[0] + next_point[0]) * cross
        cy += (point[1] + next_point[1]) * cross
    return (cx * factor, cy * factor)


def ensure_ccw(polygon: Sequence[Point]) -> list[Point]:
    points = list(polygon)
    if signed_area(points) < 0:
        points.reverse()
    return points


def is_convex(polygon: Sequence[Point]) -> bool:
    if len(polygon) < 3:
        return False
    direction = 0
    points = list(polygon)
    for index in range(len(points)):
        a = points[index]
        b = points[(index + 1) % len(points)]
        c = points[(index + 2) % len(points)]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) <= EPS:
            continue
        current = 1 if cross > 0 else -1
        if direction == 0:
            direction = current
        elif current != direction:
            return False
    return True


def _cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _line_intersection(a: Point, b: Point, c: Point, d: Point) -> Point:
    abx = b[0] - a[0]
    aby = b[1] - a[1]
    cdx = d[0] - c[0]
    cdy = d[1] - c[1]
    denominator = abx * cdy - aby * cdx
    if abs(denominator) <= EPS:
        return b
    t = ((c[0] - a[0]) * cdy - (c[1] - a[1]) * cdx) / denominator
    return (a[0] + t * abx, a[1] + t * aby)


def convex_polygon_intersection(subject: Sequence[Point], clip: Sequence[Point]) -> list[Point]:
    """Sutherland-Hodgman clipping; both polygons must be convex and clip CCW."""
    output = list(subject)
    clip_ccw = ensure_ccw(clip)
    if len(output) < 3 or len(clip_ccw) < 3:
        return []
    for index in range(len(clip_ccw)):
        edge_start = clip_ccw[index]
        edge_end = clip_ccw[(index + 1) % len(clip_ccw)]
        input_points = output
        output = []
        if not input_points:
            break
        previous = input_points[-1]
        previous_inside = _cross(edge_start, edge_end, previous) >= -EPS
        for current in input_points:
            current_inside = _cross(edge_start, edge_end, current) >= -EPS
            if current_inside:
                if not previous_inside:
                    output.append(_line_intersection(edge_start, edge_end, previous, current))
                output.append(current)
            elif previous_inside:
                output.append(_line_intersection(edge_start, edge_end, previous, current))
            previous = current
            previous_inside = current_inside
    return output if len(output) >= 3 else []


def union_intersection_area(
    polygons: Sequence[Sequence[Point]],
    clip: Sequence[Point] | None = None,
) -> float:
    """Area of union(polygons) intersected with clip, via inclusion-exclusion."""
    if not polygons:
        return 0.0
    total = 0.0
    count = len(polygons)
    for mask in range(1, 1 << count):
        intersection: list[Point] | None = None
        bits = 0
        for index in range(count):
            if not (mask & (1 << index)):
                continue
            bits += 1
            if intersection is None:
                intersection = list(polygons[index])
            else:
                intersection = convex_polygon_intersection(intersection, polygons[index])
            if not intersection:
                break
        if intersection is None or len(intersection) < 3:
            continue
        if clip is not None:
            intersection = convex_polygon_intersection(intersection, clip)
        if len(intersection) >= 3:
            area = polygon_area(intersection)
            total += area if bits % 2 == 1 else -area
    return max(0.0, total)


def average_point(points: Iterable[Point]) -> Point:
    values = list(points)
    if not values:
        return (0.0, 0.0)
    return (
        sum(point[0] for point in values) / len(values),
        sum(point[1] for point in values) / len(values),
    )
