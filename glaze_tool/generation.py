"""Deterministic per-vertex glaze latent generation and RGB decoding."""

from __future__ import annotations

from typing import Any

import numpy as np

from .dependency import build_dependency_weights, effective_vertex_conditions
from .errors import BusinessError, E_SEED_INVALID, E_STEPS_INVALID
from .shape import Mesh, build_shape_constraint_field
from .truth import stable_noise


def _validate_generation_args(seed: int, steps: int) -> tuple[int, int]:
    try:
        parsed_seed = int(seed)
    except (TypeError, ValueError) as exc:
        raise BusinessError(E_SEED_INVALID, "Seed must be an integer", {"seed": seed}) from exc
    try:
        parsed_steps = int(steps)
    except (TypeError, ValueError) as exc:
        raise BusinessError(E_STEPS_INVALID, "Steps must be an integer", {"steps": steps}) from exc
    if parsed_seed < 0:
        raise BusinessError(E_SEED_INVALID, "Seed must be non-negative", {"seed": parsed_seed})
    if parsed_steps <= 0:
        raise BusinessError(E_STEPS_INVALID, "Steps must be positive", {"steps": parsed_steps})
    return parsed_seed, parsed_steps


def _noise_array(seed: int, step: int, vertices: np.ndarray, channel_count: int = 3) -> np.ndarray:
    result = np.empty((vertices.size, channel_count), dtype=np.float64)
    for row, vertex in enumerate(vertices.tolist()):
        for channel in range(channel_count):
            result[row, channel] = stable_noise(seed, step, int(vertex), channel)
    return result


def _initial_guidance(
    mesh: Mesh,
    local_conditions: dict[str, Any],
    shape_field: dict[str, Any],
    seed: int,
) -> np.ndarray:
    vertices = mesh.vertices
    minima = np.min(vertices, axis=0)
    extents = np.maximum(np.max(vertices, axis=0) - minima, 1e-9)
    normalized = (vertices - minima) / extents
    curvature = np.asarray(
        [float(item["curvature"]) for item in shape_field["vertices"]],
        dtype=np.float64,
    )
    rate = np.asarray(
        [float(item["curvature_rate"]) for item in shape_field["vertices"]],
        dtype=np.float64,
    )
    normal_shade = np.clip(0.5 + 0.5 * mesh.vertex_normals[:, 2], 0.0, 1.0)

    phase = (
        2.1 * normalized[:, 0]
        + 1.7 * normalized[:, 1]
        + 1.1 * normalized[:, 2]
        + 0.55 * np.tanh(curvature)
        + 0.30 * np.tanh(rate)
    )
    texture = np.empty((mesh.vertex_count, 3), dtype=np.float64)
    for channel, offset in enumerate((0.0, 0.65, 1.30)):
        wave = np.sin(phase + offset)
        noise = np.asarray(
            [stable_noise(seed, -1, vertex, channel) for vertex in range(mesh.vertex_count)]
        )
        texture[:, channel] = (
            0.50
            + 0.145 * wave
            + 0.055 * (normal_shade - 0.5)
            + 0.045 * noise
        )

    # The local palette centre already carries the composition/firing mapping.
    centre = 0.5 * (local_conditions["palette_low"] + local_conditions["palette_high"])
    span = np.maximum(local_conditions["palette_high"] - local_conditions["palette_low"], 1e-6)
    normalized_centre = (centre - local_conditions["palette_low"]) / span
    return np.clip(0.72 * texture + 0.28 * normalized_centre, 0.02, 0.98)


def _decode_colors(
    latent: np.ndarray,
    low: np.ndarray,
    high: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    u = 1.0 / (1.0 + np.exp(-np.clip(latent, -24.0, 24.0)))
    rgb01 = low + (high - low) * u
    low_i = np.ceil(low * 255.0 - 1e-10).astype(np.int64)
    high_i = np.floor(high * 255.0 + 1e-10).astype(np.int64)
    quantized = np.rint(rgb01 * 255.0).astype(np.int64)
    colors = np.clip(quantized, low_i, high_i).astype(np.int64)
    decoded01 = colors.astype(np.float64) / 255.0
    return colors, decoded01


def _roughness_mean(
    colors: np.ndarray,
    mesh: Mesh,
    curvature_rate: np.ndarray,
    active_vertices: np.ndarray | None = None,
) -> float:
    if mesh.edges.size == 0:
        return 0.0
    edges = mesh.edges
    lengths = mesh.edge_lengths
    if active_vertices is not None:
        positions = np.full(mesh.vertex_count, -1, dtype=np.int64)
        positions[active_vertices] = np.arange(active_vertices.size, dtype=np.int64)
        edge_active = (positions[edges[:, 0]] >= 0) & (positions[edges[:, 1]] >= 0)
        if not np.any(edge_active):
            return 0.0
        local_left = positions[edges[edge_active, 0]]
        local_right = positions[edges[edge_active, 1]]
        active_edges = edges[edge_active]
        active_lengths = lengths[edge_active]
        delta = np.linalg.norm(
            colors[local_left].astype(np.float64)
            - colors[local_right].astype(np.float64),
            axis=1,
        ) / 255.0
        gradient = delta / np.maximum(active_lengths, 1e-9)
        weights = 1.0 + np.maximum(
            curvature_rate[active_edges[:, 0]], curvature_rate[active_edges[:, 1]]
        )
    else:
        delta = np.linalg.norm(
            colors[edges[:, 0]].astype(np.float64)
            - colors[edges[:, 1]].astype(np.float64),
            axis=1,
        ) / 255.0
        gradient = delta / np.maximum(lengths, 1e-9)
        weights = 1.0 + np.maximum(
            curvature_rate[edges[:, 0]], curvature_rate[edges[:, 1]]
        )
    if gradient.size == 0:
        return 0.0
    return float(np.sum(gradient * weights) / np.sum(weights))


def generate_surface(
    condition: dict[str, Any],
    mesh: Mesh,
    shape_params_payload: Any,
    seed: int,
    steps: int,
    vertex_mask: np.ndarray | None = None,
) -> dict[str, Any]:
    seed, steps = _validate_generation_args(seed, steps)
    weights = build_dependency_weights(condition, mesh)
    local_conditions = effective_vertex_conditions(condition, mesh, weights)
    shape_field = build_shape_constraint_field(mesh, shape_params_payload)
    curvature_rate = np.asarray(
        [float(item["curvature_rate"]) for item in shape_field["vertices"]],
        dtype=np.float64,
    )
    guidance = _initial_guidance(mesh, local_conditions, shape_field, seed)

    if vertex_mask is None:
        active = np.arange(mesh.vertex_count, dtype=np.int64)
    else:
        mask = np.asarray(vertex_mask, dtype=bool).reshape(-1)
        if mask.size != mesh.vertex_count:
            raise BusinessError(
                E_SEED_INVALID,
                "Vertex mask must match mesh vertex count",
                {"expected": mesh.vertex_count, "actual": int(mask.size)},
            )
        active = np.flatnonzero(mask).astype(np.int64)

    latent = np.zeros((mesh.vertex_count, 3), dtype=np.float64)
    initial_logit = np.maximum(2.0 * (guidance[active] - 0.5), -4.0)
    initial_noise = _noise_array(seed, -2, active)
    latent[active] = 0.52 * initial_logit + 0.10 * initial_noise

    logs: list[dict[str, Any]] = []
    final_colors: np.ndarray | None = None
    final_rgb01: np.ndarray | None = None
    for step in range(steps):
        noise = _noise_array(seed, step, active)
        target_logit = np.maximum(2.0 * (guidance[active] - 0.5), -4.0)
        latent[active] = (
            0.74 * latent[active]
            + 0.22 * target_logit
            + 0.10 * noise
        )
        colors, rgb01 = _decode_colors(
            latent[active],
            local_conditions["palette_low"][active],
            local_conditions["palette_high"][active],
        )
        color_mean = np.mean(rgb01, axis=0) if rgb01.size else np.zeros(3)
        roughness = _roughness_mean(colors, mesh, curvature_rate, active)
        logs.append(
            {
                "step": step,
                "color_mean_rgb01": color_mean.tolist(),
                "roughness_mean": roughness,
                "latent_mean": float(np.mean(latent[active])),
            }
        )
        final_colors = colors
        final_rgb01 = rgb01

    assert final_colors is not None and final_rgb01 is not None
    colors_all = np.full((mesh.vertex_count, 3), -1, dtype=np.int64)
    rgb_all = np.full((mesh.vertex_count, 3), np.nan, dtype=np.float64)
    colors_all[active] = final_colors
    rgb_all[active] = final_rgb01

    palette_low = local_conditions["palette_low"]
    palette_high = local_conditions["palette_high"]
    envelope_low = np.min(palette_low, axis=0)
    envelope_high = np.max(palette_high, axis=0)

    return {
        "colors": colors_all,
        "colors_rgb01": rgb_all,
        "latent": latent,
        "active_vertices": active.tolist(),
        "logs": logs,
        "shape_field": shape_field,
        "dependency": {
            "summary": local_conditions["summary"],
            "composition_weights": weights["composition"],
            "temperature_weights": weights["temperature"],
        },
        "local_conditions": {
            "composition": local_conditions["composition"],
            "temperature": local_conditions["temperature"],
        },
        "vertex_palette_interval": np.stack([palette_low, palette_high], axis=1),
        "palette_interval": [envelope_low.tolist(), envelope_high.tolist()],
        "seed": seed,
        "steps": steps,
    }


def vertex_records(result: dict[str, Any], mesh: Mesh) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    shape_vertices = result["shape_field"]["vertices"]
    for index in range(mesh.vertex_count):
        color = result["colors"][index]
        interval = result["vertex_palette_interval"][index]
        records.append(
            {
                "vertex": index,
                "position": mesh.vertices[index].tolist(),
                "color": [int(channel) for channel in color],
                "color_hex": "#{:02x}{:02x}{:02x}".format(*[int(channel) for channel in color]),
                "normal": mesh.vertex_normals[index].tolist(),
                "latent": result["latent"][index].tolist(),
                "curvature": shape_vertices[index]["curvature"],
                "curvature_rate": shape_vertices[index]["curvature_rate"],
                "thickness": shape_vertices[index]["thickness"],
                "palette_interval_rgb01": interval.tolist(),
                "shape_violating": shape_vertices[index]["violating"],
                "shape_reasons": shape_vertices[index]["reasons"],
            }
        )
    return records

