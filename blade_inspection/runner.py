from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .errors import SchemaError
from .pipeline import (
    AnalysisOptions,
    analyze_sample,
    compare_incremental_with_full,
)
from .schema import validate_sample
from .snapshot import (
    apply_adjustments,
    identify_affected_segments,
    list_snapshot_versions,
    load_snapshot,
    save_snapshot,
    validate_version_request,
)
from .util import read_json, write_json
from .visualize import write_diagnostic_view


def _sample_file(sample_path: str | Path) -> Path:
    path = Path(sample_path)
    if path.is_dir():
        path = path / "sample.json"
    if not path.exists():
        raise SchemaError("sample", f"sample file does not exist: {path}")
    return path


def load_sample(sample_path: str | Path):
    path = _sample_file(sample_path)
    try:
        raw = read_json(path)
    except (OSError, ValueError) as exc:
        raise SchemaError("sample", f"cannot read sample JSON: {exc}") from exc
    return validate_sample(raw)


def _write_analysis_outputs(
    out_dir: Path,
    sample,
    analysis: dict[str, Any],
    *,
    version: int,
    previous_version: int | None,
    adjustments: dict[str, Any] | None,
    incremental_validation: dict[str, Any] | None,
    affected: dict[str, Any] | None,
) -> dict[str, str]:
    files: dict[str, str] = {}
    write_json(out_dir / "centerline_after.json", analysis["centerline_after"])
    write_json(out_dir / "centerline_before.json", analysis["centerline_before"])
    write_json(
        out_dir / "stroke_geometry.json",
        {
            "schema": "stroke_geometry_v1",
            "after": analysis["stroke_after"],
            "before": analysis["stroke_before"],
        },
    )
    write_json(
        out_dir / "detection_list.json",
        {
            "schema": "stroke_detection_list_v1",
            "after": analysis["detections_after"],
            "before": analysis["detections_before"],
            "difference": analysis["detection_comparison"],
        },
    )
    report = {
        "schema": "inspection_verification_report_v1",
        "snapshot_version": version,
        "previous_snapshot_version": previous_version,
        "sample": analysis["sample"],
        "region_deviation_report": analysis["region_report"],
        "verification": analysis["verification"],
        "detection_difference_summary": analysis["detection_comparison"]["counts"],
        "affected_sections": affected,
        "incremental_validation": incremental_validation,
        "adjustments": adjustments,
    }
    write_json(out_dir / "verification_report.json", report)
    write_json(out_dir / "region_deviation_report.json", analysis["region_report"])
    files["centerline_after"] = str(out_dir / "centerline_after.json")
    files["centerline_before"] = str(out_dir / "centerline_before.json")
    files["stroke_geometry"] = str(out_dir / "stroke_geometry.json")
    files["detection_list"] = str(out_dir / "detection_list.json")
    files["verification_report"] = str(out_dir / "verification_report.json")
    files["region_deviation_report"] = str(out_dir / "region_deviation_report.json")
    diagnostic_files = write_diagnostic_view(out_dir, sample, analysis)
    files.update(diagnostic_files)
    return files


def run_new_snapshot(
    *,
    sample_path: str | Path,
    out_dir: str | Path,
    version: int,
    options: AnalysisOptions,
    adjustment_path: str | Path | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    has_adjustment = adjustment_path is not None
    previous_version = validate_version_request(out, version, has_adjustment=has_adjustment)
    if has_adjustment:
        previous_version = version - 1
        previous_snapshot = load_snapshot(out, previous_version)
        adjustment_file = Path(adjustment_path)
        if not adjustment_file.exists():
            raise SchemaError(
                "adjustments",
                f"adjustment file does not exist: {adjustment_file}",
            )
        adjustments = read_json(adjustment_file)
        if not isinstance(adjustments, dict):
            raise SchemaError("adjustments", "adjustment payload must be a JSON object")
        state, hints = apply_adjustments(previous_snapshot["input_state"], adjustments)
        sample = validate_sample(state)
        affected = identify_affected_segments(previous_snapshot, sample, hints)
        prior_after = previous_snapshot["analysis"].get("stroke_after")
        prior_before = previous_snapshot["analysis"].get("stroke_before")
        if prior_after is None:
            raise SchemaError(
                "snapshot.analysis.stroke_after",
                f"previous snapshot v{previous_version} lacks stroke_after",
            )
        incremental_analysis = analyze_sample(
            sample,
            options,
            prior_stroke_after=prior_after,
            prior_stroke_before=prior_before,
            affected_segments=set(affected["affected_segments"]),
        )
        full_sample = validate_sample(copy.deepcopy(state))
        full_analysis = analyze_sample(full_sample, options)
        comparison = compare_incremental_with_full(incremental_analysis, full_analysis)
        incremental_analysis["verification"]["incremental_recompute"].update(
            {
                "previous_snapshot_version": previous_version,
                "affected_sections": affected,
                "comparison": comparison,
            }
        )
        incremental_analysis["verification"]["incremental_vs_full_passed"] = bool(
            comparison["passed"]
        )
        write_json(out / "adjusted_sample.json", state)
        write_json(out / "incremental_vs_full.json", comparison)
        active_analysis = incremental_analysis
        incremental_validation = comparison
        adjustments_out = adjustments
    else:
        sample = load_sample(sample_path)
        active_analysis = analyze_sample(sample, options)
        affected = None
        adjustments_out = None
        incremental_validation = None
        previous_version = None

    snapshot_target = save_snapshot(
        out,
        version=version,
        sample=sample,
        analysis=active_analysis,
        adjustments=adjustments_out,
        affected=affected,
        incremental_validation=incremental_validation,
    )
    files = _write_analysis_outputs(
        out,
        sample,
        active_analysis,
        version=version,
        previous_version=previous_version,
        adjustments=adjustments_out,
        incremental_validation=incremental_validation,
        affected=affected,
    )
    files["snapshot"] = str(snapshot_target / "snapshot.json")
    files["snapshot_manifest"] = str(snapshot_target / "manifest.json")
    write_json(
        out / "run_result.json",
        {
            "ok": True,
            "snapshot_version": version,
            "previous_snapshot_version": previous_version,
            "sample_id": sample.data["sample_id"],
            "affected_sections": affected,
            "incremental_validation": incremental_validation,
            "files": files,
        },
    )
    return {
        "ok": True,
        "snapshot_version": version,
        "previous_snapshot_version": previous_version,
        "sample_id": sample.data["sample_id"],
        "files": files,
        "detections_after": len(active_analysis["detections_after"]),
        "detections_before": len(active_analysis["detections_before"]),
        "over_limit_regions": active_analysis["region_report"]["over_limit_regions"],
        "critical_fixture_check": active_analysis["verification"]["critical_fixture"],
        "cylinder_analytic_check_passed": active_analysis["verification"][
            "cylinder_analytic"
        ]["passed"],
        "incremental_vs_full_passed": (
            incremental_validation["passed"] if incremental_validation else None
        ),
        "snapshot_versions": list_snapshot_versions(out),
    }


def validate_only(sample_path: str | Path) -> dict[str, Any]:
    sample = load_sample(sample_path)
    return {
        "ok": True,
        "sample_id": sample.data["sample_id"],
        "sample_digest": sample.sample_digest,
        "vertices": len(sample.vertices_before),
        "triangles": len(sample.triangles),
        "path_points": len(sample.point_indices),
        "path_segments": len(sample.connections),
        "regions": [region["region"] for region in sample.regions],
        "layers": [layer["layer_id"] for layer in sample.layers],
    }
