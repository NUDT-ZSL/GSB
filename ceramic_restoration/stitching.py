from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .holes import HoleRecord
from .mesh import (
    Mesh,
    boundary_edge_incidence,
    extract_boundary_loops,
    face_normals,
    vertex_normals,
)
from .patches import PatchMesh
from .util import angle_between_deg, unit_vector


@dataclass
class StitchedResult:
    mesh: Mesh
    patches: list[PatchMesh]
    patch_global_indices: dict[str, np.ndarray]
    patch_face_ranges: dict[str, tuple[int, int]]
    edge_report: list[dict]
    region_face_indices: dict[str, np.ndarray]
    region_vertex_indices: dict[str, np.ndarray]
    vertex_regions: np.ndarray
    boundary_band_ratio: np.ndarray
    band_widths: dict[str, float]
    summary: dict[str, Any] = field(default_factory=dict)

    def edge_report_document(self) -> dict:
        return {
            "format": "boundary-normal-angle-report v1",
            "edge_count": len(self.edge_report),
            "regions": sorted(self.region_face_indices),
            "threshold_deg": self.summary.get("threshold_deg"),
            "max_normal_angle_deg": self.summary.get("max_normal_angle_deg"),
            "over_threshold_count": self.summary.get("over_threshold_count"),
            "edges": self.edge_report,
        }


def _point_segment_distances(points: np.ndarray, starts: np.ndarray, ends: np.ndarray) -> np.ndarray:
    result = np.full(len(points), np.inf, dtype=np.float64)
    for start, end in zip(starts, ends):
        segment = end - start
        length2 = float(np.dot(segment, segment))
        if length2 < 1.0e-20:
            distances = np.linalg.norm(points - start, axis=1)
        else:
            t = np.clip(((points - start) @ segment) / length2, 0.0, 1.0)
            projection = start + t[:, None] * segment
            distances = np.linalg.norm(points - projection, axis=1)
        result = np.minimum(result, distances)
    return result


def _boundary_band_ratio(
    points: np.ndarray,
    starts: np.ndarray,
    ends: np.ndarray,
    widths: np.ndarray,
) -> np.ndarray:
    ratio = np.zeros(len(points), dtype=np.float64)
    for start, end, width in zip(starts, ends, widths):
        segment = end - start
        length2 = float(np.dot(segment, segment))
        if length2 < 1.0e-20:
            distances = np.linalg.norm(points - start, axis=1)
        else:
            t = np.clip(((points - start) @ segment) / length2, 0.0, 1.0)
            projection = start + t[:, None] * segment
            distances = np.linalg.norm(points - projection, axis=1)
        candidate = np.clip(1.0 - distances / max(float(width), 1.0e-9), 0.0, 1.0)
        ratio = np.maximum(ratio, candidate)
    return ratio


def _boundary_face_lookup(mesh: Mesh) -> dict[tuple[int, int], int]:
    result: dict[tuple[int, int], int] = {}
    for a, b, face_id in boundary_edge_incidence(mesh.faces):
        result[(min(a, b), max(a, b))] = face_id
    return result


def _patch_boundary_face_lookup(patch: PatchMesh) -> dict[tuple[int, int], int]:
    boundary = set(int(value) for value in patch.boundary_local_indices)
    result: dict[tuple[int, int], int] = {}
    for face_id, face in enumerate(patch.faces):
        for a, b in ((int(face[0]), int(face[1])), (int(face[1]), int(face[2])), (int(face[2]), int(face[0]))):
            if a in boundary and b in boundary:
                key = (min(a, b), max(a, b))
                if key not in result:
                    result[key] = face_id
    return result


def stitch_patches(
    original: Mesh,
    patches: list[PatchMesh],
    holes: list[HoleRecord],
    *,
    stitching: dict,
    holes_by_id: dict[str, HoleRecord] | None = None,
) -> StitchedResult:
    holes_by_id = holes_by_id or {hole.hole_id: hole for hole in holes}
    original_normals = vertex_normals(original.vertices, original.faces)
    original_face_normals = face_normals(original.vertices, original.faces)
    original_boundary_faces = _boundary_face_lookup(original)

    vertices_parts = [original.vertices.copy()]
    faces_parts = [original.faces.copy()]
    region_face_parts = [np.full(original.face_count, "original", dtype=object)]
    vertex_region_parts = [np.full(original.vertex_count, "original", dtype=object)]
    boundary_region_assignments: list[tuple[np.ndarray, str]] = []
    next_vertex = original.vertex_count
    patch_global_indices: dict[str, np.ndarray] = {}
    patch_face_ranges: dict[str, tuple[int, int]] = {}
    region_face_indices: dict[str, np.ndarray] = {}
    region_vertex_indices: dict[str, np.ndarray] = {}
    boundary_starts: list[np.ndarray] = []
    boundary_ends: list[np.ndarray] = []
    boundary_widths: list[np.ndarray] = []
    edge_report: list[dict] = []
    face_offset = original.face_count
    threshold = float(stitching.get("normal_threshold_deg", 8.0))
    band_widths: dict[str, float] = {}

    patches_sorted = sorted(patches, key=lambda item: item.region_id)
    for patch in patches_sorted:
        if patch.hole_id not in holes_by_id:
            raise ValueError(f"patch {patch.patch_id} references unknown hole {patch.hole_id}")
        hole = holes_by_id[patch.hole_id]
        boundary_count = len(patch.boundary_local_indices)
        global_map = np.empty(len(patch.vertices), dtype=np.int64)
        global_map[:boundary_count] = patch.boundary_global_indices
        global_map[boundary_count:] = np.arange(next_vertex, next_vertex + len(patch.vertices) - boundary_count)
        next_vertex += len(patch.vertices) - boundary_count
        patch_global_indices[patch.patch_id] = global_map
        vertices_parts.append(patch.vertices[boundary_count:])

        patch_faces_global = global_map[patch.faces]
        patch_face_start = face_offset
        patch_face_stop = face_offset + len(patch.faces)
        face_offset = patch_face_stop
        patch_face_ranges[patch.patch_id] = (patch_face_start, patch_face_stop)
        faces_parts.append(patch_faces_global)
        region_face_parts.append(np.full(len(patch.faces), patch.region_id, dtype=object))
        region_face_indices[patch.region_id] = np.arange(
            patch_face_start, patch_face_stop, dtype=np.int64
        )
        region_vertex_indices[patch.region_id] = np.unique(
            np.concatenate([patch.boundary_global_indices, global_map[boundary_count:]])
        )
        boundary_region_assignments.append((patch.boundary_global_indices, patch.region_id))
        if len(patch.vertices) > boundary_count:
            vertex_region_parts.append(
                np.full(len(patch.vertices) - boundary_count, patch.region_id, dtype=object)
            )
        boundary_starts.append(patch.boundary_global_indices)
        boundary_ends.append(np.roll(patch.boundary_global_indices, -1))
        boundary_widths.append(np.full(boundary_count, patch.band_width, dtype=np.float64))
        band_widths[patch.region_id] = patch.band_width

        local_boundary_faces = _patch_boundary_face_lookup(patch)
        boundary_local_to_global = patch.boundary_global_indices
        for index in range(boundary_count):
            local_a = index
            local_b = (index + 1) % boundary_count
            global_a = int(boundary_local_to_global[local_a])
            global_b = int(boundary_local_to_global[local_b])
            original_face = original_boundary_faces.get((min(global_a, global_b), max(global_a, global_b)))
            patch_face_local = local_boundary_faces.get((min(local_a, local_b), max(local_a, local_b)))
            if original_face is None or patch_face_local is None:
                continue
            original_side_normals = original_normals[[global_a, global_b]]
            original_side_normal = unit_vector(original_side_normals.mean(axis=0))
            patch_side_normal = unit_vector(patch.vertex_normals[[local_a, local_b]].mean(axis=0))
            raw_angle = float(
                angle_between_deg(
                    original_face_normals[original_face],
                    patch.raw_face_normals[patch_face_local],
                )
            )
            constrained_angle = float(angle_between_deg(original_side_normal, patch_side_normal))
            midpoint = 0.5 * (
                original.vertices[global_a] + original.vertices[global_b]
            )
            edge_report.append(
                {
                    "edge_id": f"stitch:{patch.region_id}:{index:03d}",
                    "region_id": patch.region_id,
                    "hole_id": patch.hole_id,
                    "patch_id": patch.patch_id,
                    "source_kind": patch.source_kind,
                    "source_label": "对称映射",
                    "vertex_a": global_a,
                    "vertex_b": global_b,
                    "local_vertex_a": local_a,
                    "local_vertex_b": local_b,
                    "midpoint": midpoint.tolist(),
                    "original_face_id": int(original_face),
                    "patch_face_local_id": int(patch_face_local),
                    "patch_face_global_id": int(patch_face_start + patch_face_local),
                    "raw_normal_angle_deg": raw_angle,
                    "normal_angle_deg": constrained_angle,
                    "threshold_deg": threshold,
                    "over_threshold": bool(constrained_angle > threshold + 1.0e-12),
                    "normal_constraint_strength": patch.normal_constraint_strength,
                    "transition_band_width": patch.band_width,
                    "seam_is_shared_vertex_pair": True,
                }
            )

    merged_vertices = np.concatenate(vertices_parts, axis=0)
    merged_faces = np.concatenate(faces_parts, axis=0)
    merged_regions = np.concatenate(region_face_parts, axis=0)
    vertex_regions = np.concatenate(vertex_region_parts, axis=0)
    for indices, region_id in boundary_region_assignments:
        vertex_regions[indices] = region_id
    complete = Mesh(merged_vertices, merged_faces, merged_regions, name="stitched_complete")

    all_starts = np.concatenate(boundary_starts, axis=0) if boundary_starts else np.zeros(0, dtype=np.int64)
    all_ends = np.concatenate(boundary_ends, axis=0) if boundary_ends else np.zeros(0, dtype=np.int64)
    all_widths = (
        np.concatenate(boundary_widths, axis=0)
        if boundary_widths
        else np.zeros(0, dtype=np.float64)
    )
    if len(all_starts):
        boundary_band_ratio = _boundary_band_ratio(
            complete.vertices,
            complete.vertices[all_starts],
            complete.vertices[all_ends],
            all_widths,
        )
    else:
        boundary_band_ratio = np.zeros(complete.vertex_count, dtype=np.float64)

    residual_boundary_edges = len(extract_boundary_loops(complete.faces, complete.vertices))
    max_angle = max((record["normal_angle_deg"] for record in edge_report), default=0.0)
    over_count = sum(1 for record in edge_report if record["over_threshold"])
    summary = {
        "threshold_deg": threshold,
        "max_normal_angle_deg": float(max_angle),
        "mean_normal_angle_deg": float(
            np.mean([record["normal_angle_deg"] for record in edge_report])
        )
        if edge_report
        else 0.0,
        "max_raw_normal_angle_deg": float(
            max((record["raw_normal_angle_deg"] for record in edge_report), default=0.0)
        ),
        "over_threshold_count": int(over_count),
        "boundary_edge_count": len(edge_report),
        "residual_boundary_loop_count": int(residual_boundary_edges),
        "watertight_after_stitch": residual_boundary_edges == 0,
        "inserted_transition_vertex_count": int(
            sum(len(patch.vertices) - len(patch.boundary_global_indices) for patch in patches_sorted)
        ),
        "transition_band_widths": band_widths,
    }
    return StitchedResult(
        mesh=complete,
        patches=patches_sorted,
        patch_global_indices=patch_global_indices,
        patch_face_ranges=patch_face_ranges,
        edge_report=edge_report,
        region_face_indices=region_face_indices,
        region_vertex_indices=region_vertex_indices,
        vertex_regions=vertex_regions,
        boundary_band_ratio=boundary_band_ratio,
        band_widths=band_widths,
        summary=summary,
    )
