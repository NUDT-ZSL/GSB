"""Geometric defect detection on skinned meshes.

* Stretch: every unique mesh edge is measured on the skinned positions and
  compared with its rest length (ratio and absolute excess).  Joint attribution
  comes from the delivered weight rows of both endpoints.
* Penetration: each skinned vertex is tested against non-incident triangles using
  the *skinned* triangle normals (adjacent face orientation).  A vertex inside a
  triangle's barycentric region on the inward side (signed plane distance below
  the depth threshold) is a penetration vertex.  Weight values alone are never
  used to decide penetration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .topology import MeshTopology, face_normals


@dataclass
class DefectReport:
    segment_id: str
    stretch_records: list[dict[str, Any]] = field(default_factory=list)
    penetration_records: list[dict[str, Any]] = field(default_factory=list)
    stretch_by_frame: dict[int, list[int]] = field(default_factory=dict)
    penetration_by_frame: dict[int, list[int]] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)

    def frame_summary(self, frame: int) -> dict[str, Any]:
        return {
            "frame": frame,
            "stretch_edge_ids": list(self.stretch_by_frame.get(frame, [])),
            "penetration_vertex_ids": list(self.penetration_by_frame.get(frame, [])),
        }


def attribute_joint(vertex_a: int, vertex_b: int, weights: np.ndarray,
                    joint_order: list[str]) -> tuple[str, list[str], dict[str, float]]:
    influence = weights[vertex_a] + weights[vertex_b]
    ranked = np.argsort(influence)[::-1]
    joint_ids = [joint_order[int(index)] for index in ranked if influence[int(index)] > 1e-9]
    scores = {joint_order[int(index)]: float(influence[int(index)])
              for index in ranked if influence[int(index)] > 1e-9}
    primary = joint_order[int(ranked[0])] if ranked.size else joint_order[0]
    return primary, joint_ids[:4], scores


def detect_stretch_frame(
    positions: np.ndarray,
    topology: MeshTopology,
    weights: np.ndarray,
    joint_order: list[str],
    ratio_limit: float,
    abs_excess_m: float,
    frame: int,
) -> list[dict[str, Any]]:
    edge_endpoints = topology.edges
    now_lengths = np.linalg.norm(positions[edge_endpoints[:, 0]] - positions[edge_endpoints[:, 1]], axis=1)
    rest_lengths = topology.edge_rest_length
    ratio = now_lengths / np.maximum(rest_lengths, 1e-12)
    excess = now_lengths - rest_lengths
    over = (ratio >= ratio_limit) | (excess >= abs_excess_m)
    records: list[dict[str, Any]] = []
    for edge_id in np.flatnonzero(over):
        edge_id = int(edge_id)
        vertex_a, vertex_b = (int(x) for x in edge_endpoints[edge_id])
        primary, joint_ids, scores = attribute_joint(vertex_a, vertex_b, weights, joint_order)
        records.append({
            "frame": frame,
            "edge_id": edge_id,
            "vertex_a": vertex_a,
            "vertex_b": vertex_b,
            "rest_length_m": float(rest_lengths[edge_id]),
            "now_length_m": float(now_lengths[edge_id]),
            "ratio": float(ratio[edge_id]),
            "excess_m": float(excess[edge_id]),
            "limit_ratio": ratio_limit,
            "primary_joint": primary,
            "joint_ids": joint_ids,
            "weight_influence": scores,
        })
    records.sort(key=lambda item: item["ratio"], reverse=True)
    return records


def detect_penetration_frame(
    positions: np.ndarray,
    topology: MeshTopology,
    weights: np.ndarray,
    joint_order: list[str],
    depth_min_m: float,
    bary_eps: float,
    frame: int,
    depth_max_m: float = 0.12,
    local_face_mask: np.ndarray | None = None,
) -> list[dict[str, Any]]:
    faces = topology.faces
    normals = face_normals(positions, faces)
    a = positions[faces[:, 0]]
    b = positions[faces[:, 1]]
    c = positions[faces[:, 2]]
    vertex_count = positions.shape[0]

    # Signed plane distance for every (vertex, face) pair.
    relative = positions[:, None, :] - a[None, :, :]          # (V, F, 3)
    signed_distance = np.einsum("vfj,fj->vf", relative, normals)  # (V, F)

    v0 = c - a                                                 # (F, 3)
    v1 = b - a                                                 # (F, 3)
    v2 = positions[:, None, :] - a[None, :, :]                 # (V, F, 3)
    dot00 = np.sum(v0 * v0, axis=1)                            # (F,)
    dot01 = np.sum(v0 * v1, axis=1)
    dot11 = np.sum(v1 * v1, axis=1)
    dot20 = np.einsum("vfj,fj->vf", v2, v0)
    dot21 = np.einsum("vfj,fj->vf", v2, v1)
    denominator = dot00 * dot11 - dot01 * dot01
    inv_denominator = 1.0 / np.maximum(denominator, 1e-18)
    bary_u = (dot11[None, :] * dot20 - dot01[None, :] * dot21) * inv_denominator
    bary_w = (dot00[None, :] * dot21 - dot01[None, :] * dot20) * inv_denominator
    inside = ((bary_u >= -bary_eps) & (bary_w >= -bary_eps)
              & (bary_u + bary_w <= 1.0 + bary_eps))

    # A penetration event is a vertex whose plane projection lands inside a
    # NON-incident triangle and which lies on the triangle's inward side with a
    # penetration depth in a physically plausible band.  The upper bound rejects
    # far-away pairs (e.g. a distant tube vertex projecting onto an end cap),
    # which are not contacts at all.
    penetration_band = (signed_distance <= -depth_min_m) & (signed_distance >= -depth_max_m)
    non_local = (~local_face_mask) if local_face_mask is not None else (~topology.incident_face_mask)
    candidate = inside & non_local & penetration_band
    records: list[dict[str, Any]] = []
    for vertex_id in range(vertex_count):
        face_ids = np.flatnonzero(candidate[vertex_id])
        if face_ids.size == 0:
            continue
        # Keep the deepest penetration for this vertex at this frame.
        best_face = int(face_ids[np.argmin(signed_distance[vertex_id, face_ids])])
        depth = float(-signed_distance[vertex_id, best_face])
        primary, joint_ids, scores = attribute_joint(vertex_id, int(faces[best_face, 0]),
                                                     weights, joint_order)
        records.append({
            "frame": frame,
            "vertex_id": int(vertex_id),
            "face_id": best_face,
            "edge_id": None,
            "method": "vertex_face_oriented",
            "depth_m": depth,
            "signed_distance_m": float(signed_distance[vertex_id, best_face]),
            "face_normal": [float(x) for x in normals[best_face]],
            "barycentric_u": float(bary_u[vertex_id, best_face]),
            "barycentric_w": float(bary_w[vertex_id, best_face]),
            "primary_joint": primary,
            "joint_ids": joint_ids,
            "weight_influence": scores,
        })
    records.sort(key=lambda item: item["depth_m"], reverse=True)
    return records


def detect_edge_face_crossings_frame(
    positions: np.ndarray,
    rest_positions: np.ndarray,
    topology: MeshTopology,
    weights: np.ndarray,
    joint_order: list[str],
    frame: int,
) -> list[dict[str, Any]]:
    """Detect actual mesh-edge / triangle intersections on the skinned mesh.

    Every unique mesh edge is tested (Möller-Trumbore segment/triangle) against
    every triangle that does not share an endpoint with it.  Crossings are real
    surface penetrations; the reported vertex is the edge endpoint with the
    largest rest-to-skinned displacement (the driven-through vertex).
    """
    edges = topology.edges
    faces = topology.faces
    edge_count = edges.shape[0]
    face_count = faces.shape[0]

    p0 = positions[edges[:, 0]]
    p1 = positions[edges[:, 1]]
    direction = p1 - p0
    a_vertex = positions[faces[:, 0]]
    b_vertex = positions[faces[:, 1]]
    c_vertex = positions[faces[:, 2]]
    edge1 = b_vertex - a_vertex
    edge2 = c_vertex - a_vertex

    shared = topology.incident_face_mask[edges[:, 0]] | topology.incident_face_mask[edges[:, 1]]

    direction_b = direction[:, None, :]
    edge2_b = edge2[None, :, :]
    edge1_b = edge1[None, :, :]
    a_b = a_vertex[None, :, :]
    p0_b = p0[:, None, :]

    h = np.cross(direction_b, edge2_b)
    determinant = np.einsum("efj,fj->ef", h, edge1)
    parallel = np.abs(determinant) <= 1e-9
    inverse_det = np.where(parallel, 1.0, 1.0 / np.where(parallel, 1.0, determinant))
    s = p0_b - a_b
    bary_u = inverse_det * np.einsum("efj,efj->ef", s, h)
    q = np.cross(s, edge1_b)
    bary_v = inverse_det * np.einsum("efj,efj->ef", direction_b, q)
    segment_t = inverse_det * np.einsum("efj,efj->ef", edge2_b, q)

    eps = 1e-7
    hit = ((~parallel)
           & (~shared)
           & (bary_u >= -eps) & (bary_u <= 1.0 + eps)
           & (bary_v >= -eps) & (bary_u + bary_v <= 1.0 + eps)
           & (segment_t >= -eps) & (segment_t <= 1.0 + eps))

    normals = face_normals(positions, faces)
    rest_displacement = np.linalg.norm(positions - rest_positions, axis=1)
    records: list[dict[str, Any]] = []
    for edge_id, face_id in np.argwhere(hit):
        edge_id = int(edge_id)
        face_id = int(face_id)
        vertex_a, vertex_b = (int(x) for x in edges[edge_id])
        penetrating_vertex = vertex_a if rest_displacement[vertex_a] >= rest_displacement[vertex_b] else vertex_b
        face_normal = normals[face_id]
        signed_distance = float((positions[penetrating_vertex] - a_vertex[face_id]) @ face_normal)
        primary, joint_ids, _ = attribute_joint(penetrating_vertex, int(faces[face_id, 0]),
                                                 weights, joint_order)
        intersection = p0[edge_id] + float(np.clip(segment_t[edge_id, face_id], 0.0, 1.0)) * direction[edge_id]
        records.append({
            "frame": frame,
            "vertex_id": penetrating_vertex,
            "face_id": face_id,
            "edge_id": edge_id,
            "method": "edge_triangle_cross",
            "depth_m": abs(signed_distance),
            "signed_distance_m": signed_distance,
            "barycentric_u": float(bary_u[edge_id, face_id]),
            "barycentric_w": float(bary_v[edge_id, face_id]),
            "intersection_m": [float(x) for x in intersection],
            "face_normal": [float(x) for x in face_normal],
            "primary_joint": primary,
            "joint_ids": joint_ids,
            "weight_influence": {},
        })
    records.sort(key=lambda item: item["depth_m"], reverse=True)
    return records


def detect_defects(
    segment_id: str,
    skinned_positions: np.ndarray,
    rest_positions: np.ndarray,
    topology: MeshTopology,
    weights: np.ndarray,
    joint_order: list[str],
    config: dict[str, Any],
) -> DefectReport:
    ratio_limit = float(config.get("stretch_ratio_limit", 2.0))
    abs_excess_m = float(config.get("stretch_abs_excess_m", 0.06))
    depth_min_m = float(config.get("penetration_depth_m", 0.015))
    bary_eps = float(config.get("penetration_bary_eps", 1e-6))
    depth_max_m = float(config.get("penetration_max_depth_m", 0.12))
    topo_radius = int(config.get("penetration_topo_radius", 2))
    local_face_mask = topology.local_face_mask(radius=topo_radius)
    # Incident faces are always local; keep the explicit incidence exclusion too.
    local_face_mask = local_face_mask | topology.incident_face_mask

    report = DefectReport(segment_id=segment_id)
    frame_count = skinned_positions.shape[0]
    for frame in range(frame_count):
        stretch_records = detect_stretch_frame(
            skinned_positions[frame], topology, weights, joint_order,
            ratio_limit, abs_excess_m, frame)
        penetration_records = detect_penetration_frame(
            skinned_positions[frame], topology, weights, joint_order,
            depth_min_m, bary_eps, frame, depth_max_m, local_face_mask)
        crossing_records = detect_edge_face_crossings_frame(
            skinned_positions[frame], rest_positions, topology, weights, joint_order, frame)
        penetration_records = penetration_records + crossing_records
        report.stretch_records.extend(stretch_records)
        report.penetration_records.extend(penetration_records)
        if stretch_records:
            report.stretch_by_frame[frame] = [item["edge_id"] for item in stretch_records]
        if penetration_records:
            unique_vertices = sorted({item["vertex_id"] for item in penetration_records})
            report.penetration_by_frame[frame] = unique_vertices

    stretch_edges = {item["edge_id"] for item in report.stretch_records}
    penetration_vertices = {item["vertex_id"] for item in report.penetration_records}
    crossing_records = [item for item in report.penetration_records
                        if item.get("method") == "edge_triangle_cross"]
    oriented_records = [item for item in report.penetration_records
                        if item.get("method") == "vertex_face_oriented"]
    stretch_frames = sorted(report.stretch_by_frame)
    penetration_frames = sorted(report.penetration_by_frame)
    max_ratio = max((item["ratio"] for item in report.stretch_records), default=0.0)
    max_depth = max((item["depth_m"] for item in report.penetration_records), default=0.0)
    report.stats = {
        "stretch_record_count": len(report.stretch_records),
        "stretch_unique_edge_count": len(stretch_edges),
        "stretch_frame_count": len(stretch_frames),
        "stretch_frames": stretch_frames,
        "stretch_edge_ids": sorted(stretch_edges),
        "max_stretch_ratio": float(max_ratio),
        "penetration_record_count": len(report.penetration_records),
        "penetration_crossing_count": len(crossing_records),
        "penetration_oriented_count": len(oriented_records),
        "penetration_unique_vertex_count": len(penetration_vertices),
        "penetration_frame_count": len(penetration_frames),
        "penetration_frames": penetration_frames,
        "penetration_vertex_ids": sorted(penetration_vertices),
        "max_penetration_depth_m": float(max_depth),
        "thresholds": {
            "stretch_ratio_limit": ratio_limit,
            "stretch_abs_excess_m": abs_excess_m,
            "penetration_depth_m": depth_min_m,
            "penetration_max_depth_m": depth_max_m,
            "penetration_topo_radius": topo_radius,
        },
    }
    return report
