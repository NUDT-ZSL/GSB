from __future__ import annotations

import math

import numpy as np

from pollen_batch.prefix import chunked_masked_prefix
from pollen_batch.segments import (
    compute_segment_counts,
    segment_count,
    segment_layout,
    segment_valid_view_counts,
    total_valid_count,
)


def test_segment_boundaries_can_fall_inside_processing_chunks() -> None:
    counts = np.arange(1, 12, dtype=np.float64)
    valid = np.array([True, True, False, True, True, True, False, True, True, True, True])
    width = 4
    expected = np.array([7.0, 19.0, 30.0])

    assert np.array_equal(compute_segment_counts(counts, valid, width), expected)
    for chunk_size in (3, 5, 7, 11):
        assert np.array_equal(
            compute_segment_counts(counts, valid, width),
            expected,
        )
        assert np.array_equal(
            chunked_masked_prefix(counts, valid, chunk_size).prefix,
            chunked_masked_prefix(counts, valid, 1).prefix,
        )


def test_tail_interval_and_zero_valid_are_explicit() -> None:
    counts = np.arange(10, dtype=np.float64)
    valid = np.zeros(10, dtype=np.bool_)
    width = 4
    segments = compute_segment_counts(counts, valid, width)
    assert segments.shape == (3,)
    assert np.array_equal(segments, np.zeros(3))
    assert segments.sum() == 0

    layout = segment_layout(10, width)
    assert layout[-1] == {
        "index": 2,
        "view_start": 8,
        "view_end": 10,
        "view_count": 2,
        "complete": False,
    }


def test_segment_sum_equals_total_valid_count() -> None:
    counts = np.array([0.0, 1.125, 2.25, 3.5, 4.0, 5.0, 6.0])
    valid = np.array([True, False, True, True, False, True, True])
    width = 3
    segments = compute_segment_counts(counts, valid, width)
    total = total_valid_count(counts, valid)
    assert math.fsum(float(value) for value in segments) == total


def test_layout_and_valid_counts() -> None:
    valid = np.array([True, False, True, True, False, True, False])
    assert segment_count(7, 3) == 3
    assert np.array_equal(segment_valid_view_counts(valid, 3), np.array([2, 2, 0]))
