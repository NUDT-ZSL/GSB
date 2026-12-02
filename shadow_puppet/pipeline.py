from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from .kinematics import (
    FKResult,
    forward_kinematics,
    plane_to_pixels,
    project_points,
)
from .schema import Scene
from .silhouette import (
    compare_shadow_masks,
    render_shadow,
    save_shadow_outputs,
)
from .solver import TargetSolution, solve_scene_targets, solve_target
from .storage import compute_digest
from .verification import recompute_solution, verify_boundary


def _safe_name(value: str) -> str:
    return "".join(
        character if character.isalnum() or character in "-_." else "_"
        for character in value
    )


def _vec(values: Any) -> list[float]:
    return [float(value) for value in np.asarray(values, dtype=float)]


def scene_summary(scene: Scene) -> dict[str, Any]:
    bones = []
    for name in scene.order:
        bone = scene.bones[name]
        bones.append(
            {
                "name": name,
                "parent": bone.parent,
                "offset": _vec(bone.offset),
                "rotation_order": bone.rotation_order,
                "angle_range_rad": {
                    "min": bone.angle_min,
                    "max": bone.angle_max,
                },
                "angle_range_deg": {
                    "min": float(np.degrees(bone.angle_min)),
                    "max": float(np.degrees(bone.angle_max)),
                },
                "initial_angle_rad": bone.initial_angle,
            }
        )
    return {
        "seed": scene.seed,
        "production": scene.production,
        "character": scene.raw.get("character"),
        "bones": bones,
        "end_effector_bone": scene.end_effector_bone,
        "tip_offset": _vec(scene.tip_offset),
        "tolerance": scene.tolerance,
        "max_iterations": scene.max_iterations,
        "projection": {
            "origin": _vec(scene.projection.origin),
            "u": _vec(scene.projection.u),
            "v": _vec(scene.projection.v),
            "width": scene.projection.width,
            "height": scene.projection.height,
            "resolution": list(scene.projection.resolution),
            "shadow_width": scene.projection.shadow_width,
            "gap_threshold_px": scene.projection.gap_threshold_px,
        },
        "targets": [
            {
                "id": target.id,
                "position": _vec(target.position),
                "end_effector_bone": target.end_effector_bone or scene.end_effector_bone,
                "tolerance": target.tolerance,
            }
            for target in scene.targets
        ],
    }


def scene_schema_digest(scene: Scene) -> str:
    return compute_digest(scene.raw)


def _projected_geometry(scene: Scene, fk: FKResult) -> dict[str, Any]:
    points = [fk.joint_positions[name] for name in scene.order] + [fk.end_effector]
    plane_points = project_points(np.stack(points), scene.projection)
    pixels = plane_to_pixels(plane_points, scene.projection)
    joints: dict[str, Any] = {}
    for index, name in enumerate(scene.order):
        joints[name] = {
            "plane_uv": [float(plane_points[index, 0]), float(plane_points[index, 1])],
            "pixels_xy": [float(pixels[index, 0]), float(pixels[index, 1])],
        }
    end_index = len(scene.order)
    return {
        "joints": joints,
        "end_effector": {
            "plane_uv": [
                float(plane_points[end_index, 0]),
                float(plane_points[end_index, 1]),
            ],
            "pixels_xy": [float(pixels[end_index, 0]), float(pixels[end_index, 1])],
        },
    }


def _target_shadow_payload(
    scene: Scene,
    solution: TargetSolution,
    output_dir: Path,
    *,
    save_images: bool,
) -> dict[str, Any]:
    initial_fk = forward_kinematics(
        scene,
        solution.initial_angles,
        end_effector_bone=solution.end_effector_bone,
    )
    final_fk = forward_kinematics(
        scene,
        solution.final_angles,
        end_effector_bone=solution.end_effector_bone,
    )
    initial_render = render_shadow(scene, initial_fk)
    solved_render = render_shadow(scene, final_fk)
    initial_analysis = initial_render.analysis(scene.projection)
    solved_analysis = solved_render.analysis(scene.projection)
    difference = compare_shadow_masks(initial_render.mask, solved_render.mask)
    files: dict[str, str] = {}
    if save_images:
        target_dir = output_dir / _safe_name(solution.target_id)
        files = save_shadow_outputs(target_dir, initial_render, solved_render)
    return {
        "solved": solved_analysis,
        "initial": initial_analysis,
        "projected_geometry": {
            "solved": _projected_geometry(scene, final_fk),
            "initial": _projected_geometry(scene, initial_fk),
        },
        "difference": difference,
        "files": files,
    }


def solution_as_dict(
    scene: Scene,
    solution: TargetSolution,
    *,
    shadow: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = solution.as_dict()
    independent = recompute_solution(scene, result)
    result["independent_recompute"] = independent
    boundary_check = verify_boundary(scene, result)
    if boundary_check is not None:
        result["reachability"]["independent_recompute"] = boundary_check
        for entry in result["out_of_bounds"]:
            if entry.get("bound_type") == "max_reach":
                entry["independent_recomputed_position"] = boundary_check[
                    "independent_end_effector"
                ]
                entry["independent_consistency_error"] = boundary_check[
                    "boundary_consistency_error"
                ]
    if shadow is not None:
        result["shadow"] = shadow
    return result


def build_solve_report(
    scene: Scene,
    *,
    shadow_output_dir: str | Path = "artifacts/shadows",
    save_images: bool = True,
) -> dict[str, Any]:
    solved = solve_scene_targets(scene)
    output_dir = Path(shadow_output_dir)
    targets_payload: list[dict[str, Any]] = []
    for solution in solved.solutions:
        shadow = _target_shadow_payload(
            scene,
            solution,
            output_dir,
            save_images=save_images,
        )
        targets_payload.append(
            solution_as_dict(scene, solution, shadow=shadow)
        )

    out_of_bounds = [
        {"target_id": target["target_id"], **entry}
        for target in targets_payload
        for entry in target["out_of_bounds"]
    ]
    failures = [target["failure"] for target in targets_payload if target["failure"]]
    return {
        "ok": solved.code is None,
        "code": solved.code,
        "scene": {
            **scene_summary(scene),
            "schema_digest": scene_schema_digest(scene),
        },
        "targets": targets_payload,
        "out_of_bounds": out_of_bounds,
        "failures": failures,
    }


def build_tune_comparison(
    scene: Scene,
    target_id: str,
    new_position: list[float] | tuple[float, float, float],
    baseline_angles: dict[str, float],
    *,
    shadow_output_dir: str | Path = "artifacts/shadows/tune",
    save_images: bool = True,
    angle_tolerance: float = 1e-9,
) -> dict[str, Any]:
    original = scene.target(target_id)
    position = np.asarray(new_position, dtype=float)
    if position.size == 2:
        position = np.array([position[0], position[1], 0.0], dtype=float)
    tuned_target = replace(original, position=position)
    local_chain = scene.ancestors_of(tuned_target.end_effector_bone or scene.end_effector_bone)
    local_solution = solve_target(
        scene,
        tuned_target,
        initial_angles=baseline_angles,
        active_joints=local_chain,
    )
    full_solution = solve_target(
        scene,
        tuned_target,
        initial_angles=baseline_angles,
    )
    local_result = solution_as_dict(
        scene,
        local_solution,
        shadow=_target_shadow_payload(
            scene,
            local_solution,
            Path(shadow_output_dir) / "local",
            save_images=save_images,
        ),
    )
    full_result = solution_as_dict(
        scene,
        full_solution,
        shadow=_target_shadow_payload(
            scene,
            full_solution,
            Path(shadow_output_dir) / "full",
            save_images=save_images,
        ),
    )

    differences: dict[str, dict[str, float]] = {}
    first_mismatch: dict[str, Any] | None = None
    for joint in scene.order:
        local_angle = local_solution.final_angles[joint]
        full_angle = full_solution.final_angles[joint]
        delta = abs(local_angle - full_angle)
        differences[joint] = {
            "local_rad": local_angle,
            "full_rad": full_angle,
            "absolute_difference_rad": delta,
        }
        if first_mismatch is None and delta > angle_tolerance:
            first_mismatch = {
                "joint": joint,
                "local_rad": local_angle,
                "full_rad": full_angle,
                "absolute_difference_rad": delta,
            }
    code = None if local_solution.converged and full_solution.converged else "E_SOLVE"
    return {
        "ok": code is None,
        "code": code,
        "mode": "local_vs_full",
        "tuned_target": {
            "target_id": target_id,
            "old_position": _vec(original.position),
            "new_position": _vec(position),
        },
        "local_reused_joints": list(local_solution.reused_joints),
        "comparison": {
            "all_angles_equal": first_mismatch is None,
            "angle_tolerance_rad": angle_tolerance,
            "first_mismatch": first_mismatch,
            "joints": differences,
        },
        "local": local_result,
        "full": full_result,
    }


def write_json_report(report: dict[str, Any], path: str | Path) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        canonical_json_with_indent(report),
        encoding="utf-8",
    )


def canonical_json_with_indent(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
