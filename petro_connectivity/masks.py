from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np

NEIGHBORS_8 = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)

NEIGHBORS_4 = ((-1, 0), (0, -1), (0, 1), (1, 0))


@dataclass
class Component:
    label: int
    pixels: list[tuple[int, int]]
    size: int
    centroid: tuple[float, float]
    bbox: tuple[int, int, int, int]


def _as_mask(mask: np.ndarray) -> np.ndarray:
    array = np.asarray(mask)
    if array.ndim != 2:
        raise ValueError("mask must be a two-dimensional array")
    return array.astype(bool, copy=False)


def _filter_along_axis(
    array: np.ndarray, size: int, axis: int, *, use_all: bool
) -> np.ndarray:
    radius = size // 2
    pad_width = [(0, 0), (0, 0)]
    pad_width[axis] = (radius, radius)
    padded = np.pad(
        array, pad_width, mode="constant", constant_values=False
    )
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, size, axis=axis
    )
    return np.all(windows, axis=-1) if use_all else np.any(windows, axis=-1)


def erode(mask: np.ndarray, se_scale: int) -> np.ndarray:
    array = _as_mask(mask)
    if se_scale < 1 or se_scale % 2 == 0:
        raise ValueError("se_scale must be a positive odd integer")
    horizontal = _filter_along_axis(array, se_scale, 1, use_all=True)
    return _filter_along_axis(horizontal, se_scale, 0, use_all=True)


def dilate(mask: np.ndarray, se_scale: int) -> np.ndarray:
    array = _as_mask(mask)
    if se_scale < 1 or se_scale % 2 == 0:
        raise ValueError("se_scale must be a positive odd integer")
    horizontal = _filter_along_axis(array, se_scale, 1, use_all=False)
    return _filter_along_axis(horizontal, se_scale, 0, use_all=False)


def opening(mask: np.ndarray, se_scale: int) -> np.ndarray:
    return dilate(erode(mask, se_scale), se_scale)


def closing(mask: np.ndarray, se_scale: int) -> np.ndarray:
    return erode(dilate(mask, se_scale), se_scale)


def label_components(
    mask: np.ndarray, connectivity: int = 8
) -> tuple[np.ndarray, list[Component]]:
    array = _as_mask(mask)
    height, width = array.shape
    labels = np.zeros((height, width), dtype=np.int32)
    offsets = NEIGHBORS_8 if connectivity == 8 else NEIGHBORS_4
    components: list[Component] = []
    next_label = 1

    for y in range(height):
        for x in range(width):
            if not array[y, x] or labels[y, x] != 0:
                continue
            stack = [(y, x)]
            labels[y, x] = next_label
            pixels: list[tuple[int, int]] = []
            while stack:
                cy, cx = stack.pop()
                pixels.append((cy, cx))
                for dy, dx in offsets:
                    ny, nx = cy + dy, cx + dx
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and array[ny, nx]
                        and labels[ny, nx] == 0
                    ):
                        labels[ny, nx] = next_label
                        stack.append((ny, nx))
            ys = [pixel[0] for pixel in pixels]
            xs = [pixel[1] for pixel in pixels]
            components.append(
                Component(
                    label=next_label,
                    pixels=pixels,
                    size=len(pixels),
                    centroid=(float(np.mean(ys)), float(np.mean(xs))),
                    bbox=(min(ys), min(xs), max(ys), max(xs)),
                )
            )
            next_label += 1
    return labels, components


def neighbor_offsets(connectivity: int = 8) -> tuple[tuple[int, int], ...]:
    return NEIGHBORS_8 if connectivity == 8 else NEIGHBORS_4


def degree_at(skeleton: np.ndarray, y: int, x: int) -> int:
    array = _as_mask(skeleton)
    height, width = array.shape
    degree = 0
    for dy, dx in NEIGHBORS_8:
        ny, nx = y + dy, x + dx
        if 0 <= ny < height and 0 <= nx < width and array[ny, nx]:
            degree += 1
    return degree


def find_endpoints(skeleton: np.ndarray) -> list[tuple[int, int]]:
    array = _as_mask(skeleton)
    height, width = array.shape
    endpoints: list[tuple[int, int]] = []
    for y, x in np.argwhere(array):
        if degree_at(array, int(y), int(x)) == 1:
            endpoints.append((int(y), int(x)))
    return endpoints


def find_branchpoints(skeleton: np.ndarray) -> list[tuple[int, int]]:
    array = _as_mask(skeleton)
    height, width = array.shape
    branchpoints: list[tuple[int, int]] = []
    for y, x in np.argwhere(array):
        if degree_at(array, int(y), int(x)) >= 3:
            branchpoints.append((int(y), int(x)))
    return branchpoints


def shortest_path(
    skeleton: np.ndarray,
    start: tuple[int, int],
    goal: tuple[int, int],
) -> list[tuple[int, int]] | None:
    """Shortest 8-connected path with orthogonal cost 1 and diagonal sqrt(2)."""
    array = _as_mask(skeleton)
    height, width = array.shape
    sy, sx = start
    gy, gx = goal
    if not (0 <= sy < height and 0 <= sx < width and array[sy, sx]):
        return None
    if not (0 <= gy < height and 0 <= gx < width and array[gy, gx]):
        return None
    if start == goal:
        return [start]

    costs = np.full((height, width), np.inf, dtype=np.float64)
    previous: dict[tuple[int, int], tuple[int, int] | None] = {}
    costs[sy, sx] = 0.0
    queue: list[tuple[float, int, int]] = [(0.0, sy, sx)]

    while queue:
        cost, y, x = heapq.heappop(queue)
        if cost != costs[y, x]:
            continue
        if (y, x) == goal:
            break
        for dy, dx in NEIGHBORS_8:
            ny, nx = y + dy, x + dx
            if not (0 <= ny < height and 0 <= nx < width and array[ny, nx]):
                continue
            step = math.sqrt(2.0) if dy != 0 and dx != 0 else 1.0
            new_cost = cost + step
            if new_cost < costs[ny, nx]:
                costs[ny, nx] = new_cost
                previous[(ny, nx)] = (y, x)
                heapq.heappush(queue, (new_cost, ny, nx))

    if not np.isfinite(costs[gy, gx]):
        return None
    path: list[tuple[int, int]] = []
    current: tuple[int, int] | None = (gy, gx)
    while current is not None:
        path.append(current)
        current = previous.get(current)
    path.reverse()
    return path


def path_length(path: Iterable[tuple[int, int]]) -> float:
    points = list(path)
    if len(points) <= 1:
        return 0.0
    total = 0.0
    for (y0, x0), (y1, x1) in zip(points, points[1:]):
        dy = abs(y1 - y0)
        dx = abs(x1 - x0)
        total += math.sqrt(2.0) if dy and dx else 1.0
    return total


def pixels_to_xy(pixels: Iterable[tuple[int, int]]) -> list[list[int]]:
    return [[int(x), int(y)] for y, x in pixels]


def xy_to_pixel(xy: Iterable[float]) -> tuple[int, int]:
    return int(round(xy[1])), int(round(xy[0]))


def point_segment_distance(
    point: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    px, py = point
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    denominator = vx * vx + vy * vy
    if denominator == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / denominator))
    qx, qy = ax + t * vx, ay + t * vy
    return math.hypot(px - qx, py - qy)


def distance_to_polyline(
    point_xy: tuple[float, float],
    polyline_xy: list[tuple[float, float]],
) -> float:
    if len(polyline_xy) == 1:
        return math.hypot(
            point_xy[0] - polyline_xy[0][0], point_xy[1] - polyline_xy[0][1]
        )
    return min(
        point_segment_distance(point_xy, a, b)
        for a, b in zip(polyline_xy, polyline_xy[1:])
    )


def sample_polyline(points_xy: list[tuple[float, float]], step: float = 0.5) -> list[tuple[float, float]]:
    if not points_xy:
        return []
    sampled = [points_xy[0]]
    for a, b in zip(points_xy, points_xy[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        count = max(1, int(math.ceil(length / step)))
        for index in range(1, count + 1):
            t = index / count
            sampled.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return sampled


def polyline_arc_lengths(
    points_xy: list[tuple[float, float]],
) -> list[float]:
    lengths = [0.0]
    for a, b in zip(points_xy, points_xy[1:]):
        lengths.append(lengths[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return lengths


def point_at_fraction(
    points_xy: list[tuple[float, float]], fraction: float
) -> tuple[float, float]:
    if not points_xy:
        raise ValueError("empty polyline")
    lengths = polyline_arc_lengths(points_xy)
    target = max(0.0, min(1.0, fraction)) * lengths[-1]
    for index in range(1, len(points_xy)):
        if target <= lengths[index] or index == len(points_xy) - 1:
            segment = lengths[index] - lengths[index - 1]
            if segment == 0:
                return points_xy[index]
            t = (target - lengths[index - 1]) / segment
            a, b = points_xy[index - 1], points_xy[index]
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
    return points_xy[-1]


def crop_to_bbox(
    array: np.ndarray, bbox: tuple[int, int, int, int], padding: int = 2
) -> tuple[np.ndarray, tuple[int, int]]:
    y0, x0, y1, x1 = bbox
    height, width = array.shape
    y0 = max(0, y0 - padding)
    x0 = max(0, x0 - padding)
    y1 = min(height - 1, y1 + padding)
    x1 = min(width - 1, x1 + padding)
    return array[y0 : y1 + 1, x0 : x1 + 1], (y0, x0)
