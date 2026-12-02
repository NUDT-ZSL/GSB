#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from camera_planner.config import PlannerConfig
from camera_planner.geometry import (
    Pose,
    load_mesh,
    pose_has_collision,
    projected_bbox_fraction,
    quaternion_angle_deg,
    quaternion_to_rotation,
    visible_surface_ratio,
)
from camera_planner.reporting import json_ready, write_json
from camera_planner.scene import make_demo_scene


def _pose(position: np.ndarray, quaternion: np.ndarray) -> Pose:
    rotation = quaternion_to_rotation(quaternion)
    return Pose(
        position=np.asarray(position, dtype=np.float64),
        right=rotation[:, 0].copy(),
        up=rotation[:, 1].copy(),
        forward=-rotation[:, 2].copy(),
        quaternion=np.asarray(quaternion, dtype=np.float64),
    )


def _check(checks: list[dict], name: str, passed: bool, detail) -> None:
    checks.append({"name": name, "passed": bool(passed), "detail": detail})


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Independently verify camera-planner output constraints."
    )
    parser.add_argument("--out", default="output", help="Output directory")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    root = Path(args.out)
    inputs = root / "inputs"
    config = PlannerConfig()
    checks: list[dict] = []

    mesh = load_mesh(inputs / "mesh.npz")
    with np.load(inputs / "steps.npz", allow_pickle=False) as loaded_steps:
        stored_seed = json.loads(
            (inputs / "scene_manifest.json").read_text(encoding="utf-8")
        )["seed"]
        config = PlannerConfig(seed=int(stored_seed))
        focus_part_ids = loaded_steps["focus_part_ids"].copy()
        ratio_min = loaded_steps["ratio_min"].copy()
        ratio_max = loaded_steps["ratio_max"].copy()
        step_ids = loaded_steps["step_ids"].copy()

    regenerated = make_demo_scene(stored_seed)
    _check(
        checks,
        "deterministic_mesh_regeneration",
        np.array_equal(mesh.vertices, regenerated.mesh.vertices)
        and np.array_equal(mesh.faces, regenerated.mesh.faces)
        and np.array_equal(mesh.face_part_ids, regenerated.mesh.face_part_ids),
        {"seed": stored_seed},
    )
    _check(
        checks,
        "deterministic_step_regeneration",
        np.array_equal(focus_part_ids, regenerated.steps.focus_part_ids)
        and np.array_equal(ratio_min, regenerated.steps.ratio_min)
        and np.array_equal(ratio_max, regenerated.steps.ratio_max),
        {"seed": stored_seed},
    )

    with np.load(root / "trajectory.npz", allow_pickle=False) as data:
        positions = data["positions"].copy()
        quaternions = data["quaternions_wxyz"].copy()
        is_keyframe = data["is_keyframe"].copy()
        keyframe_step_indices = data["keyframe_step_indices"].copy()
    collision_flags = []
    for frame in range(positions.shape[0]):
        collision_flags.append(pose_has_collision(mesh, _pose(positions[frame], quaternions[frame]), config))
    _check(
        checks,
        "every_frame_frustum_collision_free",
        not any(collision_flags),
        {
            "collision_frames": [
                index for index, value in enumerate(collision_flags) if value
            ]
        },
    )
    if positions.shape[0] >= 2:
        translation_speed = (
            np.linalg.norm(np.diff(positions, axis=0), axis=1) * config.fps
        )
        angular_speed = np.asarray(
            [
                quaternion_angle_deg(quaternions[i], quaternions[i + 1])
                * config.fps
                for i in range(positions.shape[0] - 1)
            ]
        )
    else:
        translation_speed = np.zeros(1)
        angular_speed = np.zeros(1)
    smoothing_ok = bool(
        translation_speed.max() <= config.max_translation_speed
        and angular_speed.max() <= config.max_angular_speed_deg
    )
    _check(
        checks,
        "transition_smoothing_thresholds_met",
        smoothing_ok,
        {
            "max_translation_speed_m_s": float(translation_speed.max()),
            "translation_threshold": config.max_translation_speed,
            "max_angular_speed_deg_s": float(angular_speed.max()),
            "angular_threshold": config.max_angular_speed_deg,
        },
    )

    with np.load(root / "keyframes.npz", allow_pickle=False) as data:
        frame_indices = data["frame_indices"].copy()
        key_part_ids = data["part_ids"].copy()
        key_targets = data["look_targets"].copy()
        key_collision = data["collision_free"].copy()
        stored_ratios = data["ratios"].copy()
        stored_visibility = data["visible_ratios"].copy()
        stored_step_ids = data["step_ids"].copy()
    key_ratio_ok = []
    key_visibility_ok = []
    key_collision_ok = []
    key_details = []
    for index, frame in enumerate(frame_indices):
        part_id = int(key_part_ids[index])
        samples, normals = mesh.sample_surface(part_id, config.surface_samples_per_triangle)
        pose = _pose(positions[frame], quaternions[frame])
        ratio = projected_bbox_fraction(samples, pose, config.fov_deg, config.aspect)
        visible, _, _ = visible_surface_ratio(mesh, part_id, samples, normals, pose)
        ratio_pass = bool(ratio_min[index] <= ratio <= ratio_max[index])
        visible_pass = bool(visible >= config.visibility_threshold)
        collision_pass = not collision_flags[frame] and bool(key_collision[index])
        key_ratio_ok.append(ratio_pass)
        key_visibility_ok.append(visible_pass)
        key_collision_ok.append(collision_pass)
        key_details.append(
            {
                "step_number": index + 1,
                "step_id": int(stored_step_ids[index]),
                "part_id": part_id,
                "frame": int(frame),
                "ratio": float(ratio),
                "stored_ratio": float(stored_ratios[index]),
                "ratio_interval": [
                    float(ratio_min[index]),
                    float(ratio_max[index]),
                ],
                "visible_ratio": float(visible),
                "stored_visible_ratio": float(stored_visibility[index]),
                "ratio_ok": ratio_pass,
                "occlusion_ok": visible_pass,
                "collision_free": collision_pass,
            }
        )
    _check(
        checks,
        "keyframe_projected_fraction_in_interval",
        all(key_ratio_ok),
        key_details,
    )
    _check(
        checks,
        "keyframe_visibility_threshold_met",
        all(key_visibility_ok),
        {
            "threshold": config.visibility_threshold,
            "failed_steps": [
                index + 1
                for index, value in enumerate(key_visibility_ok)
                if not value
            ],
        },
    )
    _check(
        checks,
        "keyframe_frustum_collision_free",
        all(key_collision_ok),
        {
            "failed_steps": [
                index + 1
                for index, value in enumerate(key_collision_ok)
                if not value
            ]
        },
    )

    comparison = json.loads(
        (root / "local_update" / "local_update_comparison.json").read_text(
            encoding="utf-8"
        )
    )
    affected = comparison["affected_frame_range"]
    with np.load(
        root / "local_update" / "local_trajectory.npz", allow_pickle=False
    ) as local_data:
        local_positions = local_data["positions"].copy()
        local_quaternions = local_data["quaternions_wxyz"].copy()
    with np.load(
        root / "local_update" / "full_recompute_trajectory.npz", allow_pickle=False
    ) as full_data:
        full_positions = full_data["positions"].copy()
        full_quaternions = full_data["quaternions_wxyz"].copy()
    if local_positions.shape == full_positions.shape:
        outside = np.ones(local_positions.shape[0], dtype=bool)
        outside[affected[0] : affected[1] + 1] = False
        position_diff = np.linalg.norm(local_positions - full_positions, axis=1)
        angular_diff = np.asarray(
            [
                quaternion_angle_deg(local_quaternions[i], full_quaternions[i])
                for i in range(local_quaternions.shape[0])
            ]
        )
        local_update_stable = bool(
            position_diff[outside].max(initial=0.0) < 1e-10
            and angular_diff[outside].max(initial=0.0) < 1e-4
        )
        detail = {
            "affected_frame_range": affected,
            "max_unaffected_translation_diff": float(
                position_diff[outside].max(initial=0.0)
            ),
            "max_unaffected_angular_diff_deg": float(
                angular_diff[outside].max(initial=0.0)
            ),
        }
    else:
        local_update_stable = False
        detail = {
            "reason": "local and full trajectory frame counts differ",
            "local_frames": int(local_positions.shape[0]),
            "full_frames": int(full_positions.shape[0]),
        }
    _check(checks, "local_update_only_affects_neighbors", local_update_stable, detail)

    local_collisions = []
    for frame in range(local_positions.shape[0]):
        local_collisions.append(
            pose_has_collision(
                mesh,
                _pose(local_positions[frame], local_quaternions[frame]),
                config,
            )
        )
    _check(
        checks,
        "locally_recomputed_trajectory_collision_free",
        not any(local_collisions),
        {
            "collision_frames": [
                index for index, value in enumerate(local_collisions) if value
            ]
        },
    )

    report = json.loads((root / "constraint_report.json").read_text(encoding="utf-8"))
    _check(
        checks,
        "report_claims_match_independent_checks",
        report["summary"]["all_keyframes_resolved"] == all(key_ratio_ok)
        and all(key_visibility_ok)
        and report["summary"]["all_frames_collision_free"] == (not any(collision_flags)),
        {
            "report_all_keyframes_resolved": report["summary"][
                "all_keyframes_resolved"
            ],
            "report_all_frames_collision_free": report["summary"][
                "all_frames_collision_free"
            ],
        },
    )

    passed = all(item["passed"] for item in checks)
    result = {
        "schema": "assembly-camera-validation/v1",
        "passed": passed,
        "checks": checks,
    }
    write_json(root / "validation_report.json", result)
    print(
        json.dumps(
            json_ready({"passed": passed, "checks": checks}),
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
