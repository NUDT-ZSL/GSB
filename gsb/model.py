from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import numpy as np

from .config import GraphConfig
from .ops import (
    chunk_layer_norm_backward,
    chunk_layer_norm_forward,
    gelu_backward,
    gelu_forward,
    linear_broadcast_forward,
    masked_view_mean_backward,
    masked_view_mean_forward,
    scatter_add_backward,
    scatter_add_forward,
    weighted_ce_with_scale,
)


def _vector_norm(values: np.ndarray) -> float:
    values = np.asarray(values)
    if values.size == 0:
        return 0.0
    return float(np.sqrt(np.sum(values * values)))


def _axis_norm(values: np.ndarray, axis: int) -> np.ndarray:
    squared = np.square(values)
    axes = tuple(i for i in range(values.ndim) if i != axis)
    return np.sqrt(squared.sum(axis=axes))


@dataclass(frozen=True)
class ParameterSpec:
    name: str
    node: str
    shape: tuple[int, ...]
    role: str


@dataclass
class Batch:
    x: np.ndarray
    token_mask: np.ndarray
    view_mask: np.ndarray
    route_index: np.ndarray
    y: np.ndarray
    state: np.ndarray | None = None
    missing_geometry: np.ndarray | None = None
    missing_material: np.ndarray | None = None
    sample_id: np.ndarray | None = None

    def __len__(self) -> int:
        return int(self.x.shape[0])

    def slice(self, start: int, stop: int) -> "Batch":
        def cut(array: np.ndarray | None) -> np.ndarray | None:
            return None if array is None else array[start:stop]

        return Batch(
            x=self.x[start:stop],
            token_mask=self.token_mask[start:stop],
            view_mask=self.view_mask[start:stop],
            route_index=self.route_index[start:stop],
            y=self.y[start:stop],
            state=cut(self.state),
            missing_geometry=cut(self.missing_geometry),
            missing_material=cut(self.missing_material),
            sample_id=cut(self.sample_id),
        )

    def astype(self, dtype: np.dtype | str) -> "Batch":
        return Batch(
            x=self.x.astype(dtype, copy=False),
            token_mask=self.token_mask.astype(dtype, copy=False),
            view_mask=self.view_mask.astype(dtype, copy=False),
            route_index=self.route_index,
            y=self.y,
            state=self.state,
            missing_geometry=self.missing_geometry,
            missing_material=self.missing_material,
            sample_id=self.sample_id,
        )


@dataclass
class ForwardCache:
    x: np.ndarray
    view_mask: np.ndarray
    token_mask: np.ndarray
    route_index: np.ndarray
    token_u: np.ndarray
    reduced: np.ndarray
    reduced_counts: np.ndarray
    safe_counts: np.ndarray
    norm_cache: dict[str, np.ndarray]
    normed: np.ndarray
    tanh_inner: np.ndarray
    activated: np.ndarray
    route_weights: np.ndarray
    aggregated: np.ndarray
    flat_aggregated: np.ndarray
    logits: np.ndarray


def parameter_specs(config: GraphConfig) -> tuple[ParameterSpec, ...]:
    return (
        ParameterSpec("W_in", "linear_broadcast", (config.input_dim, config.hidden_dim), "weight"),
        ParameterSpec("b_in", "linear_broadcast", (config.hidden_dim,), "bias"),
        ParameterSpec("gamma", "chunk_norm_gelu", (config.hidden_dim,), "scale"),
        ParameterSpec("beta", "chunk_norm_gelu", (config.hidden_dim,), "shift"),
        ParameterSpec(
            "W_cls",
            "classifier",
            (config.classifier_input_dim, config.num_classes),
            "weight",
        ),
        ParameterSpec("b_cls", "classifier", (config.num_classes,), "bias"),
    )


def init_params(
    config: GraphConfig,
    seed: int = 0,
    initial: Mapping[str, np.ndarray] | None = None,
) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    dtype = np.dtype(config.dtype)
    params: dict[str, np.ndarray] = {
        "W_in": (
            rng.standard_normal((config.input_dim, config.hidden_dim))
            * np.sqrt(2.0 / config.input_dim)
        ).astype(dtype),
        "b_in": np.zeros(config.hidden_dim, dtype=dtype),
        "gamma": np.ones(config.hidden_dim, dtype=dtype),
        "beta": np.zeros(config.hidden_dim, dtype=dtype),
        "W_cls": (
            rng.standard_normal((config.classifier_input_dim, config.num_classes))
            * np.sqrt(2.0 / config.classifier_input_dim)
        ).astype(dtype),
        "b_cls": np.zeros(config.num_classes, dtype=dtype),
    }
    if initial:
        aliases = {
            "linear.weight": "W_in",
            "linear.bias": "b_in",
            "norm.weight": "gamma",
            "norm.bias": "beta",
            "classifier.weight": "W_cls",
            "classifier.bias": "b_cls",
        }
        for raw_name, value in initial.items():
            name = aliases.get(raw_name, raw_name)
            if name not in params:
                continue
            array = np.asarray(value, dtype=dtype)
            expected = params[name].shape
            if array.shape != expected:
                if name in {"b_in", "gamma", "beta", "b_cls"} and array.ndim == 2 and array.shape[0] == 1:
                    array = array[0]
                elif name == "W_in" and array.shape == expected[::-1]:
                    array = array.T
                elif name == "W_cls" and array.shape == expected[::-1]:
                    array = array.T
            if array.shape != expected:
                raise ValueError(f"initial weight {raw_name!r} has shape {array.shape}, expected {expected}")
            params[name] = array.copy()
    return params


class GraphModel:
    def __init__(self, config: GraphConfig):
        self.config = config
        self.dtype = np.dtype(config.dtype)
        self._routes = np.arange(config.num_routes, dtype=np.int64)

    def _token_valid(self, batch: Batch) -> np.ndarray:
        any_view = np.asarray(batch.view_mask).sum(axis=2) > 0
        return np.asarray(batch.token_mask).astype(bool, copy=False) & any_view

    def forward(self, params: Mapping[str, np.ndarray], batch: Batch) -> tuple[np.ndarray, ForwardCache]:
        cfg = self.config
        x = np.asarray(batch.x)
        view_mask = np.asarray(batch.view_mask, dtype=self.dtype)
        token_mask = self._token_valid(batch)
        route_index = np.asarray(batch.route_index, dtype=np.int64)
        if x.ndim != 4 or x.shape[1:] != (cfg.tokens, cfg.views, cfg.input_dim):
            raise ValueError(
                f"x must have shape [B,{cfg.tokens},{cfg.views},{cfg.input_dim}], got {x.shape}"
            )
        if view_mask.shape != x.shape[:3]:
            raise ValueError(f"view_mask shape {view_mask.shape} does not match x {x.shape}")
        if token_mask.shape != x.shape[:2]:
            raise ValueError(f"token_mask shape {token_mask.shape} does not match x {x.shape}")
        if route_index.shape != x.shape[:2]:
            raise ValueError(f"route_index shape {route_index.shape} does not match x {x.shape}")

        token_u = linear_broadcast_forward(x, params["W_in"], params["b_in"])
        reduced, counts, safe_counts = masked_view_mean_forward(token_u, view_mask)
        normed, norm_cache = chunk_layer_norm_forward(
            reduced, params["gamma"], params["beta"], cfg.norm_chunk, cfg.eps
        )
        activated, tanh_inner = gelu_forward(normed)
        activated = activated * token_mask[..., None]
        aggregated, route_weights, _ = scatter_add_forward(
            activated, route_index, token_mask, cfg.num_routes
        )
        flat_aggregated = aggregated.reshape(x.shape[0], -1)
        logits = linear_broadcast_forward(flat_aggregated, params["W_cls"], params["b_cls"])
        cache = ForwardCache(
            x=x,
            view_mask=view_mask,
            token_mask=token_mask,
            route_index=route_index,
            token_u=token_u,
            reduced=reduced,
            reduced_counts=counts,
            safe_counts=safe_counts,
            norm_cache=norm_cache,
            normed=normed,
            tanh_inner=tanh_inner,
            activated=activated,
            route_weights=route_weights,
            aggregated=aggregated,
            flat_aggregated=flat_aggregated,
            logits=logits,
        )
        return logits, cache

    def loss_and_gradients(
        self,
        params: Mapping[str, np.ndarray],
        batch: Batch,
        scale: np.ndarray | None = None,
    ) -> tuple[float, dict[str, np.ndarray], dict[str, Any]]:
        logits, cache = self.forward(params, batch)
        if scale is None:
            scale = np.full(len(batch), 1.0 / len(batch), dtype=logits.dtype)
        loss, grad_logits = weighted_ce_with_scale(logits, batch.y, scale)
        grads, diagnostics = self.backward(params, cache, grad_logits)
        return loss, grads, diagnostics

    def backward(
        self,
        params: Mapping[str, np.ndarray],
        cache: ForwardCache,
        grad_logits: np.ndarray,
    ) -> tuple[dict[str, np.ndarray], dict[str, Any]]:
        cfg = self.config
        batch_size, tokens, hidden = cache.activated.shape
        grad_flat = np.matmul(grad_logits, params["W_cls"].T)
        grad_aggregated = grad_flat.reshape(batch_size, cfg.num_routes, hidden)
        grad_activated = scatter_add_backward(grad_aggregated, cache.route_weights)
        grad_activated *= cache.token_mask[..., None]

        grad_normed = gelu_backward(grad_activated, cache.normed, cache.tanh_inner)
        grad_reduced, grad_gamma, grad_beta = chunk_layer_norm_backward(
            grad_normed, cache.norm_cache, cfg.norm_chunk
        )
        grad_token_u = masked_view_mean_backward(
            grad_reduced, cache.view_mask, cache.safe_counts
        )
        grad_token_u *= cache.token_mask[..., None, None]
        grad_w_in = np.einsum("blvd,blvh->dh", cache.x, grad_token_u, optimize=True)
        grad_b_in = grad_token_u.sum(axis=(0, 1, 2))
        grad_w_cls = np.matmul(cache.flat_aggregated.T, grad_logits)
        grad_b_cls = grad_logits.sum(axis=0)
        grads = {
            "W_in": grad_w_in,
            "b_in": grad_b_in,
            "gamma": grad_gamma,
            "beta": grad_beta,
            "W_cls": grad_w_cls,
            "b_cls": grad_b_cls,
        }

        valid_tokens = cache.token_mask & (cache.route_index >= 0)
        route_counts = np.zeros(cfg.num_routes, dtype=np.int64)
        for route in cache.route_index[valid_tokens]:
            route_counts[int(route)] += 1
        repeated = np.flatnonzero(route_counts > 1)
        present = np.flatnonzero(route_counts > 0)
        absent = np.flatnonzero(route_counts == 0)
        invalid_view = ~cache.view_mask.astype(bool)
        masked_leak = _vector_norm(grad_token_u[invalid_view]) if np.any(invalid_view) else 0.0
        route_row_norms = _axis_norm(grad_aggregated, axis=1)
        aggregated_row_norms = _axis_norm(cache.aggregated, axis=1)
        route_blocks = grad_w_cls.reshape(cfg.num_routes, hidden, cfg.num_classes)
        classifier_route_norms = _axis_norm(route_blocks, axis=0)
        diagnostics = {
            "route_counts": route_counts,
            "present_routes": present,
            "repeated_routes": repeated,
            "absent_routes": absent,
            "masked_leak_norm": masked_leak,
            "route_row_grad_norms": route_row_norms,
            "aggregated_row_norms": aggregated_row_norms,
            "classifier_route_grad_norms": classifier_route_norms,
            "node_grad_norms": {
                "linear_broadcast": _vector_norm(grad_w_in) + _vector_norm(grad_b_in),
                "chunk_norm_gelu": _vector_norm(grad_gamma) + _vector_norm(grad_beta),
                "scatter_add": _vector_norm(grad_aggregated),
                "classifier": _vector_norm(grad_w_cls) + _vector_norm(grad_b_cls),
            },
        }
        return grads, diagnostics

    def predict(self, params: Mapping[str, np.ndarray], batch: Batch) -> np.ndarray:
        logits, _ = self.forward(params, batch)
        return np.argmax(logits, axis=1)

    @staticmethod
    def empty_gradients(params: Mapping[str, np.ndarray]) -> dict[str, np.ndarray]:
        return {name: np.zeros_like(value) for name, value in params.items()}


def chunked_loss_and_gradients(
    model: GraphModel,
    params: Mapping[str, np.ndarray],
    batch: Batch,
    boundaries: list[int],
    scale: np.ndarray,
) -> tuple[float, dict[str, np.ndarray], dict[str, Any]]:
    """Accumulate exactly the same additive objective across arbitrary chunks."""
    if boundaries[0] != 0 or boundaries[-1] != len(batch):
        raise ValueError("boundaries must start at 0 and end at len(batch)")
    if any(b <= a for a, b in zip(boundaries, boundaries[1:])):
        raise ValueError("boundaries must be strictly increasing")
    grads = model.empty_gradients(params)
    total_loss = 0.0
    route_counts = np.zeros(model.config.num_routes, dtype=np.int64)
    masked_leak_sq = 0.0
    for start, stop in zip(boundaries, boundaries[1:]):
        loss, chunk_grads, diag = model.loss_and_gradients(
            params, batch.slice(start, stop), scale[start:stop]
        )
        total_loss += loss
        route_counts += diag["route_counts"]
        masked_leak_sq += diag["masked_leak_norm"] ** 2
        for name in grads:
            grads[name] += chunk_grads[name]
    diagnostics = {
        "route_counts": route_counts,
        "masked_leak_norm": float(np.sqrt(masked_leak_sq)),
    }
    return total_loss, grads, diagnostics
