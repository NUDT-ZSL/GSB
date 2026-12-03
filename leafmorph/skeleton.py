"""NumPy-only thresholding, component cleanup and skeleton thinning."""

from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np

NEIGHBOR_OFFSETS = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)


def otsu_threshold(gray: np.ndarray) -> int:
    values = np.asarray(gray, dtype=np.uint8).ravel()
    histogram = np.bincount(values, minlength=256).astype(np.float64)
    total = float(values.size)
    if total <= 0.0:
        return 128
    levels = np.arange(256, dtype=np.float64)
    weight_background = np.cumsum(histogram)
    weight_foreground = total - weight_background
    sum_background = np.cumsum(histogram * levels)
    sum_foreground = np.cumsum(histogram * levels)[-1] - sum_background
    valid = (weight_background > 0.0) & (weight_foreground > 0.0)
    variance = np.zeros(256, dtype=np.float64)
    variance[valid] = (
        (sum_background[valid] / weight_background[valid])
        - (sum_foreground[valid] / weight_foreground[valid])
    ) ** 2 * weight_background[valid] * weight_foreground[valid]
    return int(np.argmax(variance))


def threshold_image(gray: np.ndarray, mode: str = "otsu") -> tuple[np.ndarray, int]:
    if mode != "otsu":
        raise ValueError(f"unsupported threshold mode: {mode}")
    threshold = otsu_threshold(gray)
    threshold = min(220, max(20, threshold))
    return np.asarray(gray, dtype=np.uint8) <= threshold, threshold


def neighbors_count(binary: np.ndarray) -> np.ndarray:
    mask = np.asarray(binary, dtype=np.uint8)
    padded = np.pad(mask, 1, mode="constant")
    count = np.zeros_like(mask, dtype=np.uint8)
    height, width = mask.shape
    for row_offset, column_offset in NEIGHBOR_OFFSETS:
        count += padded[
            1 + row_offset : 1 + row_offset + height,
            1 + column_offset : 1 + column_offset + width,
        ]
    return count


def connected_components(binary: np.ndarray) -> tuple[np.ndarray, int]:
    """Eight-connected component labelling with a deterministic scan order."""
    mask = np.asarray(binary, dtype=bool)
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    component_count = 0
    for start_y, start_x in zip(*np.nonzero(mask)):
        if labels[start_y, start_x] != 0:
            continue
        component_count += 1
        labels[start_y, start_x] = component_count
        queue: deque[tuple[int, int]] = deque([(int(start_y), int(start_x))])
        while queue:
            y, x = queue.popleft()
            for row_offset, column_offset in NEIGHBOR_OFFSETS:
                next_y = y + row_offset
                next_x = x + column_offset
                if (
                    0 <= next_y < height
                    and 0 <= next_x < width
                    and mask[next_y, next_x]
                    and labels[next_y, next_x] == 0
                ):
                    labels[next_y, next_x] = component_count
                    queue.append((next_y, next_x))
    return labels, component_count


def remove_small_components(binary: np.ndarray, minimum_pixels: int) -> tuple[np.ndarray, int]:
    labels, count = connected_components(binary)
    if count == 0:
        return np.zeros_like(binary, dtype=bool), 0
    areas = np.bincount(labels.ravel(), minlength=count + 1)
    keep = areas >= max(1, int(minimum_pixels))
    keep[0] = False
    cleaned = keep[labels]
    return cleaned, int(np.count_nonzero(keep))


def keep_largest_component(binary: np.ndarray) -> np.ndarray:
    labels, count = connected_components(binary)
    if count <= 1:
        return np.asarray(binary, dtype=bool)
    areas = np.bincount(labels.ravel(), minlength=count + 1)
    areas[0] = 0
    largest = int(np.argmax(areas))
    return labels == largest


def _zhang_suen_step(image: np.ndarray, step: int) -> np.ndarray:
    padded = np.pad(image, 1, mode="constant")
    p2 = padded[:-2, 1:-1]
    p3 = padded[:-2, 2:]
    p4 = padded[1:-1, 2:]
    p5 = padded[2:, 2:]
    p6 = padded[2:, 1:-1]
    p7 = padded[2:, :-2]
    p8 = padded[1:-1, :-2]
    p9 = padded[:-2, :-2]

    center = image
    neighbor_sum = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
    transitions = (
        ((p2 == 0) & (p3 == 1)).astype(np.uint8)
        + ((p3 == 0) & (p4 == 1)).astype(np.uint8)
        + ((p4 == 0) & (p5 == 1)).astype(np.uint8)
        + ((p5 == 0) & (p6 == 1)).astype(np.uint8)
        + ((p6 == 0) & (p7 == 1)).astype(np.uint8)
        + ((p7 == 0) & (p8 == 1)).astype(np.uint8)
        + ((p8 == 0) & (p9 == 1)).astype(np.uint8)
        + ((p9 == 0) & (p2 == 1)).astype(np.uint8)
    )
    common = (
        (center == 1)
        & (neighbor_sum >= 2)
        & (neighbor_sum <= 6)
        & (transitions == 1)
    )
    if step == 1:
        condition = (
            common
            & ((p2 * p4 * p6) == 0)
            & ((p4 * p6 * p8) == 0)
        )
    else:
        condition = (
            common
            & ((p2 * p4 * p8) == 0)
            & ((p2 * p6 * p8) == 0)
        )
    output = image.copy()
    output[condition] = 0
    return output


def zhang_suen_thin(binary: np.ndarray, max_iterations: int = 500) -> np.ndarray:
    image = np.asarray(binary, dtype=np.uint8).copy()
    for _ in range(max_iterations):
        first = _zhang_suen_step(image, 1)
        second = _zhang_suen_step(first, 2)
        if np.array_equal(second, image):
            break
        image = second
    return image.astype(bool)


def skeletonize(gray: np.ndarray, config: dict[str, Any]) -> dict[str, Any]:
    binary, threshold = threshold_image(gray, str(config.get("threshold_mode", "otsu")))
    cleaned, kept_components = remove_small_components(
        binary, int(config["minimum_component_pixels"])
    )
    skeleton = zhang_suen_thin(cleaned)
    skeleton = keep_largest_component(skeleton)
    return {
        "threshold": threshold,
        "foreground_pixels": int(np.count_nonzero(binary)),
        "cleaned_pixels": int(np.count_nonzero(cleaned)),
        "skeleton_pixels": int(np.count_nonzero(skeleton)),
        "kept_components": kept_components,
        "skeleton": skeleton,
    }
