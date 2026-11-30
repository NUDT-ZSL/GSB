"""Recomputable cross-shot character and color consistency metrics."""

from __future__ import annotations

from itertools import combinations
from typing import Any

import numpy as np
from PIL import Image

from .image_utils import (
    circular_hue_distance,
    color_histogram,
    dominant_tone,
    histogram_distance,
)


CHARACTER_REFERENCE_REGION = (0.25, 0.16, 0.50, 0.68)
CHARACTER_FRAME_REGION = (0.28, 0.20, 0.44, 0.52)


def _character_metrics(
    shots: list[dict[str, Any]],
    frame_images: dict[int, Image.Image],
    reference_images: dict[int, Image.Image],
    bins: int,
    threshold: float,
) -> dict[str, Any]:
    metrics: dict[int, dict[str, Any]] = {}
    for shot in shots:
        ordinal = shot["ordinal"]
        if ordinal not in frame_images:
            continue
        frame = frame_images[ordinal]
        reference = reference_images.get(ordinal)
        character_bbox = (
            tuple(shot["character_bbox"]) if shot.get("character_bbox") else None
        )
        if character_bbox is None:
            bbox = None
        else:
            x, y, width, height = character_bbox
            bbox = (
                x + CHARACTER_FRAME_REGION[0] * width,
                y + CHARACTER_FRAME_REGION[1] * height,
                CHARACTER_FRAME_REGION[2] * width,
                CHARACTER_FRAME_REGION[3] * height,
            )
        frame_histogram = color_histogram(frame, bbox=bbox, bins=bins)
        reference_histogram = (
            color_histogram(
                reference, bbox=CHARACTER_REFERENCE_REGION, bins=bins
            )
            if reference is not None
            else np.zeros(bins * bins * bins, dtype=np.float64)
        )
        reference_distance = histogram_distance(
            frame_histogram, reference_histogram
        )
        metrics[ordinal] = {
            "ordinal": ordinal,
            "shot_id": shot["shot_id"],
            "shot_number": shot["shot_number"],
            "character": shot.get("character") or None,
            "reference_kind": shot.get("reference_kind"),
            "degraded": bool(shot.get("degraded")),
            "reference_distance": reference_distance,
            "histogram_bins": bins,
            "frame_character_bbox": shot.get("character_bbox"),
            "frame_feature_region_normalized_bbox": (
                list(bbox) if bbox is not None else None
            ),
            "_frame_histogram": frame_histogram,
            "_reference_histogram": reference_histogram,
        }

    roles: dict[str, dict[str, Any]] = {}
    all_pairs: list[dict[str, Any]] = []
    for character in sorted(
        {
            metric["character"]
            for metric in metrics.values()
            if metric["character"]
        }
    ):
        role_ordinals = sorted(
            metric["ordinal"]
            for metric in metrics.values()
            if metric["character"] == character
        )
        role_pairs: list[dict[str, Any]] = []
        for first_ordinal, second_ordinal in combinations(role_ordinals, 2):
            first = metrics[first_ordinal]
            second = metrics[second_ordinal]
            frame_distance = histogram_distance(
                first["_frame_histogram"], second["_frame_histogram"]
            )
            reference_distance = histogram_distance(
                first["_reference_histogram"], second["_reference_histogram"]
            )
            combined = round(
                0.72 * frame_distance + 0.28 * reference_distance, 8
            )
            pair = {
                "shot_a": first["shot_id"],
                "shot_b": second["shot_id"],
                "shot_a_ordinal": first_ordinal,
                "shot_b_ordinal": second_ordinal,
                "frame_region_histogram_distance": frame_distance,
                "reference_feature_region_histogram_distance": reference_distance,
                "combined_distance": combined,
                "threshold": threshold,
                "violates": combined > threshold,
            }
            role_pairs.append(pair)
            all_pairs.append({**pair, "character": character})

        reference_distances = [
            metrics[ordinal]["reference_distance"] for ordinal in role_ordinals
        ]
        pair_distances = [pair["combined_distance"] for pair in role_pairs]
        aggregate_distance = (
            round(float(np.mean(pair_distances)), 8) if pair_distances else 0.0
        )
        violating_pairs = [pair for pair in role_pairs if pair["violates"]]
        role_pass = not violating_pairs
        roles[character] = {
            "character": character,
            "shots": role_ordinals,
            "shot_ids": [metrics[ordinal]["shot_id"] for ordinal in role_ordinals],
            "reference_distance_mean": round(
                float(np.mean(reference_distances)), 8
            ),
            "reference_distance_max": round(
                float(np.max(reference_distances)), 8
            ),
            "reference_distance_diagnostic_only": True,
            "cross_shot_pair_evaluable": bool(role_pairs),
            "pair_distance_mean": round(
                float(np.mean(pair_distances)), 8
            ) if pair_distances else None,
            "aggregate_distance": aggregate_distance,
            "score": round(max(0.0, 100.0 * (1.0 - min(aggregate_distance, 1.0))), 4),
            "threshold": threshold,
            "pairs": role_pairs,
            "violating_pairs": violating_pairs,
            "pass": bool(role_pass),
        }

    per_shot: list[dict[str, Any]] = []
    for ordinal, metric in sorted(metrics.items()):
        peers = [
            pair
            for pair in all_pairs
            if metric["character"]
            and pair["character"] == metric["character"]
            and ordinal
            in (pair["shot_a_ordinal"], pair["shot_b_ordinal"])
        ]
        peer_distances = [
            pair["combined_distance"] for pair in peers
        ]
        aggregate_distance = (
            float(np.mean(peer_distances)) if peer_distances else 0.0
        )
        per_shot.append(
            {
                "ordinal": ordinal,
                "shot_id": metric["shot_id"],
                "shot_number": metric["shot_number"],
                "character": metric["character"],
                "reference_kind": metric["reference_kind"],
                "degraded": metric["degraded"],
                "reference_feature_region_histogram_distance": metric[
                    "reference_distance"
                ],
                "frame_feature_region_normalized_bbox": metric[
                    "frame_feature_region_normalized_bbox"
                ],
                "peer_combined_distances": [
                    round(float(value), 8) for value in peer_distances
                ],
                "aggregate_distance": round(float(aggregate_distance), 8),
                "score": round(
                    max(0.0, 100.0 * (1.0 - min(aggregate_distance, 1.0))),
                    4,
                ),
                "threshold": threshold,
                "pass": aggregate_distance <= threshold,
            }
        )

    role_passes = [role["pass"] for role in roles.values()]
    overall_pass = all(role_passes) if role_passes else True
    overall_score = (
        round(float(np.mean([role["score"] for role in roles.values()])), 4)
        if roles
        else 100.0
    )
    return {
        "metric": "same_character_cross_shot_histogram_l1",
        "reference_feature_region_normalized_bbox": list(
            CHARACTER_REFERENCE_REGION
        ),
        "frame_feature_region_normalized_bbox_within_character_box": list(
            CHARACTER_FRAME_REGION
        ),
        "histogram_bins_per_channel": bins,
        "threshold": threshold,
        "roles": roles,
        "per_shot": per_shot,
        "violating_pairs": [
            pair for pair in all_pairs if pair["violates"]
        ],
        "overall_score": overall_score,
        "pass": bool(overall_pass),
    }


def _tone_metrics(
    shots: list[dict[str, Any]],
    frame_images: dict[int, Image.Image],
    target_hue: float,
    adjacent_threshold: float,
    variance_threshold: float,
) -> dict[str, Any]:
    tone_shots: list[dict[str, Any]] = []
    for shot in shots:
        ordinal = shot["ordinal"]
        if ordinal not in frame_images:
            continue
        tone = dominant_tone(frame_images[ordinal])
        hue = tone["hue_deg"]
        target_distance = (
            circular_hue_distance(hue, target_hue) if hue is not None else None
        )
        tone_shots.append(
            {
                "ordinal": ordinal,
                "shot_id": shot["shot_id"],
                "shot_number": shot["shot_number"],
                "dominant_hue_deg": hue,
                "dominant_rgb": tone["rgb"],
                "target_hue_deg": target_hue,
                "target_hue_distance_deg": round(float(target_distance), 4)
                if target_distance is not None
                else None,
            }
        )

    adjacent_pairs: list[dict[str, Any]] = []
    for first, second in zip(tone_shots, tone_shots[1:]):
        first_hue = first["dominant_hue_deg"]
        second_hue = second["dominant_hue_deg"]
        distance = (
            circular_hue_distance(first_hue, second_hue)
            if first_hue is not None and second_hue is not None
            else None
        )
        pair = {
            "shot_a": first["shot_id"],
            "shot_b": second["shot_id"],
            "shot_a_ordinal": first["ordinal"],
            "shot_b_ordinal": second["ordinal"],
            "hue_distance_deg": round(float(distance), 4)
            if distance is not None
            else None,
            "threshold_deg": adjacent_threshold,
            "violates": distance is not None and distance > adjacent_threshold,
        }
        adjacent_pairs.append(pair)

    hues = [
        shot["dominant_hue_deg"]
        for shot in tone_shots
        if shot["dominant_hue_deg"] is not None
    ]
    if hues:
        radians = np.deg2rad(np.asarray(hues, dtype=np.float64))
        resultant_length = float(
            np.hypot(np.sin(radians).mean(), np.cos(radians).mean())
        )
        circular_variance = 1.0 - resultant_length
        hue_variance = float(np.var(np.asarray(hues, dtype=np.float64)))
    else:
        circular_variance = 0.0
        hue_variance = 0.0

    per_shot: list[dict[str, Any]] = []
    for index, shot in enumerate(tone_shots):
        neighbor_distances = []
        if index > 0 and adjacent_pairs[index - 1]["hue_distance_deg"] is not None:
            neighbor_distances.append(adjacent_pairs[index - 1]["hue_distance_deg"])
        if index < len(adjacent_pairs) and adjacent_pairs[index]["hue_distance_deg"] is not None:
            neighbor_distances.append(adjacent_pairs[index]["hue_distance_deg"])
        target_distance = shot["target_hue_distance_deg"] or 0.0
        neighbor_mean = float(np.mean(neighbor_distances)) if neighbor_distances else 0.0
        weighted_deviation = 0.45 * target_distance + 0.55 * neighbor_mean
        per_shot.append(
            {
                **shot,
                "neighbor_hue_distances_deg": [
                    round(float(value), 4) for value in neighbor_distances
                ],
                "score": round(
                    max(0.0, 100.0 * (1.0 - weighted_deviation / 180.0)), 4
                ),
                "pass": target_distance <= adjacent_threshold
                and neighbor_mean <= adjacent_threshold,
            }
        )

    violating_pairs = [pair for pair in adjacent_pairs if pair["violates"]]
    tone_pass = (
        not violating_pairs and hue_variance <= variance_threshold
    )
    overall_score = (
        round(float(np.mean([shot["score"] for shot in per_shot])), 4)
        if per_shot
        else 100.0
    )
    return {
        "metric": "adjacent_dominant_hue_distance_and_segment_variance",
        "adjacent_threshold_deg": adjacent_threshold,
        "segment_hue_variance_threshold_deg2": variance_threshold,
        "per_shot": per_shot,
        "adjacent_pairs": adjacent_pairs,
        "violating_pairs": violating_pairs,
        "segment": {
            "shot_count": len(tone_shots),
            "dominant_hues_deg": [round(float(value), 4) for value in hues],
            "hue_variance_deg2": round(float(hue_variance), 4),
            "hue_std_deg": round(float(np.sqrt(hue_variance)), 4),
            "circular_variance_0_to_1": round(float(circular_variance), 6),
            "pass": bool(tone_pass),
        },
        "overall_score": overall_score,
        "pass": bool(tone_pass),
    }


def compute_consistency(
    shots: list[dict[str, Any]],
    frame_images: dict[int, Image.Image],
    reference_images: dict[int, Image.Image],
    config: dict[str, Any],
) -> dict[str, Any]:
    consistency_config = config["consistency"]
    bins = int(consistency_config["histogram_bins"])
    character = _character_metrics(
        shots,
        frame_images,
        reference_images,
        bins,
        float(consistency_config["character_distance_max"]),
    )
    tone = _tone_metrics(
        shots,
        frame_images,
        float(config["style"]["target_hue_deg"]),
        float(consistency_config["adjacent_hue_distance_max_deg"]),
        float(consistency_config["segment_hue_variance_max_deg2"]),
    )
    result = {
        "character": character,
        "tone": tone,
    }
    return {
        **result,
        "pass": bool(character["pass"] and tone["pass"]),
        "summary": {
            "character_pass": character["pass"],
            "character_score": character["overall_score"],
            "character_violating_pair_count": len(character["violating_pairs"]),
            "tone_pass": tone["pass"],
            "tone_score": tone["overall_score"],
            "tone_violating_pair_count": len(tone["violating_pairs"]),
            "segment_hue_variance_deg2": tone["segment"]["hue_variance_deg2"],
        },
    }
