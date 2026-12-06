"""Independent FP32 row-softmax reference that never uses segment ledgers."""

from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np

from .sanitize import sanitize_features


def reference_softmax_fp32(
    features: np.ndarray,
    kernel_probabilities: np.ndarray,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    """Compute row softmax elementwise in FP32 and compare with the kernel."""

    sanitized = sanitize_features(features, config)
    working = sanitized.working.astype(np.float32, copy=False)
    invalid_mask = sanitized.invalid_mask
    rows, columns = working.shape
    tolerance = config["tolerance"]
    atol = float(tolerance["absolute"])
    rtol = float(tolerance["relative"])

    reference = np.zeros((rows, columns), dtype=np.float32)
    for row_index in range(rows):
        valid = ~invalid_mask[row_index]
        if not np.any(valid):
            reference[row_index, :] = np.float32(1.0 / columns)
            continue

        row = working[row_index, :].copy()
        row_max = np.max(row[valid])
        shifted = np.zeros((columns,), dtype=np.float32)
        shifted[valid] = np.exp(
            (row[valid] - row_max).astype(np.float32),
            dtype=np.float32,
        )
        denominator = np.sum(shifted, dtype=np.float32)
        if not np.isfinite(denominator) or denominator <= np.float32(0.0):
            reference[row_index, valid] = np.float32(1.0 / np.count_nonzero(valid))
            continue
        reference[row_index, :] = shifted / denominator

    kernel = np.asarray(kernel_probabilities, dtype=np.float64)
    if kernel.shape != reference.shape:
        raise ValueError(
            f"kernel probability shape {kernel.shape} != reference shape "
            f"{reference.shape}"
        )

    abs_error = np.abs(kernel - reference.astype(np.float64))
    denominator = np.maximum(
        np.abs(reference.astype(np.float64)),
        np.abs(kernel),
    )
    denominator = np.maximum(denominator, np.finfo(np.float64).tiny)
    relative_error = abs_error / denominator
    close = np.isclose(
        kernel,
        reference.astype(np.float64),
        rtol=rtol,
        atol=atol,
        equal_nan=True,
    )
    mismatched_rows: list[dict[str, Any]] = []
    for row_index in range(rows):
        row_close = close[row_index, :]
        if np.all(row_close):
            continue
        columns_mismatched = [
            int(column) for column in np.flatnonzero(~row_close)
        ]
        first = columns_mismatched[0]
        mismatched_rows.append(
            {
                "row_index": row_index,
                "max_abs_error": float(np.max(abs_error[row_index, :])),
                "max_relative_error": float(
                    np.max(relative_error[row_index, :])
                ),
                "mismatched_columns": columns_mismatched,
                "first_mismatch": {
                    "column": first,
                    "kernel_probability": float(kernel[row_index, first]),
                    "reference_probability": float(
                        reference[row_index, first]
                    ),
                    "absolute_error": float(abs_error[row_index, first]),
                    "relative_error": float(
                        relative_error[row_index, first]
                    ),
                },
            }
        )

    finite_reference = bool(np.all(np.isfinite(reference)))
    all_close = bool(np.all(close))
    return {
        "implementation": "independent_fp32_row_softmax",
        "uses_segment_path": False,
        "probabilities": reference.astype(np.float64).tolist(),
        "all_reference_probabilities_finite": finite_reference,
        "max_absolute_error": float(np.max(abs_error)),
        "max_relative_error": float(np.max(relative_error)),
        "mismatched_time_indices": [
            int(record["row_index"]) for record in mismatched_rows
        ],
        "mismatch_count": len(mismatched_rows),
        "mismatch_details": mismatched_rows,
        "tolerance": {
            "absolute": atol,
            "relative": rtol,
        },
        "within_tolerance": all_close and finite_reference,
        "reference_probability_sums": [
            float(math.fsum(reference[row_index, :].astype(np.float64)))
            for row_index in range(rows)
        ],
    }
