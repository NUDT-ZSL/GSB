from __future__ import annotations

import math
from typing import Any

import numpy as np


SAMPLE_SEED = 20261130


def _mesh(vertices: list[list[float]], triangles: list[list[int]]) -> dict[str, Any]:
    array = np.asarray(vertices, dtype=np.float64)
    return {
        "vertices": vertices,
        "triangles": triangles,
        "bounds": {
            "min": np.min(array, axis=0).tolist(),
            "max": np.max(array, axis=0).tolist(),
        },
        "bounds_space": "local",
    }


def _mesh_fields(mesh: dict[str, Any]) -> dict[str, Any]:
    return {
        "mesh": {"vertices": mesh["vertices"], "triangles": mesh["triangles"]},
        "bounds": mesh["bounds"],
        "bounds_space": mesh["bounds_space"],
    }


def _box_mesh(
    size: tuple[float, float, float],
    center: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    half_x, half_y, half_z = (dimension * 0.5 for dimension in size)
    cx, cy, cz = center
    vertices = [
        [cx - half_x, cy - half_y, cz - half_z],
        [cx + half_x, cy - half_y, cz - half_z],
        [cx + half_x, cy - half_y, cz + half_z],
        [cx - half_x, cy - half_y, cz + half_z],
        [cx - half_x, cy + half_y, cz - half_z],
        [cx + half_x, cy + half_y, cz - half_z],
        [cx + half_x, cy + half_y, cz + half_z],
        [cx - half_x, cy + half_y, cz + half_z],
    ]
    triangles = [
        [0, 2, 1],
        [0, 3, 2],
        [4, 5, 6],
        [4, 6, 7],
        [0, 1, 5],
        [0, 5, 4],
        [1, 2, 6],
        [1, 6, 5],
        [2, 3, 7],
        [2, 7, 6],
        [3, 0, 4],
        [3, 4, 7],
    ]
    return _mesh(vertices, triangles)


def _tent_mesh() -> dict[str, Any]:
    width, depth, height = 2.2, 1.9, 1.5
    half_width, half_depth = width / 2.0, depth / 2.0
    vertices = [
        [-half_width, 0.0, -half_depth],
        [half_width, 0.0, -half_depth],
        [half_width, 0.0, half_depth],
        [-half_width, 0.0, half_depth],
        [0.0, height, -half_depth],
        [0.0, height, half_depth],
    ]
    triangles = [
        [0, 1, 4],
        [3, 5, 2],
        [0, 4, 5],
        [0, 5, 3],
        [1, 2, 5],
        [1, 5, 4],
        [0, 3, 2],
        [0, 2, 1],
    ]
    return _mesh(vertices, triangles)


def _terrain_height(x: float, z: float, ripple: np.ndarray) -> float:
    base = 0.5 + 0.08 * x + 0.03 * z
    ridge = 0.9 * math.exp(-((x + 1.2) ** 2) / 1.8)
    return base + ridge + float(ripple)


def generate_project(seed: int = SAMPLE_SEED) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    ripple_phase = float(rng.uniform(0.0, 2.0 * math.pi))
    grid_x = np.linspace(-6.0, 6.0, 13)
    grid_z = np.linspace(-5.0, 5.0, 11)
    heights = []
    for row, z in enumerate(grid_z):
        height_row = []
        for column, x in enumerate(grid_x):
            ripple = 0.012 * math.sin(0.8 * x + 0.6 * z + ripple_phase)
            height_row.append(round(_terrain_height(x, z, np.asarray(ripple)), 6))
        heights.append(height_row)

    def ground(x: float, z: float) -> float:
        column_float = (x + 6.0)
        row_float = (z + 5.0)
        column = min(max(int(round(column_float)), 0), len(grid_x) - 1)
        row = min(max(int(round(row_float)), 0), len(grid_z) - 1)
        return float(heights[row][column])

    tent_position = [0.25, ground(0.25, 0.15) + 0.02, 0.15]
    pole_position = [0.25, ground(0.25, 0.15), 1.35]
    bag_position = [1.45, ground(1.45, 2.35) + 0.13, 2.35]
    stove_position = [-1.25, ground(-1.25, -0.4) + 0.2, -0.4]
    obstacle_position = [2.35, ground(2.35, -2.1), -2.1]

    equipment = [
        {
            "equipment_id": "tent_a",
            "name": "双人帐篷",
            "category": "tent_body",
            "blocks_view": True,
            "pose": {
                "position": tent_position,
                "rotation_deg": [0.0, 18.0, 0.0],
            },
            **_mesh_fields(_tent_mesh()),
            "grip_points": [[0.0, 0.72, 1.02], [0.0, 0.24, 1.02]],
        },
        {
            "equipment_id": "pole_a",
            "name": "帐篷支架杆",
            "category": "support_pole",
            "blocks_view": True,
            "pose": {
                "position": pole_position,
                "rotation_deg": [0.0, 18.0, 12.0],
            },
            **_mesh_fields(_box_mesh((0.07, 1.9, 0.07), (0.0, 0.95, 0.0))),
            "grip_points": [[0.0, 1.72, 0.0], [0.0, 0.9, 0.0]],
        },
        {
            "equipment_id": "bag_a",
            "name": "睡袋",
            "category": "sleeping_bag",
            "blocks_view": False,
            "pose": {
                "position": bag_position,
                "rotation_deg": [0.0, -12.0, 0.0],
            },
            **_mesh_fields(_box_mesh((0.82, 0.26, 1.85))),
            "grip_points": [[0.0, 0.13, 0.72], [0.0, 0.13, -0.72]],
        },
        {
            "equipment_id": "stove_a",
            "name": "露营炉具",
            "category": "stove",
            "blocks_view": False,
            "pose": {
                "position": stove_position,
                "rotation_deg": [0.0, 0.0, 0.0],
            },
            **_mesh_fields(_box_mesh((0.42, 0.36, 0.42))),
            "grip_points": [[0.18, 0.1, 0.0], [-0.18, 0.1, 0.0]],
        },
    ]

    obstacles = [
        {
            "obstacle_id": "tree_rock_a",
            "name": "树木与岩石障碍",
            "category": "tree_rock_obstacle",
            "pose": {
                "position": obstacle_position,
                "rotation_deg": [0.0, 35.0, 0.0],
            },
            **_mesh_fields(_mesh(
                [
                    [-0.42, 0.0, -0.34],
                    [0.42, 0.0, -0.34],
                    [0.42, 0.0, 0.34],
                    [-0.42, 0.0, 0.34],
                    [-0.18, 1.7, -0.16],
                    [0.18, 1.7, -0.16],
                    [0.18, 1.7, 0.16],
                    [-0.18, 1.7, 0.16],
                ],
                [
                    [0, 2, 1],
                    [0, 3, 2],
                    [4, 5, 6],
                    [4, 6, 7],
                    [0, 1, 5],
                    [0, 5, 4],
                    [1, 2, 6],
                    [1, 6, 5],
                    [2, 3, 7],
                    [2, 7, 6],
                    [3, 0, 4],
                    [3, 4, 7],
                ],
            )),
        }
    ]

    steps = [
        {
            "step_id": 1,
            "title": "展开帐篷并固定地钉",
            "duration_seconds": 2.4,
            "budget_seconds": 2.0,
            "equipment_id": "tent_a",
            "hand_trajectory": [
                {"time_ratio": 0.0, "position": [1.45, 1.25, 1.65]},
                {"time_ratio": 0.45, "position": [0.95, 1.05, 1.42]},
                {"time_ratio": 1.0, "position": [0.48, 0.88, 1.22]},
            ],
            "operation_points": [
                {"equipment_id": "tent_a", "local_position": [0.0, 0.72, 1.02]},
                {"equipment_id": "tent_a", "local_position": [0.0, 0.24, 1.02]},
            ],
            "grip_time_ratio": 1.0,
        },
        {
            "step_id": 2,
            "title": "穿入支架杆",
            "duration_seconds": 2.8,
            "budget_seconds": 3.0,
            "equipment_id": "pole_a",
            "hand_trajectory": [
                {"time_ratio": 0.0, "position": [0.6, 1.65, 1.85]},
                {"time_ratio": 0.5, "position": [0.45, 1.85, 1.55]},
                {"time_ratio": 1.0, "position": [0.27, 1.94, 1.38]},
            ],
            "operation_points": [
                {"equipment_id": "pole_a", "local_position": [0.0, 1.72, 0.0]},
                {"equipment_id": "tent_a", "local_position": [0.0, 1.42, 0.22]},
            ],
            "grip_time_ratio": 1.0,
        },
        {
            "step_id": 3,
            "title": "铺放并展开睡袋",
            "duration_seconds": 2.0,
            "budget_seconds": 2.0,
            "equipment_id": "bag_a",
            "hand_trajectory": [
                {"time_ratio": 0.0, "position": [2.15, 1.05, 2.55]},
                {"time_ratio": 0.55, "position": [1.7, 0.72, 2.42]},
                {"time_ratio": 1.0, "position": [1.45, 0.55, 2.18]},
            ],
            "operation_points": [
                {"equipment_id": "bag_a", "local_position": [0.0, 0.13, 0.72]},
                {"equipment_id": "bag_a", "local_position": [0.0, 0.13, -0.72]},
            ],
            "grip_time_ratio": 1.0,
        },
        {
            "step_id": 4,
            "title": "组装炉具并检查气阀",
            "duration_seconds": 3.2,
            "budget_seconds": 3.0,
            "equipment_id": "stove_a",
            "hand_trajectory": [
                {"time_ratio": 0.0, "position": [-0.55, 1.0, -0.2]},
                {"time_ratio": 0.5, "position": [-0.9, 0.78, -0.32]},
                {"time_ratio": 1.0, "position": [-1.08, 0.62, -0.42]},
            ],
            "operation_points": [
                {"equipment_id": "stove_a", "local_position": [0.18, 0.1, 0.0]},
                {"equipment_id": "stove_a", "local_position": [-0.18, 0.1, 0.0]},
            ],
            "grip_time_ratio": 1.0,
        },
        {
            "step_id": 5,
            "title": "折叠收纳帐篷",
            "duration_seconds": 1.8,
            "budget_seconds": 2.2,
            "equipment_id": "tent_a",
            "hand_trajectory": [
                {"time_ratio": 0.0, "position": [1.0, 1.2, 1.2]},
                {"time_ratio": 0.5, "position": [0.65, 0.9, 1.05]},
                {"time_ratio": 1.0, "position": [0.28, 0.55, 1.12]},
            ],
            "operation_points": [
                {"equipment_id": "tent_a", "local_position": [0.0, 0.24, 1.02]},
            ],
            "grip_time_ratio": 1.0,
        },
    ]

    cameras = [
        {
            "camera_id": "cam_front",
            "name": "学员正面近景",
            "position": [2.8, 1.85, 3.1],
            "target": [0.2, 1.12, 0.4],
            "up": [0.0, 1.0, 0.0],
            "fov_deg": 70.0,
            "aspect": 16.0 / 9.0,
            "student_pose": {
                "reach_origin": [1.25, 1.15, 1.25],
                "arm_reach_m": 1.05,
                "grip_reach_m": 0.13,
            },
        },
        {
            "camera_id": "cam_side",
            "name": "学员侧面中景",
            "position": [-2.9, 1.45, -3.0],
            "target": [0.2, 1.05, 0.2],
            "up": [0.0, 1.0, 0.0],
            "fov_deg": 72.0,
            "aspect": 16.0 / 9.0,
            "student_pose": {
                "reach_origin": [-0.65, 1.1, -0.9],
                "arm_reach_m": 0.9,
                "grip_reach_m": 0.13,
            },
        },
        {
            "camera_id": "cam_low",
            "name": "学员坡下低机位",
            "position": [-4.8, 0.86, 0.35],
            "target": [0.2, 1.05, 0.35],
            "up": [0.0, 1.0, 0.0],
            "fov_deg": 76.0,
            "aspect": 16.0 / 9.0,
            "student_pose": {
                "reach_origin": [-1.5, 0.95, 0.35],
                "arm_reach_m": 1.05,
                "grip_reach_m": 0.13,
            },
        },
    ]

    revisions = [
        {
            "name": "延长炉具步骤并调整帐篷位姿与侧面机位",
            "revisions": [
                {
                    "kind": "step_duration",
                    "step_id": 4,
                    "duration_seconds": 3.6,
                    "budget_seconds": 3.0,
                },
                {
                    "kind": "equipment_pose",
                    "equipment_id": "tent_a",
                    "pose": {
                        "position": [
                            tent_position[0] + 0.18,
                            tent_position[1],
                            tent_position[2] - 0.12,
                        ],
                        "rotation_deg": [0.0, 31.0, 0.0],
                    },
                },
                {
                    "kind": "camera",
                    "camera_id": "cam_side",
                    "position": [-2.5, 1.6, -2.6],
                    "fov_deg": 68.0,
                },
            ],
        }
    ]

    return {
        "schema_version": 1,
        "project_id": f"camp-teaching-seed-{seed}",
        "seed": seed,
        "units": "meters",
        "fps": 30,
        "action_range": {"start_seconds": 0.0, "end_seconds": 14.0},
        "thresholds": {
            "visible_frame_ratio": 0.8,
            "partial_frame_ratio": 0.2,
            "ray_epsilon": 1e-6,
            "reach_tolerance_m": 1e-5,
            "bounds_tolerance_m": 1e-3,
        },
        "terrain": {
            "origin": [-6.0, 0.0, -5.0],
            "cell_size": [1.0, 1.0],
            "heights": heights,
            "diagonal": "p00_p11",
        },
        "equipment": equipment,
        "obstacles": obstacles,
        "steps": steps,
        "cameras": cameras,
        "sample_revisions": revisions,
    }


def generate_revisions(project: dict[str, Any]) -> dict[str, Any]:
    return project["sample_revisions"][0]


def generate_revision_sets(project: dict[str, Any]) -> dict[str, Any]:
    tent = project["equipment"][0]
    tent_position = list(tent["pose"]["position"])
    tent_position[0] += 0.18
    tent_position[2] -= 0.12
    return {
        "duration_only": {
            "name": "仅延长炉具教学步骤",
            "revisions": [
                {
                    "kind": "step_duration",
                    "step_id": 4,
                    "duration_seconds": 3.6,
                    "budget_seconds": 3.0,
                }
            ],
        },
        "equipment_pose_only": {
            "name": "仅调整帐篷位姿",
            "revisions": [
                {
                    "kind": "equipment_pose",
                    "equipment_id": "tent_a",
                    "pose": {
                        "position": tent_position,
                        "rotation_deg": [0.0, 31.0, 0.0],
                    },
                }
            ],
        },
        "camera_only": {
            "name": "仅调整侧面机位",
            "revisions": [
                {
                    "kind": "camera",
                    "camera_id": "cam_side",
                    "position": [-2.5, 1.6, -2.6],
                    "fov_deg": 68.0,
                }
            ],
        },
    }
