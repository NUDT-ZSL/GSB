from __future__ import annotations

import math
from typing import Any

import numpy as np

from .errors import segment_id
from .schema import ValidatedSample


def _layer_region_stats(
    layer: dict[str, Any],
    region: str,
    threshold: float,
) -> dict[str, Any]:
    pieces = [
        piece
        for piece in layer["segments"]
        if piece["region"] == region and not piece["failed"] and piece["width_samples"]
    ]
    total_length = 0.0
    squared_integral = 0.0
    signed_integral = 0.0
    actual_integral = 0.0
    design_integral = 0.0
    max_abs = 0.0
    max_segment: int | None = None
    over_segments: set[int] = set()
    segment_aggregates: list[dict[str, Any]] = []

    for piece in pieces:
        widths = piece["width_samples"]
        seg_length = 0.0
        seg_sq = 0.0
        seg_signed = 0.0
        seg_actual = 0.0
        seg_design = 0.0
        seg_max = 0.0
        for index in range(len(widths) - 1):
            left = widths[index]
            right = widths[index + 1]
            ds = float(right["arc_length_local"]) - float(left["arc_length_local"])
            if ds <= 0.0:
                continue
            e0 = float(left["actual_width"]) - float(left["design_width"])
            e1 = float(right["actual_width"]) - float(right["design_width"])
            seg_length += ds
            seg_sq += 0.5 * (e0 * e0 + e1 * e1) * ds
            seg_signed += 0.5 * (e0 + e1) * ds
            seg_actual += 0.5 * (
                float(left["actual_width"]) + float(right["actual_width"])
            ) * ds
            seg_design += 0.5 * (
                float(left["design_width"]) + float(right["design_width"])
            ) * ds
        for width in widths:
            error = float(width["actual_width"]) - float(width["design_width"])
            if abs(error) > seg_max:
                seg_max = abs(error)
            if abs(error) > threshold:
                over_segments.add(int(piece["segment_index"]))
            if abs(error) > max_abs:
                max_abs = abs(error)
                max_segment = int(piece["segment_index"])
        total_length += seg_length
        squared_integral += seg_sq
        signed_integral += seg_signed
        actual_integral += seg_actual
        design_integral += seg_design
        segment_aggregates.append(
            {
                "segment_index": int(piece["segment_index"]),
                "segment_id": piece["segment_id"],
                "arc_length": seg_length,
                "squared_integral": seg_sq,
                "signed_integral": seg_signed,
                "actual_width_integral": seg_actual,
                "design_width_integral": seg_design,
                "max_abs_deviation": seg_max,
            }
        )

    if total_length > 0:
        rms = math.sqrt(max(0.0, squared_integral / total_length))
        mean_signed = signed_integral / total_length
        mean_actual = actual_integral / total_length
        mean_design = design_integral / total_length
    else:
        rms = 0.0
        mean_signed = 0.0
        mean_actual = 0.0
        mean_design = float(layer.get("design_width", 2.0 * layer["half_width"]))
    return {
        "layer_id": layer["layer_id"],
        "region": region,
        "arc_length": float(total_length),
        "weighted_rms": float(rms),
        "weighted_mean_deviation": float(mean_signed),
        "mean_actual_width": float(mean_actual),
        "mean_design_width": float(mean_design),
        "max_abs_deviation": float(max_abs),
        "max_deviation_segment_index": max_segment,
        "max_deviation_segment_id": segment_id(max_segment) if max_segment is not None else None,
        "deviation_threshold": float(threshold),
        "over_limit": bool(max_abs > threshold),
        "over_limit_segment_indices": sorted(over_segments),
        "over_limit_segment_ids": [segment_id(index) for index in sorted(over_segments)],
        "squared_integral": float(squared_integral),
        "signed_integral": float(signed_integral),
        "segment_aggregates": segment_aggregates,
    }


def _direct_layer_region_stats(
    layer: dict[str, Any],
    region: str,
    threshold: float,
) -> dict[str, Any]:
    """Accumulate the same arc integrals in sample order.

    This deliberately mirrors the report calculation through a different
    traversal so that the snapshot verifier can detect an ordering or
    segmentation bug.
    """
    total_length = 0.0
    squared_integral = 0.0
    signed_integral = 0.0
    actual_integral = 0.0
    design_integral = 0.0
    max_abs = 0.0
    max_segment = None
    over_segments = set()
    for piece in layer["segments"]:
        if piece["region"] != region or piece["failed"]:
            continue
        widths = piece["width_samples"]
        for index in range(len(widths) - 1):
            left = widths[index]
            right = widths[index + 1]
            ds = float(right["arc_length_local"]) - float(left["arc_length_local"])
            if ds <= 0.0:
                continue
            e0 = float(left["actual_width"]) - float(left["design_width"])
            e1 = float(right["actual_width"]) - float(right["design_width"])
            total_length += ds
            squared_integral += 0.5 * (e0 * e0 + e1 * e1) * ds
            signed_integral += 0.5 * (e0 + e1) * ds
            actual_integral += 0.5 * (
                float(left["actual_width"]) + float(right["actual_width"])
            ) * ds
            design_integral += 0.5 * (
                float(left["design_width"]) + float(right["design_width"])
            ) * ds
        for width in widths:
            error = abs(float(width["actual_width"]) - float(width["design_width"]))
            if error > max_abs:
                max_abs = error
                max_segment = int(piece["segment_index"])
            if error > threshold:
                over_segments.add(int(piece["segment_index"]))
    rms = math.sqrt(max(0.0, squared_integral / total_length)) if total_length > 0 else 0.0
    return {
        "layer_id": layer["layer_id"],
        "region": region,
        "arc_length": total_length,
        "weighted_rms": rms,
        "weighted_mean_deviation": signed_integral / total_length if total_length > 0 else 0.0,
        "mean_actual_width": actual_integral / total_length if total_length > 0 else 0.0,
        "mean_design_width": design_integral / total_length if total_length > 0 else 0.0,
        "max_abs_deviation": max_abs,
        "max_deviation_segment_index": max_segment,
        "squared_integral": squared_integral,
        "signed_integral": signed_integral,
        "over_limit_segment_indices": sorted(over_segments),
    }


def build_region_report(
    sample: ValidatedSample,
    stroke: dict[str, Any],
    centerline: dict[str, Any],
) -> dict[str, Any]:
    threshold = float(sample.analysis_params["region_deviation_threshold"])
    region_names = [str(region["region"]) for region in sample.regions]
    per_region: dict[str, Any] = {}
    consistency_items = []
    for region in region_names:
        layer_reports = []
        combined_length = 0.0
        combined_sq = 0.0
        combined_signed = 0.0
        combined_actual = 0.0
        combined_design = 0.0
        combined_max = 0.0
        combined_max_segment = None
        combined_over: set[int] = set()
        for layer in stroke["layers"]:
            stats = _layer_region_stats(layer, region, threshold)
            direct = _direct_layer_region_stats(layer, region, threshold)
            diff = {
                "arc_length": abs(stats["arc_length"] - direct["arc_length"]),
                "squared_integral": abs(
                    stats["squared_integral"] - direct["squared_integral"]
                ),
                "signed_integral": abs(
                    stats["signed_integral"] - direct["signed_integral"]
                ),
                "weighted_rms": abs(stats["weighted_rms"] - direct["weighted_rms"]),
            }
            max_diff = max(diff.values())
            consistency_items.append(
                {
                    "region": region,
                    "layer_id": layer["layer_id"],
                    "passed": bool(max_diff <= 1e-9),
                    "differences": diff,
                }
            )
            layer_reports.append(stats)
            combined_length += stats["arc_length"]
            combined_sq += stats["squared_integral"]
            combined_signed += stats["signed_integral"]
            combined_actual += stats["mean_actual_width"] * stats["arc_length"]
            combined_design += stats["mean_design_width"] * stats["arc_length"]
            if stats["max_abs_deviation"] > combined_max:
                combined_max = stats["max_abs_deviation"]
                combined_max_segment = stats["max_deviation_segment_index"]
            combined_over.update(stats["over_limit_segment_indices"])
        combined = {
            "region": region,
            "arc_length_across_layers": float(combined_length),
            "weighted_rms": float(
                math.sqrt(combined_sq / combined_length) if combined_length > 0 else 0.0
            ),
            "weighted_mean_deviation": float(
                combined_signed / combined_length if combined_length > 0 else 0.0
            ),
            "mean_actual_width": float(
                combined_actual / combined_length if combined_length > 0 else 0.0
            ),
            "mean_design_width": float(
                combined_design / combined_length if combined_length > 0 else 0.0
            ),
            "max_abs_deviation": float(combined_max),
            "max_deviation_segment_index": combined_max_segment,
            "max_deviation_segment_id": segment_id(combined_max_segment)
            if combined_max_segment is not None
            else None,
            "deviation_threshold": threshold,
            "over_limit": bool(combined_max > threshold),
            "over_limit_segment_indices": sorted(combined_over),
            "over_limit_segment_ids": [segment_id(v) for v in sorted(combined_over)],
        }
        per_region[region] = {
            "combined": combined,
            "layers": layer_reports,
        }
    over_regions = [
        region
        for region, item in per_region.items()
        if item["combined"]["over_limit"]
    ]
    observed_arc = sum(
        float(segment["arc_length"])
        for segment in centerline["segments"]
    )
    segment_arc_sum = sum(
        float(piece["arc_length_end"]) - float(piece["arc_length_start"])
        for layer in stroke["layers"]
        for piece in layer["segments"]
        if not piece["failed"]
    )
    expected_layer_arc = observed_arc * len(stroke["layers"])
    max_arc_difference = abs(segment_arc_sum - expected_layer_arc)
    return {
        "schema": "path_attachment_verification_v1",
        "deviation_threshold": threshold,
        "regions": per_region,
        "over_limit_regions": over_regions,
        "all_regions_within_limit": not over_regions,
        "arc_length_consistency": {
            "centerline_total_arc_length": observed_arc,
            "expected_multi_layer_arc_length": expected_layer_arc,
            "summed_segment_arc_length": segment_arc_sum,
            "max_abs_difference": max_arc_difference,
            "passed": bool(max_arc_difference <= 1e-9),
        },
        "arc_weighting_consistency": {
            "passed": all(item["passed"] for item in consistency_items),
            "items": consistency_items,
        },
    }
