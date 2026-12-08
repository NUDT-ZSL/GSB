from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from dental_morph.common import (
    LOW_CONFIDENCE_THRESHOLD,
    exponential_weight,
    mean_or_zero,
    stable_float,
    stable_point,
)
from dental_morph.matching import build_source_match_statistics


CLASSIFICATION_THRESHOLDS = {
    "auto_max_coverage_gap": 0.20,
    "auto_min_confidence": 0.72,
    "auto_max_prediction_residual": 0.15,
    "remold_min_coverage_gap": 0.55,
    "remold_max_confidence": 0.45,
    "remold_max_prediction_residual": 0.35,
    "minimum_source_views": 2,
}


def _group_tooth_boxes(
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
) -> dict[tuple[str, str], dict[str, float]]:
    boxes: dict[tuple[str, str], dict[str, float]] = {}
    for view_id, grouped in view_features.items():
        for feature in grouped.get("outer", []):
            key = (view_id, feature["tooth_id"])
            bucket = boxes.get(key)
            if bucket is None:
                boxes[key] = {
                    "min_x": feature["arch_x"],
                    "max_x": feature["arch_x"],
                    "min_y": feature["arch_y"],
                    "max_y": feature["arch_y"],
                }
            else:
                bucket["min_x"] = min(bucket["min_x"], feature["arch_x"])
                bucket["max_x"] = max(bucket["max_x"], feature["arch_x"])
                bucket["min_y"] = min(bucket["min_y"], feature["arch_y"])
                bucket["max_y"] = max(bucket["max_y"], feature["arch_y"])
    for bucket in boxes.values():
        bucket["center_x"] = (bucket["min_x"] + bucket["max_x"]) / 2.0
        bucket["height"] = max(1.0, bucket["max_y"] - bucket["min_y"])
        bucket["width"] = max(1.0, bucket["max_x"] - bucket["min_x"])
    return boxes


def _source_proximal_samples(
    layout: dict[str, Any],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    boxes: dict[tuple[str, str], dict[str, float]],
    match_statistics: dict[tuple[str, str, str], dict[str, Any]],
    target_site: dict[str, Any],
    normalization_grid: np.ndarray,
) -> tuple[dict[str, list[dict[str, Any]]], list[float]]:
    source_slots = [
        slot
        for slot in layout["slots"]
        if slot["tooth_type"] == target_site["tooth_type"]
        and slot["tooth_id"] != target_site["tooth_id"]
    ]
    source_tooth_ids = {slot["tooth_id"] for slot in source_slots}
    all_curvature = []
    for grouped in view_features.values():
        for feature in grouped.get("proximal", []):
            if feature["tooth_id"] in source_tooth_ids:
                all_curvature.append(abs(feature["curvature"]))
    curvature_prior = float(np.median(all_curvature)) if all_curvature else 0.01
    minimum_source_width = float(layout["nominal_half_width"]) * 1.25
    minimum_source_height = 190.0
    samples_by_side: dict[str, list[dict[str, Any]]] = {"left": [], "right": []}
    for side in ("left", "right"):
        sequence_by_view_tooth: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for view_id, grouped in view_features.items():
            for feature in grouped.get("proximal", []):
                if feature["tooth_id"] not in source_tooth_ids or feature["side"] != side:
                    continue
                statistics = match_statistics.get((view_id, feature["tooth_id"], side))
                if statistics is None or statistics["match_count"] < 1:
                    continue
                key = (view_id, feature["tooth_id"])
                sequence_by_view_tooth.setdefault(key, []).append(feature)
        for (view_id, tooth_id), sequence in sorted(sequence_by_view_tooth.items()):
            sequence.sort(key=lambda item: item["sequence_index"])
            box = boxes.get((view_id, tooth_id))
            source_slot = slot_by_index_by_id(layout, tooth_id)
            if (
                box is None
                or len(sequence) < 3
                or box["width"] < minimum_source_width
                or box["height"] < minimum_source_height
                or abs(box["center_x"] - float(source_slot["center_x"])) > 8.0
            ):
                continue
            statistics = match_statistics[(view_id, tooth_id, side)]
            source_center_x = float(source_slot["center_x"])
            y_normalized = np.asarray(
                [(feature["arch_y"] - box["min_y"]) / box["height"] for feature in sequence],
                dtype=float,
            )
            source_half_width = max(1.0, box["width"] / 2.0)
            x_offset = np.asarray(
                [(feature["arch_x"] - source_center_x) / source_half_width for feature in sequence],
                dtype=float,
            )
            order = np.argsort(y_normalized)
            interpolated = np.interp(normalization_grid, y_normalized[order], x_offset[order])
            local_curvature = float(np.mean([abs(feature["curvature"]) for feature in sequence]))
            prior_weight = exponential_weight(abs(local_curvature - curvature_prior), scale=0.15)
            match_weight = float(statistics["match_weight"])
            extraction_confidence = float(np.mean([feature["confidence"] for feature in sequence]))
            weight = max(1e-8, match_weight * prior_weight * extraction_confidence)
            samples_by_side[side].append(
                {
                    "source_view_id": view_id,
                    "source_tooth_id": tooth_id,
                    "side": side,
                    "match_weight": stable_float(match_weight, 6),
                    "curvature_prior_weight": stable_float(prior_weight, 6),
                    "extraction_confidence": stable_float(extraction_confidence, 6),
                    "weight": stable_float(weight, 8),
                    "match_residual": statistics["representative_residual"],
                    "normalized_profile": interpolated,
                    "source_box": box,
                    "local_curvature": stable_float(local_curvature, 6),
                }
            )
    return samples_by_side, [curvature_prior]


def slot_by_index_by_id(layout: dict[str, Any], tooth_id: str) -> dict[str, Any]:
    for slot in layout["slots"]:
        if slot["tooth_id"] == tooth_id:
            return slot
    raise KeyError(tooth_id)


def _predicted_contact_points(
    layout: dict[str, Any],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    boxes: dict[tuple[str, str], dict[str, float]],
    match_statistics: dict[tuple[str, str, str], dict[str, Any]],
    source_tooth_ids: set[str],
    target_center_x: float,
    target_bottom_y: float,
    target_height: float,
    target_width: float,
) -> list[dict[str, Any]]:
    minimum_source_width = float(layout["nominal_half_width"]) * 1.25
    minimum_source_height = 190.0
    groups: dict[str, list[dict[str, Any]]] = {"negative": [], "positive": []}
    for view_id, grouped in view_features.items():
        for feature in grouped.get("contact", []):
            tooth_id = feature["tooth_id"]
            if tooth_id not in source_tooth_ids:
                continue
            box = boxes.get((view_id, tooth_id))
            source_slot = slot_by_index_by_id(layout, tooth_id)
            if (
                box is None
                or box["width"] < minimum_source_width
                or box["height"] < minimum_source_height
                or abs(box["center_x"] - float(source_slot["center_x"])) > 8.0
            ):
                continue
            local_offset = feature["arch_x"] - float(source_slot["center_x"])
            related_statistics = [
                statistics
                for side in ("left", "right")
                if (statistics := match_statistics.get((view_id, tooth_id, side))) is not None
            ]
            match_weight = mean_or_zero([statistics["match_weight"] for statistics in related_statistics]) or 0.45
            group_name = "negative" if local_offset < 0 else "positive"
            groups[group_name].append(
                {
                    "dx": local_offset / box["width"],
                    "dy_from_bottom": (feature["arch_y"] - box["max_y"]) / box["height"],
                    "weight": match_weight * feature["confidence"],
                    "source_view_id": view_id,
                    "source_tooth_id": tooth_id,
                }
            )
    predictions = []
    for group_name, samples in groups.items():
        if not samples:
            continue
        weights = np.asarray([sample["weight"] for sample in samples], dtype=float)
        weights = weights / max(1e-12, float(np.sum(weights)))
        dx = float(np.dot(weights, [sample["dx"] for sample in samples]))
        dy_from_bottom = float(np.dot(weights, [sample["dy_from_bottom"] for sample in samples]))
        predicted_x = target_center_x + dx * target_width
        predicted_y = target_bottom_y + dy_from_bottom * target_height
        predictions.append(
            {
                "arch_x": stable_float(predicted_x),
                "arch_y": stable_float(predicted_y),
                "cluster": group_name,
                "weight": stable_float(float(np.sum([sample["weight"] for sample in samples])), 6),
                "source_view_ids": sorted({sample["source_view_id"] for sample in samples}),
                "source_tooth_ids": sorted({sample["source_tooth_id"] for sample in samples}),
                "source_count": len(samples),
            }
        )
    return predictions


def predict_site(
    layout: dict[str, Any],
    site: dict[str, Any],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    matches: Sequence[dict[str, Any]],
    match_statistics: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    normalization_grid = np.linspace(0.06, 0.94, 21)
    boxes = _group_tooth_boxes(view_features)
    target_slot = slot_by_index_by_id(layout, site["tooth_id"])
    source_slots = [
        slot
        for slot in layout["slots"]
        if slot["tooth_type"] == site["tooth_type"] and slot["tooth_id"] != site["tooth_id"]
    ]
    source_tooth_ids = {slot["tooth_id"] for slot in source_slots}
    samples_by_side, curvature_prior = _source_proximal_samples(
        layout,
        view_features,
        boxes,
        match_statistics,
        site,
        normalization_grid,
    )
    all_source_boxes = [
        boxes[(view_id, tooth_id)]
        for view_id, tooth_id in boxes
        if tooth_id in source_tooth_ids
    ]
    neighbor_groups: dict[str, list[dict[str, float]]] = {}
    for (view_id, tooth_id), box in boxes.items():
        if tooth_id not in set(site["adjacent_tooth_ids"]):
            continue
        if box["width"] < float(layout["nominal_half_width"]) * 1.25 or box["height"] < 190.0:
            continue
        neighbor_groups.setdefault(tooth_id, []).append(box)
    per_neighbor_frames = [
        {
            "top": float(np.median([box["min_y"] for box in group])),
            "bottom": float(np.median([box["max_y"] for box in group])),
        }
        for group in neighbor_groups.values()
    ]
    vertical_boxes = all_source_boxes
    if per_neighbor_frames:
        target_top_y = float(np.median([frame["top"] for frame in per_neighbor_frames]))
        target_bottom_y = float(max(frame["bottom"] for frame in per_neighbor_frames))
    elif vertical_boxes:
        target_top_y = float(np.median([box["min_y"] for box in vertical_boxes]))
        target_bottom_y = float(np.median([box["max_y"] for box in vertical_boxes]))
    else:
        target_top_y, target_bottom_y = layout.get("nominal_crown_y", [132.0, 414.0])
    if all_source_boxes:
        target_width = float(np.median([box["width"] for box in all_source_boxes]))
        target_half_width = target_width / 2.0
    else:
        target_width = float(layout["nominal_half_width"]) * 2.0
        target_half_width = float(layout["nominal_half_width"])
    target_height = max(1.0, float(target_bottom_y) - float(target_top_y))
    target_center_x = float(target_slot["center_x"])
    predicted_boundaries: dict[str, list[list[float]]] = {}
    used_samples: list[dict[str, Any]] = []
    dispersion_values: list[float] = []
    for side in ("left", "right"):
        samples = samples_by_side.get(side, [])
        if not samples:
            continue
        weights = np.asarray([sample["weight"] for sample in samples], dtype=float)
        weights = weights / max(1e-12, float(np.sum(weights)))
        profiles = np.vstack([sample["normalized_profile"] for sample in samples])
        predicted_profile = weights @ profiles
        dispersion = float(
            np.sqrt(
                np.sum(
                    weights[:, None] * (profiles - predicted_profile[None, :]) ** 2
                )
            )
        )
        dispersion_values.append(dispersion)
        y_values = target_top_y + normalization_grid * target_height
        x_values = target_center_x + predicted_profile * target_half_width
        predicted_boundaries[side] = [
            stable_point([x_values[index], y_values[index]])
            for index in range(len(y_values))
        ]
        for sample_index, sample in enumerate(samples):
            sample_without_profile = {
                key: value for key, value in sample.items() if key not in {"normalized_profile", "source_box"}
            }
            sample_without_profile["normalized_weight"] = stable_float(float(weights[sample_index]), 8)
            used_samples.append(sample_without_profile)
    predicted_contacts = _predicted_contact_points(
        layout,
        view_features,
        boxes,
        match_statistics,
        source_tooth_ids,
        target_center_x,
        target_bottom_y,
        target_height,
        target_width,
    )
    source_view_ids = sorted({sample["source_view_id"] for sample in used_samples})
    source_tooth_ids_used = sorted({sample["source_tooth_id"] for sample in used_samples})
    source_count = len(used_samples)
    view_weights: dict[str, float] = {}
    for sample in used_samples:
        view_weights[sample["source_view_id"]] = (
            view_weights.get(sample["source_view_id"], 0.0) + sample["normalized_weight"]
        )
    total_view_weight = sum(view_weights.values())
    if total_view_weight > 0:
        for view_id in view_weights:
            view_weights[view_id] /= total_view_weight
    match_residuals = [float(sample["match_residual"]) for sample in used_samples]
    mean_match_residual = mean_or_zero(match_residuals)
    prediction_residual = 0.72 * (mean_or_zero(dispersion_values)) + 0.28 * mean_match_residual
    coverage_score = max(0.0, 1.0 - float(site["coverage_gap_ratio"]))
    match_score = math.exp(-mean_match_residual / 0.20)
    consistency_score = math.exp(-4.0 * mean_or_zero(dispersion_values))
    source_score = min(1.0, len(source_view_ids) / 3.0)
    confidence = 0.62 * coverage_score + 0.14 * match_score + 0.12 * consistency_score + 0.12 * source_score
    source_shortfall = source_count < 2 or len(source_view_ids) < 2
    if source_shortfall:
        confidence = min(confidence, 0.30)
    low_confidence = confidence < LOW_CONFIDENCE_THRESHOLD or source_shortfall
    return {
        "site_id": site["site_id"],
        "tooth_id": site["tooth_id"],
        "tooth_type": site["tooth_type"],
        "predicted_boundaries": predicted_boundaries,
        "predicted_contacts": predicted_contacts,
        "confidence": stable_float(confidence, 6),
        "low_confidence": bool(low_confidence),
        "prediction_residual": stable_float(prediction_residual, 6),
        "mean_match_residual": stable_float(mean_match_residual, 6),
        "curvature_prior": stable_float(curvature_prior[0], 6),
        "source_sample_count": source_count,
        "source_view_count": len(source_view_ids),
        "source_view_ids": source_view_ids,
        "source_tooth_ids": source_tooth_ids_used,
        "source_view_weights": {
            view_id: stable_float(weight, 8)
            for view_id, weight in sorted(view_weights.items())
        },
        "sources": sorted(
            used_samples,
            key=lambda sample: (
                sample["side"],
                sample["source_view_id"],
                sample["source_tooth_id"],
            ),
        ),
        "source_shortfall": bool(source_shortfall),
        "target_frame": {
            "center_x": stable_float(target_center_x),
            "top_y": stable_float(target_top_y),
            "bottom_y": stable_float(target_bottom_y),
        },
    }


def classify_site(site: dict[str, Any], prediction: dict[str, Any]) -> dict[str, Any]:
    gap_ratio = float(site["coverage_gap_ratio"])
    confidence = float(prediction["confidence"])
    residual = float(prediction["prediction_residual"])
    source_views = int(prediction["source_view_count"])
    source_samples = int(prediction["source_sample_count"])
    thresholds = CLASSIFICATION_THRESHOLDS
    if (
        gap_ratio <= thresholds["auto_max_coverage_gap"]
        and confidence >= thresholds["auto_min_confidence"]
        and residual <= thresholds["auto_max_prediction_residual"]
        and source_views >= thresholds["minimum_source_views"]
        and source_samples >= thresholds["minimum_source_views"]
    ):
        category = "auto_complete"
        category_label = "可自动补全"
        rationale = "覆盖率缺口低、预测残差低且至少两个视角源样本一致。"
    elif (
        gap_ratio >= thresholds["remold_min_coverage_gap"]
        or confidence < thresholds["remold_max_confidence"]
        or residual > thresholds["remold_max_prediction_residual"]
        or source_views < thresholds["minimum_source_views"]
        or source_samples < thresholds["minimum_source_views"]
    ):
        category = "remold_required"
        category_label = "必须重新取模"
        reasons = []
        if gap_ratio >= thresholds["remold_min_coverage_gap"]:
            reasons.append(f"覆盖率缺口 {gap_ratio:.3f} ≥ {thresholds['remold_min_coverage_gap']:.3f}")
        if confidence < thresholds["remold_max_confidence"]:
            reasons.append(f"置信度 {confidence:.3f} < {thresholds['remold_max_confidence']:.3f}")
        if residual > thresholds["remold_max_prediction_residual"]:
            reasons.append(f"预测残差 {residual:.3f} > {thresholds['remold_max_prediction_residual']:.3f}")
        if source_views < thresholds["minimum_source_views"] or source_samples < thresholds["minimum_source_views"]:
            reasons.append("有效同类源视角不足两个")
        rationale = "；".join(reasons) + "。"
    else:
        category = "manual_inpaint"
        category_label = "需人工补画"
        rationale = "存在可见缺口或置信度未达自动补全门槛，但仍有足够邻接视角支撑人工复核。"
    supporting_residuals = {
        view_id: stable_float(
            mean_or_zero(
                [
                    source["match_residual"]
                    for source in prediction["sources"]
                    if source["source_view_id"] == view_id
                ]
            ),
            6,
        )
        for view_id in prediction["source_view_ids"]
    }
    return {
        "site_id": site["site_id"],
        "tooth_id": site["tooth_id"],
        "category": category,
        "category_label": category_label,
        "confidence": prediction["confidence"],
        "coverage_gap_ratio": site["coverage_gap_ratio"],
        "prediction_residual": prediction["prediction_residual"],
        "source_view_count": source_views,
        "source_sample_count": source_samples,
        "supporting_view_ids": prediction["source_view_ids"],
        "source_view_weights": prediction["source_view_weights"],
        "supporting_match_residuals": supporting_residuals,
        "rationale": rationale,
        "thresholds": thresholds,
        "exclusive_category": True,
    }


def predict_and_classify_sites(
    layout: dict[str, Any],
    sites: Sequence[dict[str, Any]],
    view_features: dict[str, dict[str, list[dict[str, Any]]]],
    matches: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    match_statistics = build_source_match_statistics(matches)
    predictions = []
    recommendations = []
    for site in sites:
        prediction = predict_site(layout, site, view_features, matches, match_statistics)
        recommendation = classify_site(site, prediction)
        predictions.append(prediction)
        recommendations.append(recommendation)
    return predictions, recommendations
