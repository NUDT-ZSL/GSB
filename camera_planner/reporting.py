from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .geometry import quaternion_angle_deg, quaternion_to_rotation
from .planner import Solution, Trajectory
from .scene import step_instructions


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    if isinstance(value, np.ndarray):
        return json_ready(value.tolist())
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def write_json(path: str | Path, payload: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(json_ready(payload), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def save_look_targets(path: str | Path, solution: Solution) -> None:
    targets = solution.targets
    np.savez_compressed(
        path,
        step_ids=np.asarray([target.step_id for target in targets], dtype=np.int32),
        part_ids=np.asarray([target.part_id for target in targets], dtype=np.int32),
        target_points=np.asarray([target.point for target in targets], dtype=np.float64),
        ratio_min=np.asarray([target.ratio_min for target in targets], dtype=np.float64),
        ratio_max=np.asarray([target.ratio_max for target in targets], dtype=np.float64),
        operation_normals=np.asarray(
            [target.operation_normal for target in targets], dtype=np.float64
        ),
        correction_modes=np.asarray([target.correction_mode for target in targets]),
        longest_axes=np.asarray([target.longest_axis for target in targets], dtype=np.int32),
    )


def save_keyframes(path: str | Path, solution: Solution) -> None:
    keyframes = solution.keyframes
    frames = solution.keyframe_indices
    np.savez_compressed(
        path,
        frame_indices=np.asarray(frames, dtype=np.int32),
        step_ids=np.asarray([item.step_id for item in keyframes], dtype=np.int32),
        step_indices=np.asarray([item.step_index for item in keyframes], dtype=np.int32),
        part_ids=np.asarray([item.part_id for item in keyframes], dtype=np.int32),
        positions=np.asarray([item.pose.position for item in keyframes], dtype=np.float64),
        quaternions_wxyz=np.asarray(
            [item.pose.quaternion for item in keyframes], dtype=np.float64
        ),
        look_targets=np.asarray([item.target for item in keyframes], dtype=np.float64),
        ratios=np.asarray([item.ratio for item in keyframes], dtype=np.float64),
        ratio_min=np.asarray([item.ratio_min for item in keyframes], dtype=np.float64),
        ratio_max=np.asarray([item.ratio_max for item in keyframes], dtype=np.float64),
        visible_ratios=np.asarray(
            [item.visible_ratio for item in keyframes], dtype=np.float64
        ),
        visibility_threshold=np.asarray(
            [item.visibility_threshold for item in keyframes], dtype=np.float64
        ),
        collision_free=np.asarray(
            [item.collision_free for item in keyframes], dtype=bool
        ),
        ratio_ok=np.asarray([item.ratio_ok for item in keyframes], dtype=bool),
        occlusion_ok=np.asarray(
            [item.occlusion_ok for item in keyframes], dtype=bool
        ),
        resolved=np.asarray([item.resolved for item in keyframes], dtype=bool),
        camera_anchors=np.asarray(
            [item.candidate_anchor for item in keyframes], dtype=np.float64
        ),
        distance_adjustments=np.asarray(
            [item.distance_adjustment for item in keyframes], dtype=np.float64
        ),
        framing_directions=np.asarray(
            [item.framing_direction for item in keyframes]
        ),
        occlusion_refine_steps=np.asarray(
            [item.occlusion_refine_steps for item in keyframes], dtype=np.int32
        ),
        occlusion_refine_position=np.asarray(
            [item.occlusion_refine_position for item in keyframes], dtype=np.float64
        ),
        occlusion_refine_angle_deg=np.asarray(
            [item.occlusion_refine_angle_deg for item in keyframes], dtype=np.float64
        ),
    )


def save_trajectory(path: str | Path, trajectory: Trajectory) -> None:
    np.savez_compressed(
        path,
        frame_indices=trajectory.frame_indices,
        times_s=trajectory.times_s,
        positions=trajectory.positions,
        quaternions_wxyz=trajectory.quaternions,
        forward_vectors=trajectory.forwards,
        up_vectors=trajectory.ups,
        segment_indices=trajectory.segment_indices,
        is_keyframe=trajectory.is_keyframe,
        keyframe_step_indices=trajectory.keyframe_step_indices,
        collision_free=trajectory.collision_free,
        frames_per_segment=np.asarray(trajectory.frames_per_segment, dtype=np.int32),
        repaired_frames=np.asarray(trajectory.repaired_frames, dtype=np.int32),
        repair_frames=np.asarray(
            [item["frame"] for item in trajectory.repair_records], dtype=np.int32
        ),
        repair_before_positions=np.asarray(
            [item["before"] for item in trajectory.repair_records], dtype=np.float64
        ).reshape(-1, 3),
        repair_after_positions=np.asarray(
            [item["after"] for item in trajectory.repair_records], dtype=np.float64
        ).reshape(-1, 3),
        repair_displacements=np.asarray(
            [item["displacement_m"] for item in trajectory.repair_records],
            dtype=np.float64,
        ),
        repair_resolved=np.asarray(
            [item["resolved"] for item in trajectory.repair_records], dtype=bool
        ),
        retuned_segments=np.asarray(trajectory.retuned_segments, dtype=np.int32),
    )


def _step_status(keyframe) -> str:
    if keyframe.resolved:
        return "ready"
    if not keyframe.occlusion_ok:
        return "occlusion_unresolved"
    if not keyframe.ratio_ok:
        return "framing_unresolved"
    return "collision_unresolved"


def build_constraint_report(
    solution: Solution,
    local_solution: Solution,
    full_solution: Solution,
    local_comparison: dict[str, Any],
    changed_step_index: int,
) -> dict[str, Any]:
    trajectory = solution.trajectory
    instructions = step_instructions()
    step_rows = []
    for keyframe in solution.keyframes:
        target = solution.targets[keyframe.step_index]
        step_rows.append(
            {
                "step_index": keyframe.step_index,
                "step_number": keyframe.step_index + 1,
                "step_id": keyframe.step_id,
                "instruction": instructions[keyframe.step_index],
                "focus_part_id": keyframe.part_id,
                "focus_part_name": keyframe.part_name,
                "look_target": target.point,
                "correction_mode": target.correction_mode,
                "longest_axis": target.longest_axis,
                "expected_ratio_interval": [keyframe.ratio_min, keyframe.ratio_max],
                "keyframe_index": solution.keyframe_indices[keyframe.step_index],
                "camera_position": keyframe.pose.position,
                "camera_quaternion_wxyz": keyframe.pose.quaternion,
                "projected_bbox_fraction": keyframe.ratio,
                "ratio_ok": keyframe.ratio_ok,
                "occlusion": {
                    "visible_surface_ratio": keyframe.visible_ratio,
                    "required_ratio": keyframe.visibility_threshold,
                    "ok": keyframe.occlusion_ok,
                },
                "collision_free": keyframe.collision_free,
                "framing_adjustment": {
                    "direction": keyframe.framing_direction,
                    "distance_m": keyframe.distance_adjustment,
                },
                "occlusion_adjustment": {
                    "search_steps": keyframe.occlusion_refine_steps,
                    "position_m": keyframe.occlusion_refine_position,
                    "orientation_deg": keyframe.occlusion_refine_angle_deg,
                },
                "smoothing_related_segments": [
                    segment
                    for segment in (keyframe.step_index - 1, keyframe.step_index)
                    if segment in trajectory.retuned_segments
                ],
                "post_smoothing_reverified": True,
                "resolved": keyframe.resolved,
                "status": _step_status(keyframe),
                "notes": keyframe.notes,
            }
        )
    unresolved = [
        row["step_number"]
        for row in step_rows
        if row["status"] != "ready"
    ]
    local_changed = local_solution.keyframes[changed_step_index]
    full_changed = full_solution.keyframes[changed_step_index]
    base_changed = solution.keyframes[changed_step_index]
    return {
        "schema": "assembly-camera-constraint-report/v1",
        "apparatus": {
            "seed": solution.scene.seed,
            "part_count": solution.scene.mesh.part_count,
            "triangle_count": int(solution.scene.mesh.faces.shape[0]),
            "bbox_min": solution.scene.mesh.bbox_min,
            "bbox_max": solution.scene.mesh.bbox_max,
            "part_names": solution.scene.mesh.part_names.tolist(),
            "part_orientation_labels": (
                solution.scene.mesh.part_orientation_labels.tolist()
            ),
            "part_parent_ids": solution.scene.mesh.part_parent_ids.tolist(),
        },
        "camera_model": solution.config.to_dict(),
        "summary": {
            "all_keyframes_resolved": all(item.resolved for item in solution.keyframes),
            "all_frames_collision_free": bool(trajectory.collision_free.all()),
            "smoothing_thresholds_satisfied": bool(
                trajectory.metrics_after["max_translation_speed_m_s"]
                <= solution.config.max_translation_speed
                and trajectory.metrics_after["max_angular_speed_deg_s"]
                <= solution.config.max_angular_speed_deg
            ),
            "unresolved_steps": unresolved,
            "frame_count": trajectory.frame_count,
            "local_update_stable": local_comparison["local_vs_full"][
                "unaffected_frames_identical"
            ],
            "deliverable": len(unresolved) == 0
            and bool(trajectory.collision_free.all())
            and trajectory.metrics_after["max_translation_speed_m_s"]
            <= solution.config.max_translation_speed
            and trajectory.metrics_after["max_angular_speed_deg_s"]
            <= solution.config.max_angular_speed_deg,
        },
        "steps": step_rows,
        "trajectory": {
            "fps": solution.config.fps,
            "frame_count": trajectory.frame_count,
            "keyframe_indices": solution.keyframe_indices,
            "frames_per_segment": trajectory.frames_per_segment,
            "retuned_segments": trajectory.retuned_segments,
            "retuned_steps": sorted(
                {
                    int(segment + 1)
                    for segment in trajectory.retuned_segments
                }
                | {
                    int(segment + 2)
                    for segment in trajectory.retuned_segments
                    if segment + 1 <= len(solution.keyframes)
                }
            ),
            "repaired_frames": trajectory.repaired_frames,
            "repair_records": trajectory.repair_records,
            "metrics_before_smoothing": trajectory.metrics_before,
            "metrics_after_smoothing": trajectory.metrics_after,
            "all_frames_collision_free": bool(trajectory.collision_free.all()),
            "post_smoothing_keyframe_recheck": [
                {
                    "step_number": item.step_index + 1,
                    "ratio_ok": item.ratio_ok,
                    "occlusion_ok": item.occlusion_ok,
                    "collision_free": item.collision_free,
                }
                for item in solution.keyframes
            ],
        },
        "local_update": {
            "changed_step_index": changed_step_index,
            "changed_step_number": changed_step_index + 1,
            "changed_step_id": local_comparison["changed_step_id"],
            "affected_frame_range": local_comparison["affected_frame_range"],
            "recomputed_segment_indices": local_comparison["recomputed_segment_indices"],
            "reused_keyframe_indices": local_comparison["reused_keyframe_indices"],
            "local_vs_full": local_comparison["local_vs_full"],
            "local_vs_base": local_comparison["local_vs_base"],
            "changed_keyframe_delta": {
                "base_vs_local_translation_m": float(
                    np.linalg.norm(
                        local_changed.pose.position - base_changed.pose.position
                    )
                ),
                "base_vs_local_angular_deg": float(
                    quaternion_angle_deg(
                        local_changed.pose.quaternion,
                        base_changed.pose.quaternion,
                    )
                ),
                "local_vs_full_translation_m": float(
                    np.linalg.norm(
                        local_changed.pose.position - full_changed.pose.position
                    )
                ),
                "local_vs_full_ratio": float(
                    abs(local_changed.ratio - full_changed.ratio)
                ),
                "local_ratio": float(local_changed.ratio),
                "full_ratio": float(full_changed.ratio),
            },
            "full_recomputed": True,
        },
        "violations": {
            "unresolved_steps": unresolved,
            "collision_frames": [
                int(index)
                for index, value in enumerate(trajectory.collision_free)
                if not bool(value)
            ],
            "occlusion_steps": [
                row["step_number"]
                for row in step_rows
                if not row["occlusion"]["ok"]
            ],
            "framing_steps": [
                row["step_number"] for row in step_rows if not row["ratio_ok"]
            ],
        },
    }


def build_shooting_script(solution: Solution) -> dict[str, Any]:
    trajectory = solution.trajectory
    instructions = step_instructions()
    camera_frames = []
    for frame in range(trajectory.frame_count):
        rotation = quaternion_to_rotation(trajectory.quaternions[frame])
        camera_frames.append(
            {
                "frame": frame,
                "time_s": float(trajectory.times_s[frame]),
                "segment": int(trajectory.segment_indices[frame]),
                "is_keyframe": bool(trajectory.is_keyframe[frame]),
                "step_number": (
                    int(trajectory.keyframe_step_indices[frame]) + 1
                    if trajectory.is_keyframe[frame]
                    else None
                ),
                "camera_position": trajectory.positions[frame],
                "quaternion_wxyz": trajectory.quaternions[frame],
                "forward": -rotation[:, 2],
                "up": rotation[:, 1],
                "collision_free": bool(trajectory.collision_free[frame]),
            }
        )
    shots = []
    for keyframe in solution.keyframes:
        frame = solution.keyframe_indices[keyframe.step_index]
        shots.append(
            {
                "step_number": keyframe.step_index + 1,
                "step_id": keyframe.step_id,
                "instruction": instructions[keyframe.step_index],
                "frame": frame,
                "time_s": frame / solution.config.fps,
                "focus_part_id": keyframe.part_id,
                "focus_part_name": keyframe.part_name,
                "look_target": keyframe.target,
                "camera_position": keyframe.pose.position,
                "camera_quaternion_wxyz": keyframe.pose.quaternion,
                "projected_bbox_fraction": keyframe.ratio,
                "visible_surface_ratio": keyframe.visible_ratio,
                "status": _step_status(keyframe),
            }
        )
    return {
        "schema": "assembly-camera-shooting-script/v1",
        "seed": solution.scene.seed,
        "fps": solution.config.fps,
        "resolution": {"width": 1920, "height": 1080},
        "fov_deg": solution.config.fov_deg,
        "camera_coordinate_system": (
            "World Z up; quaternion is (w,x,y,z); forward points from camera "
            "to the look target; OpenGL-style local -Z is view direction."
        ),
        "shots": shots,
        "camera_frames": camera_frames,
    }


def report_markdown(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# 装配示范环绕取景约束报告",
        "",
        f"- 固定种子：`{report['apparatus']['seed']}`",
        f"- 部件 / 三角面：`{report['apparatus']['part_count']}` / `{report['apparatus']['triangle_count']}`",
        f"- 关键帧数：`{len(report['steps'])}`",
        f"- 总帧数：`{summary['frame_count']}`",
        f"- 可交付：`{summary['deliverable']}`",
        f"- 全帧无近端碰撞：`{summary['all_frames_collision_free']}`",
        f"- 平滑阈值满足：`{summary['smoothing_thresholds_satisfied']}`",
        f"- 局部改动稳定：`{summary['local_update_stable']}`",
        "",
        "## 逐步骤关键帧",
        "",
        "| 步骤 | 关注部件 | 目标点 | 占比 | 期望区间 | 可见率 | 状态 |",
        "|---:|---|---|---|---|---|---|",
    ]
    for row in report["steps"]:
        target = ", ".join(f"{value:.4f}" for value in row["look_target"])
        interval = (
            f"{row['expected_ratio_interval'][0]:.4f}–"
            f"{row['expected_ratio_interval'][1]:.4f}"
        )
        lines.append(
            f"| {row['step_number']} | {row['focus_part_name']} "
            f"| ({target}) | {row['projected_bbox_fraction']:.4f} "
            f"| {interval} | {row['occlusion']['visible_surface_ratio']:.3f} "
            f"| {row['status']} |"
        )
    trajectory = report["trajectory"]
    lines.extend(
        [
            "",
            "## 轨迹与平滑",
            "",
            f"- 每段帧数：`{trajectory['frames_per_segment']}`",
            f"- 重采样修正过渡段：`{trajectory['retuned_segments']}`",
            f"- 帧级径向修复：`{trajectory['repaired_frames']}`",
            f"- 修正前最大平移速度：`{trajectory['metrics_before_smoothing']['max_translation_speed_m_s']:.3f} m/s`",
            f"- 修正后最大平移速度：`{trajectory['metrics_after_smoothing']['max_translation_speed_m_s']:.3f} m/s`",
            f"- 修正前最大角速度：`{trajectory['metrics_before_smoothing']['max_angular_speed_deg_s']:.3f} °/s`",
            f"- 修正后最大角速度：`{trajectory['metrics_after_smoothing']['max_angular_speed_deg_s']:.3f} °/s`",
            "",
            "## 局部改动对照",
            "",
            f"- 变更步骤：`{report['local_update']['changed_step_number']}`",
            f"- 受影响帧范围：`{report['local_update']['affected_frame_range']}`",
            f"- 未受影响帧位姿一致：`{summary['local_update_stable']}`",
            f"- 变更关键帧相对原机位平移：`{report['local_update']['changed_keyframe_delta']['base_vs_local_translation_m']:.3f} m`",
            f"- 变更关键帧相对原机位转角：`{report['local_update']['changed_keyframe_delta']['base_vs_local_angular_deg']:.3f} °`",
            f"- 未受影响最大平移差：`{report['local_update']['local_vs_full']['max_unaffected_translation_diff']:.3e} m`",
            f"- 未受影响最大角差：`{report['local_update']['local_vs_full']['max_unaffected_angular_diff_deg']:.3e} °`",
            "",
        ]
    )
    if summary["unresolved_steps"]:
        lines.append(
            f"> 需录制前修正的步骤：{summary['unresolved_steps']}"
        )
    else:
        lines.append("> 所有关键步骤均已满足取景约束，可按取景脚本录制。")
    lines.append("")
    return "\n".join(lines)
