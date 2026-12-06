"""Condition-to-vertex dependency weights.

Each oxide reaches a compact angular sector of the mesh surface, and each
equal-spaced firing sample reaches a compact band along the height axis. This
turns a global condition vector into a per-vertex material/firing state while
keeping zero weights exactly zero. A changed condition field therefore has an
exact dependency closure and vertices outside it remain bitwise identical.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .shape import Mesh
from .truth import palette_bounds

COMPOSITION_EPS = 1e-12


def build_dependency_weights(
    condition: dict[str, Any],
    mesh: Mesh,
) -> dict[str, np.ndarray]:
    vertices = mesh.vertices
    count = mesh.vertex_count
    oxide_order = list(condition["oxide_order"])
    oxide_count = len(oxide_order)

    centred = vertices - np.mean(vertices, axis=0)
    angles = np.arctan2(centred[:, 1], centred[:, 0])
    radial = np.linalg.norm(centred[:, :2], axis=1)
    radial_scale = float(np.max(radial)) if radial.size else 1.0
    radial_bias = 0.35 + 0.65 * np.clip(radial / max(radial_scale, 1e-12), 0.0, 1.0)

    composition_weights = np.zeros((count, oxide_count), dtype=np.float64)
    for oxide_index in range(oxide_count):
        center_angle = -np.pi + 2.0 * np.pi * oxide_index / max(oxide_count, 1)
        sector = np.maximum(0.0, np.cos(angles - center_angle))
        composition_weights[:, oxide_index] = sector**1.6 * radial_bias

    z_min = float(np.min(vertices[:, 2]))
    z_max = float(np.max(vertices[:, 2]))
    if z_max - z_min > 1e-9:
        height = (vertices[:, 2] - z_min) / (z_max - z_min)
    else:
        y_min = float(np.min(vertices[:, 1]))
        y_max = float(np.max(vertices[:, 1]))
        height = (vertices[:, 1] - y_min) / max(y_max - y_min, 1e-12)

    temperature_values = np.asarray(condition["temperature_values"], dtype=np.float64)
    sample_count = int(temperature_values.size)
    sample_centers = (
        np.linspace(0.0, 1.0, sample_count) if sample_count > 1 else np.asarray([0.5])
    )
    half_width = 0.06
    temperature_weights = np.zeros((count, sample_count), dtype=np.float64)
    for sample_index, center in enumerate(sample_centers):
        distance = np.abs(height - center)
        band = np.maximum(0.0, 1.0 - distance / half_width)
        temperature_weights[:, sample_index] = band**1.25

    comp_sums = np.sum(composition_weights, axis=1)
    temp_sums = np.sum(temperature_weights, axis=1)
    if np.any(comp_sums <= COMPOSITION_EPS) or np.any(temp_sums <= COMPOSITION_EPS):
        # A compact support can logically miss an isolated vertex; assign it the
        # nearest sector/band rather than silently changing the full condition.
        for vertex_index in range(count):
            if comp_sums[vertex_index] <= COMPOSITION_EPS:
                delta = np.abs(
                    (angles[vertex_index] - (-np.pi + 2.0 * np.pi * np.arange(oxide_count) / max(oxide_count, 1)))
                )
                nearest = int(np.argmin(delta))
                composition_weights[vertex_index, nearest] = 1.0
            if temp_sums[vertex_index] <= COMPOSITION_EPS:
                nearest = int(np.argmin(np.abs(height[vertex_index] - sample_centers)))
                temperature_weights[vertex_index, nearest] = 1.0

    return {
        "composition": composition_weights,
        "temperature": temperature_weights,
        "height": height,
        "angles": angles,
    }


def effective_vertex_conditions(
    condition: dict[str, Any],
    mesh: Mesh,
    weights: dict[str, np.ndarray] | None = None,
) -> dict[str, Any]:
    weights = weights or build_dependency_weights(condition, mesh)
    oxide_order = list(condition["oxide_order"])
    raw_parts = np.asarray(
        [float(condition["raw_mass_parts"][name]) for name in oxide_order],
        dtype=np.float64,
    )
    local_raw = raw_parts[None, :] * weights["composition"]
    local_sums = np.sum(local_raw, axis=1)
    local_composition = np.zeros_like(local_raw)
    valid = local_sums > COMPOSITION_EPS
    local_composition[valid] = local_raw[valid] / local_sums[valid, None]
    if np.any(~valid):
        global_composition = np.asarray(
            [float(condition["composition"][name]) for name in oxide_order],
            dtype=np.float64,
        )
        local_composition[~valid] = global_composition / max(float(np.sum(global_composition)), 1e-12)

    temperatures = np.asarray(condition["temperature_values"], dtype=np.float64)
    numerator = weights["temperature"] @ temperatures
    denominator = np.sum(weights["temperature"], axis=1)
    local_temperature = np.zeros_like(numerator)
    valid_temp = denominator > COMPOSITION_EPS
    local_temperature[valid_temp] = numerator[valid_temp] / denominator[valid_temp]
    fallback_temp = 1000.0
    local_temperature[~valid_temp] = fallback_temp

    lows = np.zeros((mesh.vertex_count, 3), dtype=np.float64)
    highs = np.zeros((mesh.vertex_count, 3), dtype=np.float64)
    for vertex_index in range(mesh.vertex_count):
        low, high = palette_bounds(
            local_composition[vertex_index],
            np.asarray([local_temperature[vertex_index]]),
            oxide_order,
        )
        lows[vertex_index] = low
        highs[vertex_index] = high

    return {
        "composition": local_composition,
        "temperature": local_temperature,
        "temperature_series": np.repeat(local_temperature[:, None], temperatures.size, axis=1),
        "palette_low": lows,
        "palette_high": highs,
        "weights": weights,
        "summary": {
            "composition_weight_nonzero_count": int(np.count_nonzero(weights["composition"] > COMPOSITION_EPS)),
            "temperature_weight_nonzero_count": int(np.count_nonzero(weights["temperature"] > COMPOSITION_EPS)),
            "mean_composition_weight_sum": float(np.mean(np.sum(weights["composition"], axis=1))),
            "mean_temperature_weight_sum": float(np.mean(np.sum(weights["temperature"], axis=1))),
        },
    }


def weighted_vertex_delta(
    weights: np.ndarray,
    indices: list[int],
    deltas: np.ndarray,
) -> np.ndarray:
    """Maximum absolute changed-field influence per vertex."""

    if not indices:
        return np.zeros(weights.shape[0], dtype=np.float64)
    selected = weights[:, np.asarray(indices, dtype=np.int64)]
    delta = np.abs(np.asarray(deltas, dtype=np.float64)[np.asarray(indices, dtype=np.int64)])
    return np.max(selected * delta[None, :], axis=1)

