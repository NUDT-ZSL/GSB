"""Block-wise reduction of window readings into covariance and correlation.

The sample rows of each window are split into configurable blocks.  A first
block pass accumulates column sums for the window mean; a second pass
accumulates the centered outer product ``G_b = sum (x-mu)(x-mu)^T`` per
block.  Every block account (id, input row range, in-block accumulated value,
rescale factors) is returned so each correlation entry is traceable to the
blocks that produced it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import PipelineConfig


@dataclass
class ReductionResult:
    covariance: np.ndarray
    correlation: np.ndarray
    mean: np.ndarray
    diag_scale: np.ndarray
    cov_scale: float
    symmetry_err: float
    ledger: dict[str, Any]


def block_reduce_covariance(
    window_data: np.ndarray,
    config: PipelineConfig,
    window_id: str,
) -> ReductionResult:
    """Accumulate ``C = sum_b G_b / (n-1)`` via sample-axis blocks."""
    x = np.asarray(window_data, dtype=float)
    n_samples, n_sensors = x.shape
    block_rows = max(1, int(config.sample_reduce_block_rows))
    edges = list(range(0, n_samples, block_rows)) + [n_samples]

    # Pass 1: block column sums -> window mean.
    block_accounts: list[dict[str, Any]] = []
    total_sum = np.zeros(n_sensors, dtype=float)
    for block_id, (row_start, row_end) in enumerate(zip(edges[:-1], edges[1:])):
        block = x[row_start:row_end, :]
        column_sums = block.sum(axis=0)
        total_sum += column_sums
        block_accounts.append({
            "block_id": block_id,
            "axis": "sample_rows",
            "input_row_range": [int(row_start), int(row_end)],
            "n_rows": int(row_end - row_start),
            "column_sums": [float(v) for v in column_sums],
        })
    mean = total_sum / n_samples

    # Pass 2: centered block outer-product accumulation.
    outer_total = np.zeros((n_sensors, n_sensors), dtype=float)
    for account, (row_start, row_end) in zip(block_accounts, zip(edges[:-1], edges[1:])):
        block = x[row_start:row_end, :]
        centered = block - mean
        g_block = centered.T @ centered
        outer_total += g_block
        account["block_accumulator"] = "G_b = sum_{r in block} (x_r - mean)(x_r - mean)^T"
        account["in_block_accumulated_value"] = g_block.tolist()
        account["block_frobenius_norm"] = float(np.linalg.norm(g_block, ord="fro"))
        account["block_trace"] = float(np.trace(g_block))

    cov_scale = 1.0 / max(n_samples - 1, 1)
    covariance = outer_total * cov_scale
    covariance = 0.5 * (covariance + covariance.T)
    symmetry_err = float(np.max(np.abs(covariance - covariance.T))) if n_sensors > 1 else 0.0

    diag = np.diag(covariance).copy()
    diag_scale = np.sqrt(np.maximum(diag, 0.0))
    if float(np.min(diag_scale)) <= config.condition_eigen_floor:
        raise ZeroVarianceError(
            f"窗口 {window_id} 存在零方差传感器，相关系数无法定义 (diag={diag.tolist()})"
        )
    correlation = covariance / np.outer(diag_scale, diag_scale)
    correlation = 0.5 * (correlation + correlation.T)

    ledger = {
        "window_id": window_id,
        "n_samples": int(n_samples),
        "n_sensors": int(n_sensors),
        "sample_reduce_block_rows": block_rows,
        "block_count": len(block_accounts),
        "window_mean": [float(v) for v in mean],
        "covariance_rescale_factor": cov_scale,
        "covariance_rescale_formula": "C = (1/(n-1)) * sum_b G_b",
        "diag_scale": [float(v) for v in diag_scale],
        "correlation_rescale_formula": "R_ij = C_ij / sqrt(C_ii * C_jj)",
        "symmetry_err": symmetry_err,
        "blocks": block_accounts,
    }
    return ReductionResult(
        covariance=covariance,
        correlation=correlation,
        mean=mean,
        diag_scale=diag_scale,
        cov_scale=cov_scale,
        symmetry_err=symmetry_err,
        ledger=ledger,
    )


class ZeroVarianceError(ValueError):
    pass


def correlation_shift(
    covariance: np.ndarray,
    regularization_lambda: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Diagonal-scaled correlation of ``C + lambda I`` for sensitivity analysis."""
    regularized = np.asarray(covariance, dtype=float) + float(regularization_lambda) * np.eye(
        covariance.shape[0]
    )
    diag_scale = np.sqrt(np.diag(regularized))
    corr = regularized / np.outer(diag_scale, diag_scale)
    return 0.5 * (corr + corr.T), regularized
