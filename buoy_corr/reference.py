"""Independent serial per-window reference path.

This module deliberately uses neither the blocked kernels nor the batch
scheduler: each window is solved as a whole with direct NumPy/LAPACK calls.
It provides the reference correlation matrix (direct Pearson via
``np.corrcoef`` / ``np.cov``) and a reference symmetric inverse (whole-matrix
serial Cholesky + triangular solve, plus ``np.linalg.inv`` as a second
oracle).  The pipeline's blocked products are checked element-wise against
these results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class ReferenceInverse:
    inverse: np.ndarray | None
    method: str
    identity_residual: float | None
    singular: bool = False


def serial_reference_correlation(window_data: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(covariance, correlation)`` computed directly and serially."""
    x = np.asarray(window_data, dtype=float)
    covariance = np.cov(x, rowvar=False, ddof=1)
    if covariance.ndim == 0:  # single sensor edge case (not used by this dataset)
        covariance = np.array([[float(np.var(x, ddof=1))]])
    correlation = np.corrcoef(x, rowvar=False)
    if correlation.ndim == 0:
        correlation = np.array([[1.0]])
    correlation = 0.5 * (correlation + correlation.T)
    return covariance, correlation


def serial_reference_inverse(matrix: np.ndarray) -> ReferenceInverse:
    """Whole-matrix serial Cholesky inverse; fall back to pseudoinverse if singular."""
    a = np.asarray(matrix, dtype=float)
    eye = np.eye(a.shape[0], dtype=float)
    try:
        lower = np.linalg.cholesky(a)
        factor_inverse = np.linalg.solve(lower, eye)
        inverse = factor_inverse.T @ factor_inverse
        inverse = 0.5 * (inverse + inverse.T)
        residual = float(np.max(np.abs(a @ inverse - eye)))
        # Cross-check against the LAPACK general inverse.
        lapack_inverse = np.linalg.inv(a)
        oracle_err = float(np.max(np.abs(inverse - lapack_inverse)))
        return ReferenceInverse(
            inverse=inverse,
            method="serial_whole_cholesky+solve (np.linalg.inv oracle err=%.3e)" % oracle_err,
            identity_residual=residual,
            singular=False,
        )
    except np.linalg.LinAlgError:
        pinv = np.linalg.pinv(a)
        residual = float(np.max(np.abs(a @ pinv - eye)))
        return ReferenceInverse(
            inverse=pinv,
            method="np.linalg.pinv (matrix singular)",
            identity_residual=residual,
            singular=True,
        )


@dataclass
class ElementComparison:
    max_abs_error: float
    violations: list[dict[str, Any]] = field(default_factory=list)
    compared_elements: int = 0


def compare_elementwise(
    actual: np.ndarray,
    reference: np.ndarray,
    tolerance: float,
    sensor_ids: list[str] | None = None,
) -> ElementComparison:
    """Element-wise comparison with the out-of-tolerance position list."""
    actual_arr = np.asarray(actual, dtype=float)
    ref_arr = np.asarray(reference, dtype=float)
    if actual_arr.shape != ref_arr.shape:
        raise ValueError(f"比对矩阵形状不一致: {actual_arr.shape} vs {ref_arr.shape}")
    diff = np.abs(actual_arr - ref_arr)
    max_error = float(np.max(diff)) if diff.size else 0.0
    violations: list[dict[str, Any]] = []
    rows, cols = np.where(diff > tolerance)
    for i, j in zip(rows.tolist(), cols.tolist()):
        violations.append({
            "i": i,
            "j": j,
            "sensor_i": sensor_ids[i] if sensor_ids and i < len(sensor_ids) else f"S{i}",
            "sensor_j": sensor_ids[j] if sensor_ids and j < len(sensor_ids) else f"S{j}",
            "actual": float(actual_arr[i, j]),
            "reference": float(ref_arr[i, j]),
            "abs_error": float(diff[i, j]),
        })
    violations.sort(key=lambda item: item["abs_error"], reverse=True)
    return ElementComparison(
        max_abs_error=max_error,
        violations=violations,
        compared_elements=int(diff.size),
    )
