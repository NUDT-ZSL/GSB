from __future__ import annotations

import math
from typing import Any

import numpy as np

from .errors import BusinessCode, Diagnostic, ValidationFailure, diagnostic
from .timeline import build_timeline
from .transforms import pose_matrix, transform_points
from .util import finite_number, vector3


EQUIPMENT_CATEGORIES = ("tent_body", "support_pole", "sleeping_bag", "stove")
POSE_KEYS = ("position", "rotation_deg")


def _check_pose(pose: Any, path: str, errors: list[Diagnostic]) -> None:
    if pose is None:
        return
    if not isinstance(pose, dict):
        errors.append(
            diagnostic(BusinessCode.POSE_INVALID, "pose must be an object", path)
        )
        return
    if not vector3(pose.get("position", [0.0, 0.0, 0.0])):
        errors.append(
            diagnostic(
                BusinessCode.POSE_INVALID,
                "pose.position must be a finite 3-vector",
                f"{path}.position",
            )
        )
    if not vector3(pose.get("rotation_deg", [0.0, 0.0, 0.0])):
        errors.append(
            diagnostic(
                BusinessCode.POSE_INVALID,
                "pose.rotation_deg must be a finite 3-vector",
                f"{path}.rotation_deg",
            )
        )


def _check_mesh_and_bounds(
    item: dict[str, Any],
    path: str,
    errors: list[Diagnostic],
    tolerance: float,
) -> None:
    mesh = item.get("mesh")
    if not isinstance(mesh, dict):
        errors.append(
            diagnostic(BusinessCode.MESH_EMPTY, "mesh must be an object", f"{path}.mesh")
        )
        return
    vertices = mesh.get("vertices")
    triangles = mesh.get("triangles")
    if not isinstance(vertices, list) or not vertices:
        errors.append(
            diagnostic(
                BusinessCode.MESH_EMPTY,
                "mesh.vertices must be a non-empty array",
                f"{path}.mesh.vertices",
            )
        )
        return
    if not isinstance(triangles, list) or not triangles:
        errors.append(
            diagnostic(
                BusinessCode.MESH_EMPTY,
                "mesh.triangles must be a non-empty array",
                f"{path}.mesh.triangles",
            )
        )
        return
    valid_vertices = True
    for index, vertex in enumerate(vertices):
        if not vector3(vertex):
            errors.append(
                diagnostic(
                    BusinessCode.MESH_INVALID,
                    "mesh vertex must be a finite 3-vector",
                    f"{path}.mesh.vertices[{index}]",
                )
            )
            valid_vertices = False
    if not valid_vertices:
        return

    local_vertices = np.asarray(vertices, dtype=np.float64)
    valid_indices = True
    for index, triangle in enumerate(triangles):
        if (
            not isinstance(triangle, list)
            or len(triangle) != 3
            or not all(isinstance(item, int) and not isinstance(item, bool) for item in triangle)
        ):
            errors.append(
                diagnostic(
                    BusinessCode.MESH_INVALID,
                    "triangle must contain three integer vertex indices",
                    f"{path}.mesh.triangles[{index}]",
                )
            )
            valid_indices = False
            continue
        if any(item < 0 or item >= len(local_vertices) for item in triangle):
            errors.append(
                diagnostic(
                    BusinessCode.MESH_INVALID,
                    "triangle vertex index is out of range",
                    f"{path}.mesh.triangles[{index}]",
                )
            )
            valid_indices = False
            continue
        tri = local_vertices[np.asarray(triangle)]
        if np.linalg.norm(np.cross(tri[1] - tri[0], tri[2] - tri[0])) <= 1e-12:
            errors.append(
                diagnostic(
                    BusinessCode.MESH_INVALID,
                    "triangle is degenerate",
                    f"{path}.mesh.triangles[{index}]",
                )
            )
            valid_indices = False
    if not valid_indices:
        return

    bounds = item.get("bounds")
    if not isinstance(bounds, dict):
        errors.append(
            diagnostic(
                BusinessCode.BOUNDS_INVALID,
                "bounds must be an object with min and max",
                f"{path}.bounds",
            )
        )
        return
    minimum = bounds.get("min")
    maximum = bounds.get("max")
    if not vector3(minimum) or not vector3(maximum):
        errors.append(
            diagnostic(
                BusinessCode.BOUNDS_INVALID,
                "bounds.min and bounds.max must be finite 3-vectors",
                f"{path}.bounds",
            )
        )
        return
    minimum_array = np.asarray(minimum, dtype=np.float64)
    maximum_array = np.asarray(maximum, dtype=np.float64)
    if np.any(minimum_array > maximum_array):
        errors.append(
            diagnostic(
                BusinessCode.BOUNDS_INVALID,
                "bounds.min must not exceed bounds.max",
                f"{path}.bounds",
            )
        )
        return

    bounds_space = item.get("bounds_space", bounds.get("space", "world"))
    if bounds_space not in ("local", "world"):
        errors.append(
            diagnostic(
                BusinessCode.BOUNDS_INVALID,
                "bounds_space must be local or world",
                f"{path}.bounds_space",
            )
        )
        return
    if bounds_space == "local":
        compared_vertices = local_vertices
    else:
        compared_vertices = transform_points(local_vertices, pose_matrix(item.get("pose")))
    world_min = np.min(compared_vertices, axis=0)
    world_max = np.max(compared_vertices, axis=0)
    if (
        np.any(np.abs(world_min - minimum_array) > tolerance)
        or np.any(np.abs(world_max - maximum_array) > tolerance)
    ):
        errors.append(
            diagnostic(
                BusinessCode.BOUNDS_INVALID,
                f"declared {bounds_space} bounds do not match the mesh",
                f"{path}.bounds",
            )
        )


def validate_project(project: Any) -> None:
    errors: list[Diagnostic] = []
    if not isinstance(project, dict):
        raise ValidationFailure(
            [
                diagnostic(
                    BusinessCode.PROJECT_SCHEMA_INVALID,
                    "project root must be a JSON object",
                    "$",
                )
            ]
        )
    if project.get("schema_version") != 1:
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "schema_version must be 1",
                "schema_version",
            )
        )
    if not isinstance(project.get("project_id"), str) or not project.get("project_id"):
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "project_id must be a non-empty string",
                "project_id",
            )
        )
    if (
        not isinstance(project.get("seed"), int)
        or isinstance(project.get("seed"), bool)
        or project.get("seed") < 0
    ):
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "seed must be a non-negative integer",
                "seed",
            )
        )

    thresholds = project.get("thresholds")
    visible_threshold = 0.8
    partial_threshold = 0.2
    ray_epsilon = 1e-6
    reach_tolerance = 1e-5
    bounds_tolerance = 1e-3
    if not isinstance(thresholds, dict):
        errors.append(
            diagnostic(
                BusinessCode.THRESHOLD_INVALID,
                "thresholds must be an object",
                "thresholds",
            )
        )
    else:
        required_thresholds = (
            "visible_frame_ratio",
            "partial_frame_ratio",
            "ray_epsilon",
            "reach_tolerance_m",
            "bounds_tolerance_m",
        )
        for key in required_thresholds:
            if not finite_number(thresholds.get(key)):
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        f"thresholds.{key} must be a finite number",
                        f"thresholds.{key}",
                    )
                )
        if all(finite_number(thresholds.get(key)) for key in required_thresholds):
            visible_threshold = float(thresholds["visible_frame_ratio"])
            partial_threshold = float(thresholds["partial_frame_ratio"])
            ray_epsilon = float(thresholds["ray_epsilon"])
            reach_tolerance = float(thresholds["reach_tolerance_m"])
            bounds_tolerance = float(thresholds["bounds_tolerance_m"])
            if not 0.0 <= visible_threshold <= 1.0:
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        "visible_frame_ratio must be in [0, 1]",
                        "thresholds.visible_frame_ratio",
                    )
                )
            if not 0.0 <= partial_threshold <= visible_threshold:
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        "partial_frame_ratio must be in [0, visible_frame_ratio]",
                        "thresholds.partial_frame_ratio",
                    )
                )
            if not 0.0 < ray_epsilon < 0.1:
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        "ray_epsilon must be in (0, 0.1)",
                        "thresholds.ray_epsilon",
                    )
                )
            if reach_tolerance < 0.0:
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        "reach_tolerance_m must be non-negative",
                        "thresholds.reach_tolerance_m",
                    )
                )
            if bounds_tolerance <= 0.0:
                errors.append(
                    diagnostic(
                        BusinessCode.THRESHOLD_INVALID,
                        "bounds_tolerance_m must be positive",
                        "thresholds.bounds_tolerance_m",
                    )
                )

    terrain = project.get("terrain")
    if not isinstance(terrain, dict):
        errors.append(
            diagnostic(
                BusinessCode.TERRAIN_INVALID,
                "terrain must be an object",
                "terrain",
            )
        )
    else:
        if not vector3(terrain.get("origin")):
            errors.append(
                diagnostic(
                    BusinessCode.TERRAIN_INVALID,
                    "terrain.origin must be a finite 3-vector",
                    "terrain.origin",
                )
            )
        cell_size = terrain.get("cell_size")
        if (
            not isinstance(cell_size, list)
            or len(cell_size) != 2
            or not all(finite_number(item) and float(item) > 0 for item in cell_size)
        ):
            errors.append(
                diagnostic(
                    BusinessCode.TERRAIN_INVALID,
                    "terrain.cell_size must contain two positive finite numbers",
                    "terrain.cell_size",
                )
            )
        heights = terrain.get("heights")
        if not isinstance(heights, list) or len(heights) < 2:
            errors.append(
                diagnostic(
                    BusinessCode.TERRAIN_INVALID,
                    "terrain.heights must contain at least two rows",
                    "terrain.heights",
                )
            )
        elif not all(isinstance(row, list) for row in heights):
            errors.append(
                diagnostic(
                    BusinessCode.TERRAIN_INVALID,
                    "every terrain.heights row must be an array",
                    "terrain.heights",
                )
            )
        else:
            width = len(heights[0])
            if width < 2:
                errors.append(
                    diagnostic(
                        BusinessCode.TERRAIN_INVALID,
                        "terrain.heights must contain at least two columns",
                        "terrain.heights",
                    )
                )
            for row_index, row in enumerate(heights):
                if len(row) != width:
                    errors.append(
                        diagnostic(
                            BusinessCode.TERRAIN_INVALID,
                            "terrain.heights rows must have equal length",
                            f"terrain.heights[{row_index}]",
                        )
                    )
                    break
                for column_index, height in enumerate(row):
                    if not finite_number(height):
                        errors.append(
                            diagnostic(
                                BusinessCode.TERRAIN_INVALID,
                                "terrain height must be finite",
                                f"terrain.heights[{row_index}][{column_index}]",
                            )
                        )
                        break
        diagonal = terrain.get("diagonal", "p00_p11")
        if diagonal not in ("p00_p11", "p10_p01"):
            errors.append(
                diagnostic(
                    BusinessCode.TERRAIN_INVALID,
                    "terrain.diagonal must be p00_p11 or p10_p01",
                    "terrain.diagonal",
                )
            )

    equipment = project.get("equipment")
    equipment_ids: set[str] = set()
    if not isinstance(equipment, list) or not equipment:
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "equipment must be a non-empty array",
                "equipment",
            )
        )
    else:
        for index, item in enumerate(equipment):
            path = f"equipment[{index}]"
            if not isinstance(item, dict):
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "equipment item must be an object",
                        path,
                    )
                )
                continue
            equipment_id = item.get("equipment_id")
            if not isinstance(equipment_id, str) or not equipment_id:
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "equipment_id must be a non-empty string",
                        f"{path}.equipment_id",
                    )
                )
            elif equipment_id in equipment_ids:
                errors.append(
                    diagnostic(
                        BusinessCode.DUPLICATE_ID,
                        f"duplicate equipment_id: {equipment_id}",
                        f"{path}.equipment_id",
                    )
                )
            else:
                equipment_ids.add(equipment_id)
            if item.get("category") not in EQUIPMENT_CATEGORIES:
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        f"equipment category must be one of {EQUIPMENT_CATEGORIES}",
                        f"{path}.category",
                    )
                )
            blocks_view = item.get("blocks_view")
            if blocks_view is not None and not isinstance(blocks_view, bool):
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "equipment.blocks_view must be a boolean when supplied",
                        f"{path}.blocks_view",
                    )
                )
            if blocks_view is True and item.get("category") not in (
                "tent_body",
                "support_pole",
            ):
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "only tent_body and support_pole may block the view",
                        f"{path}.blocks_view",
                    )
                )
            _check_pose(item.get("pose"), f"{path}.pose", errors)
            _check_mesh_and_bounds(item, path, errors, bounds_tolerance)
            grip_points = item.get("grip_points", [])
            if not isinstance(grip_points, list):
                errors.append(
                    diagnostic(
                        BusinessCode.MESH_INVALID,
                        "grip_points must be an array",
                        f"{path}.grip_points",
                    )
                )
            else:
                for grip_index, point in enumerate(grip_points):
                    if not vector3(point):
                        errors.append(
                            diagnostic(
                                BusinessCode.MESH_INVALID,
                                "grip point must be a finite local 3-vector",
                                f"{path}.grip_points[{grip_index}]",
                            )
                        )

    obstacles = project.get("obstacles", [])
    obstacle_ids: set[str] = set()
    if not isinstance(obstacles, list):
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "obstacles must be an array",
                "obstacles",
            )
        )
    else:
        for index, item in enumerate(obstacles):
            path = f"obstacles[{index}]"
            if not isinstance(item, dict):
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "obstacle item must be an object",
                        path,
                    )
                )
                continue
            obstacle_id = item.get("obstacle_id")
            if not isinstance(obstacle_id, str) or not obstacle_id:
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "obstacle_id must be a non-empty string",
                        f"{path}.obstacle_id",
                    )
                )
            elif obstacle_id in obstacle_ids:
                errors.append(
                    diagnostic(
                        BusinessCode.DUPLICATE_ID,
                        f"duplicate obstacle_id: {obstacle_id}",
                        f"{path}.obstacle_id",
                    )
                )
            else:
                obstacle_ids.add(obstacle_id)
            if item.get("category") != "tree_rock_obstacle":
                errors.append(
                    diagnostic(
                        BusinessCode.PROJECT_SCHEMA_INVALID,
                        "obstacle category must be tree_rock_obstacle",
                        f"{path}.category",
                    )
                )
            _check_pose(item.get("pose"), f"{path}.pose", errors)
            _check_mesh_and_bounds(item, path, errors, bounds_tolerance)

    cameras = project.get("cameras")
    camera_ids: set[str] = set()
    if not isinstance(cameras, list) or not cameras:
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "cameras must be a non-empty array",
                "cameras",
            )
        )
    else:
        for index, camera in enumerate(cameras):
            path = f"cameras[{index}]"
            if not isinstance(camera, dict):
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera item must be an object",
                        path,
                    )
                )
                continue
            camera_id = camera.get("camera_id")
            if not isinstance(camera_id, str) or not camera_id:
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera_id must be a non-empty string",
                        f"{path}.camera_id",
                    )
                )
            elif camera_id in camera_ids:
                errors.append(
                    diagnostic(
                        BusinessCode.DUPLICATE_ID,
                        f"duplicate camera_id: {camera_id}",
                        f"{path}.camera_id",
                    )
                )
            else:
                camera_ids.add(camera_id)
            position = camera.get("position")
            target = camera.get("target")
            up = camera.get("up", [0.0, 1.0, 0.0])
            if not vector3(position):
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.position must be a finite 3-vector",
                        f"{path}.position",
                    )
                )
            if not vector3(target):
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.target must be a finite 3-vector",
                        f"{path}.target",
                    )
                )
            if not vector3(up):
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.up must be a finite 3-vector",
                        f"{path}.up",
                    )
                )
            if vector3(position) and vector3(target):
                direction = np.asarray(target) - np.asarray(position)
                if np.linalg.norm(direction) <= 1e-12:
                    errors.append(
                        diagnostic(
                            BusinessCode.CAMERA_INVALID,
                            "camera.target must differ from camera.position",
                            f"{path}.target",
                        )
                    )
                if vector3(up) and np.linalg.norm(
                    np.cross(direction, np.asarray(up, dtype=np.float64))
                ) <= 1e-12:
                    errors.append(
                        diagnostic(
                            BusinessCode.CAMERA_INVALID,
                            "camera.up must not be parallel to the view direction",
                            f"{path}.up",
                        )
                    )
            fov = camera.get("fov_deg")
            if not finite_number(fov) or not 0.0 < float(fov) < 180.0:
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.fov_deg must be in (0, 180)",
                        f"{path}.fov_deg",
                    )
                )
            aspect = camera.get("aspect", 16.0 / 9.0)
            if not finite_number(aspect) or float(aspect) <= 0:
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.aspect must be a positive finite number",
                        f"{path}.aspect",
                    )
                )
            student = camera.get("student_pose")
            if not isinstance(student, dict):
                errors.append(
                    diagnostic(
                        BusinessCode.CAMERA_INVALID,
                        "camera.student_pose must be an object",
                        f"{path}.student_pose",
                    )
                )
            else:
                if not vector3(student.get("reach_origin")):
                    errors.append(
                        diagnostic(
                            BusinessCode.CAMERA_INVALID,
                            "student_pose.reach_origin must be a finite 3-vector",
                            f"{path}.student_pose.reach_origin",
                        )
                    )
                reach = student.get("arm_reach_m")
                if not finite_number(reach) or float(reach) <= 0:
                    errors.append(
                        diagnostic(
                            BusinessCode.CAMERA_INVALID,
                            "student_pose.arm_reach_m must be positive",
                            f"{path}.student_pose.arm_reach_m",
                        )
                    )
                grip_reach = student.get("grip_reach_m")
                if not finite_number(grip_reach) or float(grip_reach) <= 0:
                    errors.append(
                        diagnostic(
                            BusinessCode.CAMERA_INVALID,
                            "student_pose.grip_reach_m must be positive",
                            f"{path}.student_pose.grip_reach_m",
                        )
                    )

    steps = project.get("steps")
    step_ids: set[int] = set()
    if not isinstance(steps, list) or not steps:
        errors.append(
            diagnostic(
                BusinessCode.PROJECT_SCHEMA_INVALID,
                "steps must be a non-empty array",
                "steps",
            )
        )
    else:
        for index, step in enumerate(steps):
            path = f"steps[{index}]"
            if not isinstance(step, dict):
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_ACTION_INVALID,
                        "step must be an object",
                        path,
                    )
                )
                continue
            step_id = step.get("step_id")
            if not isinstance(step_id, int) or isinstance(step_id, bool) or step_id <= 0:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_ACTION_INVALID,
                        "step_id must be a positive integer",
                        f"{path}.step_id",
                    )
                )
            elif step_id in step_ids:
                errors.append(
                    diagnostic(
                        BusinessCode.DUPLICATE_ID,
                        f"duplicate step_id: {step_id}",
                        f"{path}.step_id",
                    )
                )
            else:
                step_ids.add(step_id)
            if "duration_seconds" not in step and "duration_weight" not in step:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_TIMELINE_INVALID,
                        "step requires duration_seconds or duration_weight",
                        path,
                    )
                )
            hand_trajectory = step.get("hand_trajectory")
            if not isinstance(hand_trajectory, list) or not hand_trajectory:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_ACTION_INVALID,
                        "hand_trajectory must be a non-empty array",
                        f"{path}.hand_trajectory",
                    )
                )
            else:
                previous_ratio = -math.inf
                for point_index, point in enumerate(hand_trajectory):
                    point_path = f"{path}.hand_trajectory[{point_index}]"
                    if not isinstance(point, dict):
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "hand trajectory point must be an object",
                                point_path,
                            )
                        )
                        continue
                    ratio = point.get("time_ratio")
                    if not finite_number(ratio) or not 0.0 <= float(ratio) <= 1.0:
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "time_ratio must be in [0, 1]",
                                f"{point_path}.time_ratio",
                            )
                        )
                    elif float(ratio) < previous_ratio - 1e-12:
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "hand trajectory time_ratio values must be monotonic",
                                f"{point_path}.time_ratio",
                            )
                        )
                    else:
                        previous_ratio = float(ratio)
                    if not vector3(point.get("position")):
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "hand trajectory position must be a finite 3-vector",
                                f"{point_path}.position",
                            )
                        )
            operation_points = step.get("operation_points")
            if not isinstance(operation_points, list) or not operation_points:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_ACTION_INVALID,
                        "operation_points must be a non-empty array",
                        f"{path}.operation_points",
                    )
                )
            else:
                for point_index, point in enumerate(operation_points):
                    point_path = f"{path}.operation_points[{point_index}]"
                    if not isinstance(point, dict):
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "operation point must be an object",
                                point_path,
                            )
                        )
                        continue
                    equipment_id = point.get("equipment_id")
                    if equipment_id is not None:
                        if not isinstance(equipment_id, str) or equipment_id not in equipment_ids:
                            errors.append(
                                diagnostic(
                                    BusinessCode.EQUIPMENT_REF_INVALID,
                                    "operation point references an unknown equipment_id",
                                    f"{point_path}.equipment_id",
                                )
                            )
                        if not vector3(point.get("local_position")):
                            errors.append(
                                diagnostic(
                                    BusinessCode.STEP_ACTION_INVALID,
                                    "equipment operation point requires local_position",
                                    f"{point_path}.local_position",
                                )
                            )
                    elif not vector3(point.get("position")):
                        errors.append(
                            diagnostic(
                                BusinessCode.STEP_ACTION_INVALID,
                                "world operation point requires position",
                                f"{point_path}.position",
                            )
                        )
            equipment_id = step.get("equipment_id")
            if equipment_id is not None and (
                not isinstance(equipment_id, str) or equipment_id not in equipment_ids
            ):
                errors.append(
                    diagnostic(
                        BusinessCode.EQUIPMENT_REF_INVALID,
                        "step references an unknown equipment_id",
                        f"{path}.equipment_id",
                    )
                )
            grip_ratio = step.get("grip_time_ratio", 1.0)
            if not finite_number(grip_ratio) or not 0.0 <= float(grip_ratio) <= 1.0:
                errors.append(
                    diagnostic(
                        BusinessCode.STEP_ACTION_INVALID,
                        "grip_time_ratio must be in [0, 1]",
                        f"{path}.grip_time_ratio",
                    )
                )

    if errors:
        raise ValidationFailure(errors)

    try:
        build_timeline(project)
    except ValidationFailure as failure:
        errors.extend(failure.errors)
    if errors:
        raise ValidationFailure(errors)
