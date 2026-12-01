from __future__ import annotations

import numpy as np

from pollen_batch.comparison import compare_series


def test_comparison_is_exact_and_reports_first_block_position() -> None:
    reference = np.array([1.0, 2.0, 3.0, 4.0])
    candidate = np.array([1.0, 2.0, 99.0, 4.0])
    result = compare_series(reference, candidate, candidate_chunk_size=2)
    assert result["equal"] is False
    assert result["max_abs_diff"] == 96.0
    assert result["first_difference"] == {
        "view_index": 2,
        "reference": 3.0,
        "candidate": 99.0,
        "block_index": 1,
        "chunk_size": 2,
    }


def test_comparison_accepts_no_tolerance() -> None:
    reference = np.array([1.0, 2.0])
    candidate = np.array([1.0, np.nextafter(2.0, np.inf)])
    result = compare_series(reference, candidate)
    assert result["equal"] is False
    assert result["first_difference"]["view_index"] == 1
