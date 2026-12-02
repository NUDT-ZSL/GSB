from __future__ import annotations

import math

import numpy as np

from .stitching import UnfoldedResult
from .types import AnalysisParameters, SampleData
from .utils import angle_distance, dilate_mask, doubled_vector_mean


def _weighted_direction(
    angles: np.ndarray, weights: np.ndarray
) -> tuple[float, float]:
    direction, coherence = doubled_vector_mean(angles, weights)
    return direction, coherence


def _score_region(
    mask: np.ndarray,
    unfolded: UnfoldedResult,
    parameters: AnalysisParameters,
    mark: dict[str, object],
) -> dict[str, object]:
    direction = unfolded.direction
    raw_confidence = unfolded.confidence
    support_confidence = unfolded.support_confidence
    ring = dilate_mask(mask, 4) & ~mask & ~unfolded.repair_mask
    ring_direction = direction[ring]
    ring_weight = raw_confidence[ring]
    finite_ring = np.isfinite(ring_direction) & (ring_weight > 1.0e-6)
    ring_direction = ring_direction[finite_ring]
    ring_weight = ring_weight[finite_ring]

    interior_direction = direction[mask]
    interior_raw = raw_confidence[mask]
    interior_support = support_confidence[mask]
    finite_interior = np.isfinite(interior_direction)
    interior_direction = interior_direction[finite_interior]
    interior_raw = interior_raw[finite_interior]
    interior_support = interior_support[finite_interior]

    ring_mean, ring_strength = _weighted_direction(ring_direction, ring_weight)
    interior_mean, interior_strength = _weighted_direction(
        interior_direction, interior_support
    )
    raw_deviation = float(
        np.degrees(angle_distance(interior_mean, ring_mean))
    ) if interior_direction.size and ring_direction.size else 180.0
    ring_weight_mean = float(np.mean(ring_weight)) if ring_weight.size else 0.0
    raw_interior_confidence = float(np.mean(interior_raw)) if interior_raw.size else 0.0
    support_interior_confidence = (
        float(np.mean(interior_support)) if interior_support.size else 0.0
    )
    assessment_weights = np.maximum(interior_support, 0.015)
    deviations = angle_distance(interior_direction, ring_mean)
    cosine = float(
        np.sum(assessment_weights * np.cos(2.0 * deviations))
        / max(1.0e-9, np.sum(assessment_weights))
    )
    base_score = 100.0 * max(0.0, min(1.0, 0.5 + 0.5 * cosine))

    confident_pixels = interior_support >= parameters.confidence_threshold
    confident_fraction = (
        float(np.mean(confident_pixels)) if confident_pixels.size else 0.0
    )
    if np.any(confident_pixels):
        confident_deviation = float(
            np.degrees(
                np.mean(angle_distance(interior_direction[confident_pixels], ring_mean))
            )
        )
    else:
        confident_deviation = 90.0
    if np.any(~confident_pixels):
        uncertain_deviation = float(
            np.degrees(
                np.mean(angle_distance(interior_direction[~confident_pixels], ring_mean))
            )
        )
    else:
        uncertain_deviation = 0.0

    evidence = float(
        np.clip(
            0.5 * ring_weight_mean + 0.5 * support_interior_confidence,
            0.0,
            1.0,
        )
    )
    if confident_fraction < 0.22 or ring_weight_mean < parameters.confidence_threshold:
        classification = "low_confidence_uncertain"
    elif confident_deviation > 18.0:
        classification = "direction_conflict"
    else:
        classification = "consistent"
    adjusted_score = float(
        np.clip(
            50.0 + (base_score - 50.0) * (0.35 + 0.65 * evidence),
            0.0,
            100.0,
        )
    )
    result = {
        "repair_id": str(mark["repair_id"]),
        "station_start_m": float(mark["station_start_m"]),
        "station_end_m": float(mark["station_end_m"]),
        "pixel_count": int(mark["pixel_count"]),
        "source_frame_ids": mark["source_frame_ids"],
        "main_direction_deg": float(math.degrees(interior_mean) % 180.0),
        "surrounding_direction_deg": float(math.degrees(ring_mean) % 180.0),
        "direction_deviation_deg": float(raw_deviation),
        "confident_direction_deviation_deg": float(confident_deviation),
        "uncertain_direction_deviation_deg": float(uncertain_deviation),
        "mean_raw_confidence": raw_interior_confidence,
        "mean_support_confidence": support_interior_confidence,
        "surrounding_confidence": ring_weight_mean,
        "confident_pixel_fraction": confident_fraction,
        "low_confidence_fraction": float(1.0 - confident_fraction),
        "direction_coherence_interior": float(interior_strength),
        "direction_coherence_ring": float(ring_strength),
        "evidence_factor": evidence,
        "raw_score": float(base_score),
        "score": float(base_score),
        "confidence_adjusted_score": adjusted_score,
        "classification": classification,
    }
    return result


def score_texture_continuity(
    sample: SampleData,
    unfolded: UnfoldedResult,
    parameters: AnalysisParameters,
    orientation_tolerance_deg: float = 18.0,
) -> dict[str, object]:
    regions = []
    exceed_items = []
    for mark in unfolded.repair_marks:
        mask = unfolded.repair_labels == int(mark["region_label"])
        score = _score_region(mask, unfolded, parameters, mark)
        regions.append(score)
        if score["classification"] == "direction_conflict":
            exceed_items.append(
                {
                    "item_type": "texture_direction_conflict",
                    "severity": "high",
                    "repair_id": score["repair_id"],
                    "station_start_m": score["station_start_m"],
                    "station_end_m": score["station_end_m"],
                    "direction_deviation_deg": score[
                        "confident_direction_deviation_deg"
                    ],
                    "effective_confidence": score["mean_support_confidence"],
                    "score": score["score"],
                    "low_confidence_reason": False,
                }
            )
        elif score["classification"] == "low_confidence_uncertain":
            exceed_items.append(
                {
                    "item_type": "low_confidence_uncertain",
                    "severity": "review",
                    "repair_id": score["repair_id"],
                    "station_start_m": score["station_start_m"],
                    "station_end_m": score["station_end_m"],
                    "direction_deviation_deg": score[
                        "confident_direction_deviation_deg"
                    ],
                    "effective_confidence": score["mean_support_confidence"],
                    "score": score["score"],
                    "low_confidence_reason": True,
                }
            )

    pixel_weights = np.asarray(
        [max(1, int(region["pixel_count"])) for region in regions],
        dtype=np.float64,
    )
    scores = np.asarray([region["score"] for region in regions], dtype=np.float64)
    if regions:
        overall_score = float(np.average(scores, weights=pixel_weights))
        conflict_count = sum(
            region["classification"] == "direction_conflict" for region in regions
        )
        uncertain_count = sum(
            region["classification"] == "low_confidence_uncertain"
            for region in regions
        )
    else:
        overall_score = 100.0
        conflict_count = 0
        uncertain_count = 0
    exceed_items.sort(
        key=lambda item: (
            item["item_type"] != "texture_direction_conflict",
            -float(item["score"]),
            float(item["station_start_m"]),
        )
    )
    return {
        "scoring_method": (
            "Confidence-weighted double-angle mean between each repaired region "
            "and its valid ring; low-support deviations are separated from "
            "confident orientation conflicts."
        ),
        "orientation_tolerance_deg": float(orientation_tolerance_deg),
        "overall_score": overall_score,
        "region_count": len(regions),
        "direction_conflict_count": int(conflict_count),
        "low_confidence_uncertain_count": int(uncertain_count),
        "regions": regions,
        "exceed_items": exceed_items,
    }


def score_station_window(
    unfolded: UnfoldedResult,
    continuity: dict[str, object],
    station_start: float,
    station_end: float,
) -> dict[str, object]:
    low = min(station_start, station_end)
    high = max(station_start, station_end)
    regions = [
        region
        for region in continuity["regions"]
        if float(region["station_end_m"]) >= low
        and float(region["station_start_m"]) <= high
    ]
    if regions:
        weights = np.asarray(
            [max(1, int(region["pixel_count"])) for region in regions],
            dtype=np.float64,
        )
        score = float(
            np.average(
                np.asarray([region["score"] for region in regions], dtype=np.float64),
                weights=weights,
            )
        )
    else:
        score = 100.0
    items = [
        item
        for item in continuity["exceed_items"]
        if float(item["station_end_m"]) >= low
        and float(item["station_start_m"]) <= high
    ]
    return {
        "station_start_m": low,
        "station_end_m": high,
        "score": score,
        "region_count": len(regions),
        "exceed_items": items,
    }
