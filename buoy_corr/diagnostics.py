"""Ill-conditioning assessment from diagonal-block condition estimates.

The trigger used by the path selector is block-native: the condition number of
each sensor diagonal block (symmetric eigenspectrum) plus the Cholesky pivot
spread.  An SVD 2-norm condition estimate is retained as an independent oracle
for the report.  The scalar ``illness_score`` is ``log10(kappa)`` with
``kappa`` the maximum of the block/pivot/SVD estimates.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from .block_cholesky import block_edges
from .config import PipelineConfig


def _symmetric_condition(block: np.ndarray, eigen_floor: float) -> tuple[float, float, float]:
    eigenvalues = np.linalg.eigvalsh(0.5 * (block + block.T))
    eig_max = float(eigenvalues[-1])
    eig_min = float(max(eigenvalues[0], 0.0))
    denominator = max(eig_min, eigen_floor)
    condition = eig_max / denominator if eig_max > 0 else math.inf
    return condition, eig_min, eig_max


def assess_condition(
    covariance: np.ndarray,
    config: PipelineConfig,
    *,
    lower: np.ndarray | None = None,
    cholesky_failed: bool = False,
    cholesky_failure_code: int | None = None,
    inverse_residual: float | None = None,
) -> dict[str, Any]:
    matrix = np.asarray(covariance, dtype=float)
    n = matrix.shape[0]
    edges = block_edges(n, config.block_size)
    eigen_floor = float(config.condition_eigen_floor)

    block_conditions: list[dict[str, Any]] = []
    block_kappa_max = 1.0
    for block_id in range(len(edges) - 1):
        r0, r1 = edges[block_id], edges[block_id + 1]
        block = matrix[r0:r1, r0:r1]
        condition, eig_min, eig_max = _symmetric_condition(block, eigen_floor)
        block_kappa_max = max(block_kappa_max, condition if math.isfinite(condition) else 1e18)
        block_conditions.append({
            "block_id": block_id,
            "sensor_range": [int(r0), int(r1 - 1)],
            "condition_estimate": condition if math.isfinite(condition) else None,
            "eigen_min": eig_min,
            "eigen_max": eig_max,
        })

    try:
        svd_values = np.linalg.svd(matrix, compute_uv=False)
        svd_max = float(svd_values[0])
        svd_min = float(max(svd_values[-1], eigen_floor))
        cond_svd = svd_max / svd_min if svd_max > 0 else math.inf
    except np.linalg.LinAlgError:
        cond_svd = math.inf

    pivot_ratio = None
    pivot_kappa = 1.0
    if lower is not None:
        pivots = np.diag(lower)
        positive = pivots[pivots > 0]
        if positive.size:
            pivot_ratio = float(positive.max() / max(positive.min(), eigen_floor))
            # Cholesky diagonal pivots are sqrt-Schur-pivots; squared spread
            # tracks the condition scale of the original matrix.
            pivot_kappa = max(1.0, pivot_ratio * pivot_ratio)

    kappa = max(
        block_kappa_max,
        pivot_kappa,
        cond_svd if math.isfinite(cond_svd) else 1e18,
    )
    illness_score = math.log10(max(kappa, 1.0))
    threshold = float(config.ill_condition_log10_threshold)
    score_flag = illness_score >= threshold
    residual_flag = bool(
        inverse_residual is not None and inverse_residual > float(config.inv_residual_tol)
    )
    ill_flag = bool(score_flag or cholesky_failed or residual_flag)

    reasons: list[str] = []
    if score_flag:
        reasons.append(f"illness_log10={illness_score:.3f} >= threshold={threshold:.3f}")
    if cholesky_failed:
        reasons.append(f"blocked_cholesky_failed_code={cholesky_failure_code}")
    if residual_flag:
        reasons.append(f"inverse_residual={inverse_residual:.3e} > tol={config.inv_residual_tol:.3e}")
    if not reasons:
        reasons.append("condition_and_residual_within_gate")

    return {
        "illness_score_log10": round(illness_score, 6),
        "threshold_log10": threshold,
        "ill_conditioned": ill_flag,
        "trigger_reasons": reasons,
        "condition_svd_estimate": cond_svd if math.isfinite(cond_svd) else None,
        "condition_diag_block_max": block_kappa_max if math.isfinite(block_kappa_max) else None,
        "cholesky_pivot_ratio": pivot_ratio,
        "diag_block_conditions": block_conditions,
        "cholesky_failed": cholesky_failed,
        "cholesky_failure_code": cholesky_failure_code,
        "inverse_residual": inverse_residual,
    }
