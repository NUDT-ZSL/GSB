"""Shared finite-input preparation for kernel and reference paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np


@dataclass(frozen=True)
class SanitizedMatrix:
    """A finite working matrix plus provenance for invalid source cells."""

    working: np.ndarray
    invalid_mask: np.ndarray
    invalid_positions: list[dict[str, Any]]
    all_invalid_rows: list[int]


def sanitize_features(
    features: np.ndarray, config: Mapping[str, Any]
) -> SanitizedMatrix:
    """Replace non-finite cells while preserving their invalid-cell mask.

    Invalid cells are excluded from the probability distribution later. The
    working value only keeps segment ledgers finite; it has no probability
    effect because the cell is masked after the segmented reduction.
    """

    del config  # The current policy is deliberately fixed and fully reported.
    source = np.asarray(features, dtype=np.float64)
    if source.ndim != 2:
        raise ValueError("features must be a two-dimensional matrix")

    invalid_mask = ~np.isfinite(source)
    working = source.copy()
    invalid_positions: list[dict[str, Any]] = []
    all_invalid_rows: list[int] = []

    for row_index in range(source.shape[0]):
        row = source[row_index]
        finite = np.isfinite(row)
        if np.any(~finite):
            for column in np.flatnonzero(~finite):
                value = float(row[column])
                if np.isnan(value):
                    token = "NaN"
                elif value > 0:
                    token = "+Infinity"
                else:
                    token = "-Infinity"
                invalid_positions.append(
                    {
                        "row": int(row_index),
                        "column": int(column),
                        "source_value": token,
                    }
                )
        if not np.any(finite):
            working[row_index, :] = 0.0
            all_invalid_rows.append(int(row_index))
            continue

        finite_values = row[finite]
        low = float(np.min(finite_values))
        high = float(np.max(finite_values))
        replaced = row.copy()
        replaced[np.isnan(replaced)] = low
        replaced[np.isposinf(replaced)] = high
        replaced[np.isneginf(replaced)] = low
        working[row_index, :] = replaced

    return SanitizedMatrix(
        working=working,
        invalid_mask=invalid_mask,
        invalid_positions=invalid_positions,
        all_invalid_rows=all_invalid_rows,
    )
