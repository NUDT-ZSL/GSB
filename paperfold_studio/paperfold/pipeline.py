"""End-to-end scenario pipeline and requirement-7 local/full re-solve."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import numpy as np

from .edges import check_connection_edges
from .intersect import detect_intersections
from .io_utils import (
    dump_json,
    load_json,
    read_pgm_mask,
    sha256_bytes,
    write_pgm_mask,
)
from .kinematics import forward_kinematics
from .schema import ValidationRejected, validate_dataset
from .shadow import (
    analyze_occlusion,
    analyze_shadow_mask,
    diff_gap_regions,
    render_annotated_png,
    render_shadow_mask,
    render_shadow_png,
    write_shadow_svg,
)
from .solver import solve_fold_angles
from .topology import TopologyError, build_topology


def _solver_config(dataset: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    merged = dict(cfg.get("solver", {}))
    merged.update(dataset.get("solver", {}) or {})
    return merged


def run_scenario(
    dataset: dict[str, Any],
    cfg: dict[str, Any],
    out_dir: str | Path,
    *,
    reference_mask_path: str | Path | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"scenario": dataset.get("scenario"), "output_dir": str(out)}

    # Requirement 1: validate and refuse on any error.
    validation = validate_dataset(dataset)
    dump_json(out / "validation_report.json", validation.to_dict())
    if not validation.ok:
        raise ValidationRejected(validation)
    report["validation"] = {"ok": True, "error_count": 0}

    # Requirement 2: topology / joint chain.
    topology = build_topology(dataset)
    topology_report = topology.report()
    dump_json(out / "topology.json", topology_report)
    report["topology"] = {
        "root_facet": topology_report["root_facet"],
        "fold_count": topology_report["fold_count"],
        "facet_count": topology_report["facet_count"],
    }

    # Requirement 3: CCD solve with clamping.
    solver_cfg = _solver_config(dataset, cfg)
    solution = solve_fold_angles(topology, dataset["targets"], solver_cfg)
    dump_json(out / "solution.json", solution.to_report())
    report["solver"] = {
        "converged": solution.converged,
        "stop_reason": solution.stop_reason,
        "sweeps": solution.sweeps,
        "max_target_error_mm": solution.max_error_mm,
        "rms_target_error_mm": solution.rms_error_mm,
        "total_clamp_events": sum(joint["clamp_count"] for joint in solution.joint_records),
        "clamped_joint_ids": [
            joint["fold_line_id"] for joint in solution.joint_records if joint["clamped"]
        ],
    }

    # Requirement 4: forward kinematics + edge inextensibility.
    pose = forward_kinematics(topology, solution.angles_deg)
    positions_payload = {
        "units": dataset.get("units", "mm"),
        "angles_deg": solution.angles_deg,
        "facet_vertices_world_mm": {
            facet_id: np.asarray(points).tolist()
            for facet_id, points in pose.facet_points.items()
        },
        "vertex_positions_world_mm": {
            vid: np.asarray(point).tolist() for vid, point in pose.vertex_positions.items()
        },
    }
    dump_json(out / "folded_positions.json", positions_payload)
    edge_cfg = {**cfg.get("edge_check", {}), **(dataset.get("edge_check", {}) or {})}
    edge_report = check_connection_edges(
        topology,
        pose,
        rel_tol=float(edge_cfg.get("inextensible_rel_tol", 1e-6)),
        abs_tol_mm=float(edge_cfg.get("abs_tol_mm", 1e-7)),
    )
    dump_json(out / "edge_check.json", edge_report)
    report["edge_check"] = {
        "ok": edge_report["ok"],
        "edge_count": edge_report["edge_count"],
        "violation_count": edge_report["violation_count"],
        "max_abs_relative_elongation": edge_report["max_abs_relative_elongation"],
    }

    # Angle limit compliance (defensive: solver already clamps).
    angle_violations = []
    for joint in solution.joint_records:
        angle = joint["final_angle_deg"]
        if angle < joint["min_deg"] - 1e-9 or angle > joint["max_deg"] + 1e-9:
            angle_violations.append(
                {
                    "fold_line_id": joint["fold_line_id"],
                    "final_angle_deg": angle,
                    "min_deg": joint["min_deg"],
                    "max_deg": joint["max_deg"],
                }
            )

    # Requirement 5: triangle intersection.
    intersection_cfg = cfg.get("intersection", {})
    intersection_report = detect_intersections(
        topology, pose, eps_mm=float(intersection_cfg.get("eps_mm", 1e-9))
    )
    dump_json(out / "intersections.json", intersection_report)
    report["intersections"] = {
        "intersection_count": intersection_report["intersection_count"],
        "adjacent_pairs_excluded": intersection_report["adjacent_pair_count_excluded"],
        "pairs": [
            {
                "pair_id": item["pair_id"],
                "triangle_a": item["triangle_a"],
                "triangle_b": item["triangle_b"],
                "penetration_depth_mm": item["penetration_depth_mm"],
            }
            for item in intersection_report["intersections"]
        ],
    }

    # Out-of-bounds / clamp / unreachable-target list.
    tol_distance = float(solver_cfg.get("tol_distance_mm", 1e-8))
    out_of_bounds = {
        "all_angles_within_limits": not angle_violations,
        "angle_limit_violations": angle_violations,
        "total_clamp_events": report["solver"]["total_clamp_events"],
        "clamped_joints": [
            joint for joint in solution.joint_records if joint["clamp_count"] > 0 or joint["clamped"]
        ],
        "target_residuals": solution.target_errors,
        "unreachable_targets": [
            item
            for item in solution.target_errors
            if item["distance_error_mm"] > tol_distance
        ],
        "edge_length_violations": edge_report["violations"],
    }
    dump_json(out / "out_of_bounds.json", out_of_bounds)
    report["out_of_bounds"] = {
        "all_angles_within_limits": out_of_bounds["all_angles_within_limits"],
        "clamped_joint_count": len(out_of_bounds["clamped_joints"]),
        "unreachable_target_count": len(out_of_bounds["unreachable_targets"]),
        "edge_violation_count": len(out_of_bounds["edge_length_violations"]),
    }

    # Requirement 6: projection + raster shadow + analysis + occlusion.
    mask, view, triangles_px = render_shadow_mask(topology, pose, dataset["screen"])
    write_pgm_mask(out / "shadow_mask.pgm", mask)
    render_shadow_png(out / "shadow.png", mask)
    shadow_cfg = cfg.get("shadow", {})
    analysis = analyze_shadow_mask(
        mask, notch_min_depth_px=float(shadow_cfg.get("notch_min_depth_px", 2.5))
    )
    occlusion = analyze_occlusion(
        topology,
        pose,
        dataset["screen"],
        sample_steps=int(shadow_cfg.get("occlusion_sample_steps", 96)),
    )

    reference_compare: dict[str, Any] | None = None
    if reference_mask_path is not None and Path(reference_mask_path).exists():
        reference_mask = read_pgm_mask(reference_mask_path)
        if reference_mask.shape == mask.shape:
            distortion_gaps = diff_gap_regions(mask, reference_mask)
            analysis["distortion_gaps"] = distortion_gaps
            xor_count = int(np.logical_xor(mask, reference_mask).sum())
            intersection_count = int(np.logical_and(mask, reference_mask).sum())
            union_count = int(np.logical_or(mask, reference_mask).sum())
            reference_compare = {
                "reference_mask": str(reference_mask_path),
                "pixel_shape": list(mask.shape),
                "exact_pixel_match": bool(np.array_equal(mask, reference_mask)),
                "different_pixel_count": xor_count,
                "iou": round(intersection_count / union_count, 9) if union_count else 1.0,
                "distortion_gap_count": len(distortion_gaps),
            }

    shadow_report = {
        "screen": {
            "width_px": view.width_px,
            "height_px": view.height_px,
            "view_width_mm": view.view_width_mm,
            "view_height_mm": view.view_height_mm,
            "center_u_mm": view.center_u_mm,
            "center_v_mm": view.center_v_mm,
            "origin_mm": view.origin.tolist(),
            "u": view.u.tolist(),
            "v": view.v.tolist(),
            "normal": view.normal.tolist(),
        },
        "mask_sha256": sha256_bytes((out / "shadow_mask.pgm").read_bytes()),
        "reference_compare": reference_compare,
        **analysis,
        "occlusion": occlusion,
    }
    dump_json(out / "shadow_report.json", shadow_report)
    dump_json(out / "occlusion_segments.json", occlusion)
    collision_triangle_ids = sorted(
        {
            triangle_id
            for item in intersection_report["intersections"]
            for triangle_id in (item["triangle_a"], item["triangle_b"])
        }
    )
    render_annotated_png(
        str(out / "shadow_annotated.png"),
        mask,
        triangles_px,
        analysis,
        occlusion,
        view,
        triangle_ids=topology.facet_ids,
        highlight_triangle_ids=collision_triangle_ids,
    )
    write_shadow_svg(
        str(out / "shadow_preview.svg"),
        topology,
        pose,
        view,
        analysis,
        occlusion,
        highlight_triangle_ids=collision_triangle_ids,
    )
    report["shadow"] = {
        "foreground_components": analysis["foreground_component_count"],
        "closed_loops": analysis["closed_loop_count"],
        "holes": analysis["hole_count"],
        "gap_count": len(analysis["gaps"]),
        "occluded_segment_count": occlusion["occluded_segment_count"],
        "reference_compare": reference_compare,
        "mask_sha256": shadow_report["mask_sha256"],
    }
    dump_json(out / "run_report.json", report)
    return report


def run_tune_compare(
    cfg: dict[str, Any],
    project_root: Path,
    *,
    reachable_path: str | Path | None = None,
    override_path: str | Path | None = None,
    base_solution_path: str | Path | None = None,
    out_dir: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(project_root)
    data_dir = root / cfg["paths"].get("data_dir", "data")
    output_dir = root / cfg["paths"].get("output_dir", "output")
    reachable_path = Path(reachable_path or data_dir / "sample_reachable.json")
    override_path = Path(override_path or data_dir / "tune_override.json")
    base_solution_path = Path(
        base_solution_path or output_dir / "reachable" / "solution.json"
    )
    tune_out = Path(out_dir or output_dir / "tune")
    tune_out.mkdir(parents=True, exist_ok=True)

    reachable = load_json(reachable_path)
    override = load_json(override_path)

    if base_solution_path.exists():
        base_report = load_json(base_solution_path)
        base_angles = {str(k): float(v) for k, v in base_report["angles_deg"].items()}
        base_source = str(base_solution_path)
    else:
        base_topology = build_topology(reachable)
        base_solution = solve_fold_angles(
            base_topology, reachable["targets"], _solver_config(reachable, cfg)
        )
        base_angles = dict(base_solution.angles_deg)
        base_source = "fresh_base_solve"

    tuned = copy.deepcopy(reachable)
    target_id = str(override["target_id"])
    target = next(item for item in tuned["targets"] if str(item["id"]) == target_id)
    target["position_mm"] = [float(x) for x in override["new_position_mm"]]

    topology = build_topology(tuned)
    target_facet = str(target["facet"])
    ancestor_ids = list(topology.facet_ancestors[target_facet])
    expected_ancestors = [str(x) for x in override.get("expected_ancestor_fold_ids", ancestor_ids)]
    if set(expected_ancestors) != set(ancestor_ids):
        raise ValueError(
            f"tune override ancestor set {expected_ancestors} disagrees with chain {ancestor_ids}"
        )

    solver_cfg = _solver_config(tuned, cfg)
    local = solve_fold_angles(
        topology,
        tuned["targets"],
        solver_cfg,
        active_joint_ids=ancestor_ids,
        init_angles_deg=base_angles,
    )
    full = solve_fold_angles(
        topology,
        tuned["targets"],
        solver_cfg,
        active_joint_ids=None,
        init_angles_deg=base_angles,
    )

    angle_tol = float(cfg.get("compare", {}).get("angle_tol_deg", 1e-8))
    angle_comparison: list[dict[str, Any]] = []
    first_inconsistent = None
    all_consistent = True
    for joint in topology.folds:
        lid = joint.fold_id
        local_angle = float(local.angles_deg[lid])
        full_angle = float(full.angles_deg[lid])
        diff = abs(local_angle - full_angle)
        consistent = diff <= angle_tol
        if not consistent:
            all_consistent = False
            if first_inconsistent is None:
                first_inconsistent = {
                    "fold_line_id": lid,
                    "local_angle_deg": local_angle,
                    "full_angle_deg": full_angle,
                    "angle_diff_deg": abs(local_angle - full_angle),
                    "angle_tolerance_deg": angle_tol,
                }
        angle_comparison.append(
            {
                "chain_index": joint.chain_index,
                "fold_line_id": lid,
                "in_ancestor_set": lid in ancestor_ids,
                "local_angle_deg": local_angle,
                "full_angle_deg": full_angle,
                "abs_angle_diff_deg": diff,
                "consistent": bool(consistent),
            }
        )

    # Shadow pixel comparison.
    local_pose = forward_kinematics(topology, local.angles_deg)
    full_pose = forward_kinematics(topology, full.angles_deg)
    local_mask, local_view, local_tri = render_shadow_mask(topology, local_pose, tuned["screen"])
    full_mask, full_view, full_tri = render_shadow_mask(topology, full_pose, tuned["screen"])
    write_pgm_mask(tune_out / "shadow_local_mask.pgm", local_mask)
    write_pgm_mask(tune_out / "shadow_full_mask.pgm", full_mask)
    render_shadow_png(str(tune_out / "shadow_local.png"), local_mask)
    render_shadow_png(str(tune_out / "shadow_full.png"), full_mask)
    render_annotated_png(
        str(tune_out / "shadow_local_annotated.png"),
        local_mask,
        local_tri,
        analyze_shadow_mask(local_mask),
        analyze_occlusion(topology, local_pose, tuned["screen"]),
        local_view,
    )
    pixel_identical = bool(np.array_equal(local_mask, full_mask))
    pixel_diff_count = int(np.logical_xor(local_mask, full_mask).sum())
    local_hash = sha256_bytes((tune_out / "shadow_local_mask.pgm").read_bytes())
    full_hash = sha256_bytes((tune_out / "shadow_full_mask.pgm").read_bytes())

    dump_json(tune_out / "local_solution.json", local.to_report())
    dump_json(tune_out / "full_solution.json", full.to_report())

    comparison = {
        "target_id": target_id,
        "target_facet": target_facet,
        "tune_override": {
            "new_position_mm": override["new_position_mm"],
            "delta_joint_id": override.get("delta_joint_id"),
            "delta_deg": override.get("delta_deg"),
        },
        "base_solution_source": base_source,
        "ancestor_fold_ids": ancestor_ids,
        "angle_tolerance_deg": angle_tol,
        "angle_comparison": angle_comparison,
        "all_angles_consistent": bool(all_consistent),
        "first_inconsistent_fold": first_inconsistent,
        "shadow_pixel_comparison": {
            "pixel_shape": [int(local_mask.shape[0]), int(local_mask.shape[1])],
            "pixels_identical": pixel_identical,
            "different_pixel_count": pixel_diff_count,
            "local_mask_sha256": local_hash,
            "full_mask_sha256": full_hash,
        },
        "all_consistent": bool(all_consistent and pixel_identical),
        "local_max_target_error_mm": local.max_error_mm,
        "full_max_target_error_mm": full.max_error_mm,
        "local_sweeps": local.sweeps,
        "full_sweeps": full.sweeps,
    }
    dump_json(tune_out / "tune_compare.json", comparison)
    return comparison
