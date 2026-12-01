"""Fixed-width segment counts over valid views."""

from __future__ import annotations

import math

import numpy as np


def segment_count(length: int, width: int) -> int:
    if length < 0:
        raise ValueError("length must be non-negative")
    if width <= 0:
        raise ValueError("width must be positive")
    return (length + width - 1) // width if length else 0


def segment_layout(length: int, width: int) -> list[dict[str, int | bool]]:
    """Return field intervals, including a final partial interval when present."""

    layout: list[dict[str, int | bool]] = []
    for index in range(segment_count(length, width)):
        start = index * width
        end = min(start + width, length)
        layout.append(
            {
                "index": index,
                "view_start": start,
                "view_end": end,
                "view_count": end - start,
                "complete": (end - start) == width,
            }
        )
    return layout


def compute_segment_counts(
    counts: np.ndarray,
    valid: np.ndarray,
    width: int,
) -> np.ndarray:
    """Sum only valid counts in each fixed-width interval.

    Intervals are evaluated independently of chunk boundaries, so an interval
    may span any number of processing blocks. ``math.fsum`` is used to make the
    interval result deterministic and independent of the processing path.
    A zero-valid sample therefore has one zero-valued result per field interval
    rather than an undefined/empty result.
    """

    if counts.ndim != 1 or valid.ndim != 1 or counts.shape != valid.shape:
        raise ValueError("counts and valid must be one-dimensional arrays of equal length")
    if width <= 0:
        raise ValueError("width must be positive")

    n = counts.shape[0]
    result = np.zeros(segment_count(n, width), dtype=np.float64)
    for index in range(result.shape[0]):
        start = index * width
        end = min(start + width, n)
        values = counts[start:end][valid[start:end]]
        if values.size:
            result[index] = math.fsum(float(value) for value in values)
    return result


def segment_valid_view_counts(valid: np.ndarray, width: int) -> np.ndarray:
    n = valid.shape[0]
    result = np.zeros(segment_count(n, width), dtype=np.int64)
    for index in range(result.shape[0]):
        start = index * width
        end = min(start + width, n)
        result[index] = int(np.count_nonzero(valid[start:end]))
    return result


def total_valid_count(counts: np.ndarray, valid: np.ndarray) -> float:
    values = counts[valid]
    return math.fsum(float(value) for value in values)
