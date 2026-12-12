from __future__ import annotations

import numpy as np

from gsb.config import GraphConfig, TrainingConfig
from gsb.data import make_synthetic_dataset
from gsb.diagnostics import GradientMonitor
from gsb.gradcheck import run_gradient_check
from gsb.metrics import confusion_matrix, summarize_confusion
from gsb.model import Batch, GraphModel, chunked_loss_and_gradients, init_params, parameter_specs
from gsb.ops import scatter_add_backward, scatter_add_forward
from gsb.train import run_training


def small_config() -> GraphConfig:
    return GraphConfig(
        tokens=5,
        views=3,
        input_dim=6,
        hidden_dim=12,
        num_routes=5,
        num_classes=5,
        norm_chunk=4,
        dtype="float64",
    )


def test_numerical_gradient_reference_and_invariants() -> None:
    result = run_gradient_check(small_config(), coordinate_count=215)
    assert result["pass"]
    assert result["coordinate_checks"] >= 200
    assert result["max_relative_error"] <= 1e-4
    assert max(result["chunk_gradient_relative_error"].values()) <= 1e-5
    assert result["masked_input_zero"]
    assert result["absent_route_rows_zero"]


def test_arbitrary_chunk_boundaries_are_additive() -> None:
    config = small_config()
    rng = np.random.default_rng(3)
    batch_size = 7
    x = rng.standard_normal((batch_size, config.tokens, config.views, config.input_dim))
    view_mask = np.ones((batch_size, config.tokens, config.views))
    token_mask = np.ones((batch_size, config.tokens))
    view_mask[1, 2, 1] = 0
    token_mask[4, 3] = 0
    batch = Batch(
        x=x,
        token_mask=token_mask,
        view_mask=view_mask,
        route_index=np.array(
            [
                [0, 0, 1, 2, 2],
                [2, 2, 2, 1, 0],
                [3, 0, 0, 0, 1],
                [1, 3, 3, 3, 1],
                [0, 1, 1, -1, 3],
                [0, 2, 2, 3, 3],
                [1, 1, 2, 2, 0],
            ],
            dtype=np.int16,
        ),
        y=np.array([0, 1, 2, 3, 4, 0, 1], dtype=np.int16),
    )
    scale = rng.uniform(0.2, 1.0, size=batch_size)
    model = GraphModel(config)
    params = init_params(config, seed=4)
    _, full, _ = model.loss_and_gradients(params, batch, scale)
    for boundaries in ([0, 1, 4, 7], [0, 2, 3, 7], [0, 1, 2, 3, 4, 5, 6, 7]):
        _, chunked, _ = chunked_loss_and_gradients(model, params, batch, boundaries, scale)
        for name in full:
            denominator = max(1e-12, np.linalg.norm(full[name]))
            assert np.linalg.norm(full[name] - chunked[name]) / denominator <= 1e-5


def test_scatter_repeated_index_and_absent_rows() -> None:
    config = small_config()
    rng = np.random.default_rng(8)
    values = rng.standard_normal((2, config.tokens, config.hidden_dim))
    route = np.array(
        [[0, 0, 0, 2, 2], [1, 1, 1, 1, -1]], dtype=np.int16
    )
    mask = np.ones((2, config.tokens), dtype=bool)
    aggregated, weights, _ = scatter_add_forward(
        values, route, mask, config.num_routes
    )
    explicit = np.zeros_like(aggregated)
    for b in range(2):
        for t in range(config.tokens):
            if route[b, t] >= 0:
                explicit[b, route[b, t]] += values[b, t]
    np.testing.assert_allclose(aggregated, explicit, rtol=0.0, atol=0.0)
    grad_aggregated = rng.standard_normal(aggregated.shape)
    grad_values = scatter_add_backward(grad_aggregated, weights)
    explicit_grad = np.zeros_like(values)
    for b in range(2):
        for t in range(config.tokens):
            if route[b, t] >= 0:
                explicit_grad[b, t] = grad_aggregated[b, route[b, t]]
    np.testing.assert_allclose(grad_values, explicit_grad, rtol=0.0, atol=0.0)
    assert np.all(aggregated[:, 3] == 0.0)
    assert np.all(aggregated[:, 4] == 0.0)


def test_anomaly_attribution_distinguishes_data_and_kernel() -> None:
    config = small_config()
    batch_size = 2
    batch = Batch(
        x=np.zeros((batch_size, config.tokens, config.views, config.input_dim)),
        token_mask=np.ones((batch_size, config.tokens), dtype=np.uint8),
        view_mask=np.ones((batch_size, config.tokens, config.views), dtype=np.uint8),
        route_index=np.array(
            [[0, 1, 2, 3, 4], [0, 1, 2, 3, 4]], dtype=np.int16
        ),
        y=np.array([0, 1], dtype=np.int16),
        missing_geometry=np.array([1, 0], dtype=np.uint8),
        missing_material=np.array([0, 0], dtype=np.uint8),
    )
    params = init_params(config, seed=1)
    grads = {name: np.zeros_like(value) + 1e6 for name, value in params.items()}
    diagnostics = {
        "route_counts": np.ones(config.num_routes, dtype=np.int64),
        "masked_leak_norm": 0.0,
    }
    monitor = GradientMonitor(
        parameter_specs(config), spike_factor=2.0, num_routes=config.num_routes
    )
    monitor.scan(
        {name: np.zeros_like(value) for name, value in params.items()},
        batch,
        diagnostics,
    )
    health = monitor.scan(grads, batch, diagnostics)
    data_causes = {item["cause"] for item in health.anomalies}
    assert "data_missing_geometry_view" in data_causes
    assert all(item["node"] for item in health.anomalies)
    assert all(item["location"] in {"masked", "repeated_index", "ordinary"} for item in health.anomalies)

    monitor = GradientMonitor(
        parameter_specs(config), spike_factor=2.0, num_routes=config.num_routes
    )
    kernel_diag = {
        "route_counts": np.ones(config.num_routes, dtype=np.int64),
        "masked_leak_norm": 1e-3,
    }
    monitor.scan(
        {name: np.zeros_like(value) for name, value in params.items()},
        batch,
        kernel_diag,
    )
    health = monitor.scan(grads, batch, kernel_diag)
    assert any(item["cause"] == "kernel_mask_boundary_leak" for item in health.anomalies)
    assert any(item["location"] == "masked" for item in health.anomalies)


def test_small_training_run_passes_metric_floor(tmp_path) -> None:
    graph = GraphConfig()
    train_cfg = TrainingConfig(steps=25, batch_size=128, chunk_size=32, eval_every=25)
    train_data, val_data, stats = make_synthetic_dataset(
        graph, total_samples=4000, val_fraction=0.2, seed=11
    )
    summary = run_training(
        graph,
        train_cfg,
        train_data,
        val_data,
        tmp_path,
        dataset_stats=stats,
        do_gradient_check=False,
    )
    assert summary["metrics_pass"]
    assert summary["resource_pass"]
    assert (tmp_path / "confusion_matrix.csv").exists()
    assert (tmp_path / "state_confusion.npz").exists()
    assert (tmp_path / "training_ledger.csv").exists()

    matrix = confusion_matrix(val_data.y, val_data.y, graph.num_classes)
    result = summarize_confusion(matrix)
    assert result.macro_f1 == 1.0
