from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .sample import LayerMesh


@dataclass
class LODLevel:
    level: int
    stride: int
    configured_error_bound: float
    vertex_ids: np.ndarray
    vertices: np.ndarray
    normals: np.ndarray
    triangles: np.ndarray
    coarse_grid_size: int
    actual_max_error: float
    actual_rms_error: float
    error_upper_bound: float
    error_certificate: str

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])

    def to_record(self, original_vertex_count: int, original_triangle_count: int) -> dict[str, Any]:
        return {
            "level": self.level,
            "stride": self.stride,
            "vertex_count": self.vertex_count,
            "triangle_count": self.triangle_count,
            "triangle_ratio_to_original": float(self.triangle_count / max(1, original_triangle_count)),
            "vertex_ratio_to_original": float(self.vertex_count / max(1, original_vertex_count)),
            "geometric_error_max": self.actual_max_error,
            "geometric_error_rms": self.actual_rms_error,
            "error_upper_bound": self.error_upper_bound,
            "configured_error_bound": self.configured_error_bound,
            "error_bound_satisfied": bool(self.error_upper_bound <= self.configured_error_bound + 1e-9),
            "error_certificate": self.error_certificate,
            "coarse_grid_size": self.coarse_grid_size,
        }


@dataclass
class LayerLOD:
    layer_id: int
    layer_name: str
    levels: list[LODLevel] = field(default_factory=list)

    def get(self, level: int) -> LODLevel:
        return self.levels[int(level)]

    def records(self, original_vertex_count: int, original_triangle_count: int) -> list[dict[str, Any]]:
        return [
            level.to_record(original_vertex_count, original_triangle_count)
            for level in self.levels
        ]


def measure_aligned_surface_error(layer: LayerMesh, stride: int, level_vertices: np.ndarray) -> tuple[float, float, np.ndarray]:
    """Exact max error for aligned regular graph meshes.

    All LOD vertices are selected original grid nodes and share the same XY
    coordinates. Both original and LOD Z fields are piecewise linear on aligned
    triangulations, so the maximum Z difference is attained at an original grid
    vertex. The returned residual is therefore the exact graph-surface distance.
    """
    grid_size = layer.grid_size
    coarse_size = int(round(np.sqrt(len(level_vertices))))
    z_original = layer.vertices[:, 2].reshape(grid_size, grid_size)
    z_coarse = level_vertices[:, 2].reshape(coarse_size, coarse_size)

    axis = np.arange(grid_size)
    cell_i = np.minimum(axis // stride, coarse_size - 2)
    cell_j = np.minimum(axis // stride, coarse_size - 2)
    local_i = (axis - cell_i * stride) / float(stride)
    local_j = (axis - cell_j * stride) / float(stride)

    cell_i_grid, cell_j_grid = np.meshgrid(cell_i, cell_j, indexing="ij")
    local_i_grid, local_j_grid = np.meshgrid(local_i, local_j, indexing="ij")

    z_a = z_coarse[cell_i_grid, cell_j_grid]
    z_b = z_coarse[cell_i_grid + 1, cell_j_grid]
    z_c = z_coarse[cell_i_grid + 1, cell_j_grid + 1]
    z_d = z_coarse[cell_i_grid, cell_j_grid + 1]
    along_diagonal = local_j_grid <= local_i_grid

    z_lod_lower = (
        (1.0 - local_i_grid) * z_a
        + (local_i_grid - local_j_grid) * z_b
        + local_j_grid * z_c
    )
    z_lod_upper = (
        (1.0 - local_j_grid) * z_a
        + (local_j_grid - local_i_grid) * z_d
        + local_i_grid * z_c
    )
    z_lod = np.where(along_diagonal, z_lod_lower, z_lod_upper)
    residual = z_original - z_lod
    return float(np.max(np.abs(residual))), float(np.sqrt(np.mean(residual**2))), residual


def build_lod_hierarchy(layer: LayerMesh, lod_config: dict[str, Any]) -> LayerLOD:
    hierarchy = LayerLOD(layer_id=layer.layer_id, layer_name=layer.name)
    grid_size = layer.grid_size
    for spec in lod_config["levels"]:
        level_index = int(spec["level"])
        stride = int(spec["stride"])
        configured_bound = float(spec["max_geometric_error"])
        selected_axis = np.arange(0, grid_size, stride, dtype=np.int64)
        if selected_axis.size < 2 or selected_axis[-1] != grid_size - 1:
            raise ValueError(
                f"LOD stride {stride} does not align with grid size {grid_size} "
                f"(last selected index {selected_axis[-1] if selected_axis.size else None})"
            )
        coarse_size = int(selected_axis.size)
        vertex_id_grid = selected_axis[:, None] * grid_size + selected_axis[None, :]
        vertex_ids = vertex_id_grid.ravel().astype(np.int64)
        vertices = layer.vertices[vertex_ids].astype(np.float64)
        normals = layer.normals[vertex_ids].astype(np.float64)

        triangles: list[list[int]] = []
        for i in range(coarse_size - 1):
            for j in range(coarse_size - 1):
                a = i * coarse_size + j
                b = (i + 1) * coarse_size + j
                c = (i + 1) * coarse_size + (j + 1)
                d = i * coarse_size + (j + 1)
                triangles.append([a, b, c])
                triangles.append([a, c, d])
        triangle_array = np.asarray(triangles, dtype=np.int64)
        max_error, rms_error, _ = measure_aligned_surface_error(layer, stride, vertices)
        upper_bound = float(max_error)
        level = LODLevel(
            level=level_index,
            stride=stride,
            configured_error_bound=configured_bound,
            vertex_ids=vertex_ids,
            vertices=vertices,
            normals=normals,
            triangles=triangle_array,
            coarse_grid_size=coarse_size,
            actual_max_error=max_error,
            actual_rms_error=rms_error,
            error_upper_bound=upper_bound,
            error_certificate="aligned piecewise-linear graph maximum at original grid vertices",
        )
        if upper_bound > configured_bound + 1e-9:
            raise ValueError(
                f"{layer.name} LOD {level_index}: error upper bound {upper_bound:.6f} "
                f"exceeds configured boundary {configured_bound:.6f}"
            )
        hierarchy.levels.append(level)
    if not hierarchy.levels or hierarchy.levels[0].level != 0:
        raise ValueError("LOD configuration must start with level 0")
    return hierarchy


def build_all_lod_hierarchies(sample, config: dict[str, Any]) -> list[LayerLOD]:
    return [build_lod_hierarchy(layer, config["lod"]) for layer in sample.layers]


def reference_arrays_for_hierarchy(layer_lod: LayerLOD) -> dict[str, np.ndarray]:
    arrays: dict[str, np.ndarray] = {}
    layer_prefix = f"ref_layer_{layer_lod.layer_id:02d}"
    for level in layer_lod.levels:
        prefix = f"{layer_prefix}_level_{level.level:02d}"
        arrays[f"{prefix}_vertex_ids"] = level.vertex_ids
        arrays[f"{prefix}_vertices"] = level.vertices
        arrays[f"{prefix}_normals"] = level.normals
        arrays[f"{prefix}_triangles"] = level.triangles
        arrays[f"{prefix}_max_error"] = np.asarray(level.actual_max_error, dtype=np.float64)
        arrays[f"{prefix}_rms_error"] = np.asarray(level.actual_rms_error, dtype=np.float64)
        arrays[f"{prefix}_upper_bound"] = np.asarray(level.error_upper_bound, dtype=np.float64)
        arrays[f"{prefix}_configured_bound"] = np.asarray(level.configured_error_bound, dtype=np.float64)
    return arrays
