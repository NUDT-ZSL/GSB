from __future__ import annotations

import math
from typing import Any

import numpy as np

from .constants import CHANGE_LABELS, MORPHOLOGY_LABELS
from .evolution import SectionEvolution, expected_direction
from .models import CoastSection, Observations, SectionConstraint, SketchParseResult


CAUSE_LABELS = {
    "contour_deviation": "轮廓偏离",
    "morphology_class_inconsistent": "地貌类别不一致",
}


def _angle_difference(first: float, second: float) -> float:
    return abs((first - second + 180.0) % 360.0 - 180.0)


def _edge_wave_incidence(
    section: CoastSection,
    parsed: SketchParseResult,
    observations: Observations,
) -> list[dict[str, Any]]:
    point_map = {point.id: point for point in parsed.points}
    result: list[dict[str, Any]] = []
    for first_id, second_id in zip(section.vertex_ids, section.vertex_ids[1:]):
        first = point_map[first_id]
        second = point_map[second_id]
        tangent_x = second.x - first.x
        tangent_y = second.y - first.y
        length = math.hypot(tangent_x, tangent_y)
        if length <= 1e-12:
            incidence = 0.0
        else:
            normal_x = -tangent_y / length
            normal_y = tangent_x / length
            normal_angle = math.degrees(math.atan2(normal_y, normal_x))
            onshore_angle = (normal_angle + 180.0) % 360.0
            incidence = _angle_difference(observations.wave_direction_deg, onshore_angle)
        result.append(
            {
                "vertex_ids": [first_id, second_id],
                "length_px": length,
                "wave_incidence_deg": incidence,
            }
        )
    return result


def _confidence_for_incidence(incidence: float) -> float:
    if incidence <= 60.0:
        return 0.9
    if incidence <= 90.0:
        return 0.65
    if incidence <= 120.0:
        return 0.35
    return 0.12


def _actual_direction(offset_px: float) -> str:
    if offset_px <= -0.5:
        return "erosion"
    if offset_px >= 0.5:
        return "accretion"
    return "stable"


def build_conflicts_and_reviews(
    parsed: SketchParseResult,
    constraints: list[SectionConstraint],
    evolutions: list[SectionEvolution],
    observations: Observations,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    point_map = {point.id: point for point in parsed.points}
    constraint_map = {item.section.id: item for item in constraints}
    conflicts: list[dict[str, Any]] = []
    used_ids: set[str] = set()

    for evolution in evolutions:
        section = next(
            item for item in parsed.sections if item.id == evolution.section_id
        )
        constraint = constraint_map[section.id]
        edge_incidence = _edge_wave_incidence(section, parsed, observations)
        bad_edges = [
            item for item in edge_incidence if item["wave_incidence_deg"] >= 95.0
        ]
        bad_length = sum(item["length_px"] for item in bad_edges)
        bad_ratio = bad_length / section.length_px if section.length_px > 0.0 else 0.0
        contour_deviation = (
            (bad_ratio >= 0.18 and bad_length >= 18.0)
            or (
                edge_incidence
                and max(item["wave_incidence_deg"] for item in edge_incidence) >= 125.0
                and bad_length >= 12.0
            )
        )

        expected_trend, expected_reason = expected_direction(
            section, observations, evolution.mean_wave_incidence_deg
        )
        actual_trend = _actual_direction(evolution.offset_px)
        morphology_inconsistent = (
            (expected_trend == "erosion" and actual_trend == "accretion")
            or (expected_trend == "accretion" and actual_trend == "erosion")
            or (expected_trend == "erosion" and actual_trend == "stable")
        )

        causes: list[str] = []
        if contour_deviation:
            causes.append("contour_deviation")
        if morphology_inconsistent and not contour_deviation:
            causes.append("morphology_class_inconsistent")
        if not causes:
            continue

        worst_edge = max(
            edge_incidence,
            key=lambda item: item["wave_incidence_deg"],
            default={"vertex_ids": list(section.vertex_ids), "wave_incidence_deg": 0.0},
        )
        key_vertices = list(section.key_vertex_ids())
        if contour_deviation:
            key_vertices = list(dict.fromkeys([*worst_edge["vertex_ids"], section.start_vertex_id, section.end_vertex_id]))
        else:
            key_vertices = list(dict.fromkeys([section.start_vertex_id, section.end_vertex_id]))
        invalid_vertices = [item for item in key_vertices if item not in point_map]
        if invalid_vertices:
            raise ValueError(f"冲突生成器产生不存在的折点编号: {invalid_vertices}")

        primary_cause = causes[0]
        confidence = (
            _confidence_for_incidence(float(worst_edge["wave_incidence_deg"]))
            if primary_cause == "contour_deviation"
            else 0.28
        )
        conflict_id = "C01"
        suffix = 1
        while conflict_id in used_ids:
            suffix += 1
            conflict_id = f"C{suffix:02d}"
        used_ids.add(conflict_id)

        if primary_cause == "contour_deviation":
            evidence = (
                f"{worst_edge['vertex_ids'][0]}->{worst_edge['vertex_ids'][1]} "
                f"处波浪入射角 {worst_edge['wave_incidence_deg']:.1f}° 与海岸法向不符；"
                f"草图轮廓与当日波浪方向存在冲突，生成结果不应据此提高置信度。"
            )
            action = (
                f"复核并重描 {worst_edge['vertex_ids'][0]}、{worst_edge['vertex_ids'][1]} "
                f"附近轮廓，核对草图法向与当日波浪入射方向。"
            )
        else:
            evidence = (
                f"潮位归一化值 {(observations.tide_level_m - observations.tide_range_m[0]) / (observations.tide_range_m[1] - observations.tide_range_m[0]):.3f}、"
                f"波浪能量 {observations.wave_energy:.3f} 下，"
                f"{MORPHOLOGY_LABELS.get(section.morphology or '', section.morphology)} "
                f"预期方向为 {expected_trend}（{expected_reason}），"
                f"生成偏移 {evolution.offset_px:.2f}px 却对应 {actual_trend}。"
            )
            action = (
                f"复勘 {section.start_vertex_id} 至 {section.end_vertex_id} "
                f"岸段地貌类别与标注，重点核对 {MORPHOLOGY_LABELS.get(section.morphology or '', section.morphology)}。"
            )

        conflicts.append(
            {
                "conflict_id": conflict_id,
                "segment_id": section.id,
                "segment_start_vertex": section.start_vertex_id,
                "segment_end_vertex": section.end_vertex_id,
                "affected_length_px": round(section.length_px, 6),
                "morphology": section.morphology,
                "morphology_label": MORPHOLOGY_LABELS.get(section.morphology or "", section.morphology),
                "cause": primary_cause,
                "cause_label": CAUSE_LABELS[primary_cause],
                "causes": causes,
                "key_vertex_ids": key_vertices,
                "observation_values": {
                    "tide_level_m": observations.tide_level_m,
                    "tide_range_m": list(observations.tide_range_m),
                    "wave_direction_deg": observations.wave_direction_deg,
                    "wave_energy": observations.wave_energy,
                    "mean_wave_incidence_deg": round(evolution.mean_wave_incidence_deg, 3),
                    "worst_edge_incidence_deg": round(
                        float(worst_edge["wave_incidence_deg"]), 3
                    ),
                },
                "diagnostic_values": {
                    "bad_edge_ratio": round(bad_ratio, 6),
                    "expected_direction": expected_trend,
                    "expected_reason": expected_reason,
                    "actual_direction": actual_trend,
                    "actual_class": evolution.change_class,
                    "actual_class_label": CHANGE_LABELS[evolution.change_class],
                    "offset_px": round(evolution.offset_px, 6),
                    "confidence": round(confidence, 6),
                },
                "evidence": evidence,
                "review_action": action,
            }
        )

    review_items: list[dict[str, Any]] = []
    conflict_by_id = {item["conflict_id"]: item for item in conflicts}
    for review_index, conflict in enumerate(
        sorted(
            conflicts,
            key=lambda item: (-item["affected_length_px"], item["segment_id"], item["conflict_id"]),
        ),
        start=1,
    ):
        review_items.append(
            {
                "review_id": f"R{review_index:02d}",
                "conflict_id": conflict["conflict_id"],
                "segment_id": conflict["segment_id"],
                "key_vertex_ids": list(conflict["key_vertex_ids"]),
                "morphology": conflict["morphology"],
                "morphology_label": conflict["morphology_label"],
                "affected_length_px": conflict["affected_length_px"],
                "cause": conflict["cause"],
                "cause_label": conflict["cause_label"],
                "suggested_action": conflict["review_action"],
                "observation_summary": {
                    "tide_level_m": conflict["observation_values"]["tide_level_m"],
                    "wave_direction_deg": conflict["observation_values"][
                        "wave_direction_deg"
                    ],
                    "wave_energy": conflict["observation_values"]["wave_energy"],
                },
            }
        )

    traceability = validate_traceability(
        parsed, conflicts, review_items, point_map, conflict_by_id
    )
    return conflicts, review_items, traceability


def validate_traceability(
    parsed: SketchParseResult,
    conflicts: list[dict[str, Any]],
    review_items: list[dict[str, Any]],
    point_map: dict[str, Any],
    conflict_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    errors: list[str] = []
    conflict_ids = [str(item.get("conflict_id")) for item in conflicts]
    if len(conflict_ids) != len(set(conflict_ids)):
        errors.append("conflict_id 不唯一")
    section_ids = {section.id: section for section in parsed.sections}
    for conflict in conflicts:
        section_id = conflict.get("segment_id")
        if section_id not in section_ids or not section_ids[section_id].generated:
            errors.append(f"冲突 {conflict.get('conflict_id')} 引用了未生成岸段")
        for vertex_id in conflict.get("key_vertex_ids", []):
            if vertex_id not in point_map:
                errors.append(
                    f"冲突 {conflict.get('conflict_id')} 引用不存在折点 {vertex_id}"
                )
        values = conflict.get("observation_values")
        if not isinstance(values, dict):
            errors.append(f"冲突 {conflict.get('conflict_id')} 缺少观测依据")

    review_ids = {str(item.get("review_id")) for item in review_items}
    if len(review_ids) != len(review_items):
        errors.append("review_id 不唯一")
    for review in review_items:
        conflict_id = str(review.get("conflict_id"))
        if conflict_id not in conflict_by_id:
            errors.append(f"复核项 {review.get('review_id')} 无法回溯到冲突记录")
        for vertex_id in review.get("key_vertex_ids", []):
            if vertex_id not in point_map:
                errors.append(
                    f"复核项 {review.get('review_id')} 引用不存在折点 {vertex_id}"
                )
    sorted_lengths = [float(item["affected_length_px"]) for item in review_items]
    if sorted_lengths != sorted(sorted_lengths, reverse=True):
        errors.append("复核清单未按影响岸段长度降序排列")
    return {
        "valid": not errors,
        "errors": errors,
        "conflict_count": len(conflicts),
        "review_count": len(review_items),
        "all_review_items_trace_to_conflicts": all(
            str(item.get("conflict_id")) in conflict_by_id for item in review_items
        ),
        "all_vertex_ids_exist": not any("不存在折点" in error for error in errors),
    }
