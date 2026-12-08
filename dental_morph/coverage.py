from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from dental_morph.common import (
    fit_boundary_trend,
    mean_or_zero,
    polygon_area,
    run_length_encode,
    safe_divide,
    stable_float,
)
from dental_morph.layout import slot_by_index


def _zone_mask(
    canonical_width: int,
    canonical_height: int,
    bbox: dict[str, float],
) -> np.ndarray:
    left = max(0, int(math_floor(bbox["left"])))
    right = min(canonical_width - 1, int(math_ceil(bbox["right"])))
    top = max(0, int(math_floor(bbox["top"])))
    bottom = min(canonical_height - 1, int(math_ceil(bbox["bottom"])))
    mask = np.zeros((canonical_height, canonical_width), dtype=bool)
    mask[top : bottom + 1, left : right + 1] = True
    return mask


def math_floor(value: float) -> float:
    return float(np.floor(value))


def math_ceil(value: float) -> float:
    return float(np.ceil(value))


def _boundary_points_for(
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    matches: Sequence[dict[str, Any]],
    tooth_id: str,
    side: str,
) -> tuple[list[list[float]], list[str]]:
    points: list[list[float]] = []
    view_ids: set[str] = set()
    for view_id, grouped in view_features.items():
        for feature in grouped.get("proximal", []):
            if feature["tooth_id"] == tooth_id and feature["side"] == side:
                points.append([feature["arch_x"], feature["arch_y"]])
                view_ids.add(view_id)
    for match in matches:
        if match["tooth_id"] != tooth_id or match["side"] != side:
            continue
        points.append([match["source_arch_x"], match["source_arch_y"]])
        points.append([match["target_arch_x"], match["target_arch_y"]])
        view_ids.add(match["view_a"])
        view_ids.add(match["view_b"])
    deduplicated: list[list[float]] = []
    seen: set[tuple[int, int]] = set()
    for point in points:
        key = (int(round(point[0] * 2.0)), int(round(point[1] * 2.0)))
        if key in seen:
            continue
        seen.add(key)
        deduplicated.append(point)
    return deduplicated, sorted(view_ids)


def build_coverage(
    view_ids: Sequence[str],
    coverage_by_view: dict[str, np.ndarray],
    canonical_width: int,
    canonical_height: int,
) -> dict[str, Any]:
    union = np.zeros((canonical_height, canonical_width), dtype=bool)
    view_runs: dict[str, list[list[int]]] = {}
    view_pixel_counts: dict[str, int] = {}
    for view_id in sorted(view_ids):
        mask = coverage_by_view[view_id]
        union |= mask
        count = int(np.count_nonzero(mask))
        view_pixel_counts[view_id] = count
        view_runs[view_id] = run_length_encode(mask)
    union_runs = run_length_encode(union)
    return {
        "canonical_size": [canonical_width, canonical_height],
        "pixel_list_encoding": "inclusive_row_ranges",
        "view_coverage_pixels": view_pixel_counts,
        "view_coverage_runs": view_runs,
        "union_coverage_pixels": int(np.count_nonzero(union)),
        "union_coverage_runs": union_runs,
        "union_mask": union,
    }


def infer_design_sites(
    layout: dict[str, Any],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    matches: Sequence[dict[str, Any]],
    coverage_by_view: dict[str, np.ndarray],
    union_coverage: np.ndarray,
) -> list[dict[str, Any]]:
    canonical_height, canonical_width = union_coverage.shape
    observed_slots: set[int] = set()
    observed_confidences: dict[int, list[float]] = {}
    slots = layout["slots"]
    for grouped in view_features.values():
        for feature in grouped.get("outer", []):
            for slot in slots:
                if slot["tooth_id"] == feature["tooth_id"]:
                    observed_slots.add(int(slot["slot_index"]))
                    observed_confidences.setdefault(int(slot["slot_index"]), []).append(feature["confidence"])
                    break
    missing_slots = []
    for slot in slots:
        slot_index = int(slot["slot_index"])
        if slot_index in observed_slots:
            continue
        has_left = slot_index - 1 in observed_slots
        has_right = slot_index + 1 in observed_slots
        if has_left and has_right:
            missing_slots.append(slot_index)
    spacing = float(layout["slot_spacing"])
    nominal_top, nominal_bottom = layout.get("nominal_crown_y", [132.0, 414.0])
    sites: list[dict[str, Any]] = []
    for slot_index in missing_slots:
        slot = slot_by_index(layout, slot_index)
        left_slot = slot_by_index(layout, slot_index - 1)
        right_slot = slot_by_index(layout, slot_index + 1)
        center_x = float(slot["center_x"])
        bbox = {
            "left": stable_float(center_x - spacing * 0.45),
            "right": stable_float(center_x + spacing * 0.45),
            "top": stable_float(nominal_top),
            "bottom": stable_float(nominal_bottom),
        }
        zone_mask = _zone_mask(canonical_width, canonical_height, bbox)
        total_pixels = int(np.count_nonzero(zone_mask))
        covered_pixels = int(np.count_nonzero(zone_mask & union_coverage))
        uncovered_pixels = total_pixels - covered_pixels
        gap_ratio = safe_divide(uncovered_pixels, total_pixels)
        coverage_views = []
        for view_id in sorted(coverage_by_view):
            count = int(np.count_nonzero(zone_mask & coverage_by_view[view_id]))
            if count:
                coverage_views.append({"view_id": view_id, "covered_pixels": count})
        left_points, left_views = _boundary_points_for(
            view_features,
            matches,
            left_slot["tooth_id"],
            "right",
        )
        right_points, right_views = _boundary_points_for(
            view_features,
            matches,
            right_slot["tooth_id"],
            "left",
        )
        left_trend = fit_boundary_trend(left_points)
        right_trend = fit_boundary_trend(right_points)
        left_x_median = float(np.median([point[0] for point in left_points])) if left_points else bbox["left"]
        right_x_median = float(np.median([point[0] for point in right_points])) if right_points else bbox["right"]
        evidence_view_ids = sorted(set(left_views) | set(right_views) | {item["view_id"] for item in coverage_views})
        relevant_matches = []
        neighbor_tooth_ids = {left_slot["tooth_id"], right_slot["tooth_id"]}
        for match in matches:
            if match["tooth_id"] in neighbor_tooth_ids:
                x_mid = (match["source_arch_x"] + match["target_arch_x"]) / 2.0
                if bbox["left"] - spacing <= x_mid <= bbox["right"] + spacing:
                    relevant_matches.append(match)
        match_residuals = [match["residual"] for match in relevant_matches]
        match_view_pairs = sorted(
            {
                f"{match['view_a']}|{match['view_b']}"
                for match in relevant_matches
            }
        )
        polygon = [
            [bbox["left"], bbox["top"]],
            [bbox["right"], bbox["top"]],
            [bbox["right"], bbox["bottom"]],
            [bbox["left"], bbox["bottom"]],
        ]
        site = {
            "site_id": f"site_{slot['tooth_id']}",
            "tooth_id": slot["tooth_id"],
            "tooth_type": slot["tooth_type"],
            "slot_index": int(slot_index),
            "adjacent_tooth_ids": [left_slot["tooth_id"], right_slot["tooth_id"]],
            "arch_bbox": bbox,
            "arch_polygon": [[stable_float(point[0]), stable_float(point[1])] for point in polygon],
            "arch_area_pixels": stable_float(polygon_area(polygon)),
            "total_pixels": total_pixels,
            "covered_pixels": covered_pixels,
            "uncovered_pixels": uncovered_pixels,
            "coverage_gap_ratio": stable_float(gap_ratio, 6),
            "coverage_views": coverage_views,
            "adjacent_view_ids": evidence_view_ids,
            "left_boundary_trend": left_trend,
            "right_boundary_trend": right_trend,
            "left_boundary_view_ids": left_views,
            "right_boundary_view_ids": right_views,
            "neighbor_boundary_x": {
                "left": stable_float(left_x_median),
                "right": stable_float(right_x_median),
            },
            "match_support": {
                "match_count": len(relevant_matches),
                "mean_residual": stable_float(mean_or_zero(match_residuals), 6),
                "max_residual": stable_float(max(match_residuals) if match_residuals else 0.0, 6),
                "view_pairs": match_view_pairs,
            },
            "uncovered_runs": run_length_encode(zone_mask & ~union_coverage),
            "zone_mask": zone_mask,
        }
        sites.append(site)
    return sites
