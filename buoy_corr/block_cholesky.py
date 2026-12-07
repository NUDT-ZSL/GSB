"""Configurable-width blocked Cholesky decomposition with block audit logs.

The matrix (sensor x sensor, typically 4-6) is partitioned into diagonal
blocks of ``block_size`` sensors.  A right-looking blocked Cholesky records,
for every block, the square-root diagonal pivots and the Schur update amount
absorbed into that diagonal block.  Non-positive pivots or negative residual
updates raise :class:`CholeskyFailure` carrying the block/pivot context; the
caller isolates the window and routes it to the regularized degradation path.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PipelineConfig


class CholeskyFailure(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: int,
        block_id: int,
        local_pivot: int | None = None,
        pivot_value: float | None = None,
        diagonal_after: list[float] | None = None,
        block_logs: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.block_id = block_id
        self.local_pivot = local_pivot
        self.pivot_value = pivot_value
        self.diagonal_after = diagonal_after or []
        self.block_logs = block_logs or []


@dataclass
class BlockCholeskyResult:
    lower: np.ndarray
    edges: list[int]
    block_logs: list[dict[str, Any]] = field(default_factory=list)
    success: bool = True


def block_edges(n: int, block_size: int) -> list[int]:
    width = max(1, int(block_size))
    return list(range(0, n, width)) + [n]


def blocked_cholesky(
    matrix: np.ndarray,
    config: PipelineConfig,
    *,
    window_id: str = "",
) -> BlockCholeskyResult:
    """Factor symmetric positive (semi-)definite ``matrix`` as ``L L^T``."""
    a = np.asarray(matrix, dtype=float)
    n = a.shape[0]
    if a.shape != (n, n):
        raise ValueError("blocked_cholesky 需要方阵")
    edges = block_edges(n, config.block_size)
    block_count = len(edges) - 1
    work = a.copy()
    lower = np.zeros((n, n), dtype=float)
    block_logs: list[dict[str, Any]] = []
    original_diag = np.diag(a).copy()
    diag_scale = max(1.0, float(np.max(np.abs(original_diag))))
    floor = float(config.chol_pivot_abs_floor)
    rel_tol = float(config.chol_pivot_rel_tol)

    for block_id in range(block_count):
        row_start, row_end = edges[block_id], edges[block_id + 1]
        diagonal_block = work[row_start:row_end, row_start:row_end]
        diag_before = np.diag(a[row_start:row_end, row_start:row_end]).copy()
        diag_after = np.diag(diagonal_block).copy()
        prior_update = diag_before - diag_after
        update_norm = float(np.linalg.norm(
            a[row_start:row_end, row_start:row_end] - diagonal_block, ord="fro"
        ))

        # Pivot gate: a non-positive or numerically vanishing diagonal means
        # the Schur complement lost positive definiteness (near singularity).
        for local_index, pivot in enumerate(diag_after):
            threshold = floor + rel_tol * max(abs(float(diag_before[local_index])), diag_scale * 1e-6)
            if not np.isfinite(pivot):
                raise CholeskyFailure(
                    f"窗口 {window_id} 块 {block_id} 主元非有限值",
                    code=3002,
                    block_id=block_id,
                    local_pivot=local_index,
                    pivot_value=float(pivot),
                    diagonal_after=[float(v) for v in diag_after],
                    block_logs=block_logs,
                )
            if pivot < 0.0:
                raise CholeskyFailure(
                    f"窗口 {window_id} 块 {block_id} 局部主元 {local_index} 为负: {pivot:.3e}",
                    code=3002,
                    block_id=block_id,
                    local_pivot=local_index,
                    pivot_value=float(pivot),
                    diagonal_after=[float(v) for v in diag_after],
                    block_logs=block_logs,
                )
            if pivot <= threshold:
                raise CholeskyFailure(
                    f"窗口 {window_id} 块 {block_id} 局部主元 {local_index} 非正/过小: "
                    f"{pivot:.3e} <= 阈值 {threshold:.3e}",
                    code=3001,
                    block_id=block_id,
                    local_pivot=local_index,
                    pivot_value=float(pivot),
                    diagonal_after=[float(v) for v in diag_after],
                    block_logs=block_logs,
                )

        try:
            lower_diag_block = np.linalg.cholesky(diagonal_block)
        except np.linalg.LinAlgError as exc:
            raise CholeskyFailure(
                f"窗口 {window_id} 块 {block_id} Cholesky 失败（更新残留负定）: {exc}",
                code=3002,
                block_id=block_id,
                diagonal_after=[float(v) for v in diag_after],
                block_logs=block_logs,
            ) from exc

        lower[row_start:row_end, row_start:row_end] = lower_diag_block
        pivot_sqrt = np.diag(lower_diag_block).copy()

        # Panel factors L[i, block] for all trailing block rows.
        panels: dict[int, np.ndarray] = {}
        for trailing_id in range(block_id + 1, block_count):
            t0, t1 = edges[trailing_id], edges[trailing_id + 1]
            panel = work[t0:t1, row_start:row_end]
            # Block Cholesky relation: panel = L[i,k] @ L[k,k]^T.
            # Transposing gives panel^T = L[k,k] @ L[i,k]^T, so solve with L[k,k].
            factor = np.linalg.solve(lower_diag_block, panel.T).T
            lower[t0:t1, row_start:row_end] = factor
            panels[trailing_id] = factor

        # Right-looking rank-block update of the remaining Schur complement.
        for i in range(block_id + 1, block_count):
            i0, i1 = edges[i], edges[i + 1]
            for j in range(block_id + 1, block_count):
                j0, j1 = edges[j], edges[j + 1]
                work[i0:i1, j0:j1] -= panels[i] @ panels[j].T

        block_logs.append({
            "block_id": block_id,
            "sensor_range": [int(row_start), int(row_end - 1)],
            "sensor_slice": [int(row_start), int(row_end)],
            "block_width": int(row_end - row_start),
            "diagonal_pivot_sqrt": [float(v) for v in pivot_sqrt],
            "diagonal_before_update": [float(v) for v in diag_before],
            "diagonal_after_update": [float(v) for v in diag_after],
            "prior_update_diagonal": [float(v) for v in prior_update],
            "schur_update_frobenius_norm": update_norm,
            "min_pivot_sqrt": float(np.min(pivot_sqrt)),
            "status": "OK",
        })

    return BlockCholeskyResult(lower=lower, edges=edges, block_logs=block_logs, success=True)


def cholesky_residual(lower: np.ndarray, matrix: np.ndarray) -> float:
    """Return ``max|A - L L^T|`` for audit."""
    reconstructed = lower @ lower.T
    return float(np.max(np.abs(matrix - reconstructed)))
