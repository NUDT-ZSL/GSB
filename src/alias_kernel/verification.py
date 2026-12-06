from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np

from .models import Dataset, GroupPlan, ScheduleConfig, SparseCSR


@dataclass(slots=True)
class VerificationResult:
    per_group: list[dict[str, Any]] = field(default_factory=list)
    groups_out_of_tolerance: list[str] = field(default_factory=list)
    max_relative_error: float = 0.0
    max_abs_error: float = 0.0
    first_mismatch: dict[str, Any] | None = None

    @property
    def consistent(self) -> bool:
        return not self.groups_out_of_tolerance and self.first_mismatch is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "consistent": self.consistent,
            "groups_out_of_tolerance": self.groups_out_of_tolerance,
            "max_relative_error": self.max_relative_error,
            "max_abs_error": self.max_abs_error,
            "first_mismatch": self.first_mismatch,
            "per_group": self.per_group,
        }


def dense_reference(
    features: SparseCSR, weights: np.ndarray
) -> np.ndarray:
    """Independent dense reference used only for verification."""
    return features.to_dense() @ np.asarray(weights, dtype=np.float64)


def verify_against_dense(
    dataset: Dataset,
    scores: Mapping[str, np.ndarray],
    schedule: ScheduleConfig,
) -> VerificationResult:
    result = VerificationResult()
    reference_scores: dict[str, np.ndarray] = {}
    for spec in dataset.specs:
        if spec.group_id not in scores:
            continue
        features = dataset.features.get(spec.group_id)
        weights = dataset.weights.get(spec.group_id)
        if features is None or weights is None:
            continue
        reference_scores[spec.group_id] = dense_reference(features, weights)

    first_global: dict[str, Any] | None = None
    for spec in dataset.specs:
        group_id = spec.group_id
        if group_id not in scores or group_id not in reference_scores:
            continue
        observed = np.asarray(scores[group_id], dtype=np.float64)
        expected = reference_scores[group_id]
        shape_match = observed.shape == expected.shape
        if not shape_match:
            mismatch_count = int(
                max(observed.size, expected.size)
            )
            overflow_error = float(np.finfo(np.float64).max)
            first = {
                "group_id": group_id,
                "row": 0,
                "col": 0,
                "reason": (
                    f"shape mismatch observed={observed.shape} reference="
                    f"{expected.shape}"
                ),
            }
            if first_global is None:
                first_global = first
            result.per_group.append(
                {
                    "group_id": group_id,
                    "within_tolerance": False,
                    "shape_match": False,
                    "observed_shape": list(observed.shape),
                    "reference_shape": list(expected.shape),
                    "element_count": int(expected.size),
                    "mismatch_count": mismatch_count,
                    "max_abs_error": overflow_error,
                    "max_relative_error": overflow_error,
                    "first_mismatch": first,
                }
            )
            result.max_abs_error = max(result.max_abs_error, overflow_error)
            result.max_relative_error = max(
                result.max_relative_error, overflow_error
            )
            result.groups_out_of_tolerance.append(group_id)
            continue

        absolute_error = np.abs(observed - expected)
        tiny = np.finfo(np.float64).tiny
        relative_error = absolute_error / np.maximum(np.abs(expected), tiny)
        within = absolute_error <= (
            schedule.atol + schedule.rtol * np.abs(expected)
        )
        mismatch_indices = np.argwhere(~within)
        first_local: dict[str, Any] | None = None
        if mismatch_indices.size:
            row, col = (int(value) for value in mismatch_indices[0])
            first_local = {
                "group_id": group_id,
                "row": row,
                "col": col,
                "observed": float(observed[row, col]),
                "reference": float(expected[row, col]),
                "abs_error": float(absolute_error[row, col]),
                "relative_error": float(relative_error[row, col]),
                "tolerance": float(
                    schedule.atol + schedule.rtol * abs(expected[row, col])
                ),
            }
            if first_global is None:
                first_global = first_local
            result.groups_out_of_tolerance.append(group_id)
        group_max_rel = float(relative_error.max()) if relative_error.size else 0.0
        group_max_abs = float(absolute_error.max()) if absolute_error.size else 0.0
        result.max_relative_error = max(result.max_relative_error, group_max_rel)
        result.max_abs_error = max(result.max_abs_error, group_max_abs)
        result.per_group.append(
            {
                "group_id": group_id,
                "within_tolerance": bool(within.all()),
                "shape_match": True,
                "observed_shape": list(observed.shape),
                "reference_shape": list(expected.shape),
                "element_count": int(expected.size),
                "mismatch_count": int(mismatch_indices.shape[0]),
                "max_abs_error": group_max_abs,
                "max_relative_error": group_max_rel,
                "first_mismatch": first_local,
                "tolerance_rule": "abs_error <= atol + rtol * abs(reference)",
            }
        )

    if result.groups_out_of_tolerance:
        result.groups_out_of_tolerance = list(
            dict.fromkeys(result.groups_out_of_tolerance)
        )
    result.first_mismatch = first_global
    return result


def compare_to_reference(
    dataset: Dataset,
    result_scores: Mapping[str, np.ndarray],
    schedule: ScheduleConfig,
) -> VerificationResult:
    return verify_against_dense(dataset, result_scores, schedule)
