from __future__ import annotations

from collections import deque

import numpy as np


def _extreme_filter(array: np.ndarray, size: int, minimum: bool) -> np.ndarray:
    if size <= 1:
        return np.asarray(array, dtype=np.float64).copy()
    if size % 2 == 0:
        size += 1
    radius = size // 2
    padded = np.pad(np.asarray(array, dtype=np.float64), radius, mode="edge")
    height, width = array.shape
    reduce = np.minimum if minimum else np.maximum
    vertical = padded[:height].copy()
    for offset in range(1, size):
        reduce(vertical, padded[offset : offset + height], out=vertical)
    horizontal = vertical[:, :width].copy()
    for offset in range(1, size):
        reduce(horizontal, vertical[:, offset : offset + width], out=horizontal)
    return horizontal


def grayscale_opening(array: np.ndarray, size: int) -> np.ndarray:
    """Large-window grayscale opening without an external imaging library."""

    eroded = _extreme_filter(array, size, minimum=True)
    return _extreme_filter(eroded, size, minimum=False)


def _binary_filter(mask: np.ndarray, size: int, erode: bool) -> np.ndarray:
    if size <= 1:
        return np.asarray(mask, dtype=np.bool_).copy()
    if size % 2 == 0:
        size += 1
    radius = size // 2
    value = 1.0 if erode else 0.0
    padded = np.pad(mask.astype(np.float32), radius, mode="constant", constant_values=value)
    height, width = mask.shape
    reduce = np.minimum if erode else np.maximum
    vertical = padded[:height].copy()
    for offset in range(1, size):
        reduce(vertical, padded[offset : offset + height], out=vertical)
    horizontal = vertical[:, :width].copy()
    for offset in range(1, size):
        reduce(horizontal, vertical[:, offset : offset + width], out=horizontal)
    return horizontal > 0.5


def binary_erode(mask: np.ndarray, size: int = 3) -> np.ndarray:
    return _binary_filter(mask, size, erode=True)


def binary_dilate(mask: np.ndarray, size: int = 3) -> np.ndarray:
    return _binary_filter(mask, size, erode=False)


def binary_opening(mask: np.ndarray, size: int = 3) -> np.ndarray:
    return binary_dilate(binary_erode(mask, size), size)


def binary_closing(mask: np.ndarray, size: int = 3) -> np.ndarray:
    return binary_erode(binary_dilate(mask, size), size)


def connected_components(mask: np.ndarray) -> list[np.ndarray]:
    """Return connected components as arrays of ``(row, col)`` coordinates."""

    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=np.bool_)
    components: list[np.ndarray] = []
    for row in range(height):
        for col in range(width):
            if not mask[row, col] or visited[row, col]:
                continue
            queue: deque[tuple[int, int]] = deque([(row, col)])
            visited[row, col] = True
            points: list[tuple[int, int]] = []
            while queue:
                cy, cx = queue.popleft()
                points.append((cy, cx))
                for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                    if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            components.append(np.asarray(points, dtype=np.int32))
    components.sort(key=lambda points: (-len(points), int(points[:, 1].min()), int(points[:, 0].min())))
    return components


def bbox_polygon(points: np.ndarray, width: int, height: int) -> list[tuple[int, int]]:
    ys = points[:, 0]
    xs = points[:, 1]
    x0 = max(0, int(xs.min()))
    y0 = max(0, int(ys.min()))
    x1 = min(width - 1, int(xs.max()))
    y1 = min(height - 1, int(ys.max()))
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def oriented_polygon(
    mask: np.ndarray,
    angle_rad: float,
    width: int,
    height: int,
) -> list[tuple[int, int]]:
    if not np.any(mask):
        return []
    ys, xs = np.nonzero(mask)
    xx = xs.astype(np.float64) * 2.0 / max(width - 1, 1) - 1.0
    yy = ys.astype(np.float64) * 2.0 / max(height - 1, 1) - 1.0
    axis_x = np.cos(angle_rad)
    axis_y = np.sin(angle_rad)
    normal_x = -axis_y
    normal_y = axis_x
    along = axis_x * xx + axis_y * yy
    across = normal_x * xx + normal_y * yy
    bounds = (
        float(along.min()),
        float(along.max()),
        float(across.min()),
        float(across.max()),
    )
    corners = []
    for along_value, across_value in (
        (bounds[0], bounds[2]),
        (bounds[1], bounds[2]),
        (bounds[1], bounds[3]),
        (bounds[0], bounds[3]),
    ):
        x_norm = axis_x * along_value + normal_x * across_value
        y_norm = axis_y * along_value + normal_y * across_value
        px = int(round((x_norm + 1.0) * max(width - 1, 1) / 2.0))
        py = int(round((y_norm + 1.0) * max(height - 1, 1) / 2.0))
        corners.append((max(0, min(width - 1, px)), max(0, min(height - 1, py))))
    deduplicated: list[tuple[int, int]] = []
    for point in corners:
        if point not in deduplicated:
            deduplicated.append(point)
    return deduplicated


def moving_average(values: np.ndarray, window: int = 5) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    if values.size == 0 or window <= 1:
        return values.copy()
    window = min(int(window), values.size)
    if window % 2 == 0:
        window += 1
    radius = window // 2
    padded = np.pad(values, radius, mode="edge")
    kernel = np.ones(window, dtype=np.float64) / window
    return np.convolve(padded, kernel, mode="valid")
