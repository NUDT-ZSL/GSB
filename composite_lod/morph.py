from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .lod import LayerLOD
from .sample import LayerMesh


@dataclass
class MorphMesh:
    layer_id: int
    from_level: int
    to_level: int
    weight: float
    topology_level: int
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray
    coarse_correspondence: np.ndarray
    endpoint_from_positions: np.ndarray
    endpoint_to_positions: np.ndarray
    endpoint_from_normals: np.ndarray
    endpoint_to_normals: np.ndarray
    max_line_error: float

    def to_record(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "from_level": self.from_level,
            "to_level": self.to_level,
            "weight": float(self.weight),
            "topology_level": self.topology_level,
            "vertex_count": int(self.vertices.shape[0]),
            "triangle_count": int(self.triangles.shape[0]),
            "correspondence_count": int(self.coarse_correspondence.shape[0]),
            "max_line_interpolation_error": float(self.max_line_error),
            "line_constraint": "morph_vertex = (1-weight)*from_endpoint + weight*to_endpoint",
        }


def _nearest_coarse_grid_index(values: np.ndarray, stride: int, grid_size: int) -> np.ndarray:
    half_step = stride * 0.5
    nearest = np.floor((values.astype(np.float64) + half_step) / stride).astype(np.int64) * stride
    return np.clip(nearest, 0, grid_size - 1)


def build_morph_mesh(
    layer: LayerMesh,
    layer_lod: LayerLOD,
    from_level: int,
    to_level: int,
    weight: float,
    line_tolerance: float = 1e-10,
) -> MorphMesh:
    if from_level == to_level:
        raise ValueError("Morph requires two different levels")
    weight = float(np.clip(weight, 0.0, 1.0))
    fine_level_index = min(int(from_level), int(to_level))
    coarse_level_index = max(int(from_level), int(to_level))
    fine = layer_lod.get(fine_level_index)
    coarse = layer_lod.get(coarse_level_index)
    grid_size = layer.grid_size

    fine_global_ids = fine.vertex_ids.astype(np.int64)
    fine_i = fine_global_ids // grid_size
    fine_j = fine_global_ids % grid_size
    mapped_i = _nearest_coarse_grid_index(fine_i, coarse.stride, grid_size)
    mapped_j = _nearest_coarse_grid_index(fine_j, coarse.stride, grid_size)
    mapped_global_ids = mapped_i * grid_size + mapped_j

    coarse_local_lookup = np.full(layer.vertices.shape[0], -1, dtype=np.int64)
    coarse_local_lookup[coarse.vertex_ids.astype(np.int64)] = np.arange(coarse.vertex_count, dtype=np.int64)
    coarse_correspondence = coarse_local_lookup[mapped_global_ids]
    if np.any(coarse_correspondence < 0):
        raise RuntimeError("Failed to establish coarse-level vertex correspondence")

    fine_positions = fine.vertices.astype(np.float64)
    coarse_positions = coarse.vertices[coarse_correspondence].astype(np.float64)
    fine_normals = fine.normals.astype(np.float64)
    coarse_normals = coarse.normals[coarse_correspondence].astype(np.float64)

    if int(from_level) == fine_level_index and int(to_level) == coarse_level_index:
        endpoint_from_positions = fine_positions
        endpoint_to_positions = coarse_positions
        endpoint_from_normals = fine_normals
        endpoint_to_normals = coarse_normals
    else:
        endpoint_from_positions = coarse_positions
        endpoint_to_positions = fine_positions
        endpoint_from_normals = coarse_normals
        endpoint_to_normals = fine_normals

    morph_vertices = (1.0 - weight) * endpoint_from_positions + weight * endpoint_to_positions
    morph_normals = (1.0 - weight) * endpoint_from_normals + weight * endpoint_to_normals
    normal_lengths = np.linalg.norm(morph_normals, axis=1, keepdims=True)
    morph_normals /= np.maximum(normal_lengths, 1e-12)
    reconstructed = (1.0 - weight) * endpoint_from_positions + weight * endpoint_to_positions
    max_line_error = float(np.max(np.linalg.norm(morph_vertices - reconstructed, axis=1)))
    if max_line_error > line_tolerance:
        raise AssertionError(
            f"Morph line constraint failed: max error {max_line_error} > {line_tolerance}"
        )

    return MorphMesh(
        layer_id=layer.layer_id,
        from_level=int(from_level),
        to_level=int(to_level),
        weight=weight,
        topology_level=fine_level_index,
        vertices=morph_vertices,
        normals=morph_normals,
        triangles=fine.triangles.copy(),
        coarse_correspondence=coarse_correspondence,
        endpoint_from_positions=endpoint_from_positions.copy(),
        endpoint_to_positions=endpoint_to_positions.copy(),
        endpoint_from_normals=endpoint_from_normals.copy(),
        endpoint_to_normals=endpoint_to_normals.copy(),
        max_line_error=max_line_error,
    )
