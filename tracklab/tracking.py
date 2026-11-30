from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import AssociationConfig
from .util import (
    bbox_center,
    clamp01,
    cosine_distance,
    linear_sum_assignment,
    mean_feature,
    normalize,
    scene_diagonal,
)


@dataclass
class TrackState:
    track_id: str
    shot_id: str
    first_frame: int
    last_seen_frame: int
    feature: np.ndarray
    velocity: np.ndarray
    last_center: np.ndarray
    last_bbox: list[float]
    active: bool = True
    reconnected: bool = False
    reconnect_count: int = 0
    evidence: list[dict[str, Any]] = field(default_factory=list)
    termination_events: list[dict[str, Any]] = field(default_factory=list)
    review_reasons: set[str] = field(default_factory=set)
    assigned_frames: set[int] = field(default_factory=set)


def _track_id(shot_id: str, sequence: int) -> str:
    return f"T-{shot_id}-{sequence:04d}"


def _library_assignment(
    feature: np.ndarray,
    subjects: list[dict[str, Any]],
    library_matrix: np.ndarray,
) -> dict[str, Any]:
    if library_matrix.size == 0:
        return {
            "subject_id": None,
            "subject_similarity": 0.0,
            "subject_alternatives": [],
        }
    scores = library_matrix @ normalize(feature)
    ranking = np.argsort(-scores)[:3]
    return {
        "subject_id": subjects[int(ranking[0])]["subject_id"],
        "subject_similarity": round(float(scores[ranking[0]]), 6),
        "subject_alternatives": [
            {
                "subject_id": subjects[int(index)]["subject_id"],
                "similarity": round(float(scores[int(index)]), 6),
            }
            for index in ranking
        ],
    }


def _evidence_record(
    kind: str,
    frame: dict[str, Any],
    candidate: dict[str, Any],
    appearance_distance: float = 0.0,
    motion_residual: float = 0.0,
    motion_residual_px: float = 0.0,
    cost: float = 0.0,
    competition_margin: float = 1.0,
    conflict: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    record = {
        "kind": kind,
        "frame_index": int(frame["frame_index"]),
        "frame_id": frame.get("frame_id"),
        "candidate_id": candidate["candidate_id"],
        "appearance_distance": round(float(appearance_distance), 6),
        "appearance_similarity": round(1.0 - float(appearance_distance), 6),
        "motion_residual": round(float(motion_residual), 6),
        "motion_residual_px": round(float(motion_residual_px), 3),
        "cost": round(float(cost), 6),
        "competition_margin": round(float(competition_margin), 6),
        "appearance_motion_conflict": bool(conflict),
        "bbox": list(candidate["bbox"]),
    }
    if extra:
        record.update(extra)
    return record


def _competition_margin(
    costs: np.ndarray,
    row: int,
    column: int,
) -> float:
    chosen = float(costs[row, column])
    alternatives: list[float] = []
    for other_column in range(costs.shape[1]):
        if other_column == column:
            continue
        value = float(costs[row, other_column])
        if value < 1000:
            alternatives.append(value)
    for other_row in range(costs.shape[0]):
        if other_row == row:
            continue
        value = float(costs[other_row, column])
        if value < 1000:
            alternatives.append(value)
    if not alternatives:
        return 1.0
    second = min(alternatives)
    return clamp01(second - chosen)


def _appearance_motion_conflict(
    track: TrackState,
    candidates: list[dict[str, Any]],
    chosen: dict[str, Any],
    gap: int,
    diagonal: float,
) -> bool:
    if len(candidates) < 2:
        return False
    app_best = min(
        candidates,
        key=lambda candidate: cosine_distance(candidate["feature"], track.feature),
    )
    predicted = track.last_center + track.velocity * max(1, gap)
    motion_best = min(
        candidates,
        key=lambda candidate: float(np.linalg.norm(bbox_center(candidate["bbox"]) - predicted))
        / diagonal,
    )
    return (
        chosen["candidate_id"] != app_best["candidate_id"]
        or app_best["candidate_id"] != motion_best["candidate_id"]
    )


def _terminate_track(track: TrackState, frame_index: int) -> None:
    track.active = False
    track.termination_events.append(
        {
            "frame_index": frame_index,
            "last_seen_frame": track.last_seen_frame,
            "empty_frames": frame_index - track.last_seen_frame,
            "reason": "MAX_MISSING_FRAMES_EXCEEDED",
        }
    )
    track.review_reasons.add("LONG_OCCLUSION")


def _reconnect_candidate(
    candidate: dict[str, Any],
    frame: dict[str, Any],
    tracks: list[TrackState],
    config: AssociationConfig,
    diagonal: float,
) -> tuple[TrackState | None, dict[str, Any] | None]:
    frame_index = int(frame["frame_index"])
    scored: list[tuple[float, TrackState, dict[str, Any]]] = []
    for track in tracks:
        if track.active:
            continue
        gap = frame_index - track.last_seen_frame
        if gap <= config.max_missing_frames or gap > config.reconnect_window_frames:
            continue
        appearance = cosine_distance(candidate["feature"], track.feature)
        predicted = track.last_center + track.velocity * gap
        position_px = float(
            np.linalg.norm(bbox_center(candidate["bbox"]) - predicted)
        )
        position = position_px / diagonal
        if appearance > config.reconnect_appearance_max:
            continue
        if position > config.reconnect_position_max:
            continue
        score = 0.72 * appearance + 0.28 * min(1.0, position / 0.05)
        scored.append(
            (
                score,
                track,
                {
                    "appearance": appearance,
                    "position": position,
                    "position_px": position_px,
                    "gap": gap,
                },
            )
        )
    if not scored:
        return None, None
    scored.sort(key=lambda item: item[0])
    best_score, best_track, best_metrics = scored[0]
    if len(scored) > 1 and scored[1][0] - best_score < config.reconnect_margin:
        return None, None
    return best_track, {
        **best_metrics,
        "score": best_score,
        "runner_up_margin": scored[1][0] - best_score if len(scored) > 1 else 1.0,
    }


def run_intra_shot(
    shot: Any,
    subjects: list[dict[str, Any]],
    library_matrix: np.ndarray,
    config: AssociationConfig,
) -> list[dict[str, Any]]:
    """Associate detections frame-by-frame and return closed track summaries."""

    frames = shot.frames
    diagonal = scene_diagonal(shot.width, shot.height)
    all_tracks: list[TrackState] = []
    active_tracks: list[TrackState] = []
    terminated_tracks: list[TrackState] = []
    sequence = 0

    for frame in frames:
        frame_index = int(frame["frame_index"])
        candidates = list(frame.get("candidates", []))

        for track in list(active_tracks):
            if frame_index - track.last_seen_frame > config.max_missing_frames:
                _terminate_track(track, frame_index)
                active_tracks.remove(track)
                terminated_tracks.append(track)

        assigned_candidates: set[str] = set()
        if active_tracks and candidates:
            costs = np.full((len(active_tracks), len(candidates)), 1_000.0)
            raw_costs = np.zeros_like(costs)
            app_distances = np.zeros_like(costs)
            motion_residuals = np.zeros_like(costs)
            motion_pixels = np.zeros_like(costs)
            for track_index, track in enumerate(active_tracks):
                gap = frame_index - track.last_seen_frame
                predicted = track.last_center + track.velocity * max(1, gap)
                for candidate_index, candidate in enumerate(candidates):
                    appearance = cosine_distance(candidate["feature"], track.feature)
                    position_px = float(
                        np.linalg.norm(bbox_center(candidate["bbox"]) - predicted)
                    )
                    position = position_px / diagonal
                    motion = clamp01(position / 0.038)
                    cost = (
                        config.appearance_weight * min(1.0, appearance)
                        + config.motion_weight * motion
                    )
                    raw_costs[track_index, candidate_index] = cost
                    app_distances[track_index, candidate_index] = appearance
                    motion_residuals[track_index, candidate_index] = position
                    motion_pixels[track_index, candidate_index] = position_px
                    if cost <= config.max_match_cost:
                        costs[track_index, candidate_index] = cost

            assignment = linear_sum_assignment(costs)
            accepted: list[tuple[int, int]] = []
            for track_index, candidate_index in assignment:
                if costs[track_index, candidate_index] >= 1_000:
                    continue
                accepted.append((track_index, candidate_index))

            for track_index, candidate_index in accepted:
                track = active_tracks[track_index]
                candidate = candidates[candidate_index]
                gap = frame_index - track.last_seen_frame
                appearance = float(app_distances[track_index, candidate_index])
                motion = float(motion_residuals[track_index, candidate_index])
                position_px = float(motion_pixels[track_index, candidate_index])
                cost = float(raw_costs[track_index, candidate_index])
                margin = _competition_margin(costs, track_index, candidate_index)
                conflict = _appearance_motion_conflict(
                    track, candidates, candidate, gap, diagonal
                )
                observed_center = bbox_center(candidate["bbox"])
                measured_velocity = (observed_center - track.last_center) / max(1, gap)
                track.velocity = 0.58 * track.velocity + 0.42 * measured_velocity
                speed = float(np.linalg.norm(track.velocity))
                if speed > 90:
                    track.velocity = track.velocity / speed * 90.0
                adaptation = 0.18 if appearance < 0.45 else 0.06
                track.feature = normalize(
                    (1.0 - adaptation) * track.feature
                    + adaptation * normalize(candidate["feature"])
                )
                track.last_center = observed_center
                track.last_bbox = list(candidate["bbox"])
                track.last_seen_frame = frame_index
                track.assigned_frames.add(frame_index)
                track.evidence.append(
                    _evidence_record(
                        "association",
                        frame,
                        candidate,
                        appearance_distance=appearance,
                        motion_residual=motion,
                        motion_residual_px=position_px,
                        cost=cost,
                        competition_margin=margin,
                        conflict=conflict,
                        extra={"gap_frames": gap},
                    )
                )
                assigned_candidates.add(candidate["candidate_id"])

        remaining = [
            candidate
            for candidate in candidates
            if candidate["candidate_id"] not in assigned_candidates
        ]
        for candidate in remaining:
            reconnect_track, reconnect_metrics = _reconnect_candidate(
                candidate, frame, terminated_tracks, config, diagonal
            )
            if reconnect_track is not None and reconnect_metrics is not None:
                track = reconnect_track
                track.active = True
                track.reconnected = True
                track.reconnect_count += 1
                track.review_reasons.add("RECONNECTED_AFTER_OCCLUSION")
                observed_center = bbox_center(candidate["bbox"])
                gap = int(reconnect_metrics["gap"])
                measured_velocity = (
                    observed_center - track.last_center
                ) / max(1, gap)
                track.velocity = 0.55 * track.velocity + 0.45 * measured_velocity
                track.feature = normalize(0.84 * track.feature + 0.16 * normalize(candidate["feature"]))
                track.last_center = observed_center
                track.last_bbox = list(candidate["bbox"])
                track.last_seen_frame = frame_index
                track.assigned_frames.add(frame_index)
                track.evidence.append(
                    _evidence_record(
                        "reconnect",
                        frame,
                        candidate,
                        appearance_distance=reconnect_metrics["appearance"],
                        motion_residual=reconnect_metrics["position"],
                        motion_residual_px=reconnect_metrics["position_px"],
                        cost=reconnect_metrics["score"],
                        competition_margin=reconnect_metrics["runner_up_margin"],
                        extra={
                            "gap_frames": gap,
                            "reconnect_threshold": config.reconnect_appearance_max,
                        },
                    )
                )
                terminated_tracks.remove(track)
                active_tracks.append(track)
                assigned_candidates.add(candidate["candidate_id"])
                continue

            sequence += 1
            track = TrackState(
                track_id=_track_id(shot.shot_id, sequence),
                shot_id=shot.shot_id,
                first_frame=frame_index,
                last_seen_frame=frame_index,
                feature=normalize(candidate["feature"]),
                velocity=np.zeros(2, dtype=float),
                last_center=bbox_center(candidate["bbox"]),
                last_bbox=list(candidate["bbox"]),
            )
            track.assigned_frames.add(frame_index)
            track.evidence.append(_evidence_record("birth", frame, candidate))
            all_tracks.append(track)
            active_tracks.append(track)

    for track in active_tracks:
        track.active = False
    for track in terminated_tracks:
        track.active = False

    results = [
        _summarize_track(track, shot, subjects, library_matrix, config)
        for track in sorted(all_tracks, key=lambda item: (item.first_frame, item.track_id))
    ]
    return results


def _summarize_track(
    track: TrackState,
    shot: Any,
    subjects: list[dict[str, Any]],
    library_matrix: np.ndarray,
    config: AssociationConfig,
) -> dict[str, Any]:
    association_evidence = [
        item for item in track.evidence if item["kind"] in {"association", "reconnect"}
    ]
    appearance_values = [
        float(item["appearance_distance"]) for item in association_evidence
    ]
    motion_values = [float(item["motion_residual"]) for item in association_evidence]
    margins = [float(item["competition_margin"]) for item in association_evidence]
    mean_appearance = float(np.mean(appearance_values)) if appearance_values else 0.7
    mean_motion = float(np.mean(motion_values)) if motion_values else 0.04
    mean_margin = float(np.mean(margins)) if margins else 0.0
    span = track.last_seen_frame - track.first_frame + 1
    matched_count = len(track.assigned_frames)
    missed_count = max(0, span - matched_count)
    occlusion_ratio = missed_count / max(1, span)
    appearance_consistency = math.exp(-mean_appearance / 0.25)
    motion_continuity = math.exp(-mean_motion / 0.018)
    occlusion_score = clamp01(1.0 - occlusion_ratio)
    competition_score = clamp01(mean_margin / 0.16)
    confidence = (
        0.36 * appearance_consistency
        + 0.26 * motion_continuity
        + 0.20 * occlusion_score
        + 0.18 * competition_score
    )
    if track.reconnected:
        confidence *= 0.92
    confidence = clamp01(confidence)
    review_reasons = set(track.review_reasons)
    if confidence < config.track_review_threshold:
        review_reasons.add("LOW_CONFIDENCE")
    if occlusion_ratio >= 0.20:
        review_reasons.add("OCCLUDED_OR_MISSED_DETECTIONS")
    assigned_candidate_ids = {
        str(evidence["candidate_id"]) for evidence in track.evidence
    }
    features: list[list[float]] = []
    for frame in shot.frames:
        if frame["frame_index"] not in track.assigned_frames:
            continue
        for candidate in frame["candidates"]:
            if candidate["candidate_id"] in assigned_candidate_ids:
                features.append(candidate["feature"])
    mean_vector = mean_feature(features)
    if not mean_vector:
        mean_vector = track.feature.tolist()
    assignment = _library_assignment(normalize(mean_vector), subjects, library_matrix)
    confidence_label = "high" if confidence >= 0.8 else "medium" if confidence >= config.track_review_threshold else "low"
    return {
        "track_id": track.track_id,
        "shot_id": track.shot_id,
        "start_frame": track.first_frame,
        "end_frame": track.last_seen_frame,
        "frame_count": matched_count,
        "span_frames": span,
        "missing_frames": missed_count,
        "occlusion_ratio": round(occlusion_ratio, 6),
        "subject_id": assignment["subject_id"],
        "subject_similarity": assignment["subject_similarity"],
        "subject_alternatives": assignment["subject_alternatives"],
        "mean_feature": [round(float(value), 6) for value in mean_vector],
        "confidence": round(confidence, 6),
        "confidence_label": confidence_label,
        "needs_review": bool(review_reasons),
        "review_reasons": sorted(review_reasons),
        "reconnected": track.reconnected,
        "reconnect_count": track.reconnect_count,
        "termination_events": track.termination_events,
        "metrics": {
            "appearance_consistency": round(appearance_consistency, 6),
            "motion_continuity": round(motion_continuity, 6),
            "occlusion_score": round(occlusion_score, 6),
            "competition_score": round(competition_score, 6),
            "mean_appearance_distance": round(mean_appearance, 6),
            "mean_motion_residual": round(mean_motion, 6),
            "mean_competition_margin": round(mean_margin, 6),
        },
        "evidence": track.evidence,
        "evidence_summary": (
            f"外观一致度 {appearance_consistency:.2f}；运动连续度 {motion_continuity:.2f}；"
            f"遮挡比例 {occlusion_ratio:.0%}；匹配竞争余量 {mean_margin:.3f}"
        ),
    }

