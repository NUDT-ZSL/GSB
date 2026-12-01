from __future__ import annotations

import numpy as np

from pollen_batch.prefix import chunked_masked_prefix, serial_masked_prefix


def test_chunked_prefix_is_bitwise_identical_to_serial_reference() -> None:
    rng = np.random.default_rng(7301)
    counts = rng.random(5000) * 1_000_000.0
    valid = rng.random(5000) < 0.78
    reference = serial_masked_prefix(counts, valid)

    for chunk_size in (1, 2, 7, 31, 64, 257, 1000, 5001):
        result = chunked_masked_prefix(counts, valid, chunk_size)
        assert np.array_equal(result.prefix, reference)
        assert np.array_equal(result.prefix, reference)


def test_invalid_views_hold_previous_accumulator_and_are_skipped() -> None:
    counts = np.array([2.0, 9.0, 3.0, 7.0, 4.0], dtype=np.float64)
    valid = np.array([True, False, False, True, False])
    expected = np.array([2.0, 2.0, 2.0, 9.0, 9.0], dtype=np.float64)

    for chunk_size in (1, 2, 3, 5, 11):
        result = chunked_masked_prefix(counts, valid, chunk_size)
        assert np.array_equal(result.prefix, expected)
        assert result.invalid_views_skipped == 3


def test_all_invalid_and_empty_samples_are_defined() -> None:
    counts = np.arange(1, 11, dtype=np.float64)
    valid = np.zeros(10, dtype=np.bool_)
    result = chunked_masked_prefix(counts, valid, 4)
    assert np.array_equal(result.prefix, np.zeros(10))
    assert result.invalid_views_skipped == 10

    empty = chunked_masked_prefix(
        np.empty(0, dtype=np.float64),
        np.empty(0, dtype=np.bool_),
        64,
    )
    assert empty.prefix.shape == (0,)
    assert empty.block_count == 0
    assert empty.invalid_views_skipped == 0


def test_chunk_larger_than_sample_uses_one_legal_block() -> None:
    counts = np.array([1.0, 2.0, 3.0])
    valid = np.array([True, False, True])
    result = chunked_masked_prefix(counts, valid, 4096)
    assert result.chunk_size == 4096
    assert result.block_count == 1
    assert np.array_equal(result.prefix, np.array([1.0, 1.0, 4.0]))
