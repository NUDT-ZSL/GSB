#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from camera_planner.config import PlannerConfig
from camera_planner.geometry import save_mesh
from camera_planner.planner import (
    compare_solutions,
    incremental_replan,
    solve_scene,
)
from camera_planner.reporting import (
    build_constraint_report,
    build_shooting_script,
    report_markdown,
    save_keyframes,
    save_look_targets,
    save_trajectory,
    write_json,
)
from camera_planner.scene import (
    DemoScene,
    make_demo_scene,
    save_steps,
    step_instructions,
)


def _array_hash(*arrays: np.ndarray) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        contiguous = np.ascontiguousarray(array)
        digest.update(str(contiguous.dtype).encode("ascii"))
        digest.update(str(contiguous.shape).encode("ascii"))
        digest.update(contiguous.tobytes())
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Plan deterministic camera shots for an assembly demonstration."
    )
    parser.add_argument("--out", default="output", help="Output directory")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument(
        "--change-step",
        type=int,
        default=4,
        help="One-based step number to edit for the local-update audit",
    )
    parser.add_argument("--new-ratio-min", type=float, default=0.0015)
    parser.add_argument("--new-ratio-max", type=float, default=0.0045)
    parser.add_argument(
        "--new-focus-part",
        type=int,
        default=None,
        help="Optional replacement focus part id",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    out = Path(args.out)
    inputs = out / "inputs"
    local_dir = out / "local_update"
    out.mkdir(parents=True, exist_ok=True)
    inputs.mkdir(parents=True, exist_ok=True)
    local_dir.mkdir(parents=True, exist_ok=True)

    config = PlannerConfig(seed=args.seed)
    scene = make_demo_scene(args.seed)
    save_mesh(inputs / "mesh.npz", scene.mesh)
    save_steps(inputs / "steps.npz", scene.steps, step_instructions())

    manifest = {
        "schema": "assembly-camera-inputs/v1",
        "seed": args.seed,
        "mesh_shape": list(scene.mesh.vertices.shape),
        "face_shape": list(scene.mesh.faces.shape),
        "part_count": scene.mesh.part_count,
        "step_count": len(scene.steps),
        "mesh_array_hash": _array_hash(
            scene.mesh.vertices,
            scene.mesh.faces.astype(np.int64),
            scene.mesh.face_part_ids.astype(np.int64),
            scene.mesh.part_bbox_min,
            scene.mesh.part_bbox_max,
        ),
        "steps_array_hash": _array_hash(
            scene.steps.step_ids.astype(np.int64),
            scene.steps.focus_part_ids.astype(np.int64),
            scene.steps.ratio_min,
            scene.steps.ratio_max,
            scene.steps.operation_normals,
        ),
    }
    write_json(inputs / "scene_manifest.json", manifest)

    base = solve_scene(scene, config)
    save_look_targets(out / "look_targets.npz", base)
    save_keyframes(out / "keyframes.npz", base)
    save_trajectory(out / "trajectory.npz", base.trajectory)

    changed_index = args.change_step - 1
    if changed_index < 0 or changed_index >= len(scene.steps):
        raise SystemExit(
            f"--change-step must be in 1..{len(scene.steps)}, got {args.change_step}"
        )
    changed_steps = scene.steps.with_change(
        changed_index,
        focus_part_id=args.new_focus_part,
        ratio_min=args.new_ratio_min,
        ratio_max=args.new_ratio_max,
    )
    save_steps(
        local_dir / "steps_changed.npz",
        changed_steps,
        step_instructions(),
    )
    local, affected_range = incremental_replan(base, changed_steps, changed_index)
    changed_scene = DemoScene(scene.mesh, changed_steps, scene.seed)
    full = solve_scene(changed_scene, config)
    comparison = compare_solutions(
        base,
        local,
        full,
        changed_index,
        affected_range,
    )

    save_keyframes(local_dir / "local_keyframes.npz", local)
    save_trajectory(local_dir / "local_trajectory.npz", local.trajectory)
    save_trajectory(
        local_dir / "full_recompute_trajectory.npz",
        full.trajectory,
    )
    write_json(local_dir / "local_update_comparison.json", comparison)

    report = build_constraint_report(
        base,
        local,
        full,
        comparison,
        changed_index,
    )
    report["inputs"] = manifest
    script = build_shooting_script(base)
    write_json(out / "constraint_report.json", report)
    write_json(out / "shooting_script.json", script)
    (out / "constraint_report.md").write_text(
        report_markdown(report),
        encoding="utf-8",
    )

    summary = report["summary"]
    print(
        json.dumps(
            {
                "output": str(out.resolve()),
                "seed": args.seed,
                "keyframes": len(base.keyframes),
                "frames": summary["frame_count"],
                "all_keyframes_resolved": summary["all_keyframes_resolved"],
                "all_frames_collision_free": summary["all_frames_collision_free"],
                "smoothing_thresholds_satisfied": summary[
                    "smoothing_thresholds_satisfied"
                ],
                "local_update_stable": summary["local_update_stable"],
                "deliverable": summary["deliverable"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if summary["deliverable"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
