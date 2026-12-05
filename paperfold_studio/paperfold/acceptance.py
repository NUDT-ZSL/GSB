"""One-command acceptance verification for all eight business requirements."""

from __future__ import annotations

import shutil
import tempfile
import traceback
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .generator import generate_all
from .io_utils import dump_json, load_json, read_pgm_mask, sha256_file
from .kinematics import forward_kinematics
from .pipeline import run_scenario, run_tune_compare
from .schema import ValidationRejected, validate_dataset
from .shadow import rasterize_manual, render_shadow_mask
from .topology import TopologyError, build_topology


def _check(checks: list[dict[str, Any]], name: str, function: Callable[[], dict[str, Any]]) -> None:
    try:
        detail = function() or {}
        checks.append({"name": name, "passed": True, "details": detail})
        print(f"[PASS] {name}")
    except Exception as error:  # noqa: BLE001 - acceptance must collect all failures
        checks.append(
            {
                "name": name,
                "passed": False,
                "error": f"{type(error).__name__}: {error}",
                "traceback": traceback.format_exc(limit=3),
            }
        )
        print(f"[FAIL] {name}: {error}")


def run_acceptance(cfg: dict[str, Any], project_root: Path) -> dict[str, Any]:
    root = Path(project_root)
    data_dir = root / cfg["paths"].get("data_dir", "data")
    output_dir = root / cfg["paths"].get("output_dir", "output")
    reference_dir = root / cfg["paths"].get("reference_dir", "data/reference")
    output_dir.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    print("== 1/8 固定种子生成样本 ==")
    generation = generate_all(cfg, root)
    manifest = generation["manifest"]
    _check(
        checks,
        "generate_seeded_samples",
        lambda: {
            "seed": cfg["seed"],
            "generated_files": sorted(manifest["files"].keys()),
            "vertex_count": len(generation["reachable"]["vertices"]),
            "facet_count": len(generation["reachable"]["facets"]),
            "fold_count": len(generation["reachable"]["fold_lines"]),
            "edge_count": len(generation["reachable"]["connection_edges"]),
        },
    )

    print("== 2/8 同参数重跑逐字节一致 ==")

    def determinism() -> dict[str, Any]:
        tmp_parent = Path(tempfile.mkdtemp(prefix="byte_check_", dir=output_dir))
        try:
            first_root = tmp_parent / "run_a"
            second_root = tmp_parent / "run_b"
            first_root.mkdir()
            second_root.mkdir()
            manifest_a = generate_all(cfg, first_root)["manifest"]["files"]
            manifest_b = generate_all(cfg, second_root)["manifest"]["files"]
            only_a = sorted(set(manifest_a) - set(manifest_b))
            only_b = sorted(set(manifest_b) - set(manifest_a))
            mismatches = [
                path
                for path in sorted(set(manifest_a) & set(manifest_b))
                if manifest_a[path] != manifest_b[path]
            ]
            main_hashes = manifest["files"]
            rerun_main = generate_all(cfg, root)["manifest"]["files"]
            main_mismatches = [
                path for path in sorted(set(main_hashes) & set(rerun_main))
                if main_hashes[path] != rerun_main[path]
            ]
            if only_a or only_b or mismatches or main_mismatches:
                raise AssertionError(
                    f"byte mismatch only_a={only_a} only_b={only_b} "
                    f"mismatches={mismatches} main_mismatches={main_mismatches}"
                )
            return {
                "byte_identical": True,
                "file_count": len(manifest_a),
                "compared_files": sorted(manifest_a.keys()),
            }
        finally:
            shutil.rmtree(tmp_parent, ignore_errors=True)

    _check(checks, "byte_identical_reruns", determinism)

    print("== 3/8 需求1 校验与拒绝 ==")
    reachable = load_json(data_dir / "sample_reachable.json")
    unreachable = load_json(data_dir / "sample_unreachable.json")
    invalid = load_json(data_dir / "sample_invalid.json")
    chain_conflict = load_json(data_dir / "sample_chain_conflict.json")

    _check(
        checks,
        "valid_samples_pass_validation",
        lambda: {
            "reachable_errors": validate_dataset(reachable).error_count,
            "unreachable_errors": validate_dataset(unreachable).error_count,
        }
        if validate_dataset(reachable).ok and validate_dataset(unreachable).ok
        else (_ for _ in ()).throw(AssertionError("generated valid sample failed validation")),
    )

    def invalid_rejected() -> dict[str, Any]:
        report = validate_dataset(invalid)
        dump_json(output_dir / "validation_errors.json", report.to_dict())
        codes = {error["code"] for error in report.errors}
        required = {
            "E_ID_DUPLICATE",
            "E_RANGE_ORDER",
            "E_RANGE_DEGENERATE",
            "E_EDGE_FACET_REF",
        }
        missing = required - codes
        id_tags = [
            {"code": e["code"], "target_kind": e["target_kind"], "target_id": e["target_id"], "reason": e["reason"]}
            for e in report.errors
        ]
        if report.ok or missing:
            raise AssertionError(f"invalid sample not fully rejected; missing codes={missing}; errors={id_tags}")
        return {"rejected": True, "error_count": report.error_count, "codes": sorted(codes), "tagged_errors": id_tags}

    _check(checks, "invalid_sample_error_list_and_refusal", invalid_rejected)

    def chain_conflict_reported() -> dict[str, Any]:
        validation = validate_dataset(chain_conflict)
        if not validation.ok:
            raise AssertionError(f"chain conflict fixture must pass schema validation: {validation.to_dict()}")
        try:
            build_topology(chain_conflict)
        except TopologyError as error:
            dump_json(output_dir / "topology_conflict.json", error.to_dict())
            mismatch = [
                e
                for e in error.errors
                if e.get("code") == "E_CHAIN_FACET_MISMATCH"
                and e.get("fold_line_id") == "L_A_0"
                and e.get("facet_id") == "F_B1"
            ]
            if not mismatch:
                raise AssertionError(
                    f"expected E_CHAIN_FACET_MISMATCH L_A_0/F_B1, got {error.to_dict()}"
                )
            return {"reported": True, "errors": error.errors}
        raise AssertionError("chain conflict was silently accepted")

    _check(checks, "chain_facet_index_conflict_names_ids", chain_conflict_reported)

    print("== 4/8 可达样本全流程 ==")
    reachable_ref = reference_dir / "reachable_shadow_mask.pgm"
    reachable_report = run_scenario(
        reachable, cfg, output_dir / "reachable", reference_mask_path=reachable_ref
    )
    reachable_solution = load_json(output_dir / "reachable" / "solution.json")
    reachable_edge = load_json(output_dir / "reachable" / "edge_check.json")
    reachable_inter = load_json(output_dir / "reachable" / "intersections.json")
    reachable_shadow = load_json(output_dir / "reachable" / "shadow_report.json")
    reachable_occ = load_json(output_dir / "reachable" / "occlusion_segments.json")
    reachable_gt = reachable["ground_truth"]

    def reachable_acceptance() -> dict[str, Any]:
        tol_distance = float(cfg["solver"]["tol_distance_mm"])
        max_error = reachable_solution["max_target_error_mm"]
        angles_ok = all(
            joint["min_deg"] - 1e-9 <= joint["final_angle_deg"] <= joint["max_deg"] + 1e-9
            for joint in reachable_solution["joints"]
        )
        converged = reachable_solution["converged"] and max_error <= tol_distance
        edges_ok = reachable_edge["ok"] and reachable_edge["violation_count"] == 0
        ref_compare = reachable_shadow.get("reference_compare") or {}
        pixels_match = bool(ref_compare.get("exact_pixel_match"))
        expected_occ = reachable_gt["expected_occlusion"][0]
        occ_hit = any(
            segment["occluder_id"] == expected_occ["occluder_id"]
            and segment["edge_id"] == expected_occ["edge_id"]
            for segment in reachable_occ["occluded_segments"]
        )
        if not (converged and angles_ok and edges_ok and pixels_match and occ_hit):
            raise AssertionError(
                f"reachable acceptance failed: converged={converged} max_err={max_error} "
                f"angles_ok={angles_ok} edges_ok={edges_ok} pixels_match={pixels_match} "
                f"occ_hit={occ_hit} ref={ref_compare}"
            )
        return {
            "converged": converged,
            "max_target_error_mm": max_error,
            "tol_distance_mm": tol_distance,
            "angles_within_limits": angles_ok,
            "max_edge_relative_elongation": reachable_edge["max_abs_relative_elongation"],
            "shadow_pixels_match_manual_reference": pixels_match,
            "shadow_different_pixels": ref_compare.get("different_pixel_count"),
            "foreground_components": reachable_shadow["foreground_component_count"],
            "closed_loops": reachable_shadow["closed_loop_count"],
            "gaps": len(reachable_shadow["gaps"]),
            "occlusion_hit": occ_hit,
            "occluded_segment_count": reachable_occ["occluded_segment_count"],
            "intersection_count": reachable_inter["intersection_count"],
        }

    _check(checks, "reachable_solve_edges_shadow_occlusion", reachable_acceptance)

    def rasterizer_crosscheck() -> dict[str, Any]:
        topology = build_topology(reachable)
        pose = forward_kinematics(topology, reachable_solution["angles_deg"])
        mask_pipeline = read_pgm_mask(output_dir / "reachable" / "shadow_mask.pgm")
        _, view, triangles = render_shadow_mask(topology, pose, reachable["screen"])
        mask_manual = rasterize_manual(triangles, view.width_px, view.height_px)
        identical = bool(np.array_equal(mask_pipeline, mask_manual))
        if not identical:
            raise AssertionError(
                f"rasterizers disagree on {int(np.logical_xor(mask_pipeline, mask_manual).sum())} pixels"
            )
        return {"two_rasterizers_pixel_identical": True, "pixels": int(mask_pipeline.size)}

    _check(checks, "independent_manual_rasterizer_matches", rasterizer_crosscheck)

    print("== 5/8 不可达样本干涉与越界 ==")
    unreachable_ref = reference_dir / "unreachable_intended_mask.pgm"
    unreachable_report = run_scenario(
        unreachable, cfg, output_dir / "unreachable", reference_mask_path=unreachable_ref
    )
    unreachable_solution = load_json(output_dir / "unreachable" / "solution.json")
    unreachable_oob = load_json(output_dir / "unreachable" / "out_of_bounds.json")
    unreachable_inter = load_json(output_dir / "unreachable" / "intersections.json")
    unreachable_shadow = load_json(output_dir / "unreachable" / "shadow_report.json")
    u_gt = unreachable["ground_truth"]

    def unreachable_acceptance() -> dict[str, Any]:
        angles_ok = unreachable_oob["all_angles_within_limits"]
        push_ids = set(u_gt["push_joint_ids"])
        clamped_by_id = {j["fold_line_id"]: j for j in unreachable_solution["joints"]}
        clamp_hits = {
            lid: {
                "clamp_count": clamped_by_id[lid]["clamp_count"],
                "final_angle_deg": clamped_by_id[lid]["final_angle_deg"],
                "at_lower": clamped_by_id[lid]["at_lower_limit"],
                "at_upper": clamped_by_id[lid]["at_upper_limit"],
            }
            for lid in push_ids
        }
        if any(clamped_by_id[lid]["clamp_count"] <= 0 for lid in push_ids):
            raise AssertionError(f"crafted push joints were not clamped: {clamp_hits}")

        residual_ids = {item["target_id"] for item in unreachable_oob["unreachable_targets"]}
        if not {"T_A_TIP", "T_B_TIP"}.issubset(residual_ids):
            raise AssertionError(f"crafted tip targets not listed unreachable: {sorted(residual_ids)}")

        report_pairs = {item["pair_id"]: item for item in unreachable_inter["intersections"]}
        design_pairs = u_gt["design_expected_intersections"]
        missing_pairs = [item["pair_id"] for item in design_pairs if item["pair_id"] not in report_pairs]
        if missing_pairs:
            raise AssertionError(
                f"design collision pairs missing from interference list: {missing_pairs}; "
                f"report pairs={sorted(report_pairs)}"
            )
        depth_tol_rel = float(cfg["intersection"]["depth_match_rel_tol"])
        depth_tol_abs = float(cfg["intersection"]["depth_match_abs_tol_mm"])
        depth_checks = []
        for expected in design_pairs:
            actual = report_pairs[expected["pair_id"]]
            delta = abs(actual["penetration_depth_mm"] - expected["penetration_depth_mm"])
            allowed = depth_tol_abs + depth_tol_rel * max(1.0, expected["penetration_depth_mm"])
            depth_checks.append(
                {
                    "pair_id": expected["pair_id"],
                    "design_depth_mm": expected["penetration_depth_mm"],
                    "solved_depth_mm": actual["penetration_depth_mm"],
                    "abs_delta_mm": round(delta, 6),
                    "allowed_mm": round(allowed, 6),
                    "within_tolerance": delta <= allowed,
                }
            )
        if any(not item["within_tolerance"] for item in depth_checks):
            raise AssertionError(f"penetration depth mismatch: {depth_checks}")

        golden_solved = u_gt.get("expected_solved_intersections", [])
        golden_by_pair = {item["pair_id"]: item for item in golden_solved}
        if set(golden_by_pair) != set(report_pairs):
            raise AssertionError(
                "pipeline interference pair set differs from generator golden solved list: "
                f"pipeline={sorted(report_pairs)} golden={sorted(golden_by_pair)}"
            )
        exact_depth_deltas = []
        for pair_id, golden in golden_by_pair.items():
            actual = report_pairs[pair_id]
            exact_depth_deltas.append(
                abs(actual["penetration_depth_mm"] - golden["penetration_depth_mm"])
            )
        if exact_depth_deltas and max(exact_depth_deltas) > 1e-6:
            raise AssertionError(f"golden penetration depths not reproduced: {exact_depth_deltas}")

        triangle_level = all(
            item.get("triangle_a") and item.get("triangle_b")
            for item in unreachable_inter["intersections"]
        )
        distortion_gaps = unreachable_shadow.get("distortion_gaps", [])
        return {
            "angles_within_limits": angles_ok,
            "push_joint_clamps": clamp_hits,
            "unreachable_target_ids": sorted(residual_ids),
            "intersection_count": unreachable_inter["intersection_count"],
            "collision_pairs": sorted(report_pairs),
            "design_pair_hits": [item["pair_id"] for item in design_pairs],
            "depth_checks": depth_checks,
            "triangle_level_records": triangle_level,
            "adjacent_pairs_excluded": unreachable_inter["adjacent_pair_count_excluded"],
            "distortion_gap_count": len(distortion_gaps),
            "shadow_components": unreachable_shadow["foreground_component_count"],
            "closed_loops": unreachable_shadow["closed_loop_count"],
        }

    _check(checks, "unreachable_interference_and_out_of_bounds", unreachable_acceptance)

    print("== 6/8 微调局部重解 vs 全量重解 ==")
    tune_comparison = run_tune_compare(cfg, root)

    def tune_acceptance() -> dict[str, Any]:
        if not tune_comparison["all_angles_consistent"]:
            first = tune_comparison["first_inconsistent_fold"]
            raise AssertionError(f"local vs full angles differ: {first}")
        if not tune_comparison["shadow_pixel_comparison"]["pixels_identical"]:
            raise AssertionError(
                "shadow pixels differ: "
                f"{tune_comparison['shadow_pixel_comparison']['different_pixel_count']}"
            )
        max_diff = max(item["abs_angle_diff_deg"] for item in tune_comparison["angle_comparison"])
        return {
            "all_angles_consistent": True,
            "max_angle_diff_deg": max_diff,
            "first_inconsistent_fold": None,
            "shadow_pixels_identical": True,
            "different_pixel_count": 0,
            "ancestor_fold_ids": tune_comparison["ancestor_fold_ids"],
            "local_sweeps": tune_comparison["local_sweeps"],
            "full_sweeps": tune_comparison["full_sweeps"],
        }

    _check(checks, "tune_local_vs_full_identical", tune_acceptance)

    print("== 7/8 输出产物完整性 ==")

    def artifacts_present() -> dict[str, Any]:
        required_files = [
            "data/sample_reachable.json",
            "data/sample_unreachable.json",
            "data/sample_invalid.json",
            "data/sample_chain_conflict.json",
            "data/tune_override.json",
            "data/generation_manifest.json",
            "data/reference/reachable_shadow_mask.pgm",
            "output/validation_errors.json",
            "output/topology_conflict.json",
            "output/reachable/solution.json",
            "output/reachable/topology.json",
            "output/reachable/folded_positions.json",
            "output/reachable/edge_check.json",
            "output/reachable/intersections.json",
            "output/reachable/out_of_bounds.json",
            "output/reachable/shadow_report.json",
            "output/reachable/occlusion_segments.json",
            "output/reachable/shadow_mask.pgm",
            "output/reachable/shadow.png",
            "output/reachable/shadow_annotated.png",
            "output/reachable/shadow_preview.svg",
            "output/unreachable/intersections.json",
            "output/unreachable/out_of_bounds.json",
            "output/unreachable/shadow.png",
            "output/tune/tune_compare.json",
            "output/tune/shadow_local.png",
            "output/tune/shadow_full.png",
        ]
        missing = [relative for relative in required_files if not (root / relative).exists()]
        if missing:
            raise AssertionError(f"missing artifacts: {missing}")
        sizes = {
            relative: (root / relative).stat().st_size
            for relative in required_files
            if (root / relative).suffix in {".png", ".pgm", ".json"}
        }
        return {"required_artifact_count": len(required_files), "missing": [], "sizes": sizes}

    _check(checks, "all_output_artifacts_written", artifacts_present)

    print("== 8/8 汇总验收报告 ==")
    passed = sum(1 for check in checks if check["passed"])
    total = len(checks)
    report = {
        "project": "paperfold_studio",
        "seed": cfg["seed"],
        "all_passed": passed == total,
        "passed_checks": passed,
        "total_checks": total,
        "checks": checks,
    }
    dump_json(output_dir / "acceptance_report.json", report)
    lines = [
        "PaperFold Studio 验收报告",
        f"种子 seed={cfg['seed']}  通过 {passed}/{total}",
        "=" * 64,
    ]
    for check in checks:
        mark = "PASS" if check["passed"] else "FAIL"
        lines.append(f"[{mark}] {check['name']}")
        if not check["passed"]:
            lines.append(f"       {check.get('error', '')}")
        else:
            details = check.get("details", {})
            for key, value in details.items():
                if isinstance(value, (str, int, float, bool)) or value is None:
                    lines.append(f"       - {key}: {value}")
                elif isinstance(value, dict):
                    lines.append(f"       - {key}: {json_short(value)}")
                elif isinstance(value, list) and len(value) <= 6:
                    lines.append(f"       - {key}: {value}")
    lines.append("=" * 64)
    lines.append("ACCEPTANCE: PASS" if report["all_passed"] else "ACCEPTANCE: FAIL")
    (output_dir / "acceptance_report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nAcceptance {passed}/{total} checks passed -> output/acceptance_report.txt")
    return report


def json_short(value: Any) -> str:
    import json

    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return text if len(text) <= 240 else text[:237] + "..."
