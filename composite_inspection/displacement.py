from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from matplotlib import colormaps

from .io_utils import load_npz, write_csv
from .mesh import MeshData
from .surface import BezierSurface


class PatternField:
    def __init__(self, path: str, layer_ids: list[str], flatten_mapping: dict[str, Any]):
        data = load_npz(path)
        self.flat_x = np.asarray(data["flat_x_mm"], dtype=np.float64)
        self.flat_y = np.asarray(data["flat_y_mm"], dtype=np.float64)
        self.layer_ids = layer_ids
        self.mapping = flatten_mapping
        self.grids: dict[str, np.ndarray] = {}
        for layer_id in layer_ids:
            key = layer_id if layer_id in data else f"pattern_{layer_id}"
            self.grids[layer_id] = np.asarray(data[key], dtype=np.float64)

    def flatten_uv(self, uv: np.ndarray) -> np.ndarray:
        points = np.asarray(uv, dtype=np.float64)
        x_min = float(self.mapping.get("u_min", 0.0))
        x_max = float(self.mapping.get("u_max", 1.0))
        y_min = float(self.mapping.get("v_min", 0.0))
        y_max = float(self.mapping.get("v_max", 1.0))
        fx_min = float(self.mapping["flat_x_min_mm"])
        fx_max = float(self.mapping["flat_x_max_mm"])
        fy_min = float(self.mapping["flat_y_min_mm"])
        fy_max = float(self.mapping["flat_y_max_mm"])
        flat = np.empty_like(points)
        flat[:, 0] = fx_min + (points[:, 0] - x_min) / (x_max - x_min) * (fx_max - fx_min)
        flat[:, 1] = fy_min + (points[:, 1] - y_min) / (y_max - y_min) * (fy_max - fy_min)
        return flat

    def sample_flat(self, layer_id: str, flat: np.ndarray) -> np.ndarray:
        points = np.asarray(flat, dtype=np.float64)
        x = np.clip(points[:, 0], self.flat_x[0], self.flat_x[-1])
        y = np.clip(points[:, 1], self.flat_y[0], self.flat_y[-1])
        fi = (x - self.flat_x[0]) / (self.flat_x[1] - self.flat_x[0])
        fj = (y - self.flat_y[0]) / (self.flat_y[1] - self.flat_y[0])
        i0 = np.clip(np.floor(fi).astype(np.int64), 0, len(self.flat_x) - 2)
        j0 = np.clip(np.floor(fj).astype(np.int64), 0, len(self.flat_y) - 2)
        tx = fi - i0
        ty = fj - j0
        grid = self.grids[layer_id]
        return (
            grid[j0, i0] * (1.0 - tx) * (1.0 - ty)
            + grid[j0, i0 + 1] * tx * (1.0 - ty)
            + grid[j0 + 1, i0] * (1.0 - tx) * ty
            + grid[j0 + 1, i0 + 1] * tx * ty
        )

    def sample_uv(self, layer_id: str, uv: np.ndarray) -> np.ndarray:
        return self.sample_flat(layer_id, self.flatten_uv(uv))


def area_weighted_normals(positions: np.ndarray, faces: np.ndarray) -> np.ndarray:
    triangles = positions[faces]
    face_normals = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    accumulated = np.zeros_like(positions)
    for corner in range(3):
        np.add.at(accumulated, faces[:, corner], face_normals)
    lengths = np.linalg.norm(accumulated, axis=1)
    normals = accumulated / np.maximum(lengths[:, None], 1e-20)
    normals[lengths <= 1e-20] = np.array([0.0, 0.0, 1.0])
    return normals


def turbo_rgba(values: np.ndarray, vmin: float, vmax: float) -> np.ndarray:
    normalized = (np.asarray(values) - vmin) / (vmax - vmin)
    rgb = np.asarray(colormaps["turbo"](np.clip(normalized, 0.0, 1.0)))[:, :3]
    rgba = np.column_stack([np.rint(rgb * 255.0).astype(np.uint8), np.full(len(rgb), 255, dtype=np.uint8)])
    return rgba


@dataclass
class DisplacementResult:
    layer_ids: list[str]
    patterns: dict[str, np.ndarray]
    offsets: dict[str, np.ndarray]
    positions: dict[str, np.ndarray]
    normals: dict[str, np.ndarray]
    colors: dict[str, np.ndarray]
    flat_xy: np.ndarray
    jumps: list[dict[str, Any]]
    layer_summary: dict[str, Any]


def build_layer_fields(
    config: dict[str, Any],
    surface: BezierSurface,
    mesh: MeshData,
    patterns: PatternField,
) -> DisplacementResult:
    stack = config["stack"]
    layers = stack["layers"]
    layer_ids = [str(layer["layer_id"]) for layer in layers]
    nominal = {str(layer["layer_id"]): float(layer["nominal_normal_offset_mm"]) for layer in layers}
    flat_xy = patterns.flatten_uv(mesh.vertex_uv)

    pattern_values = {layer_id: patterns.sample_flat(layer_id, flat_xy) for layer_id in layer_ids}
    offsets = {layer_id: nominal[layer_id] + pattern_values[layer_id] for layer_id in layer_ids}
    positions = {
        layer_id: mesh.base_positions + mesh.base_normals * offsets[layer_id][:, None]
        for layer_id in layer_ids
    }
    normals = {layer_id: area_weighted_normals(positions[layer_id], mesh.faces) for layer_id in layer_ids}
    rendering = config["rendering"]
    color_vmin = float(rendering["color_vmin_mm"])
    color_vmax = float(rendering["color_vmax_mm"])
    colors = {
        layer_id: turbo_rgba(pattern_values[layer_id], color_vmin, color_vmax) for layer_id in layer_ids
    }

    threshold = float(config["tolerances"]["continuity_jump_mm"])
    jumps: list[dict[str, Any]] = []
    for pair_index in range(len(layer_ids) - 1):
        layer_a = layer_ids[pair_index]
        layer_b = layer_ids[pair_index + 1]
        delta = pattern_values[layer_b] - pattern_values[layer_a]
        mask = np.abs(delta) > threshold
        for vertex_index in np.flatnonzero(mask):
            jumps.append(
                {
                    "vertex_index": int(vertex_index),
                    "vertex_id": f"V{int(vertex_index):07d}",
                    "layer_a": layer_a,
                    "layer_b": layer_b,
                    "layer_pair": f"{layer_a}-{layer_b}",
                    "delta_signed_mm": float(delta[vertex_index]),
                    "delta_abs_mm": float(abs(delta[vertex_index])),
                    "threshold_mm": threshold,
                    "u": float(mesh.vertex_uv[vertex_index, 0]),
                    "v": float(mesh.vertex_uv[vertex_index, 1]),
                    "flat_x_mm": float(flat_xy[vertex_index, 0]),
                    "flat_y_mm": float(flat_xy[vertex_index, 1]),
                }
            )
    jumps.sort(key=lambda item: (-item["delta_abs_mm"], item["vertex_index"], item["layer_pair"]))
    for index, item in enumerate(jumps):
        item["jump_index"] = index
        item["jump_id"] = f"J{index:06d}"

    quantiles = [0.0, 0.25, 0.5, 0.75, 1.0]
    summary_layers = []
    for layer in layers:
        layer_id = str(layer["layer_id"])
        values = pattern_values[layer_id]
        quantile_colors = []
        for quantile in quantiles:
            sample_value = float(np.quantile(values, quantile))
            rgba = np.asarray(colormaps["turbo"]((sample_value - color_vmin) / (color_vmax - color_vmin)))[:3]
            quantile_colors.append(
                [float(round(float(channel), 5)) for channel in rgba] + [1.0]
            )
        summary_layers.append(
            {
                "layer_id": layer_id,
                "layer_index": int(layer["layer_index"]),
                "nominal_normal_offset_mm": nominal[layer_id],
                "pattern_min_mm": float(np.min(values)),
                "pattern_max_mm": float(np.max(values)),
                "pattern_mean_mm": float(np.mean(values)),
                "pattern_std_mm": float(np.std(values)),
                "normal_offset_min_mm": float(np.min(offsets[layer_id])),
                "normal_offset_max_mm": float(np.max(offsets[layer_id])),
                "colormap": "turbo",
                "color_vmin_mm": color_vmin,
                "color_vmax_mm": color_vmax,
                "color_rgb_at_quantiles": {
                    str(quantile): quantile_colors[index] for index, quantile in enumerate(quantiles)
                },
            }
        )
    return DisplacementResult(
        layer_ids=layer_ids,
        patterns=pattern_values,
        offsets=offsets,
        positions=positions,
        normals=normals,
        colors=colors,
        flat_xy=flat_xy,
        jumps=jumps,
        layer_summary={"layers": summary_layers},
    )


def write_layer_tables(out_dir: str, mesh: MeshData, layers: DisplacementResult) -> None:
    rows: list[dict[str, Any]] = []
    for vertex_index in range(len(mesh.vertex_uv)):
        u, v = mesh.vertex_uv[vertex_index]
        fx, fy = layers.flat_xy[vertex_index]
        base = mesh.base_positions[vertex_index]
        base_normal = mesh.base_normals[vertex_index]
        for layer_index, layer_id in enumerate(layers.layer_ids):
            position = layers.positions[layer_id][vertex_index]
            normal = layers.normals[layer_id][vertex_index]
            color = layers.colors[layer_id][vertex_index]
            rows.append(
                {
                    "vertex_index": vertex_index,
                    "vertex_id": f"V{vertex_index:07d}",
                    "u": float(u),
                    "v": float(v),
                    "flat_x_mm": float(fx),
                    "flat_y_mm": float(fy),
                    "base_x_mm": float(base[0]),
                    "base_y_mm": float(base[1]),
                    "base_z_mm": float(base[2]),
                    "base_normal_x": float(base_normal[0]),
                    "base_normal_y": float(base_normal[1]),
                    "base_normal_z": float(base_normal[2]),
                    "layer_id": layer_id,
                    "layer_index": layer_index,
                    "pattern_displacement_mm": float(layers.patterns[layer_id][vertex_index]),
                    "nominal_offset_mm": float(
                        np.round(layers.offsets[layer_id][vertex_index] - layers.patterns[layer_id][vertex_index], 12)
                    ),
                    "total_normal_offset_mm": float(layers.offsets[layer_id][vertex_index]),
                    "deformed_x_mm": float(position[0]),
                    "deformed_y_mm": float(position[1]),
                    "deformed_z_mm": float(position[2]),
                    "deformed_normal_x": float(normal[0]),
                    "deformed_normal_y": float(normal[1]),
                    "deformed_normal_z": float(normal[2]),
                    "color_r": int(color[0]),
                    "color_g": int(color[1]),
                    "color_b": int(color[2]),
                    "color_a": int(color[3]),
                }
            )
    fieldnames = [
        "vertex_index",
        "vertex_id",
        "u",
        "v",
        "flat_x_mm",
        "flat_y_mm",
        "base_x_mm",
        "base_y_mm",
        "base_z_mm",
        "base_normal_x",
        "base_normal_y",
        "base_normal_z",
        "layer_id",
        "layer_index",
        "pattern_displacement_mm",
        "nominal_offset_mm",
        "total_normal_offset_mm",
        "deformed_x_mm",
        "deformed_y_mm",
        "deformed_z_mm",
        "deformed_normal_x",
        "deformed_normal_y",
        "deformed_normal_z",
        "color_r",
        "color_g",
        "color_b",
        "color_a",
    ]
    write_csv(f"{out_dir}/layer_displacements.csv", fieldnames, rows)
    jump_fields = [
        "jump_id",
        "jump_index",
        "vertex_index",
        "vertex_id",
        "layer_pair",
        "layer_a",
        "layer_b",
        "delta_signed_mm",
        "delta_abs_mm",
        "threshold_mm",
        "u",
        "v",
        "flat_x_mm",
        "flat_y_mm",
    ]
    write_csv(f"{out_dir}/jump_points.csv", jump_fields, layers.jumps)
