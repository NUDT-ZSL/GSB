"""Bitwise series comparison and first-divergence reporting."""

from __future__ import annotations

from typing import Any

import numpy as np


def compare_series(
    reference: np.ndarray,
    candidate: np.ndarray,
    *,
    candidate_chunk_size: int | None = None,
) -> dict[str, Any]:
    """Compare two FP64 arrays exactly.

    No epsilon or relative tolerance is applied: ``equal`` is true only when
    every element is bit-identical in value. For the first mismatch, this
    reports both values and the candidate view/block position.
    """

    ref = np.asarray(reference, dtype=np.float64)
    cand = np.asarray(candidate, dtype=np.float64)
    if ref.shape != cand.shape:
        raise ValueError("reference and candidate must have the same shape")

    equal = bool(np.array_equal(ref, cand))
    abs_diff = np.abs(cand - ref) if ref.size else np.empty(0, dtype=np.float64)
    max_abs = float(np.max(abs_diff)) if abs_diff.size else 0.0

    if ref.size:
        denominator = np.abs(ref)
        relative = np.zeros_like(abs_diff)
        nonzero_ref = denominator > 0
        relative[nonzero_ref] = abs_diff[nonzero_ref] / denominator[nonzero_ref]
        zero_ref = ~nonzero_ref
        relative[zero_ref] = np.where(
            np.abs(cand[zero_ref]) > 0,
            1.0,
            0.0,
        )
        max_rel = float(np.max(relative))
    else:
        max_rel = 0.0

    first_difference: dict[str, Any] | None = None
    if not equal:
        mismatch_indices = np.flatnonzero(ref != cand)
        if mismatch_indices.size == 0:
            mismatch_indices = np.flatnonzero(~np.isclose(ref, cand, rtol=0.0, atol=0.0))
        if mismatch_indices.size:
            index = int(mismatch_indices[0])
            first_difference = {
                "view_index": index,
                "reference": float(ref[index]),
                "candidate": float(cand[index]),
            }
            if candidate_chunk_size is not None and candidate_chunk_size > 0:
                first_difference["block_index"] = index // candidate_chunk_size
                first_difference["chunk_size"] = candidate_chunk_size

    return {
        "equal": equal,
        "element_count": int(ref.size),
        "max_abs_diff": max_abs,
        "max_rel_diff": max_rel,
        "first_difference": first_difference,
    }
