"""Pairwise intersection-over-union calculations.

Bounding boxes use ``(x, y, width, height)`` with a top-left origin. Boxes
whose width or height is non-positive have zero or invalid area. Such pairs
are marked invalid in an explicit boolean mask and represented as NaN in the
matrix; they never cause a division-by-zero exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np

IOU_TOLERANCE = 1e-6


@dataclass(frozen=True)
class IoUMatrix:
    category_id: int
    candidate_ids: np.ndarray
    matrix: np.ndarray
    valid: np.ndarray

    @property
    def shape(self) -> tuple[int, int]:
        return self.matrix.shape

    @property
    def invalid_pair_count(self) -> int:
        n = len(self.candidate_ids)
        return int(n * n - np.count_nonzero(self.valid))


def _boxes(box: np.ndarray) -> np.ndarray:
    array = np.asarray(box, dtype=np.float64)
    if array.shape != (4,):
        raise ValueError(f"a single box must have shape (4,), got {array.shape}")
    return array


def _areas(boxes: np.ndarray) -> np.ndarray:
    return boxes[:, 2] * boxes[:, 3]


def pairwise_iou_scalar(box_a: np.ndarray, box_b: np.ndarray) -> float:
    """Reference IoU for one pair, returning NaN for an invalid box."""

    a = _boxes(box_a)
    b = _boxes(box_b)
    area_a = float(a[2] * a[3])
    area_b = float(b[2] * b[3])
    if area_a <= 0.0 or area_b <= 0.0:
        return float("nan")

    left = max(float(a[0]), float(b[0]))
    top = max(float(a[1]), float(b[1]))
    right = min(float(a[0] + a[2]), float(b[0] + b[2]))
    bottom = min(float(a[1] + a[3]), float(b[1] + b[3]))
    intersection = max(0.0, right - left) * max(0.0, bottom - top)
    union = area_a + area_b - intersection
    if union <= 0.0:
        return float("nan")
    value = float(intersection / union)
    # Floating-point cancellation on exact copies can produce values just
    # above/below 1.0. Snap them to the mathematically valid endpoint so that
    # a threshold of exactly 1.0 remains deterministic.
    if abs(value - 1.0) <= 1e-12:
        return 1.0
    return float(min(1.0, max(0.0, value)))


def pairwise_iou_matrix(boxes: Iterable[Iterable[float]]) -> tuple[np.ndarray, np.ndarray]:
    """Return an N x N IoU matrix and its N x N validity mask.

    Invalid pairs are ``NaN`` in the matrix and ``False`` in the mask.
    """

    box_array = np.asarray(boxes, dtype=np.float64)
    if box_array.ndim != 2 or box_array.shape[1] != 4:
        raise ValueError(
            f"boxes must have shape (N, 4), got {tuple(box_array.shape)}"
        )

    count = box_array.shape[0]
    areas = _areas(box_array)
    valid_boxes = (box_array[:, 2] > 0.0) & (box_array[:, 3] > 0.0)

    x1 = box_array[:, 0]
    y1 = box_array[:, 1]
    x2 = box_array[:, 0] + box_array[:, 2]
    y2 = box_array[:, 1] + box_array[:, 3]

    left = np.maximum(x1[:, None], x1[None, :])
    top = np.maximum(y1[:, None], y1[None, :])
    right = np.minimum(x2[:, None], x2[None, :])
    bottom = np.minimum(y2[:, None], y2[None, :])
    widths = np.maximum(0.0, right - left)
    heights = np.maximum(0.0, bottom - top)
    intersections = widths * heights

    unions = areas[:, None] + areas[None, :] - intersections
    valid = valid_boxes[:, None] & valid_boxes[None, :] & (unions > 0.0)
    matrix = np.full((count, count), np.nan, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        np.divide(intersections, unions, out=matrix, where=valid)
    np.clip(matrix, 0.0, 1.0, out=matrix)
    near_one = valid & (np.abs(matrix - 1.0) <= 1e-12)
    matrix[near_one] = 1.0
    return matrix, valid


def compute_iou_matrices(
    category_ids: np.ndarray,
    candidate_ids: np.ndarray,
    boxes: np.ndarray,
) -> dict[int, IoUMatrix]:
    """Compute one dense IoU matrix per category."""

    category_array = np.asarray(category_ids, dtype=np.int64)
    id_array = np.asarray(candidate_ids, dtype=np.int64)
    box_array = np.asarray(boxes, dtype=np.float64)
    if len(category_array) != len(id_array) or len(id_array) != len(box_array):
        raise ValueError("category_ids, candidate_ids, and boxes must have equal length")

    result: dict[int, IoUMatrix] = {}
    for category_id in np.unique(category_array):
        mask = category_array == category_id
        ids_for_category = id_array[mask]
        boxes_for_category = box_array[mask]
        matrix, valid = pairwise_iou_matrix(boxes_for_category)
        result[int(category_id)] = IoUMatrix(
            category_id=int(category_id),
            candidate_ids=ids_for_category,
            matrix=matrix,
            valid=valid,
        )
    return result
