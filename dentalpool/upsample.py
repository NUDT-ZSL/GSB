"""Bilinear-kernel upsampling of pooled window features to vertices.

Given pooled features ``P`` of shape ``(K, D)`` and a
:class:`~dentalpool.windows.BilinearWeightPlan` with per-vertex bracket
weights, the forward pass is

    U[i, d] = w_low[i] * P[idx_low[i], d] + w_high[i] * P[idx_high[i], d]

which is the two-corner bilinear interpolation along the window grid axis,
applied independently to every feature channel.  The backward pass scatters
upstream gradients back to the K pooled nodes with the same weights.
"""

from typing import Tuple

import numpy as np

from .windows import BilinearWeightPlan


def bilinear_upsample(pooled: np.ndarray, plan: BilinearWeightPlan) -> np.ndarray:
    pooled = np.asarray(pooled, dtype=np.float64)
    if pooled.ndim != 2:
        raise ValueError(f"pooled 特征必须是 (K, D) 二维数组，实际 {pooled.shape}")
    if pooled.shape[0] != plan.node_coords.shape[0]:
        raise ValueError(
            f"pooled 窗口数 {pooled.shape[0]} 与权重网格节点数 "
            f"{plan.node_coords.shape[0]} 不一致"
        )
    low = pooled[plan.idx_low]          # (N, D)
    high = pooled[plan.idx_high]        # (N, D)
    upsampled = plan.weight_low[:, None] * low + plan.weight_high[:, None] * high
    return upsampled.astype(np.float64, copy=False)


def bilinear_upsample_backward(
    upstream_grad: np.ndarray, plan: BilinearWeightPlan, n_windows: int
) -> np.ndarray:
    """Backprop through :func:`bilinear_upsample`.

    Returns ``grad_pooled (K, D)``.  Weights per vertex sum to 1 (including
    clamped boundary rows), so the layer conserves total gradient mass:
    ``sum(grad_pooled) == sum(upstream_grad)``.
    """
    grad_up = np.asarray(upstream_grad, dtype=np.float64)
    if grad_up.ndim != 2:
        raise ValueError(f"上游梯度必须是 (N, D) 二维数组，实际 {grad_up.shape}")
    n_vertices, d_dim = grad_up.shape
    if n_vertices != plan.idx_low.shape[0]:
        raise ValueError("上游梯度顶点数与权重计划不一致")
    grad_pooled = np.zeros((n_windows, d_dim), dtype=np.float64)

    low_contrib = grad_up * plan.weight_low[:, None]
    high_contrib = grad_up * plan.weight_high[:, None]
    np.add.at(grad_pooled, plan.idx_low, low_contrib)
    np.add.at(grad_pooled, plan.idx_high, high_contrib)
    return grad_pooled


def upsample_conservation(
    upstream_grad: np.ndarray, grad_pooled: np.ndarray, tol: float
) -> Tuple[bool, float]:
    """Check ``sum(gU) == sum(gP)`` for the interpolation layer."""
    residual = float(grad_pooled.sum() - upstream_grad.sum())
    scale = max(1.0, float(np.abs(upstream_grad.sum())), float(np.abs(grad_pooled.sum())))
    ok = abs(residual) <= tol * scale + tol
    return ok, residual
