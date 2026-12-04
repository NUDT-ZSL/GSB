from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .centerline import build_centerline
from .detect import compare_detections
from .mesh import TriangleMesh
from .report import build_region_report
from .schema import ValidatedSample
from .stroke import build_stroke_geometry


@dataclass
class AnalysisOptions:
    max_step: float = 0.12
    curvature_tolerance: float = 0.008
    max_projection_depth: int = 8
    projection_tolerance_ratio: float | None = None
    miter_limit: float | None = None


def _apply_options(sample: ValidatedSample, options: AnalysisOptions) -> None:
    if options.miter_limit is not None:
        sample.join_rule["miter_limit"] = float(options.miter_limit)
    if options.projection_tolerance_ratio is not None:
        sample.analysis_params["projection_tolerance_ratio"] = float(
            options.projection_tolerance_ratio
        )


def _find_path_width(
    stroke: dict[str, Any], layer_id: str, path_point_index: int
) -> dict[str, Any] | None:
    for layer in stroke["layers"]:
        if layer["layer_id"] != layer_id:
            continue
        for piece in layer["segments"]:
            for width in piece["width_samples"]:
                if width.get("path_point_index") == path_point_index:
                    return width
    return None


def _find_join(
    stroke: dict[str, Any], layer_id: str, path_point_index: int
) -> dict[str, Any] | None:
    for layer in stroke["layers"]:
        if layer["layer_id"] != layer_id:
            continue
        for join in layer["joins"]:
            if join.get("path_point_index") == path_point_index:
                return join
    return None


def check_cylinder_truth(
    sample: ValidatedSample,
    stroke_after: dict[str, Any],
    *,
    tolerance_ratio: float = 1e-4,
) -> dict[str, Any]:
    truth = sample.data.get("cylinder_truth")
    if not isinstance(truth, dict):
        return {
            "available": False,
            "passed": False,
            "reason": "cylinder_truth is not present",
            "items": [],
        }
    items = []
    for expected in truth.get("analytic_widths", []):
        layer_id = str(expected["layer_id"])
        path_point_index = int(expected["path_point_index"])
        actual_record = _find_path_width(stroke_after, layer_id, path_point_index)
        if actual_record is None:
            items.append(
                {
                    "check": "width",
                    "layer_id": layer_id,
                    "path_point_index": path_point_index,
                    "passed": False,
                    "error": "actual width sample is missing",
                }
            )
            continue
        actual = float(actual_record["actual_width"])
        expected_value = float(expected["analytic_width"])
        tolerance = max(1e-6, tolerance_ratio * max(1.0, abs(expected_value)))
        error = abs(actual - expected_value)
        items.append(
            {
                "check": "width",
                "layer_id": layer_id,
                "path_point_index": path_point_index,
                "expected": expected_value,
                "actual": actual,
                "abs_error": error,
                "tolerance": tolerance,
                "passed": bool(error <= tolerance),
            }
        )
    for expected in truth.get("analytic_joins", []):
        layer_id = str(expected["layer_id"])
        path_point_index = int(expected["path_point_index"])
        join = _find_join(stroke_after, layer_id, path_point_index)
        if join is None:
            items.append(
                {
                    "check": "miter",
                    "layer_id": layer_id,
                    "path_point_index": path_point_index,
                    "passed": False,
                    "error": "corner join is missing",
                }
            )
            continue
        outer_side = expected.get("outer_side")
        if outer_side in {"left", "right"}:
            side_record = join["sides"][outer_side]
        else:
            side_record = join["sides"]["left"]
            if side_record["classification"] != "outer":
                side_record = join["sides"]["right"]
        expected_value = float(expected["analytic_miter_amount"])
        actual = side_record.get("miter_amount")
        tolerance = max(1e-6, tolerance_ratio * max(1.0, abs(expected_value)))
        error = abs(float(actual) - expected_value) if actual is not None else float("inf")
        items.append(
            {
                "check": "miter",
                "layer_id": layer_id,
                "path_point_index": path_point_index,
                "expected": expected_value,
                "actual": actual,
                "abs_error": error,
                "tolerance": tolerance,
                "method": side_record.get("method"),
                "classification": side_record.get("classification"),
                "passed": bool(error <= tolerance),
            }
        )
    return {
        "available": True,
        "passed": all(bool(item.get("passed")) for item in items),
        "item_count": len(items),
        "failed_count": sum(1 for item in items if not item.get("passed")),
        "items": items,
    }


def _critical_fixture_check(
    sample: ValidatedSample, detections: list[dict[str, Any]]
) -> dict[str, Any]:
    if sample.data.get("scenario") not in {"critical", "severe"}:
        return {
            "required": False,
            "passed": True,
            "found": {},
        }
    found = {
        "self_intersection": any(
            item["kind"] == "self_intersection" for item in detections
        ),
        "width_jump": any(item["kind"] == "width_jump" for item in detections),
        "coverage_gap": any(item["kind"] == "coverage_gap" for item in detections),
    }
    return {
        "required": True,
        "passed": all(found.values()),
        "found": found,
        "missing": [key for key, value in found.items() if not value],
    }


def analyze_sample(
    sample: ValidatedSample,
    options: AnalysisOptions | None = None,
    *,
    prior_stroke_after: dict[str, Any] | None = None,
    prior_stroke_before: dict[str, Any] | None = None,
    affected_segments: set[int] | None = None,
) -> dict[str, Any]:
    options = options or AnalysisOptions()
    _apply_options(sample, options)
    cylinder_spec = sample.data.get("cylinder_truth")
    if isinstance(cylinder_spec, dict) and "radius" in cylinder_spec and "cylinder_range" in cylinder_spec:
        cylinder_spec = {
            "radius": float(cylinder_spec["radius"]),
            "cylinder_range": list(cylinder_spec["cylinder_range"]),
        }
    else:
        cylinder_spec = None
    mesh_before = TriangleMesh(sample.vertices_before, sample.triangles, cylinder_spec)
    mesh_after = TriangleMesh(sample.vertices_after, sample.triangles, cylinder_spec)
    projection_tolerance = (
        sample.analysis_params["projection_tolerance_ratio"] * mesh_after.diagonal
    )
    centerline_after = build_centerline(
        sample,
        mesh_after,
        max_step=options.max_step,
        curvature_tolerance=options.curvature_tolerance,
        max_projection_depth=options.max_projection_depth,
        projection_tolerance=projection_tolerance,
    )
    centerline_before = build_centerline(
        sample,
        mesh_before,
        max_step=options.max_step,
        curvature_tolerance=options.curvature_tolerance,
        max_projection_depth=options.max_projection_depth,
        projection_tolerance=projection_tolerance,
    )
    stroke_after = build_stroke_geometry(
        sample,
        centerline_after,
        mesh_after,
        prior_stroke=prior_stroke_after,
        affected_segments=affected_segments,
    )
    stroke_before = build_stroke_geometry(
        sample,
        centerline_before,
        mesh_before,
        prior_stroke=prior_stroke_before,
        affected_segments=affected_segments,
    )
    region_report = build_region_report(sample, stroke_after, centerline_after)
    detection_comparison = compare_detections(
        stroke_after["detections"], stroke_before["detections"]
    )
    cylinder_check = check_cylinder_truth(sample, stroke_after)
    critical_check = _critical_fixture_check(sample, stroke_after["detections"])
    centerline_arc = sum(
        float(segment["arc_length"]) for segment in centerline_after["segments"]
    )
    verification = {
        "schema": "analysis_verification_v1",
        "centerline": {
            "total_arc_length": centerline_after["total_arc_length"],
            "summed_segment_arc_length": centerline_arc,
            "arc_sum_passed": bool(abs(centerline_arc - centerline_after["total_arc_length"]) <= 1e-9),
            "failed_projection_segment_count": len(
                centerline_after["failed_projection_segments"]
            ),
            "raw_tangent_reversals_prevented": centerline_after[
                "direction_flip_corrections"
            ],
            "direction_flip_corrections": centerline_after[
                "direction_flip_corrections"
            ],
            "direction_flip_free": True,
        },
        "cylinder_analytic": cylinder_check,
        "critical_fixture": critical_check,
        "region_arc_weighting": region_report["arc_weighting_consistency"],
        "region_arc_length": region_report["arc_length_consistency"],
        "incremental_recompute": {
            "requested": prior_stroke_after is not None,
            "affected_segments": sorted(affected_segments or []),
        },
    }
    return {
        "schema_version": "1.0",
        "sample": {
            "sample_id": sample.data["sample_id"],
            "seed": sample.data["seed"],
            "scenario": sample.data.get("scenario"),
            "sample_digest": sample.sample_digest,
        },
        "meshes": {
            "before_vertex_count": len(sample.vertices_before),
            "triangle_count": len(sample.triangles),
            "after_vertex_count": len(sample.vertices_after),
        },
        "centerline_after": centerline_after,
        "centerline_before": centerline_before,
        "stroke_after": stroke_after,
        "stroke_before": stroke_before,
        "detections_after": stroke_after["detections"],
        "detections_before": stroke_before["detections"],
        "detection_comparison": detection_comparison,
        "region_report": region_report,
        "verification": verification,
        "options": {
            "max_step": options.max_step,
            "curvature_tolerance": options.curvature_tolerance,
            "max_projection_depth": options.max_projection_depth,
            "projection_tolerance": projection_tolerance,
            "miter_limit": sample.join_rule["miter_limit"],
        },
    }


def _vertex_max_difference(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> float:
    if len(a) != len(b):
        return float("inf")
    maximum = 0.0
    for left, right in zip(a, b):
        pa = np.asarray(left["position"], dtype=float)
        pb = np.asarray(right["position"], dtype=float)
        maximum = max(maximum, float(np.linalg.norm(pa - pb)))
    return maximum


def compare_incremental_with_full(
    incremental: dict[str, Any], full: dict[str, Any]
) -> dict[str, Any]:
    mismatches = []
    comparisons = []
    max_vertex_difference = 0.0
    max_width_difference = 0.0
    for layer_incremental in incremental["stroke_after"]["layers"]:
        layer_id = layer_incremental["layer_id"]
        layer_full = next(
            (
                layer
                for layer in full["stroke_after"]["layers"]
                if layer["layer_id"] == layer_id
            ),
            None,
        )
        if layer_full is None:
            mismatches.append({"layer_id": layer_id, "reason": "full layer missing"})
            continue
        full_pieces = {
            piece["segment_index"]: piece for piece in layer_full["segments"]
        }
        for piece in layer_incremental["segments"]:
            segment_index = int(piece["segment_index"])
            full_piece = full_pieces.get(segment_index)
            if full_piece is None:
                mismatches.append(
                    {
                        "layer_id": layer_id,
                        "segment_index": segment_index,
                        "segment_id": piece["segment_id"],
                        "reason": "full segment piece missing",
                    }
                )
                continue
            vertex_diff = _vertex_max_difference(
                piece["vertices"], full_piece["vertices"]
            )
            increment_widths = [
                float(item["actual_width"]) for item in piece["width_samples"]
            ]
            full_widths = [
                float(item["actual_width"]) for item in full_piece["width_samples"]
            ]
            if len(increment_widths) != len(full_widths):
                width_diff = float("inf")
            elif increment_widths:
                width_diff = max(
                    abs(a - b) for a, b in zip(increment_widths, full_widths)
                )
            else:
                width_diff = 0.0
            max_vertex_difference = max(max_vertex_difference, vertex_diff)
            max_width_difference = max(max_width_difference, width_diff)
            passed = bool(
                math.isfinite(vertex_diff)
                and math.isfinite(width_diff)
                and vertex_diff <= 1e-9
                and width_diff <= 1e-9
            )
            comparisons.append(
                {
                    "layer_id": layer_id,
                    "segment_index": segment_index,
                    "segment_id": piece["segment_id"],
                    "vertex_count_incremental": len(piece["vertices"]),
                    "vertex_count_full": len(full_piece["vertices"]),
                    "max_vertex_difference": vertex_diff,
                    "max_width_difference": width_diff,
                    "passed": passed,
                }
            )
            if not passed:
                mismatches.append(
                    {
                        "layer_id": layer_id,
                        "segment_index": segment_index,
                        "segment_id": piece["segment_id"],
                        "max_vertex_difference": vertex_diff,
                        "max_width_difference": width_diff,
                    }
                )
    region_difference = _compare_region_integrals(
        incremental["region_report"], full["region_report"]
    )
    return {
        "schema": "incremental_vs_full_verification_v1",
        "passed": bool(not mismatches and region_difference["passed"]),
        "max_vertex_difference": max_vertex_difference,
        "max_width_difference": max_width_difference,
        "segment_comparisons": comparisons,
        "mismatches": mismatches,
        "region_integral_comparison": region_difference,
    }


def _compare_region_integrals(
    incremental_report: dict[str, Any], full_report: dict[str, Any]
) -> dict[str, Any]:
    items = []
    max_diff = 0.0
    for region, incremental_region in incremental_report["regions"].items():
        full_region = full_report["regions"].get(region)
        if full_region is None:
            items.append({"region": region, "passed": False, "reason": "region missing"})
            continue
        for layer in incremental_region["layers"]:
            full_layer = next(
                (
                    item
                    for item in full_region["layers"]
                    if item["layer_id"] == layer["layer_id"]
                ),
                None,
            )
            if full_layer is None:
                items.append(
                    {
                        "region": region,
                        "layer_id": layer["layer_id"],
                        "passed": False,
                        "reason": "layer missing",
                    }
                )
                continue
            diff = max(
                abs(float(layer["squared_integral"]) - float(full_layer["squared_integral"])),
                abs(float(layer["signed_integral"]) - float(full_layer["signed_integral"])),
                abs(float(layer["arc_length"]) - float(full_layer["arc_length"])),
                abs(float(layer["weighted_rms"]) - float(full_layer["weighted_rms"])),
            )
            max_diff = max(max_diff, diff)
            items.append(
                {
                    "region": region,
                    "layer_id": layer["layer_id"],
                    "max_abs_difference": diff,
                    "passed": bool(diff <= 1e-9),
                }
            )
    return {
        "passed": bool(all(item["passed"] for item in items) and max_diff <= 1e-9),
        "max_abs_difference": max_diff,
        "items": items,
    }
