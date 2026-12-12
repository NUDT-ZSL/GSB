from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .config import GraphConfig
from .model import Batch, GraphModel, chunked_loss_and_gradients, init_params
from .ops import scatter_add_backward, scatter_add_forward, weighted_ce_with_scale


def _gradcheck_batch(config: GraphConfig) -> tuple[Batch, np.ndarray]:
    rng = np.random.default_rng(123)
    batch_size = 5
    x = rng.standard_normal(
        (batch_size, config.tokens, config.views, config.input_dim)
    )
    token_mask = np.ones((batch_size, config.tokens), dtype=np.uint8)
    view_mask = np.ones((batch_size, config.tokens, config.views), dtype=np.uint8)
    route_index = np.array(
        [
            [0, 0, 1, 2, 2],
            [2, 2, 2, 1, 0],
            [3, 0, 0, 0, 1],
            [1, 3, 3, 3, 1],
            [0, 1, 1, -1, 3],
        ],
        dtype=np.int16,
    )
    y = np.array([0, 2, 3, 1, 4], dtype=np.int16)
    state = np.array([0, 1, 2, 1, 0], dtype=np.int16)
    # The boundary deliberately contains a masked row next to active rows.
    token_mask[0, 1] = 0
    token_mask[2, 3] = 0
    view_mask[1, 2, 1] = 0
    view_mask[3, 0, 2] = 0
    view_mask[4, 2, :] = 0
    x *= token_mask[:, :, None, None]
    x *= view_mask[:, :, :, None]
    batch = Batch(
        x=x,
        token_mask=token_mask,
        view_mask=view_mask,
        route_index=route_index,
        y=y,
        state=state,
        missing_geometry=np.array([0, 1, 0, 1, 1], dtype=np.uint8),
        missing_material=np.array([0, 0, 0, 0, 1], dtype=np.uint8),
    )
    scale = np.array([0.3, 0.7, 0.2, 0.9, 0.45], dtype=np.float64)
    return batch, scale


def _scalar_loss(
    model: GraphModel, params: dict[str, np.ndarray], batch: Batch, scale: np.ndarray
) -> float:
    logits, _ = model.forward(params, batch)
    loss, _ = weighted_ce_with_scale(logits, batch.y, scale)
    return loss


def _relative_error(analytic: float, numeric: float) -> tuple[float, float]:
    absolute = abs(analytic - numeric)
    if abs(numeric) < 1e-10:
        return (0.0 if absolute <= 1e-9 else math.inf), absolute
    return absolute / abs(numeric), absolute


def _run_gradient_check_core(
    config: GraphConfig,
    batch: Batch,
    params: dict[str, np.ndarray],
    scale: np.ndarray,
    coordinate_count: int = 260,
    seed: int = 45,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed + 1)
    model = GraphModel(config)
    _, analytic, diagnostics = model.loss_and_gradients(params, batch, scale)

    forced: list[tuple[str, tuple[int, ...], str]] = []
    repeated = [int(v) for v in diagnostics["repeated_routes"]]
    if repeated:
        route = repeated[0]
        for h in range(min(6, config.hidden_dim)):
            for c in range(min(3, config.num_classes)):
                flat = (route * config.hidden_dim + h) * config.num_classes + c
                forced.append(("W_cls", np.unravel_index(flat, params["W_cls"].shape), "repeated_material_index"))
    for h in range(min(8, config.hidden_dim)):
        forced.append(("b_in", (h,), "masked_boundary"))
        forced.append(("gamma", (h,), "masked_boundary"))
        forced.append(("beta", (h,), "masked_boundary"))
    for d in range(config.input_dim):
        forced.append(("W_in", (d, d % config.hidden_dim), "masked_boundary"))

    total_coords = sum(value.size for value in params.values())
    target = min(max(200, coordinate_count), total_coords)
    seen = {(name, index) for name, index, _ in forced}
    random_flat = rng.choice(total_coords, size=min(total_coords, target * 2), replace=False)
    offsets: dict[str, tuple[int, int]] = {}
    cursor = 0
    for name, value in params.items():
        offsets[name] = (cursor, cursor + value.size)
        cursor += value.size
    selections = list(forced)
    for flat in random_flat:
        name = next(n for n, (start, stop) in offsets.items() if start <= flat < stop)
        index = np.unravel_index(flat - offsets[name][0], params[name].shape)
        if (name, index) not in seen:
            selections.append((name, index, "ordinary"))
            seen.add((name, index))
        if len(selections) >= target:
            break

    checks: list[dict[str, Any]] = []
    finite_step = 1e-5
    for name, index, context in selections:
        value = float(params[name][index])
        params[name][index] = value + finite_step
        loss_plus = _scalar_loss(model, params, batch, scale)
        params[name][index] = value - finite_step
        loss_minus = _scalar_loss(model, params, batch, scale)
        params[name][index] = value
        numeric = (loss_plus - loss_minus) / (2.0 * finite_step)
        analytic_value = float(analytic[name][index])
        rel, absolute = _relative_error(analytic_value, numeric)
        checks.append(
            {
                "parameter": name,
                "index": [int(v) for v in index],
                "context": context,
                "analytic": analytic_value,
                "numeric": numeric,
                "abs_error": absolute,
                "relative_error": rel,
            }
        )

    max_rel = max(item["relative_error"] for item in checks)
    max_abs = max(item["abs_error"] for item in checks)

    full_loss, full_grads, _ = model.loss_and_gradients(params, batch, scale)
    boundaries = [0, 1, 3, len(batch)]
    chunk_loss, chunk_grads, _ = chunked_loss_and_gradients(
        model, params, batch, boundaries, scale
    )
    chunk_rel: dict[str, float] = {}
    for name in full_grads:
        denominator = max(1e-12, float(np.linalg.norm(full_grads[name])))
        chunk_rel[name] = float(np.linalg.norm(full_grads[name] - chunk_grads[name]) / denominator)

    masked_view = np.flatnonzero(batch.view_mask == 0)
    sensitivity = 0.0
    if masked_view.size:
        base = _scalar_loss(model, params, batch, scale)
        first_3d = tuple(np.unravel_index(int(masked_view[0]), batch.view_mask.shape))
        first = (*first_3d, 0)
        original = float(batch.x[first])
        batch.x[first] = original + 0.25
        moved = _scalar_loss(model, params, batch, scale)
        batch.x[first] = original
        sensitivity = abs(moved - base)

    present = np.asarray(diagnostics["present_routes"])
    absent = np.asarray(diagnostics["absent_routes"])
    absent_route_zero = True
    if absent.size:
        absent_route_zero = bool(
            np.allclose(
                diagnostics["aggregated_row_norms"][absent],
                0.0,
                atol=0.0,
                rtol=0.0,
            )
            and np.allclose(
                diagnostics["classifier_route_grad_norms"][absent],
                0.0,
                atol=0.0,
                rtol=0.0,
            )
        )

    scatter_check = _repeated_scatter_check(config, seed + 2)
    imbalanced = _imbalanced_route_check(config, seed + 3)
    result = {
        "pass": bool(
            max_rel <= 1e-4
            and max(chunk_rel.values()) <= 1e-5
            and sensitivity <= 1e-12
            and absent_route_zero
            and scatter_check["pass"]
            and imbalanced["pass"]
        ),
        "coordinate_checks": len(checks),
        "max_relative_error": max_rel,
        "max_absolute_error": max_abs,
        "tolerance": 1e-4,
        "loss_full": full_loss,
        "loss_chunked": chunk_loss,
        "chunk_loss_abs_error": abs(full_loss - chunk_loss),
        "chunk_gradient_relative_error": chunk_rel,
        "chunk_boundaries": boundaries,
        "masked_input_sensitivity": sensitivity,
        "masked_input_zero": sensitivity <= 1e-12,
        "absent_route_rows_zero": absent_route_zero,
        "present_routes": present.tolist(),
        "absent_routes": absent.tolist(),
        "repeated_routes": diagnostics["repeated_routes"].tolist(),
        "route_gradient_row_norms": diagnostics["route_row_grad_norms"].tolist(),
        "repeated_scatter": scatter_check,
        "imbalanced_route": imbalanced,
        "checks": checks,
    }
    return result


def run_gradient_check(
    config: GraphConfig | None = None,
    coordinate_count: int = 260,
    seed: int = 45,
) -> dict[str, Any]:
    config = config or GraphConfig(
        tokens=5,
        views=3,
        input_dim=6,
        hidden_dim=12,
        num_routes=5,
        num_classes=5,
        norm_chunk=4,
        dtype="float64",
    )
    if config.dtype != "float64":
        config = GraphConfig(**{**config.to_dict(), "dtype": "float64"})
    batch, scale = _gradcheck_batch(config)
    params = init_params(config, seed=seed)
    rng = np.random.default_rng(seed + 1)
    for name in ("b_in", "beta", "b_cls"):
        params[name] += rng.standard_normal(params[name].shape) * 0.05
    return _run_gradient_check_core(config, batch, params, scale, coordinate_count, seed)


def run_gradient_check_on_batch(
    config: GraphConfig,
    params: Mapping[str, np.ndarray],
    batch: Batch,
    scale: np.ndarray,
    coordinate_count: int = 260,
    seed: int = 45,
) -> dict[str, Any]:
    config64 = GraphConfig(**{**config.to_dict(), "dtype": "float64"})
    params64 = {name: np.asarray(value, dtype=np.float64).copy() for name, value in params.items()}
    batch64 = batch.astype(np.float64)
    batch64.x = np.asarray(batch64.x, dtype=np.float64).copy()
    probe_adjustments: list[str] = []
    if batch64.token_mask.shape[1] > 1:
        batch64.token_mask[0, 1] = 0
        batch64.x[0, 1] = 0.0
        valid = np.flatnonzero(batch64.route_index[0] >= 0)
        if valid.size >= 2:
            batch64.route_index[0, 1] = batch64.route_index[0, int(valid[0])]
            batch64.token_mask[0, 1] = 1
            probe_adjustments.append("repeated route inserted at [0,1]")
        if batch64.token_mask.shape[1] > 2:
            batch64.token_mask[0, 2] = 0
            batch64.x[0, 2] = 0.0
            probe_adjustments.append("masked token boundary inserted at [0,2]")
    if batch64.view_mask.shape[2] > 1:
        batch64.view_mask[0, 0, -1] = 0
        batch64.x[0, 0, -1, 0] = 0.25
        probe_adjustments.append("masked view with non-zero input inserted at [0,0,-1]")
    scale64 = np.asarray(scale, dtype=np.float64)
    result = _run_gradient_check_core(
        config64, batch64, params64, scale64, coordinate_count, seed
    )
    result["case"] = "provided_graph_initial_weights_local_batch"
    result["probe_adjustments"] = probe_adjustments
    return result


def _repeated_scatter_check(config: GraphConfig, seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    batch, tokens, hidden = 3, config.tokens, config.hidden_dim
    values = rng.standard_normal((batch, tokens, hidden))
    base = (np.arange(tokens) // 2) % max(1, min(3, config.num_routes))
    route_index = np.stack([(base + row) % max(1, min(3, config.num_routes)) for row in range(batch)]).astype(np.int16)
    token_mask = np.ones((batch, tokens), dtype=bool)
    aggregated, route_weights, _ = scatter_add_forward(
        values, route_index, token_mask, config.num_routes
    )
    explicit = np.zeros_like(aggregated)
    for b in range(batch):
        for l in range(tokens):
            route = int(route_index[b, l])
            if route >= 0:
                explicit[b, route] += values[b, l]
    forward_error = float(np.linalg.norm(aggregated - explicit) / max(1e-12, np.linalg.norm(explicit)))

    grad_aggregated = rng.standard_normal(aggregated.shape)
    grad_values = scatter_add_backward(grad_aggregated, route_weights)
    explicit_grad = np.zeros_like(values)
    for b in range(batch):
        for l in range(tokens):
            route = int(route_index[b, l])
            if route >= 0:
                explicit_grad[b, l] = grad_aggregated[b, route]
    backward_error = float(
        np.linalg.norm(grad_values - explicit_grad) / max(1e-12, np.linalg.norm(explicit_grad))
    )

    direction = rng.standard_normal(values.shape)
    eps = 1e-6
    plus, _, _ = scatter_add_forward(
        values + eps * direction, route_index, token_mask, config.num_routes
    )
    minus, _, _ = scatter_add_forward(
        values - eps * direction, route_index, token_mask, config.num_routes
    )
    numeric_directional = float(np.sum(grad_aggregated * (plus - minus)) / (2.0 * eps))
    analytic_directional = float(np.sum(grad_values * direction))
    directional_rel = abs(numeric_directional - analytic_directional) / max(
        1e-12, abs(numeric_directional)
    )
    return {
        "forward_relative_error": forward_error,
        "backward_relative_error": backward_error,
        "directional_finite_difference_relative_error": directional_rel,
        "pass": bool(max(forward_error, backward_error, directional_rel) <= 1e-4),
    }


def _imbalanced_route_check(config: GraphConfig, seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    batch = 41
    tokens = max(5, config.tokens)
    hidden = config.hidden_dim
    route_index = np.zeros((batch, tokens), dtype=np.int16)
    route_index[-1, :] = 1
    values = rng.standard_normal((batch, tokens, hidden))
    token_mask = np.ones((batch, tokens), dtype=bool)
    _, route_weights, _ = scatter_add_forward(
        values, route_index, token_mask, config.num_routes
    )
    grad_aggregated = rng.standard_normal((batch, config.num_routes, hidden))
    grad_values = scatter_add_backward(grad_aggregated, route_weights)
    aggregated_small_route = grad_aggregated[:, 1, :]
    nonzero_ratio = float(np.count_nonzero(np.abs(grad_values[:, :, :]) > 0.0) / grad_values.size)
    actual_occurrence = float(np.count_nonzero(route_index == 1) / route_index.size)
    sample_occurrence = float(np.mean((route_index == 1).any(axis=1)))
    aggregated_nonzero_fraction = float(
        np.count_nonzero(np.abs(aggregated_small_route) > 0.0) / aggregated_small_route.size
    )
    # The small route must retain at least one non-zero hidden coordinate for
    # every sample in which the route occurs.
    small_route_grad = np.abs(grad_values[route_index == 1])
    small_route_nonzero = float(np.mean(small_route_grad > 0.0))
    return {
        "max_min_ratio": float(batch - 1),
        "small_route_token_occurrence": actual_occurrence,
        "small_route_sample_occurrence": sample_occurrence,
        "small_route_nonzero_fraction": small_route_nonzero,
        "small_route_aggregated_nonzero_fraction": aggregated_nonzero_fraction,
        "all_gradient_nonzero_fraction": nonzero_ratio,
        "pass": bool(
            small_route_nonzero >= sample_occurrence
            and aggregated_nonzero_fraction >= actual_occurrence
            and batch - 1 >= 40
        ),
    }


def write_gradient_check(path: str | Path, result: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    report = run_gradient_check()
    print(json.dumps({key: value for key, value in report.items() if key != "checks"}, indent=2))
    if not report["pass"]:
        raise SystemExit(1)
