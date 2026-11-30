"""Deterministic synthetic multi-camera calibration scene."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .geometry import project_world_points, rodrigues


def look_at_pose(center, target, world_up=(0.0, 0.0, 1.0)):
    center = np.asarray(center, dtype=float)
    target = np.asarray(target, dtype=float)
    forward = target - center
    forward = forward / np.linalg.norm(forward)
    up = np.asarray(world_up, dtype=float)
    right = np.cross(forward, up)
    if np.linalg.norm(right) < 1e-9:
        right = np.cross(forward, np.array([0.0, 1.0, 0.0]))
    right = right / np.linalg.norm(right)
    down = np.cross(forward, right)
    down = down / np.linalg.norm(down)
    R_wc = np.column_stack([right, down, forward])
    return R_wc, center


def orientation_from_normal(normal, roll_deg=0.0):
    normal = np.asarray(normal, dtype=float)
    normal = normal / np.linalg.norm(normal)
    reference = np.array([1.0, 0.0, 0.0])
    if abs(np.dot(reference, normal)) > 0.95:
        reference = np.array([0.0, 1.0, 0.0])
    x_axis = reference - np.dot(reference, normal) * normal
    x_axis = x_axis / np.linalg.norm(x_axis)
    y_axis = np.cross(normal, x_axis)
    roll = math.radians(roll_deg)
    x_axis = math.cos(roll) * x_axis + math.sin(roll) * y_axis
    y_axis = np.cross(normal, x_axis)
    return np.column_stack([x_axis, y_axis, normal])


def _rotation_matrix(axis, angle_deg):
    return rodrigues(np.asarray(axis, dtype=float) * math.radians(angle_deg))


def _make_intrinsics(fx, fy, cx, cy, k1, k2):
    return {
        "fx": float(fx),
        "fy": float(fy),
        "cx": float(cx),
        "cy": float(cy),
        "k1": float(k1),
        "k2": float(k2),
    }


def _json_matrix(matrix):
    return [[float(value) for value in row] for row in np.asarray(matrix, dtype=float)]


def _json_vector(vector):
    return [float(value) for value in np.asarray(vector, dtype=float).reshape(-1)]


def _camera_to_base(R_wc, t_wc, R_wc0, t_wc0):
    R_c0_c = R_wc0.T @ R_wc
    t_c0_c = R_wc0.T @ (t_wc - t_wc0)
    return R_c0_c, t_c0_c


def _project_to_camera(points_world, R_wc, t_wc, intrinsics):
    uv, z, _ = project_world_points(points_world, R_wc, t_wc, intrinsics)
    return uv, z


def generate_scene(output_dir, seed=20261130, noise_px=0.12):
    rng = np.random.default_rng(seed)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    width, height = 1600.0, 1200.0
    board = {
        "schema_version": "1.0",
        "name": "synthetic_9x7_coded_board",
        "cols": 9,
        "rows": 7,
        "spacing_mm": 20.0,
        "origin_mm": [-80.0, -60.0],
        "units": "mm",
        "marker_ids": [[row * 9 + col for col in range(9)] for row in range(7)],
    }
    board_points_local = np.asarray(
        [
            [board["origin_mm"][0] + col * 20.0, board["origin_mm"][1] + row * 20.0]
            for row in range(7)
            for col in range(9)
        ],
        dtype=float,
    )
    marker_ids = [marker_id for row in board["marker_ids"] for marker_id in row]

    camera_specs = [
        {
            "id": "cam0",
            "center": [0.0, -720.0, 260.0],
            "target": [0.0, 0.0, 0.0],
            "intrinsics": _make_intrinsics(1660.0, 1648.0, 812.0, 585.0, -0.065, 0.012),
            "frame_ids": ["pose_000", "pose_001", "pose_002", "pose_003", "pose_004", "pose_005", "pose_006", "pose_007"],
        },
        {
            "id": "cam1",
            "center": [650.0, -610.0, 310.0],
            "target": [0.0, 0.0, 10.0],
            "intrinsics": _make_intrinsics(1715.0, 1702.0, 790.0, 612.0, -0.085, 0.018),
            "frame_ids": ["pose_000", "pose_001", "pose_002", "pose_003", "pose_004", "pose_005", "pose_006", "pose_007"],
        },
        {
            "id": "cam2",
            "center": [-640.0, -635.0, 335.0],
            "target": [0.0, 0.0, 5.0],
            "intrinsics": _make_intrinsics(1588.0, 1601.0, 818.0, 570.0, -0.055, 0.008),
            "frame_ids": ["pose_000", "pose_001", "pose_002", "pose_003", "pose_004", "pose_005", "pose_006", "pose_007", "pose_deg_cam2"],
        },
        {
            "id": "cam3",
            "center": [48.0, -735.0, 274.0],
            "target": [0.0, 0.0, 0.0],
            "intrinsics": _make_intrinsics(1628.0, 1622.0, 803.0, 596.0, -0.070, 0.014),
            "frame_ids": ["pose_000", "pose_001", "pose_002", "pose_003", "pose_004", "pose_005", "pose_006", "pose_007"],
        },
        {
            "id": "cam4",
            "center": [530.0, -870.0, 380.0],
            "target": [0.0, 0.0, 0.0],
            "intrinsics": _make_intrinsics(1672.0, 1660.0, 796.0, 604.0, -0.072, 0.011),
            "frame_ids": ["pose_000", "pose_001", "pose_002"],
        },
    ]
    camera_centers = {}
    camera_poses = {}
    for spec in camera_specs:
        R_wc, t_wc = look_at_pose(spec["center"], spec["target"])
        camera_centers[spec["id"]] = t_wc
        camera_poses[spec["id"]] = (R_wc, t_wc)
    R_wc0, t_wc0 = camera_poses["cam0"]

    board_center = np.array([0.0, 0.0, 0.0])
    normal_to_base = camera_centers["cam0"] - board_center
    R_board_base = orientation_from_normal(normal_to_base, roll_deg=4.0)
    base_poses = {
        "pose_000": (R_board_base @ _rotation_matrix([1, 0, 0], 15.0) @ _rotation_matrix([0, 1, 0], -10.0), np.array([4.0, -3.0, 2.0])),
        "pose_001": (R_board_base @ _rotation_matrix([1, 0, 0], -18.0) @ _rotation_matrix([0, 1, 0], 14.0), np.array([-8.0, 4.0, -4.0])),
        "pose_002": (R_board_base @ _rotation_matrix([1, 0, 0], 22.0) @ _rotation_matrix([0, 1, 0], 20.0), np.array([7.0, 5.0, 3.0])),
        "pose_003": (R_board_base @ _rotation_matrix([1, 0, 0], -24.0) @ _rotation_matrix([0, 1, 0], -16.0), np.array([-5.0, -6.0, 5.0])),
        "pose_004": (R_board_base @ _rotation_matrix([1, 0, 0], 12.0) @ _rotation_matrix([0, 1, 0], 24.0), np.array([9.0, 2.0, -2.0])),
        "pose_005": (R_board_base @ _rotation_matrix([1, 0, 0], 26.0) @ _rotation_matrix([0, 1, 0], -20.0), np.array([-6.0, 8.0, 4.0])),
        "pose_006": (R_board_base @ _rotation_matrix([1, 0, 0], -13.0) @ _rotation_matrix([0, 1, 0], 18.0), np.array([2.0, -7.0, -5.0])),
        "pose_007": (R_board_base @ _rotation_matrix([1, 0, 0], 19.0) @ _rotation_matrix([0, 1, 0], -22.0), np.array([-9.0, 1.0, 6.0])),
    }
    normal_cam2 = camera_centers["cam2"] - board_center
    R_deg_cam2 = orientation_from_normal(normal_cam2, roll_deg=11.0)
    base_poses["pose_deg_cam2"] = (R_deg_cam2, np.array([0.0, 0.0, 0.0]))

    def board_world_points(frame_id):
        R_wb, t_wb = base_poses[frame_id]
        local_3d = np.column_stack(
            [board_points_local, np.zeros(len(board_points_local), dtype=float)]
        )
        return local_3d @ R_wb.T + t_wb

    camera_observations = {}
    for spec in camera_specs:
        camera_id = spec["id"]
        R_wc, t_wc = camera_poses[camera_id]
        frames = []
        for frame_id in spec["frame_ids"]:
            points_world = board_world_points(frame_id)
            uv, z = _project_to_camera(points_world, R_wc, t_wc, spec["intrinsics"])
            if np.any(z <= 0):
                raise RuntimeError(f"invalid synthetic geometry for {camera_id}/{frame_id}")
            uv = uv + rng.normal(0.0, noise_px, size=uv.shape)
            frames.append(
                {
                    "frame_id": frame_id,
                    "marker_ids": list(marker_ids),
                    "pixels": [[round(float(u), 6), round(float(v), 6)] for u, v in uv],
                }
            )
        camera_observations[camera_id] = frames

    invalid_frames = []
    # Missing markers are invalid under the default strict completeness policy.
    cam1_frame = next(frame for frame in camera_observations["cam1"] if frame["frame_id"] == "pose_003")
    cam1_frame["marker_ids"] = cam1_frame["marker_ids"][:-2]
    cam1_frame["pixels"] = cam1_frame["pixels"][:-2]
    invalid_frames.append(
        {
            "camera_id": "cam1",
            "frame_id": "pose_003",
            "reason": "MISSING_MARKERS",
            "details": {"missing_marker_ids": [61, 62]},
        }
    )

    # A duplicate marker id is invalid even if coordinates are otherwise plausible.
    cam3_frame = next(frame for frame in camera_observations["cam3"] if frame["frame_id"] == "pose_004")
    cam3_frame["marker_ids"][-1] = cam3_frame["marker_ids"][-2]
    invalid_frames.append(
        {
            "camera_id": "cam3",
            "frame_id": "pose_004",
            "reason": "DUPLICATE_MARKER_IDS",
            "details": {"duplicate_marker_id": cam3_frame["marker_ids"][-1]},
        }
    )

    # An explicit out-of-image pixel is invalid.
    cam4_frame = next(frame for frame in camera_observations["cam4"] if frame["frame_id"] == "pose_002")
    cam4_frame["pixels"][10] = [width + 35.0, 400.0]
    invalid_frames.append(
        {
            "camera_id": "cam4",
            "frame_id": "pose_002",
            "reason": "PIXEL_OUT_OF_BOUNDS",
            "details": {"marker_id": marker_ids[10], "pixel": cam4_frame["pixels"][10]},
        }
    )

    tie_world = []
    for layer_index, y_value in enumerate([-18.0, 0.0, 18.0]):
        for row in range(3):
            for col in range(4):
                tie_world.append(
                    np.array(
                        [
                            -66.0 + col * 44.0,
                            y_value,
                            -44.0 + row * 38.0 + 4.0 * layer_index,
                        ],
                        dtype=float,
                    )
                )
    tie_world = np.asarray(tie_world, dtype=float)
    point_ids = [f"P{index:03d}" for index in range(len(tie_world))]
    mismatch_observations = {
        "P007": ("cam1", np.array([42.0, -28.0])),
        "P017": ("cam2", np.array([-55.0, 34.0])),
        "P023": ("cam3", np.array([29.0, 24.0])),
    }
    tie_points = []
    tie_ground_truth = []
    for point_id, point_world in zip(point_ids, tie_world):
        observations = []
        for spec in camera_specs:
            camera_id = spec["id"]
            R_wc, t_wc = camera_poses[camera_id]
            uv, z = _project_to_camera(point_world.reshape(1, 3), R_wc, t_wc, spec["intrinsics"])
            if z[0] <= 0:
                continue
            pixel = uv[0] + rng.normal(0.0, 0.15, size=2)
            if not (-100.0 < pixel[0] < width + 100.0 and -100.0 < pixel[1] < height + 100.0):
                continue
            outlier_camera = None
            if point_id in mismatch_observations and mismatch_observations[point_id][0] == camera_id:
                pixel = pixel + mismatch_observations[point_id][1]
                outlier_camera = camera_id
            observations.append(
                {
                    "camera_id": camera_id,
                    "frame_id": "pose_004",
                    "pixel": [round(float(pixel[0]), 6), round(float(pixel[1]), 6)],
                }
            )
            if outlier_camera:
                # The corruption is recorded in the ground-truth section below.
                pass
        tie_points.append({"point_id": point_id, "observations": observations})
        tie_ground_truth.append(
            {
                "point_id": point_id,
                "X_world_mm": _json_vector(point_world),
                "expected_inlier_cameras": [
                    obs["camera_id"]
                    for obs in observations
                    if obs["camera_id"] not in {
                        camera for point, (camera, _) in mismatch_observations.items() if point == point_id
                    }
                ],
                "expected_outlier_cameras": [
                    mismatch_observations[point_id][0]
                ]
                if point_id in mismatch_observations
                else [],
            }
        )

    # A far-away point observed from the nearly co-located cam0/cam3 pair has
    # deliberately negligible parallax and must be rejected.
    forward0 = camera_poses["cam0"][0][:, 2]
    low_parallax_world = camera_centers["cam0"] + forward0 * 22000.0
    low_observations = []
    for camera_id in ["cam0", "cam3"]:
        R_wc, t_wc = camera_poses[camera_id]
        uv, z = _project_to_camera(
            low_parallax_world.reshape(1, 3),
            R_wc,
            t_wc,
            next(spec["intrinsics"] for spec in camera_specs if spec["id"] == camera_id),
        )
        low_observations.append(
            {
                "camera_id": camera_id,
                "frame_id": "pose_004",
                "pixel": [round(float(uv[0, 0]), 6), round(float(uv[0, 1]), 6)],
            }
        )
    tie_points.append({"point_id": "P_LOW_PARALLAX", "observations": low_observations})
    tie_ground_truth.append(
        {
            "point_id": "P_LOW_PARALLAX",
            "X_world_mm": _json_vector(low_parallax_world),
            "expected_inlier_cameras": [],
            "expected_outlier_cameras": [],
            "expected_rejection": "INSUFFICIENT_PARALLAX",
        }
    )

    # A same-name point with only one camera cannot be triangulated.
    only_one_world = tie_world[13]
    R_wc, t_wc = camera_poses["cam1"]
    uv, _ = _project_to_camera(
        only_one_world.reshape(1, 3),
        R_wc,
        t_wc,
        next(spec["intrinsics"] for spec in camera_specs if spec["id"] == "cam1"),
    )
    tie_points.append(
        {
            "point_id": "P_INSUFFICIENT",
            "observations": [
                {
                    "camera_id": "cam1",
                    "frame_id": "pose_004",
                    "pixel": [round(float(uv[0, 0]), 6), round(float(uv[0, 1]), 6)],
                }
            ],
        }
    )
    tie_ground_truth.append(
        {
            "point_id": "P_INSUFFICIENT",
            "X_world_mm": _json_vector(only_one_world),
            "expected_inlier_cameras": [],
            "expected_outlier_cameras": [],
            "expected_rejection": "INSUFFICIENT_OBSERVATIONS",
        }
    )

    observation_document = {
        "schema_version": "1.0",
        "dataset": "synthetic_multicamera_planar_board",
        "coordinate_units": "pixel / mm",
        "cameras": [
            {
                "id": spec["id"],
                "width": width,
                "height": height,
                "frames": camera_observations[spec["id"]],
            }
            for spec in camera_specs
        ],
        "tie_points": tie_points,
    }

    # Convert all truth into the base-camera coordinate frame.
    R_c0_w = R_wc0.T
    t_c0_w = -R_c0_w @ t_wc0

    def world_to_base(points):
        return np.asarray(points, dtype=float) @ R_c0_w.T + t_c0_w

    ground_truth_cameras = []
    for spec in camera_specs:
        R_wc, t_wc = camera_poses[spec["id"]]
        R_bc, t_bc = _camera_to_base(R_wc, t_wc, R_wc0, t_wc0)
        ground_truth_cameras.append(
            {
                "id": spec["id"],
                "intrinsics": spec["intrinsics"],
                "camera_to_world_R": _json_matrix(R_bc),
                "camera_to_world_t_mm": _json_vector(t_bc),
                "camera_center_mm": _json_vector(t_bc),
                "expected_calibrated": spec["id"] != "cam4",
            }
        )

    board_pose_truth = {}
    for frame_id, (R_wb, t_wb) in base_poses.items():
        R_bb = R_wc0.T @ R_wb
        t_bb = R_wc0.T @ (t_wb - t_wc0)
        board_pose_truth[frame_id] = {
            "R": _json_matrix(R_bb),
            "t_mm": _json_vector(t_bb),
        }

    tie_truth_with_base = []
    for entry in tie_ground_truth:
        entry = dict(entry)
        entry["X_base_mm"] = _json_vector(world_to_base(np.asarray(entry["X_world_mm"], dtype=float)))
        tie_truth_with_base.append(entry)

    ground_truth = {
        "schema_version": "1.0",
        "dataset": "synthetic_multicamera_planar_board",
        "seed": int(seed),
        "noise_sigma_px": float(noise_px),
        "reference_camera": "cam0",
        "coordinate_frame": "cam0 camera coordinates",
        "board_file": "board.json",
        "observation_file": "observations.json",
        "cameras": ground_truth_cameras,
        "board_poses": board_pose_truth,
        "tie_points": tie_truth_with_base,
        "expected": {
            "invalid_frames": invalid_frames,
            "insufficient_frame_cameras": ["cam4"],
            "degenerate_frames": [
                {
                    "camera_id": "cam2",
                    "frame_id": "pose_deg_cam2",
                    "reason": "near_frontoparallel",
                }
            ],
            "mismatch_point_ids": sorted(mismatch_observations),
            "mismatch_cameras_by_point": {
                point_id: camera_id for point_id, (camera_id, _) in mismatch_observations.items()
            },
            "low_parallax_point_ids": ["P_LOW_PARALLAX"],
            "insufficient_observation_point_ids": ["P_INSUFFICIENT"],
            "expected_active_cameras": ["cam0", "cam1", "cam2", "cam3"],
            "expected_failed_cameras": ["cam4"],
            "near_degenerate_camera_pair": ["cam0", "cam3"],
        },
        "verification_tolerances": {
            "max_intrinsics_relative_error": 0.025,
            "max_principal_point_error_px": 5.0,
            "max_radial_coefficient_error": 0.012,
            "max_camera_center_error_mm": 3.0,
            "max_camera_rotation_error_deg": 0.35,
            "max_tie_point_mean_error_mm": 1.5,
            "max_tie_point_max_error_mm": 4.0,
            "min_mismatch_detection_fraction": 1.0,
            "require_degenerate_frame_detection": True,
            "require_expected_camera_failure": True,
        },
    }

    with open(output_dir / "board.json", "w", encoding="utf-8") as handle:
        json.dump(board, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    with open(output_dir / "observations.json", "w", encoding="utf-8") as handle:
        json.dump(observation_document, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    with open(output_dir / "ground_truth.json", "w", encoding="utf-8") as handle:
        json.dump(ground_truth, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return {
        "output_dir": str(output_dir),
        "observations": str(output_dir / "observations.json"),
        "board": str(output_dir / "board.json"),
        "ground_truth": str(output_dir / "ground_truth.json"),
        "seed": int(seed),
    }

