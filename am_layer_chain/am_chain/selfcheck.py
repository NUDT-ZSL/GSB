from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import PipelineConfig
from .io_utils import write_json
from .pipeline import run_pipeline
from .sample import build_sample, write_sample
from .snapshots import compare_snapshots, save_snapshot
from .view import render_run_to_png


def _weighted_rms(layer_summary: List[Dict[str, Any]]) -> tuple[float, int, float]:
    total_vertices = sum(int(row["vertex_count"]) for row in layer_summary)
    squared_sum = sum(float(row["rms_signed_distance"]) ** 2 * int(row["vertex_count"]) for row in layer_summary)
    rms = float(np.sqrt(squared_sum / max(total_vertices, 1)))
    maximum = max((float(row["max_abs_deviation"]) for row in layer_summary), default=0.0)
    return rms, total_vertices, maximum


def _arrays_equal(left: np.ndarray, right: np.ndarray) -> bool:
    return left.shape == right.shape and np.array_equal(left, right)


def run_verification(project_root: Path | str | None = None) -> Dict[str, Any]:
    root = Path(project_root) if project_root is not None else Path(__file__).resolve().parents[1]
    verify_dir = root / "runs" / "verify"
    verify_dir.mkdir(parents=True, exist_ok=True)
    snapshot_root = verify_dir / "snapshots"
    checks: List[Dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    seed = 1008
    h5 = 0.5
    h4 = 0.4

    sample5 = build_sample(seed=seed, layer_height=h5)
    sample5_dir = verify_dir / "sample_h5"
    write_sample(sample5_dir, sample5)
    cfg5 = PipelineConfig(seed=seed, layer_height=h5, tolerance=0.12)
    run5_full_dir = verify_dir / "h5_full"
    result5_full = run_pipeline(sample5, cfg5, run5_full_dir, mode="full")
    snap5_full = save_snapshot(
        snapshot_root,
        result5_full["mesh"],
        result5_full["atlas_bundle"]["atlas"],
        result5_full["atlas_bundle"]["vertex_mapping_rows"],
        cfg5,
        sample5_dir,
        version="h5-full",
        layer_cache_dir=run5_full_dir / "layer_cache",
        extra_meta={"role": "full_h5"},
    )

    manifest5 = sample5["manifest"]
    expected_sparse = sorted(layer for interval in manifest5["sparse_layer_intervals"] for layer in interval)
    check(
        "sample_contains_required_primitives",
        any(p["role"] == "support" for p in manifest5["primitives"])
        and any(p["role"] == "overhang" for p in manifest5["primitives"])
        and any(p["role"] == "thin_wall" for p in manifest5["primitives"]),
        f"primitives={len(manifest5['primitives'])}",
    )
    check(
        "sparse_layers_detected",
        sorted(result5_full["sparse_layers"]) == expected_sparse,
        f"expected={expected_sparse}, actual={result5_full['sparse_layers']}",
    )
    normal_report = result5_full["normal_report"]
    check(
        "sparse_normal_fill_within_angle",
        bool(normal_report["passed"]) and normal_report["filled_max_angle_deg"] <= cfg5.normal_angle_tol_deg,
        f"filled_max={normal_report['filled_max_angle_deg']:.2f}deg threshold={cfg5.normal_angle_tol_deg}",
    )
    ray_summary = result5_full["ray_summary"]
    check(
        "ray_sphere_trace_and_mesh",
        len(result5_full["mesh"]["vertices"]) > 1000
        and len(result5_full["mesh"]["faces"]) > 1000
        and ray_summary["hit_ray_count"] > 1000
        and ray_summary["truncated_ray_count"] < ray_summary["ray_count"],
        f"vertices={len(result5_full['mesh']['vertices'])} faces={len(result5_full['mesh']['faces'])} rays={ray_summary}",
    )
    rms5, vertex_total, max5 = _weighted_rms(result5_full["deviation"]["layer_summary"])
    abs_quantile95 = float(np.quantile(result5_full["mesh"]["abs_distance"], 0.95))
    check(
        "analytic_deviation_reconstruction_quality",
        rms5 < 0.10 and abs_quantile95 < 0.25,
        f"weighted_rms={rms5:.4f} max_layer_max={max5:.4f} abs_p95={abs_quantile95:.4f}",
    )
    expected_actions = {
        ("SUP-GAP", "layer_gap"),
        ("SUP-SHIFT", "horizontal_offset"),
        ("OVH-A", "unsupported_overhang"),
    }
    actual_actions = {
        (action["segment_id"], action["judgement_type"])
        for action in result5_full["actions_report"]["actions"]
    }
    marker_matches = result5_full["actions_report"]["marker_matches"]
    check(
        "manual_dangling_markers_detected",
        expected_actions.issubset(actual_actions)
        and all(item["detected"] and item["start_layer_match"] for item in marker_matches),
        f"actions={sorted(actual_actions)} matches={marker_matches}",
    )
    anomaly_rows = result5_full["deviation"]["anomaly_layers"]
    anomaly_sorted = [row["layer"] for row in anomaly_rows] == sorted(row["layer"] for row in anomaly_rows)
    required_fields = all(
        {"layer", "component_id", "over_vertex_count", "over_ratio_in_layer"}.issubset(row)
        for row in anomaly_rows
    )
    check(
        "over_tolerance_layer_report_schema",
        anomaly_sorted and required_fields,
        f"anomaly_items={len(anomaly_rows)} over_layers={result5_full['deviation']['over_layer_ids']}",
    )
    mapping_rows = result5_full["atlas_bundle"]["vertex_mapping_rows"]
    support_vertex_count = int(np.sum(result5_full["mesh"]["support_mask"]))
    mapping_vertex_ids = [row["vertex_id"] for row in mapping_rows]
    check(
        "support_atlas_mapping_unique",
        len(mapping_rows) == support_vertex_count and len(set(mapping_vertex_ids)) == len(mapping_vertex_ids),
        f"support_vertices={support_vertex_count} mapping_rows={len(mapping_rows)}",
    )

    inc5_dir = verify_dir / "h5_incremental"
    result5_inc = run_pipeline(
        sample5,
        cfg5,
        inc5_dir,
        mode="incremental",
        base_snapshot=snap5_full,
        affected_layers={1, 2},
    )
    mesh5_full = result5_full["mesh"]
    mesh5_inc = result5_inc["mesh"]
    incremental_exact = (
        _arrays_equal(mesh5_full["vertices"], mesh5_inc["vertices"])
        and _arrays_equal(mesh5_full["vertex_normals"], mesh5_inc["vertex_normals"])
        and _arrays_equal(mesh5_full["faces"], mesh5_inc["faces"])
        and _arrays_equal(mesh5_full["sight_weight"], mesh5_inc["sight_weight"])
        and _arrays_equal(mesh5_full["vertex_color"], mesh5_inc["vertex_color"])
        and _arrays_equal(
            result5_full["atlas_bundle"]["atlas"],
            result5_inc["atlas_bundle"]["atlas"],
        )
    )
    snap5_inc = save_snapshot(
        snapshot_root,
        mesh5_inc,
        result5_inc["atlas_bundle"]["atlas"],
        result5_inc["atlas_bundle"]["vertex_mapping_rows"],
        cfg5,
        sample5_dir,
        version="h5-inc",
        layer_cache_dir=inc5_dir / "layer_cache",
        extra_meta={"role": "incremental_h5"},
    )
    compare_inc = compare_snapshots(
        snap5_full,
        snap5_inc,
        verify_dir / "snapshot_compare_h5_incremental.json",
    )
    check(
        "layer_interval_incremental_matches_full",
        incremental_exact
        and compare_inc["exact_position_match"]
        and compare_inc["exact_normal_match"]
        and compare_inc["exact_attribute_match"]
        and not compare_inc["changed_layer_intervals"],
        f"restored={result5_inc['incremental']['restored_cache_layers']} "
        f"recomputed={result5_inc['incremental']['recompute_layers']} "
        f"pos_max={compare_inc['position_max_abs_diff']:.3e}",
    )

    sample4 = build_sample(seed=seed, layer_height=h4)
    sample4_dir = verify_dir / "sample_h4"
    write_sample(sample4_dir, sample4)
    cfg4 = PipelineConfig(seed=seed, layer_height=h4, tolerance=0.12, normal_angle_tol_deg=50.0)
    run4_full_dir = verify_dir / "h4_full"
    result4_full = run_pipeline(sample4, cfg4, run4_full_dir, mode="full")
    snap4_full = save_snapshot(
        snapshot_root,
        result4_full["mesh"],
        result4_full["atlas_bundle"]["atlas"],
        result4_full["atlas_bundle"]["vertex_mapping_rows"],
        cfg4,
        sample4_dir,
        version="h4-full",
        layer_cache_dir=run4_full_dir / "layer_cache",
        extra_meta={"role": "full_h4"},
    )
    inc4_dir = verify_dir / "h4_incremental"
    result4_inc = run_pipeline(
        sample4,
        cfg4,
        inc4_dir,
        mode="incremental",
        base_snapshot=snap4_full,
        affected_layers={2, 3, 4},
    )
    incremental4_exact = (
        _arrays_equal(result4_full["mesh"]["vertices"], result4_inc["mesh"]["vertices"])
        and _arrays_equal(result4_full["mesh"]["vertex_normals"], result4_inc["mesh"]["vertex_normals"])
        and _arrays_equal(result4_full["mesh"]["sight_weight"], result4_inc["mesh"]["sight_weight"])
        and _arrays_equal(result4_full["atlas_bundle"]["atlas"], result4_inc["atlas_bundle"]["atlas"])
    )
    check(
        "adjusted_layer_height_local_recompute_matches_full",
        incremental4_exact,
        f"h4 vertices={len(result4_full['mesh']['vertices'])} "
        f"restored={result4_inc['incremental']['restored_cache_layers']}",
    )
    compare_height = compare_snapshots(
        snap5_full,
        snap4_full,
        verify_dir / "snapshot_compare_h5_h4.json",
    )
    check(
        "layer_height_snapshot_compare_reports_intervals",
        compare_height["common_vertices_by_ray_uid"] > 1000
        and len(compare_height["changed_layer_intervals"]) > 0,
        f"common={compare_height['common_vertices_by_ray_uid']} "
        f"intervals={compare_height['changed_layer_intervals']}",
    )

    diagnostic_png = verify_dir / "diagnostic.png"
    render_error = ""
    try:
        render_run_to_png(run5_full_dir, diagnostic_png)
        view_ok = diagnostic_png.exists() and diagnostic_png.stat().st_size > 20_000
        view_detail = f"png={diagnostic_png} size={diagnostic_png.stat().st_size if diagnostic_png.exists() else 0}"
    except Exception as exc:  # noqa: BLE001
        view_ok = False
        view_detail = f"{type(exc).__name__}: {exc}"
    check("interactive_diagnostic_view_render", view_ok, view_detail)

    passed = all(check_item["passed"] for check_item in checks)
    report = {
        "passed": passed,
        "project_root": str(root),
        "report_path": str(verify_dir / "verification_report.json"),
        "checks": checks,
        "summaries": {
            "seed": seed,
            "layer_heights": [h5, h4],
            "h5": {
                "sample_dir": str(sample5_dir),
                "run_dir": str(run5_full_dir),
                "snapshot": str(snap5_full),
                "sparse_layers": result5_full["sparse_layers"],
                "normal_report": {
                    key: value
                    for key, value in normal_report.items()
                    if key not in ("per_voxel_angle", "per_voxel_reference_angle")
                },
                "ray_summary": ray_summary,
                "weighted_rms": rms5,
                "max_layer_deviation": max5,
                "over_layer_ids": result5_full["deviation"]["over_layer_ids"],
                "actions": result5_full["actions_report"]["actions"],
                "marker_matches": marker_matches,
                "atlas_shape": list(result5_full["atlas_bundle"]["atlas"].shape),
            },
            "h4": {
                "sample_dir": str(sample4_dir),
                "run_dir": str(run4_full_dir),
                "snapshot": str(snap4_full),
                "vertex_count": len(result4_full["mesh"]["vertices"]),
                "sparse_layers": result4_full["sparse_layers"],
                "incremental_exact": incremental4_exact,
            },
            "snapshot_compare_h5_h4": compare_height,
            "diagnostic_png": str(diagnostic_png),
        },
    }
    write_json(verify_dir / "verification_report.json", report)
    return report
