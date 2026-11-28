from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .geometry import closest_points_on_triangles
from .holes import HoleRecord
from .mesh import (
    Mesh,
    boundary_edge_incidence,
    face_normals,
    triangle_areas,
    vertex_normals,
)
from .util import (
    invert_transform,
    reflection_matrix,
    rotation_z,
    sha256_bytes,
    transform_points,
    unit_vector,
)


@dataclass
class PatchMesh:
    candidate_id: str
    patch_id: str
    hole_id: str
    region_id: str
    source_kind: str
    vertices: np.ndarray
    faces: np.ndarray
    vertex_normals: np.ndarray
    raw_face_normals: np.ndarray
    boundary_local_indices: np.ndarray
    boundary_global_indices: np.ndarray
    ring_vertex_indices: list[np.ndarray]
    center_vertex_index: int
    transform: np.ndarray
    source_faces: np.ndarray
    source_vertices: np.ndarray
    source_points: np.ndarray
    projection_distances: np.ndarray
    params: dict
    band_width: float
    normal_constraint_strength: float
    metadata: dict = field(default_factory=dict)

    @property
    def area(self) -> float:
        return float(triangle_areas(self.vertices, self.faces).sum())

    def record(self, *, selected: bool = True) -> dict:
        return {
            "candidate_id": self.candidate_id,
            "patch_id": self.patch_id,
            "hole_id": self.hole_id,
            "region_id": self.region_id,
            "source_kind": self.source_kind,
            "source_region": {
                "face_indices": self.source_faces.tolist(),
                "vertex_indices": self.source_vertices.tolist(),
                "face_count": int(len(self.source_faces)),
                "vertex_count": int(len(self.source_vertices)),
                "source_points_bounds": {
                    "min": self.source_points.min(axis=0).tolist(),
                    "max": self.source_points.max(axis=0).tolist(),
                },
            },
            "mapping_transform": {
                "matrix_row_major": self.transform.tolist(),
                "kind": "reflection_across_vertical_plane",
                "invertible": True,
            },
            "expected_coverage_area": self.area,
            "boundary_vertex_count": int(len(self.boundary_global_indices)),
            "interior_vertex_count": int(len(self.vertices) - len(self.boundary_global_indices)),
            "face_count": int(len(self.faces)),
            "transition_band_width": self.band_width,
            "normal_constraint_strength": self.normal_constraint_strength,
            "source_projection_max_distance": float(self.projection_distances.max())
            if len(self.projection_distances)
            else 0.0,
            "source_projection_mean_distance": float(self.projection_distances.mean())
            if len(self.projection_distances)
            else 0.0,
            "selected": selected,
            "params": self.params,
            "metadata": self.metadata,
            "source_label": "对称映射",
        }


def symmetry_matrix_for_parameters(
    symmetry: dict,
    *,
    mirror_angle_deg: float | None = None,
) -> np.ndarray:
    normal = np.asarray(symmetry["mirror_plane_normal"], dtype=np.float64)
    angle_deg = (
        float(symmetry.get("mirror_angle_deg", 0.0))
        if mirror_angle_deg is None
        else float(mirror_angle_deg)
    )
    rotated_normal = rotation_z(math.radians(angle_deg)) @ normal
    point = np.asarray(symmetry.get("axis_point", [0.0, 0.0, 0.0]), dtype=np.float64)
    return reflection_matrix(rotated_normal, point)


def _disk_vertices(
    hole: HoleRecord,
    transform: np.ndarray,
    source_mesh: Mesh,
    *,
    transition_count: int,
    boundary_face_normals: np.ndarray,
) -> tuple[np.ndarray, list[np.ndarray], int, np.ndarray, np.ndarray, np.ndarray]:
    boundary_points = hole.points.copy()
    count = len(boundary_points)
    center = boundary_points.mean(axis=0)
    # A target-side planar interpolation is intentionally used only as a query
    # tiling.  Each interior query is then projected to the mirrored intact
    # surface and mapped back, yielding a curved patch with the scan's boundary
    # vertices preserved exactly.
    ring_points: list[np.ndarray] = [boundary_points]
    fractions = np.linspace(1.0, 0.0, transition_count + 2)[1:-1]
    # The first ring is placed along the tangent plane of the original
    # boundary.  A purely radial chord would meet the scan at an avoidable
    # dihedral angle; a tangent-plane step physically suppresses that jump.
    first_ring = np.empty_like(boundary_points)
    radius = np.linalg.norm(boundary_points - center[None, :], axis=1)
    step_scale = min(0.04, max(0.0, 1.0 - float(fractions[0])))
    for index, point in enumerate(boundary_points):
        next_point = boundary_points[(index + 1) % count]
        edge = next_point - point
        radial = center - point
        face_normal = unit_vector(boundary_face_normals[index])
        tangent = unit_vector(np.cross(edge, face_normal), radial)
        if float(np.dot(tangent, radial)) < 0.0:
            tangent = -tangent
        step = max(float(radius[index]) * step_scale, 1.0e-6)
        first_ring[index] = point + tangent * step
    ring_points.append(first_ring)
    for fraction in fractions[1:]:
        ring_points.append(center[None, :] + float(fraction) * (boundary_points - center))
    center_index = count + (transition_count) * count

    query_points = np.concatenate(
        [points for points in ring_points[1:]] + [center[None, :]], axis=0
    )
    inv = invert_transform(transform)
    source_queries = transform_points(query_points, transform)
    source_points, source_face_ids, bary, distances = closest_points_on_triangles(
        source_queries, source_mesh.vertices, source_mesh.faces
    )
    target_points = transform_points(source_points, inv)
    vertices = np.concatenate([boundary_points, target_points], axis=0)
    ring_vertex_indices: list[np.ndarray] = []
    cursor = count
    for _ in range(transition_count):
        ring_vertex_indices.append(np.arange(cursor, cursor + count, dtype=np.int64))
        cursor += count
    return (
        vertices,
        ring_vertex_indices,
        center_index,
        source_face_ids,
        source_points,
        distances,
    )


def _build_disk_faces(
    boundary_count: int,
    ring_vertex_indices: list[np.ndarray],
    center_index: int,
) -> np.ndarray:
    rings = [np.arange(boundary_count, dtype=np.int64), *ring_vertex_indices]
    faces: list[tuple[int, int, int]] = []
    for level in range(len(rings) - 1):
        ring0 = rings[level]
        ring1 = rings[level + 1]
        for i in range(boundary_count):
            ni = (i + 1) % boundary_count
            a = int(ring0[i])
            b = int(ring0[ni])
            c = int(ring1[i])
            d = int(ring1[ni])
            # Use the near ring vertex in the seam-adjacent triangle.  The
            # other diagonal places the opposite ring vertex on the seam face
            # and can create a large, purely triangulation-induced normal
            # jump even when the patch surface is smooth.
            faces.append((a, c, b))
            faces.append((b, c, d))
    last_ring = rings[-1]
    for i in range(boundary_count):
        ni = (i + 1) % boundary_count
        faces.append((int(last_ring[i]), center_index, int(last_ring[ni])))
    return np.asarray(faces, dtype=np.int64)


def _orient_patch(
    vertices: np.ndarray,
    faces: np.ndarray,
    boundary_vertex_normals: np.ndarray,
) -> np.ndarray:
    normals = face_normals(vertices, faces)
    expected = unit_vector(boundary_vertex_normals.mean(axis=0), np.array([0.0, 0.0, 1.0]))
    if float(np.dot(normals.mean(axis=0), expected)) < 0.0:
        return faces[:, [0, 2, 1]].copy()
    return faces


def _repair_face_orientation(
    vertices: np.ndarray,
    faces: np.ndarray,
    boundary_vertex_normals: np.ndarray,
    boundary_count: int,
) -> np.ndarray:
    """Flip individually folded strip triangles against the local normal field."""

    faces = faces.copy()
    for _ in range(4):
        normals = face_normals(vertices, faces)
        vertex_normal_field = vertex_normals(vertices, faces)
        expected = vertex_normal_field[faces].mean(axis=1)
        dots = np.sum(normals * expected, axis=1)
        flip = dots < 0.0
        if not np.any(flip):
            break
        faces[flip] = faces[flip][:, [0, 2, 1]]
    return faces


def _enforce_seam_face_orientation(
    vertices: np.ndarray,
    faces: np.ndarray,
    boundary_count: int,
    boundary_face_normals: np.ndarray,
) -> np.ndarray:
    faces = faces.copy()
    normals = face_normals(vertices, faces)
    for index in range(boundary_count):
        a = index
        b = (index + 1) % boundary_count
        candidates = [
            face_id
            for face_id, face in enumerate(faces)
            if a in face and b in face
        ]
        if not candidates:
            continue
        face_id = candidates[0]
        if float(np.dot(normals[face_id], boundary_face_normals[index])) < 0.0:
            faces[face_id] = faces[face_id][[0, 2, 1]]
            normals[face_id] = -normals[face_id]
    return faces


def _effective_patch_normals(
    vertices: np.ndarray,
    faces: np.ndarray,
    boundary_count: int,
    boundary_vertex_normals: np.ndarray,
    strength: float,
    transition_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    raw_face_normals = face_normals(vertices, faces)
    raw_vertex_normals = vertex_normals(vertices, faces)
    effective = raw_vertex_normals.copy()
    total_rings = transition_count + 2
    for vertex in range(len(vertices)):
        if vertex < boundary_count:
            weight = strength
            target = boundary_vertex_normals[vertex]
        else:
            ring_index = (vertex - boundary_count) // boundary_count
            fraction = 1.0 - (ring_index + 1) / total_rings
            weight = strength * max(0.0, fraction)
            # Interpolate the nearest boundary normal by angular position.
            source_index = (vertex - boundary_count) % boundary_count
            target = boundary_vertex_normals[source_index]
        blend = (1.0 - weight) * raw_vertex_normals[vertex] + weight * target
        effective[vertex] = unit_vector(blend, raw_vertex_normals[vertex])
    return effective, raw_face_normals


def build_symmetry_patch(
    mesh: Mesh,
    hole: HoleRecord,
    symmetry: dict,
    *,
    stitching: dict,
    symmetry_angle_deg: float | None = None,
    transitions_per_patch: int | None = None,
    patch_suffix: str = "symmetry_mirror",
) -> PatchMesh:
    transform = symmetry_matrix_for_parameters(symmetry, mirror_angle_deg=symmetry_angle_deg)
    original_face_normals = face_normals(mesh.vertices, mesh.faces)
    incidence = {
        (min(a, b), max(a, b)): face_id
        for a, b, face_id in boundary_edge_incidence(mesh.faces)
    }
    boundary_face_normals = []
    for index, vertex_a in enumerate(hole.vertex_indices):
        vertex_b = hole.vertex_indices[(index + 1) % len(hole.vertex_indices)]
        face_id = incidence.get((min(vertex_a, vertex_b), max(vertex_a, vertex_b)))
        if face_id is None:
            boundary_face_normals.append(
                unit_vector(
                    hole.boundary_vertex_normals[index]
                    + hole.boundary_vertex_normals[
                        (index + 1) % len(hole.vertex_indices)
                    ]
                )
            )
        else:
            boundary_face_normals.append(original_face_normals[face_id])
    boundary_face_normals_array = np.asarray(boundary_face_normals, dtype=np.float64)
    transition_count = int(
        stitching.get("transitions_per_patch", 4)
        if transitions_per_patch is None
        else transitions_per_patch
    )
    transition_count = max(2, transition_count)
    vertices, rings, center_index, source_faces, source_points, distances = _disk_vertices(
        hole,
        transform,
        mesh,
        transition_count=transition_count,
        boundary_face_normals=boundary_face_normals_array,
    )
    faces = _build_disk_faces(len(hole.vertex_indices), rings, center_index)
    faces = _orient_patch(vertices, faces, hole.boundary_vertex_normals)
    faces = _repair_face_orientation(
        vertices,
        faces,
        hole.boundary_vertex_normals,
        len(hole.vertex_indices),
    )
    faces = _enforce_seam_face_orientation(
        vertices,
        faces,
        len(hole.vertex_indices),
        boundary_face_normals_array,
    )
    strength = float(stitching.get("normal_constraint_strength", 0.8))
    effective_normals, raw_face_normals = _effective_patch_normals(
        vertices,
        faces,
        len(hole.vertex_indices),
        hole.boundary_vertex_normals,
        strength,
        transition_count,
    )
    band_width = float(stitching.get("transition_width_base", 0.06)) * max(
        float(strength), 1.0e-6
    )
    unique_source_faces = np.unique(source_faces)
    source_vertices = np.unique(mesh.faces[unique_source_faces].reshape(-1))
    patch_id = f"patch_{hole.hole_id}_{patch_suffix}"
    candidate_id = f"cand_{hole.hole_id}_{patch_suffix}"
    params = {
        "mirror_angle_deg": float(
            symmetry.get("mirror_angle_deg", 0.0)
            if symmetry_angle_deg is None
            else symmetry_angle_deg
        ),
        "transitions_per_patch": transition_count,
        "normal_constraint_strength": strength,
        "transition_width_base": float(stitching.get("transition_width_base", 0.06)),
    }
    return PatchMesh(
        candidate_id=candidate_id,
        patch_id=patch_id,
        hole_id=hole.hole_id,
        region_id=hole.hole_id,
        source_kind="symmetry_mapping",
        vertices=vertices,
        faces=faces,
        vertex_normals=effective_normals,
        raw_face_normals=raw_face_normals,
        boundary_local_indices=np.arange(len(hole.vertex_indices), dtype=np.int64),
        boundary_global_indices=np.asarray(hole.vertex_indices, dtype=np.int64),
        ring_vertex_indices=rings,
        center_vertex_index=center_index,
        transform=transform,
        source_faces=unique_source_faces,
        source_vertices=source_vertices,
        source_points=source_points,
        projection_distances=distances,
        params=params,
        band_width=band_width,
        normal_constraint_strength=strength,
        metadata={
            "boundary_points_preserved": True,
            "boundary_sha256": sha256_bytes(
                np.ascontiguousarray(hole.points, dtype=np.float64).tobytes()
            ),
            "region_kind": hole.region_kind,
        },
    )


def build_candidate_catalog(
    mesh: Mesh,
    holes: list[HoleRecord],
    symmetry: dict,
    stitching: dict,
    region_config: dict | None = None,
) -> tuple[list[PatchMesh], list[dict]]:
    region_config = region_config or {}
    patches: list[PatchMesh] = []
    records: list[dict] = []
    for hole in holes:
        region = region_config.get(hole.hole_id, {})
        angle = float(
            region.get("symmetry_angle_deg", symmetry.get("mirror_angle_deg", 0.0))
        )
        patch = build_symmetry_patch(
            mesh,
            hole,
            symmetry,
            stitching=stitching,
            symmetry_angle_deg=angle,
        )
        selected_id = region.get("patch_candidate", patch.candidate_id)
        selected = selected_id == patch.candidate_id
        patches.append(patch)
        records.append(patch.record(selected=selected))
    return patches, records
