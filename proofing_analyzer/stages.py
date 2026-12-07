"""Temporal rules for proofing stage labelling, confidence and conflict review."""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .config import StageConfig

STAGE_ORDER = {
    "not_proofed": 0,
    "proofing": 1,
    "complete": 2,
    "overproof": 3,
}
STAGE_NAMES_ZH = {
    "not_proofed": "未醒发",
    "proofing": "醒发中",
    "complete": "完成",
    "overproof": "过发",
}


def _clip01(value: float) -> float:
    return float(min(1.0, max(0.0, value)))


def _linear_slope(rows: Sequence[dict[str, Any]], key: str) -> float:
    if len(rows) < 2:
        return 0.0
    times = np.asarray([row["relative_s"] for row in rows], dtype=float)
    values = np.asarray([row[key] for row in rows], dtype=float)
    if times.size < 2 or float(times.max() - times.min()) <= 1e-9:
        return 0.0
    centered_times = times - times.mean()
    denominator = float((centered_times * centered_times).sum())
    if denominator <= 1e-12:
        return 0.0
    return float((centered_times * (values - values.mean())).sum() / denominator)


def _median(rows: Sequence[dict[str, Any]], key: str, default: float = 0.0) -> float:
    if not rows:
        return default
    return float(np.median([float(row[key]) for row in rows]))


def _find_growth_onset(
    rows: Sequence[dict[str, Any]], config: StageConfig
) -> int | None:
    threshold = max(0.0006, config.not_proofed_area * 0.08)
    for index, row in enumerate(rows):
        area_onset = (
            row["area_ratio"] >= threshold
            and row["bbox_expansion_rate"] >= 0.0
            and row["mask_pixels"] >= 20
        )
        surface_onset = float(row["wet_reflection_score"]) >= 0.55
        if area_onset or surface_onset:
            lookahead = rows[index : index + 3]
            stable_area = (
                len(lookahead) == 1
                or float(np.median([item["area_ratio"] for item in lookahead])) >= threshold
            )
            stable_surface = (
                surface_onset
                and float(np.median([item["wet_reflection_score"] for item in lookahead]))
                >= 0.42
            )
            if stable_area or stable_surface:
                return index
    return None


def _evidence_snapshot(
    rows: Sequence[dict[str, Any]],
    index: int,
    config: StageConfig,
    include_trend: bool = True,
) -> dict[str, Any]:
    row = rows[index]
    start = max(0, index - config.trend_window + 1)
    window = rows[start : index + 1]
    previous_start = max(0, index - config.trend_window * 2)
    previous_end = max(previous_start, index - config.trend_window // 2)
    baseline = rows[previous_start:previous_end]
    roughness = float(row["texture_roughness"])
    baseline_roughness = _median(baseline, "texture_roughness", roughness)
    roughness_delta = roughness - baseline_roughness
    dry_score = float(row["dry_crack_score"])
    baseline_dry = _median(baseline, "dry_crack_score", dry_score)
    dry_delta = dry_score - baseline_dry
    evidence = {
        "area_ratio": round(float(row["area_ratio"]), 6),
        "bbox_expansion_rate": round(float(row["bbox_expansion_rate"]), 6),
        "bbox_growth_px_s": round(float(row["bbox_growth_px_s"]), 3),
        "texture_roughness": round(roughness, 6),
        "roughness_delta": round(roughness_delta, 6),
        "dry_crack_score": round(dry_score, 6),
        "crack_score_delta": round(dry_delta, 6),
        "wet_reflection_score": round(float(row["wet_reflection_score"]), 6),
        "collapse_score": round(float(row["collapse_score"]), 6),
        "edge_fragmentation": round(float(row["edge_fragmentation"]), 6),
        "primary_surface_state": row["primary_surface_state"],
    }
    if include_trend:
        evidence["area_slope_per_s"] = round(_linear_slope(window, "area_ratio"), 9)
        evidence["bbox_rate_slope_per_s2"] = round(
            _linear_slope(window, "bbox_expansion_rate"), 9
        )
        evidence["roughness_slope_per_s"] = round(
            _linear_slope(window, "texture_roughness"), 9
        )
    return evidence


def classify_stages(
    rows: list[dict[str, Any]], config: StageConfig
) -> tuple[list[dict[str, Any]], list[str]]:
    """Assign a stage/confidence to every row and return global classification notes."""

    notes: list[str] = []
    if not rows:
        return rows, notes
    onset = _find_growth_onset(rows, config)
    if onset is None:
        notes.append("未找到稳定的变化起始点；整段按未醒发处理")

    labels: list[str] = []
    confidences: list[float] = []
    stage_scores_by_row: list[dict[str, float]] = []

    for index, row in enumerate(rows):
        area = float(row["area_ratio"])
        bbox_rate = float(row["bbox_expansion_rate"])
        roughness = float(row["texture_roughness"])
        dry_score = float(row["dry_crack_score"])
        collapse = float(row["collapse_score"])
        start = max(0, index - config.trend_window + 1)
        window = rows[start : index + 1]
        previous_start = max(0, index - config.trend_window * 2)
        previous_end = max(previous_start, index - config.trend_window // 2)
        previous_rows = rows[previous_start:previous_end]
        baseline_roughness = _median(previous_rows, "texture_roughness", roughness)
        baseline_dry = _median(previous_rows, "dry_crack_score", dry_score)
        roughness_rise = roughness - baseline_roughness
        crack_rise = dry_score - baseline_dry
        area_slope = _linear_slope(window, "area_ratio")
        next_rows = rows[index + 1 : index + 4]
        next_area_delta = (
            max(float(item["area_ratio"]) for item in next_rows) - area
            if next_rows
            else 0.0
        )
        future_bbox_flat = (
            all(
                abs(float(item["bbox_expansion_rate"])) <= config.stable_bbox_rate
                for item in next_rows
            )
            if next_rows
            else True
        )
        previous_area_delta = (
            area - min(float(item["area_ratio"]) for item in previous_rows)
            if previous_rows
            else 0.0
        )
        stall = abs(bbox_rate) <= config.stable_bbox_rate and abs(area_slope) <= 0.00012
        shape_collapse = bbox_rate <= config.collapse_bbox_rate
        area_decline = previous_area_delta < -0.0015
        texture_rise = roughness_rise >= config.roughness_rise or dry_score >= config.crack_cutoff

        over_evidence = 0.0
        if area >= config.overproof_area:
            over_evidence = max(
                _clip01(-bbox_rate / max(abs(config.collapse_bbox_rate), 1e-9)),
                _clip01(roughness_rise / max(config.roughness_rise, 1e-9)),
                _clip01(crack_rise / 0.05),
            )
            if dry_score >= config.crack_cutoff and roughness_rise >= 0.35 * config.roughness_rise:
                over_evidence = max(over_evidence, 0.58)
        if shape_collapse:
            over_evidence = max(over_evidence, 0.55)
        if area_decline:
            over_evidence = max(over_evidence, 0.45)
        if stall and texture_rise:
            over_evidence = max(over_evidence, 0.62)

        area_complete_like = area >= config.complete_area
        stable_shape = (
            (abs(bbox_rate) <= config.stable_bbox_rate or future_bbox_flat)
            and next_area_delta <= 0.0025
            and not area_decline
        )
        quiet_surface = roughness_rise < config.roughness_rise * 0.60 and dry_score < config.crack_cutoff
        complete_evidence = 0.0
        if area_complete_like and stable_shape and quiet_surface:
            complete_evidence = 0.62 + 0.20 * _clip01(
                (area - config.complete_area) / max(config.complete_area, 1e-9)
            )
            complete_evidence += 0.10 * _clip01(1.0 - abs(bbox_rate) / config.stable_bbox_rate)

        proofs = max(0.0, area_slope) * 900.0
        proofing_evidence = _clip01(
            0.35 * _clip01(area / max(config.complete_area, 1e-9))
            + 0.40 * _clip01(proofs)
            + 0.25 * _clip01(bbox_rate / max(config.growth_bbox_rate, 1e-9))
        )
        not_proofed_evidence = _clip01(
            1.0 - area / max(config.not_proofed_area, 1e-9)
        )

        if over_evidence >= 0.42 and area >= max(config.overproof_area, config.not_proofed_area):
            stage = "overproof"
            confidence = _clip01(0.52 + 0.42 * over_evidence)
        elif complete_evidence >= 0.60:
            stage = "complete"
            confidence = _clip01(complete_evidence)
        elif (
            onset is not None
            and index >= onset
            and (
                area >= config.proofing_area
                or proofing_evidence >= 0.22
                or float(row["wet_reflection_score"]) >= 0.45
            )
        ):
            stage = "proofing"
            confidence = _clip01(
                0.48
                + 0.36 * proofing_evidence
                + 0.12 * _clip01(area / max(config.complete_area, 1e-9))
            )
        else:
            stage = "not_proofed"
            confidence = _clip01(0.56 + 0.38 * not_proofed_evidence)

        if index > 0 and STAGE_ORDER[stage] < STAGE_ORDER[labels[-1]]:
            stage = labels[-1]
            confidence = min(confidence, 0.55)
        labels.append(stage)
        confidences.append(confidence)
        denominator = max(
            over_evidence + complete_evidence + proofing_evidence + not_proofed_evidence,
            1e-9,
        )
        stage_scores_by_row.append(
            {
                "not_proofed": round(not_proofed_evidence / denominator, 6),
                "proofing": round(proofing_evidence / denominator, 6),
                "complete": round(complete_evidence / denominator, 6),
                "overproof": round(over_evidence / denominator, 6),
            }
        )

    for index, row in enumerate(rows):
        stage = labels[index]
        confidence = confidences[index]
        start = max(0, index - config.trend_window + 1)
        window = rows[start : index + 1]
        previous_start = max(0, index - config.trend_window * 2)
        previous_end = max(previous_start, index - config.trend_window // 2)
        previous_rows = rows[previous_start:previous_end]
        roughness = float(row["texture_roughness"])
        baseline_roughness = _median(previous_rows, "texture_roughness", roughness)
        roughness_rise = roughness - baseline_roughness
        area = float(row["area_ratio"])
        bbox_rate = float(row["bbox_expansion_rate"])
        dry_score = float(row["dry_crack_score"])
        wet_score = float(row["wet_reflection_score"])
        collapse_score = float(row["collapse_score"])
        stall = (
            abs(bbox_rate) <= config.stable_bbox_rate
            and abs(_linear_slope(window, "area_ratio")) <= 0.00012
        )

        conflicts: list[str] = []
        if confidence < config.confidence_cutoff:
            conflicts.append("low_confidence")
        if stall and roughness_rise >= config.roughness_rise:
            conflicts.append("area_stalled_but_roughness_rising")
        if area >= config.complete_area and bbox_rate <= config.collapse_bbox_rate:
            conflicts.append("area_high_but_contour_shrinking")
        if dry_score >= 0.32 and wet_score >= 0.32:
            conflicts.append("dry_crack_and_wet_reflection_coexist")
        if (
            collapse_score >= 0.60
            and float(row["wrinkle_energy"]) >= 0.72
            and float(row["reflection_fraction"]) >= 0.10
        ):
            conflicts.append("collapse_texture_mixed_with_gloss")
        if stage == "complete" and (roughness_rise >= config.roughness_rise * 0.55 or dry_score >= config.crack_cutoff):
            conflicts.append("complete_label_conflicts_with_surface_texture")
        if stage == "not_proofed" and bbox_rate >= config.growth_bbox_rate:
            conflicts.append("not_proofed_label_conflicts_with_contour_growth")
        if stage == "overproof" and area < config.overproof_area:
            conflicts.append("overproof_label_conflicts_with_low_area")

        review_reasons: list[dict[str, Any]] = []
        if "low_confidence" in conflicts:
            review_reasons.append(
                {
                    "feature": "confidence",
                    "value": round(confidence, 6),
                    "threshold": config.confidence_cutoff,
                }
            )
        if "area_stalled_but_roughness_rising" in conflicts:
            review_reasons.append(
                {
                    "feature": "area_stall_vs_roughness_rise",
                    "area_ratio": round(area, 6),
                    "bbox_expansion_rate": round(bbox_rate, 6),
                    "roughness": round(roughness, 6),
                    "roughness_delta": round(roughness_rise, 6),
                }
            )
        if "area_high_but_contour_shrinking" in conflicts:
            review_reasons.append(
                {
                    "feature": "area_vs_bbox_diffusion",
                    "area_ratio": round(area, 6),
                    "bbox_expansion_rate": round(bbox_rate, 6),
                }
            )
        if "dry_crack_and_wet_reflection_coexist" in conflicts:
            review_reasons.append(
                {
                    "feature": "crack_reflection_ambiguity",
                    "dry_crack_score": round(dry_score, 6),
                    "wet_reflection_score": round(wet_score, 6),
                    "direction_coherence": row["texture_direction_coherence"],
                }
            )
        if "collapse_texture_mixed_with_gloss" in conflicts:
            review_reasons.append(
                {
                    "feature": "collapse_vs_reflection",
                    "collapse_score": round(collapse_score, 6),
                    "reflection_fraction": row["reflection_fraction"],
                }
            )
        if "complete_label_conflicts_with_surface_texture" in conflicts:
            review_reasons.append(
                {
                    "feature": "complete_vs_surface_texture",
                    "roughness_delta": round(roughness_rise, 6),
                    "dry_crack_score": round(dry_score, 6),
                }
            )
        if "not_proofed_label_conflicts_with_contour_growth" in conflicts:
            review_reasons.append(
                {
                    "feature": "not_proofed_vs_bbox_growth",
                    "bbox_expansion_rate": round(bbox_rate, 6),
                }
            )
        if "overproof_label_conflicts_with_low_area" in conflicts:
            review_reasons.append(
                {
                    "feature": "overproof_vs_area",
                    "area_ratio": round(area, 6),
                }
            )

        row["stage"] = stage
        row["stage_zh"] = STAGE_NAMES_ZH[stage]
        row["stage_confidence"] = round(confidence, 6)
        row["stage_scores"] = stage_scores_by_row[index]
        row["conflict_features"] = conflicts
        row["review_reasons"] = review_reasons
        row["needs_review"] = bool(conflicts and (confidence < config.confidence_cutoff or review_reasons))
        row["stage_evidence"] = _evidence_snapshot(rows, index, config)

    return rows, notes


def build_stage_segments(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not rows:
        return []
    segments: list[dict[str, Any]] = []
    start = 0
    for index in range(1, len(rows) + 1):
        if index == len(rows) or rows[index]["stage"] != rows[start]["stage"]:
            segment_rows = rows[start:index]
            segments.append(
                {
                    "stage": rows[start]["stage"],
                    "stage_zh": rows[start]["stage_zh"],
                    "start_frame_index": rows[start]["frame_index"],
                    "end_frame_index": rows[index - 1]["frame_index"],
                    "start_timestamp": rows[start]["timestamp"],
                    "end_timestamp": rows[index - 1]["timestamp"],
                    "frame_count": len(segment_rows),
                    "mean_confidence": round(
                        float(np.mean([item["stage_confidence"] for item in segment_rows])),
                        6,
                    ),
                }
            )
            start = index
    return segments


def build_transitions(rows: list[dict[str, Any]], config: StageConfig) -> list[dict[str, Any]]:
    transitions: list[dict[str, Any]] = []
    for index in range(1, len(rows)):
        previous = rows[index - 1]
        current = rows[index]
        if current["stage"] == previous["stage"]:
            continue
        from_stage = previous["stage"]
        to_stage = current["stage"]
        if to_stage == "overproof":
            condition = "overproof"
        elif to_stage == "proofing":
            condition = "underproof_onset"
        elif to_stage == "complete":
            condition = "proofing_complete"
        else:
            condition = "stage_transition"
        evidence = current["stage_evidence"]
        insufficient = (
            current["stage_confidence"] < config.confidence_cutoff
            or len(current["conflict_features"]) >= 2
        )
        transitions.append(
            {
                "from_stage": from_stage,
                "to_stage": to_stage,
                "condition": condition,
                "frame_index": current["frame_index"],
                "grid_index": current["grid_index"],
                "timestamp": current["timestamp"],
                "confidence": current["stage_confidence"],
                "evidence": evidence,
                "insufficient_evidence": bool(insufficient),
                "insufficient_reasons": current["conflict_features"],
                "review_window": {
                    "start_timestamp": rows[max(0, index - config.review_window_frames)][
                        "timestamp"
                    ],
                    "end_timestamp": rows[
                        min(len(rows) - 1, index + config.review_window_frames)
                    ]["timestamp"],
                },
            }
        )
    return transitions


def build_reviews(rows: list[dict[str, Any]], config: StageConfig) -> list[dict[str, Any]]:
    reviews: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        if not row["needs_review"]:
            continue
        reviews.append(
            {
                "frame_index": row["frame_index"],
                "grid_index": row["grid_index"],
                "timestamp": row["timestamp"],
                "stage": row["stage"],
                "stage_zh": row["stage_zh"],
                "confidence": row["stage_confidence"],
                "conflict_features": row["conflict_features"],
                "evidence": row["review_reasons"],
                "suggested_manual_window": {
                    "start_timestamp": rows[max(0, index - config.review_window_frames)][
                        "timestamp"
                    ],
                    "end_timestamp": rows[
                        min(len(rows) - 1, index + config.review_window_frames)
                    ]["timestamp"],
                },
                "compare_with": [
                    "温湿度记录",
                    "相邻帧变化面积与轮廓扩散",
                    "表面纹理方向一致性",
                ],
            }
        )
    return reviews
