from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import AssociationConfig
from .util import clamp01, cosine_similarity, linear_sum_assignment


def _time_gap(source_boundary: dict[str, Any], target_boundary: dict[str, Any]) -> float:
    return float(target_boundary["start_time"]) - float(source_boundary["end_time"])


def _time_score(gap: float, config: AssociationConfig) -> float:
    return math.exp(-max(0.0, gap) / max(0.1, config.cross_time_falloff))


def _pair_score(
    source: dict[str, Any],
    target: dict[str, Any],
    gap: float,
    config: AssociationConfig,
) -> dict[str, Any]:
    similarity = cosine_similarity(source["mean_feature"], target["mean_feature"])
    label_match = source.get("subject_id") == target.get("subject_id")
    label_score = 1.0 if label_match else 0.0
    time_score = _time_score(gap, config)
    combined = 0.72 * similarity + 0.18 * label_score + 0.10 * time_score
    return {
        "similarity": similarity,
        "label_match": label_match,
        "label_score": label_score,
        "time_score": time_score,
        "combined_score": combined,
    }


def build_cross_links(
    dataset: Any,
    tracks: Iterable[dict[str, Any]],
    config: AssociationConfig,
    shot_pairs: set[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    by_shot: dict[str, list[dict[str, Any]]] = {}
    for track in tracks:
        by_shot.setdefault(str(track["shot_id"]), []).append(track)
    for values in by_shot.values():
        values.sort(key=lambda item: item["track_id"])

    boundaries = {
        str(boundary["shot_id"]): boundary for boundary in dataset.boundaries
    }
    shot_ids = sorted(
        dataset.shots,
        key=lambda shot_id: (int(boundaries[shot_id]["order"]), shot_id),
    )
    links: list[dict[str, Any]] = []
    for source_index, source_shot in enumerate(shot_ids):
        for target_shot in shot_ids[source_index + 1 :]:
            pair_key = (source_shot, target_shot)
            if shot_pairs is not None and pair_key not in shot_pairs:
                continue
            source_tracks = by_shot.get(source_shot, [])
            target_tracks = by_shot.get(target_shot, [])
            if not source_tracks or not target_tracks:
                continue
            gap = _time_gap(boundaries[source_shot], boundaries[target_shot])
            if gap < -0.5 or gap > config.cross_max_time_gap:
                continue
            scores = np.full(
                (len(source_tracks), len(target_tracks)), 1_000.0, dtype=float
            )
            metrics: dict[tuple[int, int], dict[str, Any]] = {}
            for source_row, source_track in enumerate(source_tracks):
                for target_column, target_track in enumerate(target_tracks):
                    detail = _pair_score(source_track, target_track, gap, config)
                    metrics[(source_row, target_column)] = detail
                    if (
                        detail["similarity"] >= config.cross_min_similarity
                        and detail["combined_score"] >= config.cross_min_score
                    ):
                        scores[source_row, target_column] = 1.0 - detail["combined_score"]
            for source_row, target_column in linear_sum_assignment(scores):
                if scores[source_row, target_column] >= 1_000:
                    continue
                source_track = source_tracks[source_row]
                target_track = target_tracks[target_column]
                detail = metrics[(source_row, target_column)]
                all_alternatives = sorted(
                    (
                        (
                            metrics[(source_row, column)],
                            target_tracks[column],
                        )
                        for column in range(len(target_tracks))
                    ),
                    key=lambda item: item[0]["combined_score"],
                    reverse=True,
                )
                top_score = all_alternatives[0][0]["combined_score"]
                runner_up = (
                    all_alternatives[1][0]["combined_score"]
                    if len(all_alternatives) > 1
                    else 0.0
                )
                margin = clamp01(top_score - runner_up) if len(all_alternatives) > 1 else 1.0
                top_similarity = all_alternatives[0][0]["similarity"]
                second_similarity = (
                    all_alternatives[1][0]["similarity"]
                    if len(all_alternatives) > 1
                    else 0.0
                )
                appearance_margin = clamp01(top_similarity - second_similarity)
                alternatives = [
                    {
                        "target_track_id": alternative_track["track_id"],
                        "target_subject_id": alternative_track.get("subject_id"),
                        "similarity": round(alternative["similarity"], 6),
                        "combined_score": round(alternative["combined_score"], 6),
                        "time_gap_seconds": round(max(0.0, gap), 6),
                    }
                    for alternative, alternative_track in all_alternatives[:3]
                ]
                confidence = _cross_confidence(
                    detail,
                    appearance_margin,
                    source_track,
                    target_track,
                )
                review_reasons: list[str] = []
                if confidence < config.cross_review_threshold:
                    review_reasons.append("LOW_CONFIDENCE")
                if (
                    config.cross_min_similarity
                    <= detail["similarity"]
                    <= config.cross_high_similarity
                ):
                    review_reasons.append("APPEARANCE_BOUNDARY_INTERVAL")
                if (
                    appearance_margin < config.ambiguity_margin
                    and len(alternatives) > 1
                ):
                    review_reasons.append("AMBIGUOUS_CANDIDATE_ASSOCIATION")
                needs_review = bool(review_reasons)
                link = {
                    "link_id": f"X-{source_track['track_id']}--{target_track['track_id']}",
                    "source_track_id": source_track["track_id"],
                    "target_track_id": target_track["track_id"],
                    "source_shot_id": source_shot,
                    "target_shot_id": target_shot,
                    "source_subject_id": source_track.get("subject_id"),
                    "target_subject_id": target_track.get("subject_id"),
                    "similarity": round(detail["similarity"], 6),
                    "combined_score": round(detail["combined_score"], 6),
                    "confidence": round(confidence, 6),
                    "confidence_label": (
                        "high"
                        if confidence >= 0.90
                        else "medium"
                        if confidence >= config.cross_review_threshold
                        else "low"
                    ),
                    "time_gap_seconds": round(max(0.0, gap), 6),
                    "time_score": round(detail["time_score"], 6),
                    "competition_margin": round(margin, 6),
                    "appearance_competition_margin": round(appearance_margin, 6),
                    "needs_review": needs_review,
                    "review_reasons": review_reasons,
                    "status": "pending_review" if needs_review else "auto",
                    "manual": False,
                    "manual_decision_id": None,
                    "candidate_associations": alternatives,
                    "evidence_summary": (
                        f"外观相似度 {detail['similarity']:.3f}；时间差 {max(0.0, gap):.3f}s；"
                        f"综合分 {detail['combined_score']:.3f}；外观候选余量 "
                        f"{appearance_margin:.3f}"
                    ),
                    "evidence": {
                        "appearance_similarity": round(detail["similarity"], 6),
                        "subject_label_match": detail["label_match"],
                        "time_gap_seconds": round(max(0.0, gap), 6),
                        "time_score": round(detail["time_score"], 6),
                        "combined_score": round(detail["combined_score"], 6),
                        "runner_up_margin": round(margin, 6),
                        "appearance_runner_up_margin": round(appearance_margin, 6),
                        "source_track_confidence": source_track.get("confidence"),
                        "target_track_confidence": target_track.get("confidence"),
                        "source_occlusion_ratio": source_track.get("occlusion_ratio"),
                        "target_occlusion_ratio": target_track.get("occlusion_ratio"),
                    },
                }
                links.append(link)
    links.sort(
        key=lambda item: (
            item["source_shot_id"],
            item["source_track_id"],
            item["target_shot_id"],
            -item["confidence"],
        )
    )
    return links


def _cross_confidence(
    detail: dict[str, Any],
    appearance_margin: float,
    source_track: dict[str, Any],
    target_track: dict[str, Any],
) -> float:
    appearance_score = clamp01((detail["similarity"] - 0.45) / 0.55)
    competition_score = clamp01(appearance_margin / 0.15)
    track_average = (
        float(source_track.get("confidence", 0.0))
        + float(target_track.get("confidence", 0.0))
    ) / 2.0
    confidence = (
        0.36 * appearance_score
        + 0.18 * detail["label_score"]
        + 0.14 * detail["time_score"]
        + 0.18 * competition_score
        + 0.14 * track_average
    )
    ambiguity_penalty = 0.18 * clamp01(1.0 - appearance_margin / 0.12)
    confidence -= ambiguity_penalty
    return clamp01(confidence)

