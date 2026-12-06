from __future__ import annotations

from typing import Any

import numpy as np

from .displacement import DisplacementResult, PatternField
from .io_utils import write_csv, write_json
from .mesh import MeshData
from .surface import BezierSurface


def closest_point_on_triangles(point: np.ndarray, triangles: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return closest points, barycentric weights and distances for triangles (F,3,3)."""
    a = triangles[:, 0]
    b = triangles[:, 1]
    c = triangles[:, 2]
    ab = b - a
    ac = c - a
    ap = point - a
    d00 = np.einsum("ij,ij->i", ab, ab)
    d01 = np.einsum("ij,ij->i", ab, ac)
    d11 = np.einsum("ij,ij->i", ac, ac)
    d20 = np.einsum("ij,ij->i", ap, ab)
    d21 = np.einsum("ij,ij->i", ap, ac)
    denominator = d00 * d11 - d01 * d01
    denominator = np.where(np.abs(denominator) < 1e-20, 1.0, denominator)
    v = (d11 * d20 - d01 * d21) / denominator
    w = (d00 * d21 - d01 * d20) / denominator
    u = 1.0 - v - w

    inside = (u >= -1e-12) & (v >= -1e-12) & (w >= -1e-12)
    closest = a + v[:, None] * ab + w[:, None] * ac
    weights = np.column_stack([u, v, w])

    edge_pairs = ((a, b), (b, c), (c, a))
    edge_points = []
    edge_weights = []
    edge_distances = []
    for edge_index, (start, end) in enumerate(edge_pairs):
        direction = end - start
        length2 = np.einsum("ij,ij->i", direction, direction)
        ratio = np.einsum("ij,ij->i", point - start, direction) / np.maximum(length2, 1e-20)
        ratio = np.clip(ratio, 0.0, 1.0)
        projected = start + ratio[:, None] * direction
        edge_points.append(projected)
        edge_distances.append(np.linalg.norm(point - projected, axis=1))
        if edge_index == 0:
            edge_weights.append(np.column_stack([1.0 - ratio, ratio, np.zeros_like(ratio)]))
        elif edge_index == 1:
            edge_weights.append(np.column_stack([np.zeros_like(ratio), 1.0 - ratio, ratio]))
        else:
            edge_weights.append(np.column_stack([ratio, np.zeros_like(ratio), 1.0 - ratio]))

    edge_points_array = np.stack(edge_points, axis=1)
    edge_weights_array = np.stack(edge_weights, axis=1)
    edge_distances_array = np.stack(edge_distances, axis=1)
    nearest_edge = np.argmin(edge_distances_array, axis=1)
    outside_index = np.arange(len(triangles))
    closest[~inside] = edge_points_array[outside_index[~inside], nearest_edge[~inside]]
    weights[~inside] = edge_weights_array[outside_index[~inside], nearest_edge[~inside]]
    distance = np.linalg.norm(point - closest, axis=1)
    return closest, weights, distance


def _project_marker(
    point: np.ndarray,
    mesh: MeshData,
) -> tuple[int, np.ndarray, np.ndarray, float]:
    triangles = mesh.base_positions[mesh.faces]
    closest, weights, distance = closest_point_on_triangles(point, triangles)
    face_index = int(np.argmin(distance))
    return face_index, closest[face_index], weights[face_index], float(distance[face_index])


def assign_damage(
    config: dict[str, Any],
    surface: BezierSurface,
    mesh: MeshData,
    layers: DisplacementResult,
    patterns: PatternField,
    sample_markers: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    layer_ids = layers.layer_ids
    layer_nominal = {
        str(layer["layer_id"]): float(layer["nominal_normal_offset_mm"]) for layer in config["stack"]["layers"]
    }
    assignment_tolerance = float(config["tolerances"]["layer_assignment_mm"])
    findings: list[dict[str, Any]] = []
    unassigned: list[dict[str, Any]] = []

    for marker in sample_markers:
        marker_id = str(marker["marker_id"])
        marker_world = np.asarray(marker["position_world_mm"], dtype=np.float64)
        marker_uv = np.asarray(marker["uv"], dtype=np.float64)
        marker_flat = np.asarray(marker["flat_xy_mm"], dtype=np.float64)
        influence = float(marker.get("influence_radius_mm", config["damage"]["default_influence_radius_mm"]))
        face_index, closest, bary, projection_distance = _project_marker(marker_world, mesh)
        projected_uv = bary @ mesh.vertex_uv[mesh.faces[face_index]]
        normal_at_projection = surface.normals(projected_uv.reshape(1, 2))[0]
        signed_normal_coordinate = float((marker_world - closest) @ normal_at_projection)
        k1, k2, kmax, _mean, _gaussian = surface.curvatures(projected_uv.reshape(1, 2))

        predicted_offsets: dict[str, float] = {}
        predicted_patterns: dict[str, float] = {}
        for layer_id in layer_ids:
            predicted_patterns[layer_id] = float(patterns.sample_uv(layer_id, projected_uv.reshape(1, 2))[0])
            predicted_offsets[layer_id] = layer_nominal[layer_id] + predicted_patterns[layer_id]
        nearest_layer = min(layer_ids, key=lambda layer_id: abs(signed_normal_coordinate - predicted_offsets[layer_id]))
        residual = abs(signed_normal_coordinate - predicted_offsets[nearest_layer])
        assigned_layer = nearest_layer if residual <= assignment_tolerance else None
        layer_order_consistent = (
            str(marker.get("expected_layer_id") or marker.get("layer_id")) == assigned_layer
            if assigned_layer is not None
            else bool(
                all(
                    predicted_offsets[layer_ids[index]] < predicted_offsets[layer_ids[index + 1]]
                    for index in range(len(layer_ids) - 1)
                )
            )
        )

        nearby = []
        for jump in layers.jumps:
            distance = float(
                np.hypot(jump["flat_x_mm"] - marker_flat[0], jump["flat_y_mm"] - marker_flat[1])
            )
            if distance <= influence:
                item = dict(jump)
                item["distance_to_marker_mm"] = distance
                nearby.append(item)
        nearby.sort(key=lambda item: (-item["delta_abs_mm"], item["distance_to_marker_mm"], item["jump_id"]))
        jump_value = float(nearby[0]["delta_abs_mm"]) if nearby else 0.0
        top_jump = nearby[0] if nearby else None

        finding = {
            "marker_id": marker_id,
            "marker_type": marker.get("marker_type", "unknown"),
            "status": "assigned" if assigned_layer else "unassigned_layer",
            "marker_uv": marker_uv.tolist(),
            "marker_flat_xy_mm": marker_flat.tolist(),
            "marker_world_mm": marker_world.tolist(),
            "influence_radius_mm": influence,
            "projection": {
                "face_index": face_index,
                "face_id": f"F{face_index:07d}",
                "base_face_id": mesh.face_base_ids[face_index],
                "cell_id": mesh.face_cell_ids[face_index],
                "face_level": int(mesh.face_levels[face_index]),
                "closest_point_world_mm": closest.tolist(),
                "barycentric_weights": bary.tolist(),
                "projected_uv": projected_uv.tolist(),
                "projection_distance_mm": projection_distance,
            },
            "local_curvature_max_inv_mm": float(kmax[0]),
            "local_principal_1_inv_mm": float(k1[0]),
            "local_principal_2_inv_mm": float(k2[0]),
            "signed_normal_coordinate_mm": signed_normal_coordinate,
            "layer_assignment": {
                "assigned_layer_id": assigned_layer,
                "assigned_layer_index": layer_ids.index(assigned_layer) if assigned_layer else None,
                "residual_mm": float(residual),
                "tolerance_mm": assignment_tolerance,
                "predicted_normal_offsets_mm": predicted_offsets,
                "predicted_pattern_displacements_mm": predicted_patterns,
                "layer_order_consistent": bool(layer_order_consistent),
            },
            "jump_count_in_radius": len(nearby),
            "jump_value_mm": jump_value,
            "jump_vertex_id": top_jump["vertex_id"] if top_jump else None,
            "jump_vertex_index": top_jump["vertex_index"] if top_jump else None,
            "jump_layer_pair": top_jump["layer_pair"] if top_jump else None,
            "nearby_jumps": nearby,
            "ground_truth": {
                "expected_layer_id": marker.get("expected_layer_id") or marker.get("layer_id"),
                "expected_base_face_id": marker.get("expected_base_face_id"),
                "jump_mm": float(marker.get("ground_truth_jump_mm", 0.0)),
                "curvature_max_inv_mm": float(marker.get("ground_truth_curvature_max_inv_mm", kmax[0])),
                "status": marker.get("expected_status", "assigned"),
            },
        }
        findings.append(finding)
        if not assigned_layer:
            unassigned.append(finding)
    return findings, unassigned


def write_damage_outputs(
    out_dir: str,
    findings: list[dict[str, Any]],
    unassigned: list[dict[str, Any]],
) -> None:
    write_json(f"{out_dir}/damage_findings.json", {"damage_findings": findings})
    write_json(f"{out_dir}/unassigned_damage_markers.json", {"unassigned": unassigned})
    rows = []
    for finding in findings:
        rules = finding["layer_assignment"]
        projection = finding["projection"]
        truth = finding.get("ground_truth", {})
        rows.append(
            {
                "marker_id": finding["marker_id"],
                "status": finding["status"],
                "marker_type": finding["marker_type"],
                "assigned_layer_id": rules["assigned_layer_id"],
                "assigned_layer_index": rules["assigned_layer_index"],
                "layer_residual_mm": rules["residual_mm"],
                "layer_order_consistent": rules["layer_order_consistent"],
                "nearest_face_id": projection["face_id"],
                "nearest_face_index": projection["face_index"],
                "base_face_id": projection["base_face_id"],
                "cell_id": projection["cell_id"],
                "face_level": projection["face_level"],
                "projection_distance_mm": projection["projection_distance_mm"],
                "projected_u": str(projection["projected_uv"]),
                "signed_normal_coordinate_mm": finding["signed_normal_coordinate_mm"],
                "local_curvature_max_inv_mm": finding["local_curvature_max_inv_mm"],
                "jump_count_in_radius": finding["jump_count_in_radius"],
                "jump_value_mm": finding["jump_value_mm"],
                "jump_vertex_id": finding["jump_vertex_id"],
                "jump_layer_pair": finding["jump_layer_pair"],
                "influence_radius_mm": finding["influence_radius_mm"],
                "expected_layer_id": truth["expected_layer_id"],
                "expected_base_face_id": truth["expected_base_face_id"],
                "ground_truth_jump_mm": truth["jump_mm"],
                "ground_truth_curvature": truth["curvature_max_inv_mm"],
            }
        )
    fieldnames = [
        "marker_id",
        "status",
        "marker_type",
        "assigned_layer_id",
        "assigned_layer_index",
        "layer_residual_mm",
        "layer_order_consistent",
        "nearest_face_id",
        "nearest_face_index",
        "base_face_id",
        "cell_id",
        "face_level",
        "projection_distance_mm",
        "projected_u",
        "signed_normal_coordinate_mm",
        "local_curvature_max_inv_mm",
        "jump_count_in_radius",
        "jump_value_mm",
        "jump_vertex_id",
        "jump_layer_pair",
        "influence_radius_mm",
        "expected_layer_id",
        "expected_base_face_id",
        "ground_truth_jump_mm",
        "ground_truth_curvature",
    ]
    write_csv(f"{out_dir}/damage_findings.csv", fieldnames, rows)
