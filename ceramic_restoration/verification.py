from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .rendering import camera_from_view
from .service import RestorationService
from .util import angle_between_deg, sha256_file, unit_vector


def _check(check_id: str, passed: bool, details: dict) -> dict:
    return {"check_id": check_id, "passed": bool(passed), "details": details}


def _truth_hole_map(workflow) -> dict[str, set[int]]:
    return {
        record["hole_id"]: set(record["vertex_indices"])
        for record in workflow.truth.get("boundary_loops", [])
        if record.get("hole_id")
    }


def _verify_holes(workflow, core) -> dict:
    truth = _truth_hole_map(workflow)
    actual = {hole.hole_id: set(hole.vertex_indices) for hole in core.holes}
    missing = sorted(set(truth) - set(actual))
    extra = sorted(set(actual) - set(truth))
    mismatched = {
        hole_id: {
            "expected_count": len(truth[hole_id]),
            "actual_count": len(actual[hole_id]),
            "symmetric_difference_count": len(truth[hole_id] ^ actual[hole_id]),
        }
        for hole_id in sorted(set(truth) & set(actual))
        if truth[hole_id] != actual[hole_id]
    }
    ordered = all(
        next(hole for hole in core.holes if hole.hole_id == record["hole_id"]).vertex_indices
        == record["vertex_indices"]
        for record in workflow.truth.get("boundary_loops", [])
        if any(hole.hole_id == record["hole_id"] for hole in core.holes)
    )
    passed = not missing and not extra and not mismatched and ordered
    return _check(
        "hole_boundary_truth",
        passed,
        {
            "hole_count": len(actual),
            "truth_hole_count": len(truth),
            "missing_hole_ids": missing,
            "extra_hole_ids": extra,
            "mismatched": mismatched,
            "ordered_loops_match_truth": ordered,
        },
    )


def _verify_stitch(core) -> dict:
    stitched = core.stitched
    edges = stitched.edge_report
    max_angle = max((edge["normal_angle_deg"] for edge in edges), default=0.0)
    over = [edge["edge_id"] for edge in edges if edge["over_threshold"]]
    passed = (
        stitched.summary["watertight_after_stitch"]
        and stitched.summary["residual_boundary_loop_count"] == 0
        and max_angle <= stitched.summary["threshold_deg"] + 1.0e-9
        and not over
    )
    return _check(
        "stitch_boundary_normals",
        passed,
        {
            "watertight_after_stitch": stitched.summary["watertight_after_stitch"],
            "residual_boundary_loop_count": stitched.summary[
                "residual_boundary_loop_count"
            ],
            "boundary_edge_count": len(edges),
            "max_normal_angle_deg": max_angle,
            "threshold_deg": stitched.summary["threshold_deg"],
            "over_threshold_edges": over,
            "inserted_transition_vertex_count": stitched.summary[
                "inserted_transition_vertex_count"
            ],
        },
    )


def _verify_diagnostics_match(workflow, core) -> dict:
    tolerance = float(
        workflow.repository.latest_snapshot()["config"]["diagnostics"].get(
            "report_angle_tolerance_deg", 1.0e-7
        )
    )
    seam_items = {
        item["edge_id"]: item
        for item in core.diagnostics.items
        if item["kind"] == "boundary_seam"
    }
    mismatches = []
    for edge in core.stitched.edge_report:
        item = seam_items.get(edge["edge_id"])
        if item is None:
            mismatches.append(
                {
                    "edge_id": edge["edge_id"],
                    "reason": "missing_seam_diagnostic",
                }
            )
            continue
        difference = abs(
            float(item["normal_angle_deg"]) - float(edge["normal_angle_deg"])
        )
        if difference > tolerance:
            mismatches.append(
                {
                    "edge_id": edge["edge_id"],
                    "difference_deg": difference,
                    "stitch_angle_deg": edge["normal_angle_deg"],
                    "diagnostic_angle_deg": item["normal_angle_deg"],
                }
            )
    return _check(
        "stitch_diagnostic_angle_consistency",
        not mismatches and not core.diagnostics.conflicts,
        {
            "overlap_edge_count": len(seam_items),
            "angular_mismatches": mismatches,
            "declared_report_conflicts": core.diagnostics.conflicts,
            "tolerance_deg": tolerance,
        },
    )


def _verify_displacement_sampling(workflow, core) -> dict:
    maps = workflow.maps
    grid_errors: dict[str, float] = {}
    for resolution in maps.resolutions:
        values = maps.values(resolution)
        grid = (np.arange(resolution, dtype=np.float64) + 0.5) / resolution
        uu, vv = np.meshgrid(grid, grid, indexing="xy")
        sampled = maps.sample(resolution, uu, vv)
        grid_errors[str(resolution)] = float(np.max(np.abs(sampled - values)))
    sample_u = np.linspace(0.013, 0.987, 101)
    sample_v = np.linspace(0.021, 0.979, 101)
    reference = maps.sample(max(maps.resolutions), sample_u, sample_v)
    cross_resolution = {}
    for resolution in maps.resolutions:
        values = maps.sample(resolution, sample_u, sample_v)
        cross_resolution[str(resolution)] = {
            "max_abs_difference_vs_highest": float(np.max(np.abs(values - reference))),
            "rms_difference_vs_highest": float(
                np.sqrt(np.mean((values - reference) ** 2))
            ),
        }
    finite = bool(
        np.all(np.isfinite(core.displacement.final_displacement))
        and np.all(np.isfinite(core.displacement.normals))
    )
    region_reconstruction_error = 0.0
    for region in core.displacement.regions.values():
        expected = core.displacement.final_displacement[region.vertex_indices]
        region_reconstruction_error = max(
            region_reconstruction_error, float(np.max(np.abs(expected - region.final_values)))
        )
    max_cross_resolution_difference = max(
        (
            descriptor["max_abs_difference_vs_highest"]
            for descriptor in cross_resolution.values()
        ),
        default=0.0,
    )
    passed = (
        max(grid_errors.values(), default=0.0) <= 1.0e-7
        and finite
        and region_reconstruction_error <= 1.0e-12
        and max_cross_resolution_difference <= 0.5
    )
    return _check(
        "displacement_sampling",
        passed,
        {
            "resolutions": maps.resolutions,
            "grid_center_max_error": grid_errors,
            "cross_resolution_difference": cross_resolution,
            "all_values_finite": finite,
            "archived_region_reconstruction_max_error": region_reconstruction_error,
            "max_cross_resolution_difference": max_cross_resolution_difference,
            "cross_resolution_difference_threshold": 0.5,
        },
    )


def _verify_renders(workflow, core, payload: dict) -> dict:
    run_dir = Path(payload["snapshot"]["artifact_root"])
    config = payload["snapshot"]["config"]
    displacement = core.displacement
    stitched = core.stitched
    render_size = int(config["sample"]["render_size"])
    view_config = {view["view_id"]: view for view in config["rendering"]["views"]}
    view_checks = []
    passed = True
    for row in payload["renders"]:
        record = json.loads(row["metadata_json"])
        view_id = record["view_id"]
        image_path = run_dir / row["image_file"]
        depth_path = run_dir / row["depth_file"]
        normal_path = run_dir / row["normal_file"]
        exists = image_path.exists() and depth_path.exists() and normal_path.exists()
        hash_ok = exists and sha256_file(image_path) == row["image_sha256"]
        sample_errors = []
        visible_samples = 0
        if exists:
            depth = np.load(depth_path)
            normal_map = np.load(normal_path)
            camera = camera_from_view(view_config[view_id], render_size, render_size)
            for edge in stitched.edge_report:
                if edge["region_id"] not in record.get("visible_regions", []):
                    continue
                point = np.asarray(edge["midpoint"], dtype=np.float64)
                relative = point - camera["eye"]
                z_value = float(np.dot(relative, camera["forward"]))
                if z_value <= 0.0:
                    continue
                x_screen = camera["width"] * 0.5 + camera["focal"] * float(
                    np.dot(relative, camera["right"])
                ) / z_value
                y_screen = camera["height"] * 0.5 - camera["focal"] * float(
                    np.dot(relative, camera["up"])
                ) / z_value
                px = int(round(x_screen))
                py = int(round(y_screen))
                if not (0 <= px < render_size and 0 <= py < render_size):
                    continue
                rendered_depth = float(depth[py, px])
                if not np.isfinite(rendered_depth) or abs(rendered_depth - z_value) > 0.035:
                    continue
                rendered_normal = unit_vector(normal_map[py, px])
                expected_normal = unit_vector(
                    np.mean(
                        [
                            displacement.normals[edge["vertex_a"]],
                            displacement.normals[edge["vertex_b"]],
                        ],
                        axis=0,
                    )
                )
                error = float(angle_between_deg(rendered_normal, expected_normal))
                sample_errors.append(error)
                visible_samples += 1
        max_normal_error = max(sample_errors, default=0.0)
        view_passed = (
            exists
            and hash_ok
            and depth.shape == (render_size, render_size)
            and normal_map.shape[:2] == (render_size, render_size)
            and max_normal_error <= 30.0
        )
        view_checks.append(
            {
                "view_id": view_id,
                "exists": bool(exists),
                "image_sha256_matches": bool(hash_ok),
                "visible_region_names": record.get("visible_regions", []),
                "visible_boundary_sample_count": visible_samples,
                "max_normal_render_error_deg": max_normal_error,
                "passed": bool(view_passed),
            }
        )
        passed = passed and view_passed
    return _check(
        "multi_view_render_boundary_consistency",
        passed and len(view_checks) == len(view_config),
        {
            "render_size": render_size,
            "views": view_checks,
            "normal_error_threshold_deg": 30.0,
        },
    )


def _verify_sqlite_summary(service: RestorationService, core, payload: dict) -> dict:
    summary = payload["snapshot"]["summary"]
    snap_id = payload["snapshot"]["snapshot_id"]
    expected = summary.get("sqlite_expectations", {})
    count_tables = {
        "patch_record_count": "patch_records",
        "displacement_region_count": "displacement_regions",
        "displacement_source_count": "displacement_sources",
        "stitch_edge_count": "stitch_edges",
        "diagnostic_count": "diagnostics",
        "conflict_count": "report_conflicts",
        "render_count": "renders",
    }
    count_mismatches = {}
    for summary_key, table in count_tables.items():
        actual = service.repository.record_count(table, snap_id)
        if int(expected.get(summary_key, -1)) != actual:
            count_mismatches[summary_key] = {
                "summary": expected.get(summary_key),
                "sqlite": actual,
            }
    file_mismatches = []
    run_dir = Path(payload["snapshot"]["artifact_root"])
    for row in payload["files"]:
        path = run_dir / row["relative_path"]
        if not path.exists():
            file_mismatches.append({"file": row["relative_path"], "reason": "missing"})
        elif sha256_file(path) != row["sha256"]:
            file_mismatches.append({"file": row["relative_path"], "reason": "sha256"})
    source_mismatches = []
    summary_regions = {region["region_id"]: region for region in summary["regions"]}
    patch_rows = {row["region_id"]: row for row in payload["patches"]}
    for region_id, region_summary in summary_regions.items():
        patch_row = patch_rows.get(region_id)
        if patch_row is None:
            source_mismatches.append({"region_id": region_id, "reason": "missing_patch"})
            continue
        if int(patch_row["source_kind"] != region_summary["patch_source"]):
            source_mismatches.append(
                {"region_id": region_id, "reason": "patch_source_kind"}
            )
        if json.loads(patch_row["operation_sequence_json"]) != ["symmetry_mapping"]:
            source_mismatches.append(
                {"region_id": region_id, "reason": "patch_operation_sequence"}
            )
        sqlite_sources = [
            source
            for source in payload["displacement_sources"]
            if source["region_id"] == region_id
        ]
        sqlite_kinds = [source["source_kind"] for source in sqlite_sources]
        summary_kinds = [
            source["source_kind"] for source in region_summary["displacement_sources"]
        ]
        if sqlite_kinds != summary_kinds:
            source_mismatches.append(
                {"region_id": region_id, "reason": "displacement_source_order"}
            )
        sqlite_resolutions = [
            int(source["map_resolution"]) for source in sqlite_sources
        ]
        summary_resolutions = [
            int(source["map_resolution"])
            for source in region_summary["displacement_sources"]
        ]
        if sqlite_resolutions != summary_resolutions:
            source_mismatches.append(
                {"region_id": region_id, "reason": "displacement_resolution"}
            )
    key_hash_mismatches = []
    for relative_path, descriptor in summary.get("key_file_checksums", {}).items():
        path = run_dir / relative_path
        if not path.exists() or sha256_file(path) != descriptor["sha256"]:
            key_hash_mismatches.append(relative_path)
    passed = not count_mismatches and not file_mismatches and not source_mismatches and not key_hash_mismatches
    return _check(
        "sqlite_summary_render_correspondence",
        passed,
        {
            "count_mismatches": count_mismatches,
            "file_mismatches": file_mismatches,
            "source_mismatches": source_mismatches,
            "summary_key_hash_mismatches": key_hash_mismatches,
            "snapshot_id": snap_id,
        },
    )


def _verify_recovery(service: RestorationService, payload: dict) -> dict:
    before = {
        "patches": [
            {
                "patch_id": row["patch_id"],
                "region_id": row["region_id"],
                "source_kind": row["source_kind"],
                "params": json.loads(row["params_json"]),
            }
            for row in payload["patches"]
        ],
        "sources": [
            {
                "region_id": row["region_id"],
                "sequence": row["sequence"],
                "operation_id": row["operation_id"],
                "source_kind": row["source_kind"],
                "map_resolution": row["map_resolution"],
                "params": json.loads(row["params_json"]),
            }
            for row in payload["displacement_sources"]
        ],
    }
    recovered = service.repository.recover()
    after = {
        "patches": [
            {
                "patch_id": row["patch_id"],
                "region_id": row["region_id"],
                "source_kind": row["source_kind"],
                "params": json.loads(row["params_json"]),
            }
            for row in recovered["patches"]
        ],
        "sources": [
            {
                "region_id": row["region_id"],
                "sequence": row["sequence"],
                "operation_id": row["operation_id"],
                "source_kind": row["source_kind"],
                "map_resolution": row["map_resolution"],
                "params": json.loads(row["params_json"]),
            }
            for row in recovered["displacement_sources"]
        ],
    }
    working = recovered["recovered_working_state"]
    passed = before == after and not working["dirty"] and not working["staged_edits"]
    return _check(
        "published_state_recovery",
        passed,
        {
            "patch_records_identical": before["patches"] == after["patches"],
            "source_records_identical": before["sources"] == after["sources"],
            "working_state_dirty_after_recover": working["dirty"],
            "staged_edits_after_recover": working["staged_edits"],
            "recovered_snapshot_id": recovered["snapshot"]["snapshot_id"],
        },
    )


def _verify_live_incremental(service: RestorationService) -> dict:
    if service.last_core is None or service.last_config is None:
        return _check(
            "local_full_recompute_consistency",
            False,
            {"reason": "service has no committed core"},
        )
    config = service.last_config
    source = config["regions"]["belly_spall"]["displacement_sources"][1]
    current = int(source["map_resolution"])
    alternatives = [value for value in service.workflow.maps.resolutions if value != current]
    target_resolution = max(alternatives) if alternatives else current
    change = {
        "kind": "displacement_resolution",
        "region_id": "belly_spall",
        "operation_id": source["operation_id"],
        "resolution": target_resolution,
    }
    normalized, affected, changed_config = service._parse_changes(change)
    local_core, recomputed, reused = service._local_core(changed_config, affected)
    full_core = service.workflow.compute_core(changed_config)
    verification = service._verify_local_against_full(local_core, full_core, changed_config)
    return _check(
        "local_full_recompute_consistency",
        verification["passed"],
        {
            "change": normalized,
            "affected_regions": recomputed,
            "reused_regions": reused,
            "verification": verification,
        },
    )


def verify_latest(service: RestorationService) -> dict:
    payload = service.repository.published_payload()
    if payload is None:
        return {
            "format": "ceramic-restoration-verification-v1",
            "passed": False,
            "checks": [],
            "error": "no published snapshot",
        }
    if service.last_core is None or service.last_snapshot_id != payload["snapshot"]["snapshot_id"]:
        service.recover()
    core = service.last_core
    checks = [
        _verify_holes(service.workflow, core),
        _verify_stitch(core),
        _verify_diagnostics_match(service.workflow, core),
        _verify_displacement_sampling(service.workflow, core),
        _verify_renders(service.workflow, core, payload),
        _verify_sqlite_summary(service, core, payload),
        _verify_recovery(service, payload),
        _verify_live_incremental(service),
    ]
    return {
        "format": "ceramic-restoration-verification-v1",
        "snapshot_id": payload["snapshot"]["snapshot_id"],
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
        "summary": {
            "check_count": len(checks),
            "passed_count": sum(1 for check in checks if check["passed"]),
            "failed_check_ids": [
                check["check_id"] for check in checks if not check["passed"]
            ],
        },
    }
