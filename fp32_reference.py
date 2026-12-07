"""Independent whole-sequence FP32 rotary/reorder reference implementation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from rope_spec import RopeConfig


@dataclass(frozen=True)
class ReferenceResult:
    query: np.ndarray
    key: np.ndarray


def _direct_cos_sin(config: RopeConfig) -> tuple[np.ndarray, np.ndarray]:
    """Compute the complete angle grid directly, without the fused operator's table."""

    pair_indices = np.arange(0, config.head_dim, 2, dtype=np.float64)
    inverse_frequencies = np.power(
        float(config.theta_base),
        -pair_indices / float(config.head_dim),
    )
    positions = np.arange(config.sequence_length, dtype=np.float64)
    angles = (positions[:, None] + float(config.position_offset)) * inverse_frequencies[None, :]
    cos = np.cos(angles).astype(np.float32)
    sin = np.sin(angles).astype(np.float32)
    return cos, sin


def _rotate_whole_head(src: np.ndarray, cos: np.ndarray, sin: np.ndarray) -> np.ndarray:
    """Rotate all positions of one head with FP32 arithmetic."""

    even = np.array(src[:, 0::2], dtype=np.float32, order="C", copy=True)
    odd = np.array(src[:, 1::2], dtype=np.float32, order="C", copy=True)
    rotated = np.empty_like(src, dtype=np.float32, order="C")
    rotated[:, 0::2] = even * cos - odd * sin
    rotated[:, 1::2] = even * sin + odd * cos
    return rotated


def reference_rope_reorder(
    q: np.ndarray,
    k: np.ndarray,
    config: RopeConfig,
) -> ReferenceResult:
    """Compute every position's rotation and write canonical C-order output."""

    if q.shape != config.shape or k.shape != config.shape:
        raise ValueError(f"expected q and k shapes {config.shape}, got {q.shape} and {k.shape}")
    if q.dtype != np.float32 or k.dtype != np.float32:
        raise TypeError("q and k must both be float32")

    cos, sin = _direct_cos_sin(config)
    out_q = np.empty(config.shape, dtype=np.float32, order="C")
    out_k = np.empty(config.shape, dtype=np.float32, order="C")

    for batch in range(config.batch_size):
        for head in range(config.num_heads):
            out_q[batch, head, :, :] = _rotate_whole_head(q[batch, head, :, :], cos, sin)
            out_k[batch, head, :, :] = _rotate_whole_head(k[batch, head, :, :], cos, sin)

    return ReferenceResult(query=out_q, key=out_k)


def compare_arrays(
    fused: np.ndarray,
    reference: np.ndarray,
    tolerance: float,
) -> dict[str, object]:
    """Compare every element and retain the location of the absolute maximum."""

    if fused.shape != reference.shape:
        raise ValueError(f"shape mismatch: fused={fused.shape}, reference={reference.shape}")
    absolute_error = np.abs(fused.astype(np.float64) - reference.astype(np.float64))
    flat_index = int(np.argmax(absolute_error))
    location = np.unravel_index(flat_index, absolute_error.shape)
    max_error = float(absolute_error[location])
    max_error_tie_count = int(
        np.count_nonzero(np.isclose(absolute_error, max_error, rtol=0.0, atol=0.0))
    )
    violations = int(np.count_nonzero(absolute_error > tolerance))
    return {
        "shape": [int(value) for value in fused.shape],
        "compared_elements": int(fused.size),
        "max_abs_error": max_error,
        "max_error_is_zero": bool(max_error == 0.0),
        "max_error_tie_count": max_error_tie_count,
        "max_error_location": {
            "batch": int(location[0]),
            "head": int(location[1]),
            "position": int(location[2]),
            "dimension": int(location[3]),
            "flat_index": flat_index,
        },
        "tolerance": float(tolerance),
        "violation_count": violations,
        "within_tolerance": violations == 0,
        "aggregation": "none; absolute maximum over every FP32 element",
    }


def full_error_report(
    fused_query: np.ndarray,
    fused_key: np.ndarray,
    reference_query: np.ndarray,
    reference_key: np.ndarray,
    tolerance: float,
) -> dict[str, object]:
    query_result = compare_arrays(fused_query, reference_query, tolerance)
    key_result = compare_arrays(fused_key, reference_key, tolerance)
    return {
        "query": query_result,
        "key": key_result,
        "all_elements_within_tolerance": bool(
            query_result["within_tolerance"] and key_result["within_tolerance"]
        ),
        "reported_metric": "maximum absolute FP32 elementwise difference",
    }
