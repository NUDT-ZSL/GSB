from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .config import GraphConfig
from .diagnostics import GradientMonitor
from .model import Batch, init_params, parameter_specs


def _batch(config: GraphConfig, missing_geometry: bool, missing_material: bool) -> Batch:
    token_mask = np.ones((3, config.tokens), dtype=np.uint8)
    view_mask = np.ones((3, config.tokens, config.views), dtype=np.uint8)
    route = np.tile(np.arange(config.tokens, dtype=np.int16), (3, 1))
    route[0, 0] = 0
    route[0, 1] = 0
    if missing_geometry:
        view_mask[1, :, 1] = 0
    if missing_material:
        route[2, -1] = -1
    return Batch(
        x=np.zeros((3, config.tokens, config.views, config.input_dim)),
        token_mask=token_mask,
        view_mask=view_mask,
        route_index=route,
        y=np.asarray([0, 1, 2], dtype=np.int16),
        state=np.asarray([0, 1, 2], dtype=np.int16),
        missing_geometry=np.asarray([0, missing_geometry, 0], dtype=np.uint8),
        missing_material=np.asarray([0, 0, missing_material], dtype=np.uint8),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show gradient anomaly attribution examples")
    parser.add_argument("--out", default="artifacts/anomaly_attribution.json")
    args = parser.parse_args(argv)
    graph = GraphConfig()
    params = init_params(graph, seed=2)
    specs = parameter_specs(graph)
    records = []

    cases = [
        ("kernel_masked_leak", _batch(graph, True, False), 1e-3, "W_in"),
        ("data_missing_geometry", _batch(graph, True, False), 0.0, "W_in"),
        ("data_missing_material", _batch(graph, False, True), 0.0, "W_cls"),
        ("kernel_ordinary_spike", _batch(graph, False, False), 0.0, "W_cls"),
    ]
    for name, batch, leak, anomaly_parameter in cases:
        grads = {key: np.zeros_like(value) for key, value in params.items()}
        if anomaly_parameter == "W_cls":
            grads["W_cls"][:] = 1e4
        else:
            grads["W_in"][:] = 1e4
        monitor = GradientMonitor(specs, spike_factor=2.0, num_routes=graph.num_routes)
        counts = np.ones(graph.num_routes, dtype=np.int64)
        if name != "kernel_ordinary_spike":
            counts[0] += 4
        monitor.scan(
            {key: np.zeros_like(value) for key, value in params.items()},
            batch,
            {"route_counts": counts, "masked_leak_norm": leak},
        )
        health = monitor.scan(
            grads, batch, {"route_counts": counts, "masked_leak_norm": leak}
        )
        records.append(
            {
                "scenario": name,
                "missing_geometry_samples": health.missing_geometry_samples,
                "missing_material_tokens": health.missing_material_tokens,
                "anomalies": health.anomalies,
            }
        )

    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(records, handle, indent=2, ensure_ascii=False)
    print(json.dumps(records, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
