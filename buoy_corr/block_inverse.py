"""Symmetric blocked inverse built from a blocked Cholesky factor.

The Cholesky factor ``L`` is itself block-lower-triangular with triangular
diagonal blocks.  We recover ``L^{-1}`` by block forward substitution over
block columns, then form the symmetric inverse
``A^{-1} = L^{-T} L^{-1}``.  Block substitution order and per-block
solve counts are recorded in the inverse ledger.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .block_cholesky import block_edges
from .config import PipelineConfig


@dataclass
class BlockInverseResult:
    inverse: np.ndarray
    factor_inverse: np.ndarray
    identity_residual: float
    factor_residual: float
    block_logs: list[dict[str, Any]] = field(default_factory=list)


def blocked_symmetric_inverse(
    matrix: np.ndarray,
    lower: np.ndarray,
    config: PipelineConfig,
    *,
    window_id: str = "",
) -> BlockInverseResult:
    """Recover ``matrix^{-1}`` from Cholesky factor ``lower`` via block substitution."""
    a = np.asarray(matrix, dtype=float)
    l = np.asarray(lower, dtype=float)
    n = a.shape[0]
    edges = block_edges(n, config.block_size)
    block_count = len(edges) - 1
    eye = np.eye(n, dtype=float)

    linv = np.zeros((n, n), dtype=float)
    block_logs: list[dict[str, Any]] = []
    total_solves = 0

    # Solve L * X = I one block-column at a time with block forward substitution.
    for col_block in range(block_count):
        c0, c1 = edges[col_block], edges[col_block + 1]
        for row_block in range(col_block, block_count):
            r0, r1 = edges[row_block], edges[row_block + 1]
            rhs = eye[r0:r1, c0:c1].copy()
            for prior in range(col_block, row_block):
                p0, p1 = edges[prior], edges[prior + 1]
                rhs -= l[r0:r1, p0:p1] @ linv[p0:p1, c0:c1]
            # Diagonal block L[row_block, row_block] is lower triangular.
            solved = np.linalg.solve(l[r0:r1, r0:r1], rhs)
            linv[r0:r1, c0:c1] = solved
            total_solves += 1
        block_logs.append({
            "block_column": col_block,
            "target_column_range": [int(c0), int(c1 - 1)],
            "substitution_order": list(range(col_block, block_count)),
            "block_solves": int(block_count - col_block),
        })

    factor_residual = float(np.max(np.abs(l @ linv - eye)))
    inverse = linv.T @ linv
    inverse = 0.5 * (inverse + inverse.T)
    identity_residual = float(np.max(np.abs(a @ inverse - eye)))
    # Also check the opposite multiplication for symmetric safety.
    identity_residual_right = float(np.max(np.abs(inverse @ a - eye)))
    identity_residual = max(identity_residual, identity_residual_right)
    block_logs.append({
        "block_column": "final",
        "note": "A^{-1} = L^{-T} L^{-1}; symmetrized",
        "total_block_solves": total_solves,
        "factor_identity_residual": factor_residual,
        "matrix_identity_residual": identity_residual,
        "window_id": window_id,
    })
    return BlockInverseResult(
        inverse=inverse,
        factor_inverse=linv,
        identity_residual=identity_residual,
        factor_residual=factor_residual,
        block_logs=block_logs,
    )
