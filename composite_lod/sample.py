from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .geometry import compute_vertex_normals


@dataclass(frozen=True)
class DamageMarker:
    marker_id: str
    layer_id: int
    center_xy: np.ndarray
    center_xyz: np.ndarray
    radius: float
    description: str = ""

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.marker_id,
            "layer_id": self.layer_id,
            "center_xy": [float(v) for v in self.center_xy],
            "center_xyz": [float(v) for v in self.center_xyz],
            "radius": float(self.radius),
            "description": self.description,
        }


@dataclass
class LayerMesh:
    layer_id: int
    name: str
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray
    color: np.ndarray
    grid_size: int
    panel_size: float
    spacing: float
    center: np.ndarray


@dataclass
class CompositeSample:
    seed: int
    layers: list[LayerMesh] = field(default_factory=list)
    markers: list[DamageMarker] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)

    def layer(self, layer_id: int) -> LayerMesh:
        return self.layers[layer_id]

    def markers_for_layer(self, layer_id: int) -> list[DamageMarker]:
        return [marker for marker in self.markers if marker.layer_id == layer_id]


def layer_z_position(layer_id: int, layer_count: int, spacing: float) -> float:
    return (layer_id - (layer_count - 1) / 2.0) * spacing


def build_layer_mesh(layer_id: int, config: dict[str, Any], rng: np.random.Generator) -> LayerMesh:
    sample_cfg = config["sample"]
    grid_size = int(sample_cfg["grid_size"])
    panel_size = float(sample_cfg["panel_size"])
    layer_count = int(sample_cfg["layer_count"])
    layer_spacing = float(sample_cfg["layer_spacing"])
    half_panel = panel_size * 0.5
    coordinates = np.linspace(-half_panel, half_panel, grid_size)
    x_grid, y_grid = np.meshgrid(coordinates, coordinates, indexing="ij")

    base_z = layer_z_position(layer_id, layer_count, layer_spacing)
    phase_x = 0.73 * layer_id + 0.31
    phase_y = 0.91 * layer_id - 0.17
    warp = float(sample_cfg["warp_amplitude"]) * np.sin(0.55 * x_grid + phase_x) * np.cos(
        0.45 * y_grid - phase_y
    )
    secondary = float(sample_cfg["warp_secondary"]) * np.sin(
        1.27 * x_grid + 0.83 * y_grid + phase_y
    )
    micro = rng.uniform(
        -float(sample_cfg["micro_jitter"]),
        float(sample_cfg["micro_jitter"]),
        size=x_grid.shape,
    )
    z_grid = base_z + warp + secondary + micro

    vertices = np.stack([x_grid.ravel(), y_grid.ravel(), z_grid.ravel()], axis=1)
    triangles: list[list[int]] = []
    row_width = grid_size
    for i in range(grid_size - 1):
        for j in range(grid_size - 1):
            a = i * row_width + j
            b = (i + 1) * row_width + j
            c = (i + 1) * row_width + (j + 1)
            d = i * row_width + (j + 1)
            triangles.append([a, b, c])
            triangles.append([a, c, d])
    triangle_array = np.asarray(triangles, dtype=np.int64)
    normals = compute_vertex_normals(vertices, triangle_array)
    color = np.asarray(sample_cfg["layer_colors"][layer_id], dtype=np.uint8)
    center = np.array([0.0, 0.0, base_z], dtype=np.float64)

    return LayerMesh(
        layer_id=layer_id,
        name=f"Ply-{layer_id + 1:02d}",
        vertices=vertices,
        normals=normals,
        triangles=triangle_array,
        color=color,
        grid_size=grid_size,
        panel_size=panel_size,
        spacing=panel_size / (grid_size - 1),
        center=center,
    )


def build_markers(config: dict[str, Any]) -> list[DamageMarker]:
    sample_cfg = config["sample"]
    layer_count = int(sample_cfg["layer_count"])
    layer_spacing = float(sample_cfg["layer_spacing"])
    markers: list[DamageMarker] = []
    for raw in config.get("damage_markers", []):
        layer_id = int(raw["layer_id"])
        center_xy = np.asarray(raw["center_xy"], dtype=np.float64)
        z = layer_z_position(layer_id, layer_count, layer_spacing)
        center_xyz = np.array([center_xy[0], center_xy[1], z], dtype=np.float64)
        markers.append(
            DamageMarker(
                marker_id=str(raw["id"]),
                layer_id=layer_id,
                center_xy=center_xy,
                center_xyz=center_xyz,
                radius=float(raw["radius"]),
                description=str(raw.get("description", "")),
            )
        )
    return markers


def generate_composite_sample(config: dict[str, Any]) -> CompositeSample:
    seed = int(config.get("seed", 20261205))
    rng = np.random.default_rng(seed)
    layer_count = int(config["sample"]["layer_count"])
    layers = [build_layer_mesh(layer_id, config, rng) for layer_id in range(layer_count)]
    markers = build_markers(config)
    return CompositeSample(seed=seed, layers=layers, markers=markers, config=config)


def sample_raw_arrays(sample: CompositeSample) -> dict[str, np.ndarray]:
    arrays: dict[str, np.ndarray] = {
        "seed": np.asarray(sample.seed, dtype=np.int64),
        "layer_count": np.asarray(len(sample.layers), dtype=np.int64),
        "marker_count": np.asarray(len(sample.markers), dtype=np.int64),
        "marker_ids": np.asarray([marker.marker_id for marker in sample.markers]),
        "marker_layer_ids": np.asarray([marker.layer_id for marker in sample.markers], dtype=np.int64),
        "marker_centers_xy": np.asarray([marker.center_xy for marker in sample.markers], dtype=np.float64),
        "marker_centers_xyz": np.asarray([marker.center_xyz for marker in sample.markers], dtype=np.float64),
        "marker_radii": np.asarray([marker.radius for marker in sample.markers], dtype=np.float64),
        "marker_descriptions": np.asarray([marker.description for marker in sample.markers]),
    }
    for layer in sample.layers:
        prefix = f"layer_{layer.layer_id:02d}"
        arrays[f"{prefix}_vertices"] = layer.vertices
        arrays[f"{prefix}_normals"] = layer.normals
        arrays[f"{prefix}_triangles"] = layer.triangles
        arrays[f"{prefix}_color"] = layer.color
        arrays[f"{prefix}_center"] = layer.center
    return arrays


def load_composite_sample(path: str | Path) -> CompositeSample:
    npz_path = Path(path)
    with np.load(npz_path, allow_pickle=False) as archive:
        seed = int(archive["seed"])
        layer_count = int(archive["layer_count"])
        layers: list[LayerMesh] = []
        for layer_id in range(layer_count):
            prefix = f"layer_{layer_id:02d}"
            grid_size = int(round(np.sqrt(len(archive[f"{prefix}_vertices"]))))
            panel_size = float(np.ptp(archive[f"{prefix}_vertices"][:, 0]))
            spacing = panel_size / (grid_size - 1)
            layers.append(
                LayerMesh(
                    layer_id=layer_id,
                    name=f"Ply-{layer_id + 1:02d}",
                    vertices=archive[f"{prefix}_vertices"].astype(np.float64),
                    normals=archive[f"{prefix}_normals"].astype(np.float64),
                    triangles=archive[f"{prefix}_triangles"].astype(np.int64),
                    color=archive[f"{prefix}_color"].astype(np.uint8),
                    grid_size=grid_size,
                    panel_size=panel_size,
                    spacing=spacing,
                    center=archive[f"{prefix}_center"].astype(np.float64),
                )
            )

        markers: list[DamageMarker] = []
        marker_count = int(archive["marker_count"])
        for marker_index in range(marker_count):
            markers.append(
                DamageMarker(
                    marker_id=str(archive["marker_ids"][marker_index]),
                    layer_id=int(archive["marker_layer_ids"][marker_index]),
                    center_xy=archive["marker_centers_xy"][marker_index].astype(np.float64),
                    center_xyz=archive["marker_centers_xyz"][marker_index].astype(np.float64),
                    radius=float(archive["marker_radii"][marker_index]),
                    description=str(archive["marker_descriptions"][marker_index]),
                )
            )

    return CompositeSample(seed=seed, layers=layers, markers=markers)
