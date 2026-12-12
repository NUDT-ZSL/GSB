from __future__ import annotations

import numpy as np


_GELU_C = np.sqrt(2.0 / np.pi)
_GELU_A = 0.044715


def linear_broadcast_forward(x: np.ndarray, weight: np.ndarray, bias: np.ndarray) -> np.ndarray:
    """x[..., D] @ weight[D, H] + bias[H], with bias broadcast over leading axes."""
    return np.matmul(x, weight) + bias


def linear_broadcast_backward(
    x: np.ndarray, weight: np.ndarray, grad_out: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    grad_x = np.matmul(grad_out, weight.T)
    grad_w = np.einsum("...d,...h->dh", x, grad_out, optimize=True)
    grad_b = grad_out.sum(axis=tuple(range(grad_out.ndim - 1)))
    return grad_x, grad_w, grad_b


def masked_view_mean_forward(
    values: np.ndarray, view_mask: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """values[B,L,V,H], view_mask[B,L,V] -> reduced[B,L,H]."""
    counts = view_mask.sum(axis=2)
    safe_counts = np.maximum(counts, 1.0)
    reduced = np.einsum("blv,blvh->blh", view_mask, values, optimize=True)
    reduced /= safe_counts[..., None]
    return reduced, counts, safe_counts


def masked_view_mean_backward(
    grad_reduced: np.ndarray,
    view_mask: np.ndarray,
    safe_counts: np.ndarray,
) -> np.ndarray:
    grad_values = grad_reduced[:, :, None, :] * view_mask[..., None]
    grad_values /= safe_counts[:, :, None, None]
    return grad_values


def chunk_layer_norm_forward(
    values: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    chunk_size: int,
    eps: float,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """LayerNorm independently over each hidden-dimension chunk.

    Batch and token axes are never mixed. This keeps a sample's result invariant
    to arbitrary batch splitting.
    """
    batch, tokens, hidden = values.shape
    n_chunks = hidden // chunk_size
    x = values.reshape(batch, tokens, n_chunks, chunk_size)
    mean = x.mean(axis=-1, keepdims=True)
    centered = x - mean
    var = np.mean(centered * centered, axis=-1, keepdims=True)
    inv_std = 1.0 / np.sqrt(var + eps)
    x_hat = centered * inv_std
    out = x_hat * gamma.reshape(1, 1, n_chunks, chunk_size)
    out += beta.reshape(1, 1, n_chunks, chunk_size)
    cache = {
        "x": x,
        "x_hat": x_hat,
        "inv_std": inv_std,
        "gamma": gamma,
    }
    return out.reshape(batch, tokens, hidden), cache


def chunk_layer_norm_backward(
    grad_out: np.ndarray, cache: dict[str, np.ndarray], chunk_size: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    batch, tokens, hidden = grad_out.shape
    n_chunks = hidden // chunk_size
    dy = grad_out.reshape(batch, tokens, n_chunks, chunk_size)
    x = cache["x"]
    x_hat = cache["x_hat"]
    inv_std = cache["inv_std"]
    gamma = cache["gamma"].reshape(1, 1, n_chunks, chunk_size)

    grad_x_hat = dy * gamma
    grad_var = np.sum(
        grad_x_hat * (x - x.mean(axis=-1, keepdims=True)) * (-0.5) * inv_std**3,
        axis=-1,
        keepdims=True,
    )
    grad_mean = np.sum(-grad_x_hat * inv_std, axis=-1, keepdims=True)
    centered = x - x.mean(axis=-1, keepdims=True)
    grad_mean += grad_var * np.mean(-2.0 * centered, axis=-1, keepdims=True)
    grad_x = grad_x_hat * inv_std + grad_var * 2.0 * centered / chunk_size
    grad_x += grad_mean / chunk_size

    grad_gamma = np.sum(dy * x_hat, axis=(0, 1)).reshape(hidden)
    grad_beta = np.sum(dy, axis=(0, 1)).reshape(hidden)
    return grad_x.reshape(batch, tokens, hidden), grad_gamma, grad_beta


def gelu_forward(values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    inner = _GELU_C * (values + _GELU_A * values**3)
    tanh_inner = np.tanh(inner)
    out = 0.5 * values * (1.0 + tanh_inner)
    return out, tanh_inner


def gelu_backward(grad_out: np.ndarray, values: np.ndarray, tanh_inner: np.ndarray) -> np.ndarray:
    inner_grad = _GELU_C * (1.0 + 3.0 * _GELU_A * values**2)
    derivative = 0.5 * (1.0 + tanh_inner)
    derivative += 0.5 * values * (1.0 - tanh_inner**2) * inner_grad
    return grad_out * derivative


def scatter_add_forward(
    values: np.ndarray,
    route_index: np.ndarray,
    token_mask: np.ndarray,
    num_routes: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Aggregate values[B,L,H] into A[B,K,H] by repeated material route index."""
    batch, tokens, hidden = values.shape
    valid = token_mask.astype(bool, copy=False) & (route_index >= 0)
    safe_index = np.where(valid, route_index, 0)
    route_weights = np.zeros((batch, tokens, num_routes), dtype=values.dtype)
    arange = np.arange(num_routes, dtype=np.int64).reshape(1, 1, num_routes)
    route_weights[...] = (safe_index[..., None] == arange) * valid[..., None]
    aggregated = np.einsum("blk,blh->bkh", route_weights, values, optimize=True)
    return aggregated, route_weights, valid


def scatter_add_backward(
    grad_aggregated: np.ndarray, route_weights: np.ndarray
) -> np.ndarray:
    return np.einsum("bkh,blk->blh", grad_aggregated, route_weights, optimize=True)


def weighted_ce_with_scale(
    logits: np.ndarray,
    labels: np.ndarray,
    scale: np.ndarray,
) -> tuple[float, np.ndarray]:
    """Weighted cross entropy whose upstream gradient is already in ``scale``."""
    shifted = logits - logits.max(axis=1, keepdims=True)
    exp_shifted = np.exp(shifted)
    denom = exp_shifted.sum(axis=1, keepdims=True)
    probabilities = exp_shifted / denom
    rows = np.arange(labels.shape[0])
    nll = np.log(denom[:, 0]) - shifted[rows, labels]
    loss = float(np.sum(scale * nll))
    grad_logits = probabilities
    grad_logits[rows, labels] -= 1.0
    grad_logits *= scale[:, None]
    return loss, grad_logits
