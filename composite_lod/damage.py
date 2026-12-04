from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .sample import DamageMarker, LayerMesh


@dataclass
class DamageCoverage:
    marker_id: str
    layer_id: int
    center_xy: np.ndarray
    radius: float
    covered_vertex_mask: np.ndarray
    covered_triangle_mask: np.ndarray
    covered_triangle_indices: np.ndarray
    boundary_edges: np.ndarray
    vertex_distance_max: float

    @property
    def covered_vertex_count(self) -> int:
        return int(self.covered_vertex_mask.sum())

    @property
    def covered_triangle_count(self) -> int:
        return int(self.covered_triangle_mask.sum())

    def to_record(self) -> dict[str, Any]:
        return {
            "marker_id": self.marker_id,
            "layer_id": self.layer_id,
            "center_xy": [float(v) for v in self.center_xy],
            "radius": float(self.radius),
            "coverage_metric": "xy_distance_to_marker_center",
            "triangle_rule": "triangle_centroid_within_radius",
            "covered_vertex_count": self.covered_vertex_count,
            "covered_triangle_count": self.covered_triangle_count,
            "boundary_edge_count": int(len(self.boundary_edges)),
            "largest_covered_vertex_distance": float(self.vertex_distance_max),
        }


def compute_damage_coverage(layer: LayerMesh, marker: DamageMarker, damage_cfg: dict[str, Any]) -> DamageCoverage:
    epsilon = 1e-9
    xy = layer.vertices[:, :2]
    vertex_distances = np.linalg.norm(xy - marker.center_xy[None, :], axis=1)
    covered_vertex_mask = vertex_distances <= marker.radius + epsilon

    triangle_centers = layer.vertices[layer.triangles].mean(axis=1)
    triangle_distances = np.linalg.norm(triangle_centers[:, :2] - marker.center_xy[None, :], axis=1)
    covered_triangle_mask = triangle_distances <= marker.radius + epsilon
    covered_triangle_indices = np.flatnonzero(covered_triangle_mask).astype(np.int64)
    if covered_triangle_indices.size == 0:
        raise ValueError(
            f"Damage marker {marker.marker_id} on layer {marker.layer_id} covers no triangles"
        )

    edge_counts: dict[tuple[int, int], int] = {}
    for triangle_index in covered_triangle_indices:
        a, b, c = (int(v) for v in layer.triangles[triangle_index])
        for edge in ((a, b), (b, c), (c, a)):
            key = (edge[0], edge[1]) if edge[0] < edge[1] else (edge[1], edge[0])
            edge_counts[key] = edge_counts.get(key, 0) + 1
    boundary_edges = np.asarray(
        [edge for edge, count in edge_counts.items() if count == 1],
        dtype=np.int64,
    )
    if boundary_edges.size == 0:
        raise ValueError(f"Damage coverage for {marker.marker_id} has no boundary")

    return DamageCoverage(
        marker_id=marker.marker_id,
        layer_id=marker.layer_id,
        center_xy=marker.center_xy.copy(),
        radius=marker.radius,
        covered_vertex_mask=covered_vertex_mask,
        covered_triangle_mask=covered_triangle_mask,
        covered_triangle_indices=covered_triangle_indices,
        boundary_edges=boundary_edges,
        vertex_distance_max=float(vertex_distances[covered_vertex_mask].max()),
    )


def compute_all_damage_coverage(sample, config: dict[str, Any]) -> dict[str, DamageCoverage]:
    result: dict[str, DamageCoverage] = {}
    for marker in sample.markers:
        layer = sample.layer(marker.layer_id)
        result[marker.marker_id] = compute_damage_coverage(layer, marker, config["damage"])
    return result
