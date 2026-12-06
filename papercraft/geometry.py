from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .models import Plan


@dataclass
class GeometryResult:
    poses: list[np.ndarray]
    face_points: list[dict[str, np.ndarray]]
    connection_results: list[dict[str, Any]]
    translations: np.ndarray
    coordinate_adjusted_points: list[dict[str, np.ndarray]]
    ls_info: dict[str, Any] = field(default_factory=dict)
    closure_tolerance_mm: float = 1e-4


def rotation_about_axis(origin: np.ndarray, direction: np.ndarray, angle_deg: float) -> np.ndarray:
    """Return a homogeneous 4x4 transform rotating around a world-space axis."""
    origin = np.asarray(origin, dtype=float).reshape(3)
    axis = np.asarray(direction, dtype=float).reshape(3)
    norm = float(np.linalg.norm(axis))
    if norm < 1e-12:
        raise ValueError("Fold axis direction must be non-zero")
    axis = axis / norm
    theta = math.radians(float(angle_deg))
    cosine = math.cos(theta)
    sine = math.sin(theta)
    cross_matrix = np.array(
        [
            [0.0, -axis[2], axis[1]],
            [axis[2], 0.0, -axis[0]],
            [-axis[1], axis[0], 0.0],
        ],
        dtype=float,
    )
    rotation3 = np.eye(3) + sine * cross_matrix + (1.0 - cosine) * (cross_matrix @ cross_matrix)
    transform = np.eye(4)
    transform[:3, :3] = rotation3
    transform[:3, 3] = origin - rotation3 @ origin
    return transform


def apply_pose(pose: np.ndarray, points_xy: np.ndarray) -> np.ndarray:
    points = np.asarray(points_xy, dtype=float).reshape(-1, 2)
    homogeneous = np.column_stack(
        [points[:, 0], points[:, 1], np.zeros(len(points)), np.ones(len(points))]
    )
    transformed = (pose @ homogeneous.T).T
    return transformed[:, :3]


def normal_of_pose(pose: np.ndarray) -> np.ndarray:
    return pose[:3, :3] @ np.array([0.0, 0.0, 1.0])


def angle_between_vectors(vector_a: np.ndarray, vector_b: np.ndarray) -> float:
    a = np.asarray(vector_a, dtype=float).reshape(3)
    b = np.asarray(vector_b, dtype=float).reshape(3)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator < 1e-15:
        return float("nan")
    cosine = float(np.dot(a, b) / denominator)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _infer_fold_sign(
    plan: Plan,
    parent_index: int,
    child_index: int,
    crease_vertex_a: str,
    crease_vertex_b: str,
    angle_deg: float,
    parent_pose: np.ndarray,
    axis_a_world: np.ndarray,
    axis_b_world: np.ndarray,
) -> int:
    child_face = plan.faces[child_index]
    coords = [plan.vertex_map[vertex_id] for vertex_id in child_face.vertex_ids]
    centroid_xy = np.array([sum(vertex.x for vertex in coords) / len(coords), sum(vertex.y for vertex in coords) / len(coords)])
    flat_center = apply_pose(parent_pose, centroid_xy)[0]
    axis_midpoint = (axis_a_world + axis_b_world) / 2.0
    parent_normal = normal_of_pose(parent_pose)
    direction = axis_b_world - axis_a_world

    best_sign = 1
    best_score = -math.inf
    for sign in (1, -1):
        rotation = rotation_about_axis(axis_a_world, direction, sign * angle_deg)
        candidate_homogeneous = rotation @ np.array([flat_center[0], flat_center[1], flat_center[2], 1.0])
        candidate_center = candidate_homogeneous[:3]
        score = float(np.dot(candidate_center - axis_midpoint, parent_normal))
        if score > best_score:
            best_score = score
            best_sign = sign
    return best_sign


def build_face_poses(plan: Plan) -> list[np.ndarray]:
    face_count = len(plan.faces)
    poses = [np.eye(4) for _ in range(face_count)]
    assigned = [False] * face_count
    assigned[0] = True

    adjacency: list[list[tuple[int, Any, Any]]] = [[] for _ in range(face_count)]
    crease_map = plan.crease_map
    for connection in plan.connections:
        if connection.kind != "hinge" or not connection.crease_id or connection.crease_id not in crease_map:
            continue
        crease = crease_map[connection.crease_id]
        adjacency[connection.face_a].append((connection.face_b, connection, crease))
        adjacency[connection.face_b].append((connection.face_a, connection, crease))

    queue = [0]
    while queue:
        parent_index = queue.pop(0)
        parent_pose = poses[parent_index]
        for child_index, connection, crease in adjacency[parent_index]:
            if assigned[child_index]:
                continue
            angle_deg = (
                connection.target_angle
                if connection.target_angle is not None
                else (connection.angle_min + connection.angle_max) / 2.0
            )
            vertex_a = plan.vertex_map[crease.vertex_a]
            vertex_b = plan.vertex_map[crease.vertex_b]
            axis_a_world = apply_pose(parent_pose, np.array([[vertex_a.x, vertex_a.y]]))[0]
            axis_b_world = apply_pose(parent_pose, np.array([[vertex_b.x, vertex_b.y]]))[0]

            if connection.fold_sign in (1, -1):
                sign = int(connection.fold_sign)
            else:
                sign = _infer_fold_sign(
                    plan,
                    parent_index,
                    child_index,
                    crease.vertex_a,
                    crease.vertex_b,
                    angle_deg,
                    parent_pose,
                    axis_a_world,
                    axis_b_world,
                )

            axis_direction = axis_b_world - axis_a_world
            fold_rotation = rotation_about_axis(axis_a_world, axis_direction, sign * angle_deg)
            poses[child_index] = fold_rotation @ parent_pose
            assigned[child_index] = True
            queue.append(child_index)

    return poses


def build_face_points(plan: Plan, poses: list[np.ndarray]) -> list[dict[str, np.ndarray]]:
    face_points: list[dict[str, np.ndarray]] = []
    for face in plan.faces:
        coordinates = np.array(
            [[plan.vertex_map[vertex_id].x, plan.vertex_map[vertex_id].y] for vertex_id in face.vertex_ids],
            dtype=float,
        )
        world_points = apply_pose(poses[face.index], coordinates)
        face_points.append(
            {vertex_id: world_points[index] for index, vertex_id in enumerate(face.vertex_ids)}
        )
    return face_points


def least_squares_face_translations(
    plan: Plan,
    face_points: list[dict[str, np.ndarray]],
    closure_weight: float = 1000.0,
    regularization: float = 1e-3,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Solve weighted LS corrections to whole-face translations.

    Orientation and fold angles remain from the kinematic hierarchy.  Each closure
    pair contributes a 3D equality residual; a tiny prior keeps the global assembly
    fixed and selects the minimum-norm adjustment.
    """
    face_count = len(plan.faces)
    pair_count = sum(len(connection.endpoint_pairs) for connection in plan.connections)
    variable_count = 3 * face_count
    row_count = 3 * pair_count + 3 * face_count
    design = np.zeros((row_count, variable_count), dtype=float)
    target = np.zeros(row_count, dtype=float)
    row = 0
    sqrt_weight = math.sqrt(closure_weight)
    sqrt_regularization = math.sqrt(regularization)

    for connection in plan.connections:
        face_a = connection.face_a
        face_b = connection.face_b
        for vertex_a, vertex_b in connection.endpoint_pairs:
            point_a = face_points[face_a][vertex_a]
            point_b = face_points[face_b][vertex_b]
            initial_residual = point_a - point_b
            for axis in range(3):
                design[row, 3 * face_a + axis] = sqrt_weight
                design[row, 3 * face_b + axis] -= sqrt_weight
                target[row] = -sqrt_weight * initial_residual[axis]
                row += 1

    for face_index in range(face_count):
        for axis in range(3):
            design[row, 3 * face_index + axis] = sqrt_regularization
            target[row] = 0.0
            row += 1

    solution, residual_norm, rank, singular_values = np.linalg.lstsq(design, target, rcond=None)
    translations = solution.reshape(face_count, 3)
    adjusted_design_residual = design @ solution - target
    info = {
        "method": "weighted_least_squares_face_translation",
        "closure_weight": closure_weight,
        "regularization": regularization,
        "rank": int(rank),
        "singular_min": float(np.min(singular_values)) if len(singular_values) else 0.0,
        "ls_objective_residual_norm": float(np.linalg.norm(adjusted_design_residual)),
        "translations_mm": translations.tolist(),
    }
    return translations, info


def least_squares_coordinate_adjustment(
    plan: Plan,
    face_points: list[dict[str, np.ndarray]],
    closure_weight: float = 1_000_000.0,
    fidelity_weight: float = 1.0,
) -> tuple[list[dict[str, np.ndarray]], dict[str, Any]]:
    """Solve weighted LS corrections for every face-vertex occurrence.

    Closure pair equalities are high-weight observations; the generated kinematic
    coordinates are soft priors.  This produces the best-fit adjusted 3D positions
    for edges that cannot be closed by the hierarchical rigid fold alone.
    """
    occurrences: list[tuple[int, str]] = []
    occurrence_index: dict[tuple[int, str], int] = {}
    for face in plan.faces:
        for vertex_id in face.vertex_ids:
            occurrence_index[(face.index, vertex_id)] = len(occurrences)
            occurrences.append((face.index, vertex_id))

    generated = np.array(
        [face_points[face_index][vertex_id] for face_index, vertex_id in occurrences],
        dtype=float,
    )
    pair_count = sum(len(connection.endpoint_pairs) for connection in plan.connections)
    variable_count = 3 * len(occurrences)
    row_count = 3 * pair_count + variable_count
    design = np.zeros((row_count, variable_count), dtype=float)
    target = np.zeros(row_count, dtype=float)
    closure_scale = math.sqrt(closure_weight)
    fidelity_scale = math.sqrt(fidelity_weight)
    row = 0

    for connection in plan.connections:
        for vertex_a, vertex_b in connection.endpoint_pairs:
            index_a = occurrence_index[(connection.face_a, vertex_a)]
            index_b = occurrence_index[(connection.face_b, vertex_b)]
            initial_residual = generated[index_a] - generated[index_b]
            for axis in range(3):
                design[row, 3 * index_a + axis] = closure_scale
                design[row, 3 * index_b + axis] -= closure_scale
                target[row] = -closure_scale * initial_residual[axis]
                row += 1

    for occurrence_index_value in range(len(occurrences)):
        for axis in range(3):
            design[row, 3 * occurrence_index_value + axis] = fidelity_scale
            target[row] = 0.0
            row += 1

    solution, residual_norm, rank, singular_values = np.linalg.lstsq(design, target, rcond=None)
    corrections = solution.reshape(len(occurrences), 3)
    adjusted_array = generated + corrections
    adjusted_face_points: list[dict[str, np.ndarray]] = [{} for _ in plan.faces]
    for occurrence_index_value, (face_index, vertex_id) in enumerate(occurrences):
        adjusted_face_points[face_index][vertex_id] = adjusted_array[occurrence_index_value]

    info = {
        "method": "weighted_least_squares_vertex_coordinate_adjustment",
        "closure_weight": closure_weight,
        "fidelity_weight": fidelity_weight,
        "rank": int(rank),
        "singular_min": float(np.min(singular_values)) if len(singular_values) else 0.0,
        "ls_objective_residual_norm": float(np.linalg.norm(design @ solution - target)),
        "max_abs_correction_mm": float(np.max(np.abs(corrections))),
        "corrections_mm": corrections.tolist(),
    }
    return adjusted_face_points, info


def _pair_error(
    plan: Plan,
    connection: Any,
    face_points: list[dict[str, np.ndarray]],
    adjusted_face_points: list[dict[str, np.ndarray]] | None = None,
) -> list[dict[str, Any]]:
    pair_records: list[dict[str, Any]] = []
    for vertex_a, vertex_b in connection.endpoint_pairs:
        point_a = np.asarray(face_points[connection.face_a][vertex_a], dtype=float)
        point_b = np.asarray(face_points[connection.face_b][vertex_b], dtype=float)
        if adjusted_face_points is not None:
            point_a = np.asarray(
                adjusted_face_points[connection.face_a][vertex_a], dtype=float
            )
            point_b = np.asarray(
                adjusted_face_points[connection.face_b][vertex_b], dtype=float
            )
        error = float(np.linalg.norm(point_a - point_b))
        pair_records.append(
            {
                "a_vertex_id": vertex_a,
                "b_vertex_id": vertex_b,
                "a_xyz_mm": [float(value) for value in point_a],
                "b_xyz_mm": [float(value) for value in point_b],
                "endpoint_error_mm": error,
            }
        )
    return pair_records


def generate_geometry(plan: Plan, closure_tolerance_mm: float = 1e-4) -> GeometryResult:
    poses = build_face_poses(plan)
    face_points = build_face_points(plan, poses)
    translations, rigid_ls_info = least_squares_face_translations(plan, face_points)
    rigid_adjusted_points = [
        {
            vertex_id: point + translations[face.index]
            for vertex_id, point in face_points[face.index].items()
        }
        for face in plan.faces
    ]
    coordinate_adjusted_points, coordinate_ls_info = least_squares_coordinate_adjustment(
        plan, face_points
    )
    ls_info = {
        "primary": coordinate_ls_info,
        "rigid_face_translation": rigid_ls_info,
    }

    connection_results: list[dict[str, Any]] = []
    for connection in plan.connections:
        raw_pairs = _pair_error(plan, connection, face_points, None)
        rigid_pairs = _pair_error(plan, connection, face_points, rigid_adjusted_points)
        adjusted_pairs = _pair_error(
            plan, connection, face_points, coordinate_adjusted_points
        )
        raw_errors = [item["endpoint_error_mm"] for item in raw_pairs]
        rigid_errors = [item["endpoint_error_mm"] for item in rigid_pairs]
        adjusted_errors = [item["endpoint_error_mm"] for item in adjusted_pairs]

        normal_a = normal_of_pose(poses[connection.face_a])
        normal_b = normal_of_pose(poses[connection.face_b])
        actual_angle = angle_between_vectors(normal_a, normal_b)

        raw_max = max(raw_errors)
        raw_rms = math.sqrt(sum(error * error for error in raw_errors) / len(raw_errors))
        rigid_max = max(rigid_errors)
        rigid_rms = math.sqrt(sum(error * error for error in rigid_errors) / len(rigid_errors))
        adjusted_max = max(adjusted_errors)
        adjusted_rms = math.sqrt(sum(error * error for error in adjusted_errors) / len(adjusted_errors))

        connection_results.append(
            {
                "connection_id": connection.id,
                "connection_type": connection.kind,
                "crease_id": connection.crease_id,
                "face_a_index": connection.face_a,
                "face_a_id": plan.faces[connection.face_a].id,
                "face_b_index": connection.face_b,
                "face_b_id": plan.faces[connection.face_b].id,
                "angle_min_deg": connection.angle_min,
                "angle_max_deg": connection.angle_max,
                "target_angle_deg": connection.target_angle,
                "actual_angle_deg": actual_angle,
                "raw_pair_errors": raw_pairs,
                "ls_adjusted_pair_errors": adjusted_pairs,
                "rigid_translation_pair_errors": rigid_pairs,
                "raw_max_error_mm": raw_max,
                "raw_rms_error_mm": raw_rms,
                "ls_adjusted_max_error_mm": adjusted_max,
                "ls_adjusted_rms_error_mm": adjusted_rms,
                "rigid_translation_max_error_mm": rigid_max,
                "rigid_translation_rms_error_mm": rigid_rms,
                "rigid_translation_closed": rigid_max <= closure_tolerance_mm,
                "raw_closed": raw_max <= closure_tolerance_mm,
                "ls_adjusted_closed": adjusted_max <= closure_tolerance_mm,
            }
        )

    return GeometryResult(
        poses=poses,
        face_points=face_points,
        connection_results=connection_results,
        translations=translations,
        coordinate_adjusted_points=coordinate_adjusted_points,
        ls_info=ls_info,
        closure_tolerance_mm=closure_tolerance_mm,
    )


def geometry_to_dict(plan: Plan, result: GeometryResult) -> dict[str, Any]:
    faces_payload = []
    for face in plan.faces:
        vertices_payload = []
        for vertex_id in face.vertex_ids:
            generated = result.face_points[face.index][vertex_id]
            rigid_adjusted = generated + result.translations[face.index]
            adjusted = result.coordinate_adjusted_points[face.index][vertex_id]
            vertices_payload.append(
                {
                    "vertex_id": vertex_id,
                    "unfold_xy_mm": [
                        float(plan.vertex_map[vertex_id].x),
                        float(plan.vertex_map[vertex_id].y),
                    ],
                    "generated_xyz_mm": [float(value) for value in generated],
                    "rigid_translation_adjusted_xyz_mm": [
                        float(value) for value in rigid_adjusted
                    ],
                    "ls_adjusted_xyz_mm": [float(value) for value in adjusted],
                }
            )
        faces_payload.append(
            {
                "face_index": face.index,
                "face_id": face.id,
                "color": face.color,
                "pose_matrix_4x4": result.poses[face.index].tolist(),
                "normal_xyz": normal_of_pose(result.poses[face.index]).tolist(),
                "vertices": vertices_payload,
            }
        )

    return {
        "schema": "papercraft-geometry/1.0",
        "plan_id": plan.plan_id,
        "angle_convention": "unsigned angle between transformed face normals, degrees",
        "closure_tolerance_mm": result.closure_tolerance_mm,
        "least_squares": result.ls_info,
        "faces": faces_payload,
        "connections": result.connection_results,
    }
