"""Small, dependency-free NumPy image operations used by restoration."""

from __future__ import annotations

from collections import deque

import numpy as np


def box_filter(array: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return array.astype(np.float64, copy=True)
    result = array.astype(np.float64)
    for axis in (0, 1):
        pad = [(0, 0)] * result.ndim
        pad[axis] = (radius, radius)
        padded = np.pad(result, pad, mode="edge")
        total = np.zeros_like(result)
        for offset in range(2 * radius + 1):
            total += np.take(
                padded,
                np.arange(offset, offset + result.shape[axis]),
                axis=axis,
            )
        result = total / float(2 * radius + 1)
    return result


def dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    result = np.asarray(mask, dtype=bool).copy()
    if radius <= 0:
        return result
    for _ in range(radius):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        grown = np.zeros_like(result)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                grown |= padded[
                    1 + dy : 1 + dy + result.shape[0],
                    1 + dx : 1 + dx + result.shape[1],
                ]
        result = grown
    return result


def erode(mask: np.ndarray, radius: int) -> np.ndarray:
    result = np.asarray(mask, dtype=bool).copy()
    if radius <= 0:
        return result
    for _ in range(radius):
        padded = np.pad(result, 1, mode="constant", constant_values=True)
        shrunk = np.ones_like(result)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                shrunk &= padded[
                    1 + dy : 1 + dy + result.shape[0],
                    1 + dx : 1 + dx + result.shape[1],
                ]
        result = shrunk
    return result


def boundary(mask: np.ndarray) -> np.ndarray:
    mask_bool = np.asarray(mask, dtype=bool)
    return mask_bool & ~erode(mask_bool, 1)


def connected_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    mask_bool = np.asarray(mask, dtype=bool)
    labels = np.zeros(mask_bool.shape, dtype=np.int32)
    region_id = 0
    height, width = mask_bool.shape
    for start_y, start_x in zip(*np.nonzero(mask_bool)):
        if labels[start_y, start_x] != 0:
            continue
        region_id += 1
        queue: deque[tuple[int, int]] = deque([(int(start_y), int(start_x))])
        labels[start_y, start_x] = region_id
        while queue:
            y, x = queue.popleft()
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = y + dy, x + dx
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and mask_bool[ny, nx]
                        and labels[ny, nx] == 0
                    ):
                        labels[ny, nx] = region_id
                        queue.append((ny, nx))
    return labels, region_id


def chamfer_distance(mask: np.ndarray) -> np.ndarray:
    """Approximate Euclidean distance to the True pixels of a mask."""

    mask_bool = np.asarray(mask, dtype=bool)
    distance = np.where(mask_bool, 0.0, np.inf)
    height, width = distance.shape
    diagonal = float(np.sqrt(2.0))
    for y in range(height):
        for x in range(width):
            current = distance[y, x]
            if x > 0:
                current = min(current, distance[y, x - 1] + 1.0)
            if y > 0:
                current = min(current, distance[y - 1, x] + 1.0)
                if x > 0:
                    current = min(current, distance[y - 1, x - 1] + diagonal)
                if x + 1 < width:
                    current = min(current, distance[y - 1, x + 1] + diagonal)
            distance[y, x] = current
    for y in range(height - 1, -1, -1):
        for x in range(width - 1, -1, -1):
            current = distance[y, x]
            if x + 1 < width:
                current = min(current, distance[y, x + 1] + 1.0)
            if y + 1 < height:
                current = min(current, distance[y + 1, x] + 1.0)
                if x + 1 < width:
                    current = min(current, distance[y + 1, x + 1] + diagonal)
                if x > 0:
                    current = min(current, distance[y + 1, x - 1] + diagonal)
            distance[y, x] = current
    return distance


def grayscale(array: np.ndarray) -> np.ndarray:
    array = np.asarray(array)
    if array.ndim == 2 and array.shape[-1] != 3:
        return array.astype(np.float64)
    return (
        0.2126 * array[..., 0]
        + 0.7152 * array[..., 1]
        + 0.0722 * array[..., 2]
    )


def gradient_orientation(
    gray: np.ndarray, weight: np.ndarray | None = None
) -> tuple[float, float]:
    gy, gx = np.gradient(gray.astype(np.float64))
    if weight is None:
        weight_array = np.ones_like(gray, dtype=np.float64)
    else:
        weight_array = np.asarray(weight, dtype=np.float64)
    gxx = float(np.sum(weight_array * gx * gx))
    gyy = float(np.sum(weight_array * gy * gy))
    gxy = float(np.sum(weight_array * gx * gy))
    angle = 0.5 * float(np.arctan2(2.0 * gxy, gxx - gyy))
    magnitude = float(np.sqrt((gxx - gyy) ** 2 + 4.0 * gxy**2))
    return angle, magnitude


