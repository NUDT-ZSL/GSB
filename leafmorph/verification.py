"""Morphology scoring and extraction-vs-truth checks."""

from __future__ import annotations

import math
from typing import Any, Sequence

from .util import (
    interval_contains,
    interval_distance,
    resample_polyline,
    roubnd,
)

SCORE_SCHEMA_VERSION = "organ-term-score-1.0"


def format_interval(interval: Sequence[float] | None) -> str:
    if interval is None:
        return "[]"
    return "[{:.3f}, {:.3f}]".format(float(interval[0]), float(interval[1]))


def format_number(value: float | None) -> str:
    if value is None:
        return "NA"
    return "{:.3f}".format(float(value))


def _mismatch(
    term_code: str,
    term_label: str,
    field: str,
    actual: str,
    allowed: str,
    reason: str,
) -> dict[str, str]:
    return {
        "term_code": term_code,
        "term_label": term_label,
        "field": field,
        "actual": actual,
        "allowed": allowed,
        "reason": reason,
    }


def _region_for_path(path: Sequence[Sequence[float]], canvas: dict[str, float]) -> list[int]:
    xs = [float(point[0]) for point in path]
    ys = [float(point[1]) for point in path]
    x0 = max(0, int(math.floor(min(xs)) - 3))
    y0 = max(0, int(math.floor(min(ys)) - 3))
    x1 = min(int(canvas["width"]) - 1, int(math.ceil(max(xs)) + 3))
    y1 = min(int(canvas["height"]) - 1, int(math.ceil(max(ys)) + 3))
    return [x0, y0, x1, y1]


def evaluate_organs(
    species: dict[str, Any],
    alignment: dict[str, Any],
    measurements: dict[str, Any],
    lineart: dict[str, Any],
    threshold: float,
    size_reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    measurement_lookup = {
        str(record["organ_id"]): record for record in measurements["organs"]
    }
    lineart_lookup = {
        str(record["organ_id"]): record for record in lineart["organs"]
    }
    reference_lookup = (
        {
            str(record["organ_id"]): record
            for record in size_reference.get("organs", [])
        }
        if size_reference is not None
        else {}
    )
    organ_results: list[dict[str, Any]] = []
    review_organs: list[dict[str, Any]] = []
    for organ_id in species["organs"]:
        organ_id = str(organ_id)
        measurement = measurement_lookup.get(organ_id)
        constraint = alignment["organs"].get(organ_id)
        organ_lineart = lineart_lookup.get(organ_id)
        if measurement is None or constraint is None or organ_lineart is None:
            raise ValueError(f"incomplete report inputs for organ {organ_id}")

        actual_ratio = float(measurement["length_mm"]) / float(measurement["width_mm"])
        reference = reference_lookup.get(organ_id)
        reference_length_ok = (
            interval_contains(float(measurement["length_mm"]), reference["length_mm_interval"])
            if reference is not None
            else True
        )
        reference_width_ok = (
            interval_contains(float(measurement["width_mm"]), reference["width_mm_interval"])
            if reference is not None
            else True
        )
        reference_ratio_ok = (
            interval_contains(actual_ratio, reference["ratio_interval"])
            if reference is not None
            else True
        )
        size_reference_ok = bool(
            reference_length_ok and reference_width_ok and reference_ratio_ok
        )
        ratio_interval = constraint.get("allowed_ratio_interval")
        ratio_error = (
            interval_distance(actual_ratio, ratio_interval)
            if ratio_interval is not None
            else None
        )
        if ratio_interval is None:
            ratio_score = 0.0
        else:
            scale = max(0.30, (float(ratio_interval[1]) - float(ratio_interval[0])) * 0.5)
            ratio_score = 1.0 - min(1.0, ratio_error / scale)

        actual_main_relative = float(organ_lineart["main_relative_length"])
        main_interval = constraint.get("allowed_main_relative_length_interval")
        main_error = (
            interval_distance(actual_main_relative, main_interval)
            if main_interval is not None
            else None
        )
        if main_interval is None:
            main_score = 0.0
        else:
            main_score = 1.0 - min(1.0, main_error / 0.15)

        branch_interval = constraint.get("allowed_branch_angle_interval_deg")
        branch_angles = [
            float(value) for value in organ_lineart.get("branch_angles_deg", [])
        ]
        if branch_interval is None:
            angle_deviation = None
            angle_score = 1.0
        elif not branch_angles:
            angle_deviation = 90.0
            angle_score = 0.0
        else:
            deviations = [
                interval_distance(angle, branch_interval) for angle in branch_angles
            ]
            angle_deviation = sum(deviations) / len(deviations)
            angle_score = 1.0 - min(1.0, angle_deviation / 15.0)

        is_leaf = organ_id == "leaf"
        if is_leaf:
            weighted_score = (
                0.35 * angle_score + 0.25 * main_score + 0.40 * ratio_score
            )
        else:
            weighted_score = 0.40 * main_score + 0.60 * ratio_score
        alignment_flag_count = len(constraint.get("missing_terms", [])) + len(
            constraint.get("conflicts", [])
        )
        alignment_penalty = min(20.0, 10.0 * alignment_flag_count)
        score = max(0.0, 100.0 * weighted_score - alignment_penalty)

        mismatches: list[dict[str, str]] = []
        primary_shape = constraint.get("primary_shape_term")
        primary_shape_label = ""
        wonder_terms = constraint.get("terms", [])
        for term in wonder_terms:
            if term["code"] == primary_shape:
                primary_shape_label = str(term["label"])
                break
        primary_venation = constraint.get("primary_venation_term")
        primary_venation_label = ""
        for term in constraint.get("terms", []):
            if term["code"] == primary_venation:
                primary_venation_label = str(term["label"])
                break

        if ratio_interval is not None and actual_ratio > float(ratio_interval[1]):
            mismatches.append(
                _mismatch(
                    str(primary_shape or "TERM_UNRESOLVED"),
                    primary_shape_label,
                    "length_width_ratio",
                    format_number(actual_ratio),
                    format_interval(ratio_interval),
                    "尺寸越过术语允许区间（偏大）",
                )
            )
        elif ratio_interval is not None and actual_ratio < float(ratio_interval[0]):
            mismatches.append(
                _mismatch(
                    str(primary_shape or "TERM_UNRESOLVED"),
                    primary_shape_label,
                    "length_width_ratio",
                    format_number(actual_ratio),
                    format_interval(ratio_interval),
                    "尺寸越过术语允许区间（偏小）",
                )
            )
        if main_interval is not None and actual_main_relative > float(main_interval[1]):
            mismatches.append(
                _mismatch(
                    str(primary_venation or primary_shape or "TERM_UNRESOLVED"),
                    primary_venation_label or primary_shape_label,
                    "main_vein_relative_length",
                    format_number(actual_main_relative),
                    format_interval(main_interval),
                    "主脉相对长度越过术语允许区间",
                )
            )
        elif main_interval is not None and actual_main_relative < float(main_interval[0]):
            mismatches.append(
                _mismatch(
                    str(primary_venation or primary_shape or "TERM_UNRESOLVED"),
                    primary_venation_label or primary_shape_label,
                    "main_vein_relative_length",
                    format_number(actual_main_relative),
                    format_interval(main_interval),
                    "主脉相对长度越过术语允许区间",
                )
            )
        if branch_interval is not None and angle_deviation is not None:
            outside_angles = [
                angle
                for angle in branch_angles
                if not interval_contains(angle, branch_interval)
            ]
            if outside_angles or not branch_angles:
                mismatches.append(
                    _mismatch(
                        str(primary_venation or "TERM_UNRESOLVED"),
                        primary_venation_label,
                        "secondary_branch_angle",
                        ",".join(format_number(angle) for angle in branch_angles)
                        if branch_angles
                        else "NA",
                        format_interval(branch_interval),
                        "二级脉分支角越过术语允许区间"
                        if branch_angles
                        else "缺少可比对的二级脉",
                    )
                )
        for missing in constraint.get("missing_terms", []):
            mismatches.append(
                _mismatch(
                    f"UNLISTED:{missing}",
                    missing,
                    "term_alignment",
                    missing,
                    "[]",
                    "描述术语未收录于形态学术语表",
                )
            )
        for conflict in constraint.get("conflicts", []):
            mismatches.append(
                _mismatch(
                    "|".join(conflict["term_codes"]),
                    " / ".join(conflict["term_codes"]),
                    "term_conflict",
                    " / ".join(conflict["term_codes"]),
                    "单个互斥术语",
                    "同一器官出现互斥术语",
                )
            )
        if constraint.get("has_missing_description"):
            mismatches.append(
                _mismatch(
                    "DESCRIPTION_MISSING",
                    organ_id,
                    "description_alignment",
                    "NA",
                    "至少一个已对齐术语",
                    "描述中未找到该器官的形态术语",
                )
            )
        if reference is not None and not size_reference_ok:
            mismatches.append(
                _mismatch(
                    f"SIZE_REFERENCE:{organ_id}",
                    f"{measurement['label']}尺寸参考",
                    "measurement_reference",
                    "length_mm={},width_mm={},ratio={}".format(
                        format_number(float(measurement["length_mm"])),
                        format_number(float(measurement["width_mm"])),
                        format_number(actual_ratio),
                    ),
                    "length_mm={},width_mm={},ratio={}".format(
                        format_interval(reference["length_mm_interval"]),
                        format_interval(reference["width_mm_interval"]),
                        format_interval(reference["ratio_interval"]),
                    ),
                    "实测尺寸越过器官尺寸参考量程",
                )
            )

        canvas = {
            "width": float(organ_lineart["target_pixel"]["canvas_width"]),
            "height": float(organ_lineart["target_pixel"]["canvas_height"]),
        }
        main_out_of_range = bool(
            main_interval is not None
            and not interval_contains(actual_main_relative, main_interval)
        )
        branch_angle_out_of_range = bool(
            branch_interval is not None
            and (
                not branch_angles
                or any(
                    not interval_contains(angle, branch_interval)
                    for angle in branch_angles
                )
            )
        )
        mismatch_regions: list[list[int]] = []
        if is_leaf and branch_interval is not None:
            branch_paths = organ_lineart.get("branch_polylines", [])
            for angle, path in zip(branch_angles, branch_paths):
                if not interval_contains(angle, branch_interval):
                    mismatch_regions.append(_region_for_path(path, canvas))
            if not branch_angles:
                target = organ_lineart["target_pixel"]
                cx = canvas["width"] / 2.0
                cy = canvas["height"] / 2.0
                mismatch_regions.append(
                    [
                        max(0, int(cx - target["width"] / 2.0)),
                        max(0, int(cy - target["length"] / 2.0)),
                        min(
                            int(canvas["width"]) - 1,
                            int(cx + target["width"] / 2.0),
                        ),
                        min(
                            int(canvas["height"]) - 1,
                            int(cy + target["length"] / 2.0),
                        ),
                    ]
                )
            if main_out_of_range and organ_lineart.get("main_vein_polyline"):
                mismatch_regions.append(
                    _region_for_path(organ_lineart["main_vein_polyline"], canvas)
                )

        size_out_of_range = ratio_interval is not None and not interval_contains(
            actual_ratio, ratio_interval
        )
        review_triggers: list[str] = []
        if score < float(threshold):
            review_triggers.append("score_below_threshold")
        if size_out_of_range:
            review_triggers.append("size_outside_term_interval")
        if branch_angle_out_of_range:
            review_triggers.append("branch_angle_mismatch")
        if main_out_of_range:
            review_triggers.append("main_vein_length_mismatch")
        if not size_reference_ok:
            review_triggers.append("measurement_outside_size_reference")
        if constraint.get("has_missing_terms", False):
            review_triggers.append("glossary_missing_term")
        if constraint.get("has_conflicts", False):
            review_triggers.append("exclusive_term_conflict")
        if constraint.get("has_missing_description", False):
            review_triggers.append("description_term_missing")
        review_required = bool(review_triggers)
        result = {
            "organ_id": organ_id,
            "organ_label": str(measurement["label"]),
            "term_codes": list(constraint.get("term_codes", [])),
            "term_labels": list(constraint.get("term_labels", [])),
            "primary_shape_term": constraint.get("primary_shape_term"),
            "primary_venation_term": constraint.get("primary_venation_term"),
            "actual_length_mm": roubnd(measurement["length_mm"]),
            "actual_width_mm": roubnd(measurement["width_mm"]),
            "actual_ratio": roubnd(actual_ratio),
            "size_reference_length_interval_mm": (
                [roubnd(value) for value in reference["length_mm_interval"]]
                if reference is not None
                else None
            ),
            "size_reference_width_interval_mm": (
                [roubnd(value) for value in reference["width_mm_interval"]]
                if reference is not None
                else None
            ),
            "size_reference_ratio_interval": (
                [roubnd(value) for value in reference["ratio_interval"]]
                if reference is not None
                else None
            ),
            "size_reference_ok": bool(size_reference_ok),
            "allowed_ratio_interval": (
                [roubnd(value) for value in ratio_interval]
                if ratio_interval is not None
                else None
            ),
            "actual_main_relative_length": roubnd(actual_main_relative),
            "allowed_main_relative_length_interval": (
                [roubnd(value) for value in main_interval]
                if main_interval is not None
                else None
            ),
            "actual_branch_angles_deg": [roubnd(angle) for angle in branch_angles],
            "allowed_branch_angle_interval_deg": (
                [roubnd(value) for value in branch_interval]
                if branch_interval is not None
                else None
            ),
            "branch_angle_deviation_deg": (
                roubnd(angle_deviation) if angle_deviation is not None else None
            ),
            "score_components": {
                "branch_angle_score": roubnd(angle_score),
                "main_relative_length_score": roubnd(main_score),
                "organ_ratio_score": roubnd(ratio_score),
                "alignment_penalty": roubnd(alignment_penalty),
            },
            "match_score": roubnd(score),
            "score_threshold": roubnd(threshold),
            "status": "review" if review_required else "pass",
            "review_required": bool(review_required),
            "review_triggers": review_triggers,
            "mismatches": mismatches,
            "vein_mismatch_regions": mismatch_regions,
            "generation_digest": organ_lineart.get("generation_digest"),
        }
        organ_results.append(result)
        if review_required:
            review_organs.append(
                {
                    "organ_id": organ_id,
                    "organ_label": str(measurement["label"]),
                    "term_codes": result["term_codes"],
                    "match_score": result["match_score"],
                    "mismatch_terms": [
                        mismatch["term_code"] for mismatch in mismatches
                    ],
                    "review_triggers": review_triggers,
                    "mismatch_reasons": [
                        {
                            "term_code": mismatch["term_code"],
                            "field": mismatch["field"],
                            "actual": mismatch["actual"],
                            "allowed": mismatch["allowed"],
                            "reason": mismatch["reason"],
                        }
                        for mismatch in mismatches
                    ],
                    "vein_mismatch_regions": mismatch_regions,
                }
            )

    return {
        "schema_version": SCORE_SCHEMA_VERSION,
        "organs": organ_results,
        "review_organs": review_organs,
        "review_count": len(review_organs),
        "pass_count": len(organ_results) - len(review_organs),
    }


def _main_distance_metrics(
    extracted: Sequence[Sequence[float]],
    truth: Sequence[Sequence[float]],
) -> tuple[float, float]:
    extracted_resampled, _ = resample_polyline(extracted, count=101)
    truth_resampled, _ = resample_polyline(truth, count=101)
    distances = [
        math.hypot(
            float(extracted_point[0]) - float(truth_point[0]),
            float(extracted_point[1]) - float(truth_point[1]),
        )
        for extracted_point, truth_point in zip(extracted_resampled, truth_resampled)
    ]
    return max(distances), sum(distances) / len(distances)


def compare_structure_to_truth(
    structure: dict[str, Any],
    ground_truth: dict[str, Any],
    verification_config: dict[str, Any],
) -> dict[str, Any]:
    extracted_main = structure["main_vein"]["points"]
    truth_main = ground_truth["main_vein"]["points"]
    main_max, main_mean = _main_distance_metrics(extracted_main, truth_main)
    accepted = structure.get("accepted_branches", [])
    rejected = structure.get("rejected_branches", [])
    angle_errors: list[float] = []
    matches: list[dict[str, Any]] = []
    missing_truth: list[str] = []
    used_indices: set[int] = set()
    for secondary in ground_truth["secondaries"]:
        best_index: int | None = None
        best_key: tuple[float, int] | None = None
        for index, branch in enumerate(accepted):
            if index in used_indices:
                continue
            side_penalty = 0 if branch["side"] == secondary["side"] else 1
            key = (abs(float(branch["start_t"]) - float(secondary["start_t"])) + side_penalty, index)
            if best_key is None or key < best_key:
                best_key = key
                best_index = index
        if best_index is None:
            missing_truth.append(str(secondary["secondary_id"]))
            continue
        used_indices.add(best_index)
        branch = accepted[best_index]
        angle_error = abs(
            float(branch["branch_angle_deg"]) - float(secondary["branch_angle_deg"])
        )
        angle_errors.append(angle_error)
        matches.append(
            {
                "truth_secondary_id": secondary["secondary_id"],
                "extracted_branch_id": branch["branch_id"],
                "start_t_error": roubnd(
                    abs(float(branch["start_t"]) - float(secondary["start_t"]))
                ),
                "branch_angle_error_deg": roubnd(angle_error),
                "true_branch_angle_deg": roubnd(secondary["branch_angle_deg"]),
                "extracted_branch_angle_deg": roubnd(branch["branch_angle_deg"]),
                "confidence": roubnd(branch["branch_confidence"]),
            }
        )
    max_angle_error = max(angle_errors) if angle_errors else 999.0
    mean_angle_error = sum(angle_errors) / len(angle_errors) if angle_errors else 999.0
    pseudo_branches = [
        {
            "branch_id": branch["branch_id"],
            "branch_length_px": branch["branch_length_px"],
            "branch_confidence": branch["branch_confidence"],
            "used_for_generation": branch["used_for_generation"],
        }
        for branch in rejected
    ]
    expected_angle_count = len(ground_truth["secondaries"])
    expected_noise_count = len(ground_truth.get("noise_spurs", []))
    no_pseudo_used = all(
        not bool(branch["used_for_generation"]) for branch in rejected
    )
    passed = bool(
        main_max <= float(verification_config["truth_main_distance_tolerance_px"])
        and max_angle_error <= float(verification_config["truth_angle_tolerance_deg"])
        and len(matches) == expected_angle_count
        and not missing_truth
        and len(rejected) >= expected_noise_count
        and no_pseudo_used
    )
    return {
        "main_max_distance_px": roubnd(main_max),
        "main_mean_distance_px": roubnd(main_mean),
        "branch_angle_max_error_deg": roubnd(max_angle_error),
        "branch_angle_mean_error_deg": roubnd(mean_angle_error),
        "matched_secondaries": len(matches),
        "expected_secondaries": expected_angle_count,
        "unmatched_truth_secondaries": missing_truth,
        "pseudo_branches": pseudo_branches,
        "expected_noise_spurs": expected_noise_count,
        "passed": passed,
        "matches": matches,
    }
