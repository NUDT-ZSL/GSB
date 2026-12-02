"""Reproducible acceptance checks for the shadow-puppet solver."""

from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path
from typing import Any, Callable

import numpy as np

from shadow_puppet.generator import DEFAULT_SEED, build_scene
from shadow_puppet.kinematics import (
    distance,
    forward_kinematics,
    plane_to_pixels,
    project_points,
)
from shadow_puppet.pipeline import (
    build_solve_report,
    build_tune_comparison,
    solution_as_dict,
)
from shadow_puppet.schema import SchemaValidationError, validate_scene
from shadow_puppet.silhouette import (
    _count_closed_loops,
    render_shadow,
)
from shadow_puppet.solver import solve_scene_targets, solve_target
from shadow_puppet.storage import VersionError, VersionStore
from shadow_puppet.verification import independent_forward_kinematics


def _check(checks: list[dict[str, Any]], name: str, function: Callable[[], dict[str, Any]]) -> None:
    try:
        detail = function()
        checks.append({"name": name, "passed": True, **detail})
    except Exception as error:
        checks.append(
            {
                "name": name,
                "passed": False,
                "error": f"{type(error).__name__}: {error}",
            }
        )


def verify_schema_rejection() -> dict[str, Any]:
    raw = build_scene(DEFAULT_SEED, "main")

    def capture(candidate: dict[str, Any]) -> dict[str, Any]:
        try:
            validate_scene(candidate)
        except SchemaValidationError as error:
            payload = error.as_dict()
            assert payload["code"] == "E_SCHEMA"
            return payload
        raise AssertionError("invalid schema was accepted")

    cyclic = copy.deepcopy(raw)
    cyclic["bones"][0]["parent"] = "wrist"
    cyclic_payload = capture(cyclic)
    assert any(
        issue["bone"] in {"shoulder", "wrist"} and issue["field"].endswith(".parent")
        for issue in cyclic_payload["errors"]
    )

    bad_order = copy.deepcopy(raw)
    bad_order["bones"][1]["rotation_order"] = "Q"
    order_payload = capture(bad_order)
    assert any(
        issue["bone"] == "elbow" and issue["field"] == "bones[1].rotation_order"
        for issue in order_payload["errors"]
    )

    bad_range = copy.deepcopy(raw)
    bad_range["bones"][2]["angle_range"] = {"min": 1.0, "max": -1.0}
    range_payload = capture(bad_range)
    assert any(
        issue["bone"] == "wrist" and "angle_range" in issue["field"]
        for issue in range_payload["errors"]
    )
    return {
        "code": "E_SCHEMA",
        "cycle_errors": cyclic_payload["errors"][:3],
        "rotation_order_errors": order_payload["errors"],
        "range_errors": range_payload["errors"],
    }


def verify_main_solve() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "main"))
    result = solve_scene_targets(scene)
    assert result.code is None
    solution = result.solutions[0]
    assert solution.converged
    assert solution.position_error <= solution.tolerance
    independent = independent_forward_kinematics(
        scene,
        solution.final_angles,
        end_effector_bone=solution.end_effector_bone,
    )
    endpoint = np.asarray(independent["end_effector"], dtype=float)
    solver_error = distance(endpoint, solution.final_end_effector)
    independent_error = distance(endpoint, solution.target_position)
    assert solver_error <= 1e-10
    assert independent_error <= solution.tolerance

    initial_render = render_shadow(
        scene,
        forward_kinematics(
            scene,
            solution.initial_angles,
            end_effector_bone=solution.end_effector_bone,
        ),
    )
    solved_render = render_shadow(
        scene,
        forward_kinematics(
            scene,
            solution.final_angles,
            end_effector_bone=solution.end_effector_bone,
        ),
    )
    solved_analysis = solved_render.analysis(scene.projection)
    assert solved_analysis["foreground_components"] == 1
    assert (
        sum(solved_analysis["component_sizes"])
        == solved_analysis["foreground_pixels"]
    )
    assert solved_analysis["breaks"] == []
    return {
        "position_error": solution.position_error,
        "tolerance": solution.tolerance,
        "solver_vs_independent_error": solver_error,
        "shadow_components": solved_analysis["foreground_components"],
        "shadow_closed_loops": solved_analysis["closed_loops"],
    }


def verify_unreachable() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "unreachable"))
    target = scene.targets[0]
    solution = solve_target(scene, target)
    assert solution.status == "E_SOLVE"
    assert solution.max_reach is not None
    assert solution.max_reach["beyond_max_reach"] is True
    payload = solution_as_dict(scene, solution)
    boundary_entry = next(
        entry for entry in payload["out_of_bounds"] if entry["bound_type"] == "max_reach"
    )
    reported = np.asarray(boundary_entry["max_reachable_position"], dtype=float)
    independent = np.asarray(boundary_entry["independent_recomputed_position"], dtype=float)
    consistency_error = distance(reported, independent)
    assert boundary_entry["within_tolerance"]
    assert consistency_error <= scene.tolerance
    expected_reach = distance(np.asarray([0.0, 0.0, 0.0]), reported)
    assert abs(expected_reach - solution.max_reach["max_reach_length"]) <= 1e-9
    return {
        "status": solution.status,
        "boundary_position": reported.tolist(),
        "boundary_consistency_error": consistency_error,
        "max_reach_length": solution.max_reach["max_reach_length"],
        "target_distance": solution.max_reach["target_distance"],
    }


def verify_restricted() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "restricted"))
    solution = solve_target(scene, scene.targets[0])
    assert solution.status == "E_SOLVE"
    violating = []
    for name, angle in solution.final_angles.items():
        bone = scene.bones[name]
        if not (bone.angle_min - 1e-12 <= angle <= bone.angle_max + 1e-12):
            violating.append({"joint": name, "angle": angle})
    assert not violating
    bounds = [
        {
            "joint": entry.joint,
            "bound": entry.bound_type,
            "final_angle": entry.final_angle,
            "boundary_angle": entry.boundary_angle,
            "max_excess": entry.max_attempted_excess,
        }
        for entry in solution.out_of_bounds
    ]
    assert bounds
    return {
        "status": solution.status,
        "angles_within_ranges": not violating,
        "clamped_joints": bounds,
    }


def verify_gap_detection() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "main"))
    fk = forward_kinematics(scene)
    requested_gap_px = 24.0
    render = render_shadow(
        scene,
        fk,
        forced_gaps=[
            {
                "segment_index": 0,
                "center_fraction": 0.5,
                "gap_width_px": requested_gap_px,
            }
        ],
    )
    segment = render.segments[0]
    projected = project_points(np.stack([segment.start, segment.end]), scene.projection)
    segment_pixels = plane_to_pixels(projected, scene.projection)
    expected_midpoint = (segment_pixels[0] + segment_pixels[1]) / 2.0
    analysis = render.analysis(scene.projection)
    assert analysis["foreground_components"] == 2
    assert sum(analysis["component_sizes"]) == analysis["foreground_pixels"]
    assert len(analysis["breaks"]) == 1
    breakage = analysis["breaks"][0]
    midpoint = np.asarray(breakage["midpoint_pixel_xy"], dtype=float)
    midpoint_error = float(np.linalg.norm(midpoint - expected_midpoint))
    measured_gap = float(breakage["gap_width_px"])
    assert midpoint_error <= 2.0
    assert abs(measured_gap - requested_gap_px) <= 2.0
    return {
        "requested_gap_px": requested_gap_px,
        "measured_gap_px": measured_gap,
        "hand_calculated_midpoint_px": expected_midpoint.tolist(),
        "detected_midpoint_px": midpoint.tolist(),
        "midpoint_error_px": midpoint_error,
        "breaks": analysis["breaks"],
        "closed_loops": analysis["closed_loops"],
    }


def verify_closed_loop_counter() -> dict[str, Any]:
    mask = np.zeros((20, 20), dtype=bool)
    mask[4:16, 4:16] = True
    mask[8:12, 8:12] = False
    loops = _count_closed_loops(mask)
    assert loops == 1
    return {"closed_loops": loops}


def verify_local_full() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "main"))
    base = solve_target(scene, scene.targets[0])
    tuned_position = np.asarray([0.73, 0.22, 0.0])
    comparison = build_tune_comparison(
        scene,
        scene.targets[0].id,
        tuned_position.tolist(),
        base.final_angles,
        shadow_output_dir="artifacts/verification/tune",
        save_images=False,
    )
    assert comparison["ok"]
    assert comparison["comparison"]["all_angles_equal"]
    assert comparison["comparison"]["first_mismatch"] is None
    return {
        "all_angles_equal": comparison["comparison"]["all_angles_equal"],
        "first_mismatch": comparison["comparison"]["first_mismatch"],
        "local_position_error": comparison["local"]["position_error"],
        "full_position_error": comparison["full"]["position_error"],
        "joints": comparison["comparison"]["joints"],
    }


def verify_version_store() -> dict[str, Any]:
    scene = validate_scene(build_scene(DEFAULT_SEED, "main"))
    report = build_solve_report(
        scene,
        shadow_output_dir="artifacts/verification/shadows",
        save_images=False,
    )
    with tempfile.TemporaryDirectory() as directory:
        db_path = Path(directory) / "versions.sqlite"
        with VersionStore(db_path) as store:
            first = store.save(
                production=scene.production,
                payload=report,
                kind="full",
                scene_seed=scene.seed,
            )
            assert first["version"] == 1
            loaded = store.load(scene.production, 1)
            assert loaded.digest == first["digest"]
            second = store.save(
                production=scene.production,
                payload=report,
                kind="full_repeat",
                parent_version=1,
                scene_seed=scene.seed,
            )
            assert second["version"] == 2
            store.connection.execute(
                "UPDATE solve_versions SET payload_json = ? "
                "WHERE production = ? AND version = 1",
                (
                    json.dumps({"tampered": True}),
                    scene.production,
                ),
            )
            store.connection.commit()
            try:
                store.load(scene.production, 1)
            except VersionError as error:
                version_error = error.as_dict()
                assert version_error["code"] == "E_VERSION"
                assert version_error["version"] == 1
            else:
                raise AssertionError("tampered version digest was accepted")
        return {
            "versions_written": [first["version"], second["version"]],
            "baseline_digest": first["digest"],
            "tamper_error": version_error,
        }


def main() -> int:
    checks: list[dict[str, Any]] = []
    _check(checks, "E_SCHEMA hierarchy rejection", verify_schema_rejection)
    _check(checks, "main target convergence and independent FK", verify_main_solve)
    _check(checks, "unreachable max-reach boundary", verify_unreachable)
    _check(checks, "restricted joint intervals", verify_restricted)
    _check(checks, "hand-calculated shadow gap", verify_gap_detection)
    _check(checks, "closed-loop raster statistic", verify_closed_loop_counter)
    _check(checks, "local/full re-solve equality", verify_local_full)
    _check(checks, "SQLite monotonic versions and E_VERSION", verify_version_store)
    report = {
        "ok": all(check["passed"] for check in checks),
        "checks": checks,
    }
    output = Path("artifacts/acceptance_report.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
