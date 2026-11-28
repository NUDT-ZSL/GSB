from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import AnalysisConfig
from .features import FeatureCache, MetricTable


@dataclass
class Candidate:
    frame: int
    metric: float
    threshold: float
    confidence: float
    excess: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame,
            "metric": self.metric,
            "threshold": self.threshold,
            "confidence": self.confidence,
            "excess": self.excess,
        }


@dataclass
class BoundaryAnalysis:
    threshold: np.ndarray
    baseline: np.ndarray
    mad: np.ndarray
    raw_candidates: list[Candidate]
    suppressed_candidates: list[dict[str, Any]]
    candidates_after_suppression: list[Candidate]
    rejected_candidates: list[dict[str, Any]]
    boundaries_after_rejection: list[int]
    boundaries_after_merge: list[int]
    merge_report: dict[str, Any]

    def boundary_records(
        self,
        metrics: MetricTable,
        features: FeatureCache,
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for boundary in self.boundaries_after_merge:
            confidence = 1.0
            excess = float(metrics.combined[boundary] - self.threshold[boundary])
            if boundary < len(self.threshold):
                scale = max(0.015, float(self.mad[boundary] * 1.4826))
                confidence = _confidence(excess, scale)
            records.append(
                {
                    "frame": int(boundary),
                    "previous_frame": int(boundary - 1),
                    "metric": float(metrics.combined[boundary]),
                    "threshold": float(self.threshold[boundary]),
                    "confidence": float(confidence),
                    "excess": excess,
                    "components": {
                        "hist_distance": float(features.hist_distance[boundary]),
                        "hist_l1": float(features.hist_l1[boundary]),
                        "edge_density_current": float(features.edge_density[boundary]),
                        "edge_density_previous": float(
                            features.edge_density[boundary - 1]
                        ),
                        "edge_change": float(features.edge_change[boundary]),
                        "motion_residual": float(features.motion_residual[boundary]),
                        "motion_vx": float(features.motion_vx[boundary]),
                        "motion_vy": float(features.motion_vy[boundary]),
                        "motion_shear": float(features.motion_shear[boundary]),
                        "lane_shift": float(features.lane_shift[boundary]),
                    },
                    "trace": f"metrics.csv#frame={boundary}",
                }
            )
        return records


def _confidence(excess: float, scale: float) -> float:
    if excess <= 0:
        return 0.0
    return float(1.0 - np.exp(-excess / max(scale, 1e-6)))


def _rolling_median_mad(values: np.ndarray, window: int) -> tuple[np.ndarray, np.ndarray]:
    count = values.shape[0]
    baseline = np.empty(count, dtype=np.float64)
    mad = np.empty(count, dtype=np.float64)
    half = window // 2
    for index in range(count):
        left = max(0, index - half)
        right = min(count, index + half + 1)
        local = values[left:right]
        median = float(np.median(local))
        baseline[index] = median
        mad[index] = float(np.median(np.abs(local - median)))
    return baseline, mad


def _angle_degrees(vx: float, vy: float) -> float:
    return float(np.degrees(np.arctan2(vy, vx)))


def _angle_difference(first: float, second: float) -> float:
    difference = abs(first - second) % 360.0
    return float(min(difference, 360.0 - difference))


def _local_vector(
    features: FeatureCache, start: int, end: int
) -> tuple[float, float, float]:
    start = max(1, start)
    end = min(features.frame_count, end)
    if end <= start:
        return 0.0, 0.0, 0.0
    vx = float(np.median(features.motion_vx[start:end]))
    vy = float(np.median(features.motion_vy[start:end]))
    residual = float(np.median(features.motion_residual[start:end]))
    return vx, vy, residual


def _is_motion_continuous(
    left: tuple[float, float, float],
    right: tuple[float, float, float],
    config: AnalysisConfig,
) -> tuple[bool, float, float]:
    left_magnitude = float(np.hypot(left[0], left[1]))
    right_magnitude = float(np.hypot(right[0], right[1]))
    if left_magnitude < 0.20 or right_magnitude < 0.20:
        angle = 0.0 if left_magnitude < 0.20 and right_magnitude < 0.20 else 180.0
    else:
        angle = _angle_difference(
            _angle_degrees(left[0], left[1]),
            _angle_degrees(right[0], right[1]),
        )
    low_residual = (
        left[2] <= config.motion_continuity_residual
        and right[2] <= config.motion_continuity_residual
    )
    return angle <= 48.0 and low_residual, angle, max(left[2], right[2])


def detect_candidates(
    metrics: MetricTable, config: AnalysisConfig
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    list[Candidate],
    list[dict[str, Any]],
    list[Candidate],
]:
    combined = metrics.combined
    baseline, mad = _rolling_median_mad(combined, config.threshold_window)
    scale = 1.4826 * mad
    threshold = baseline + config.threshold_multiplier * scale + config.threshold_floor

    raw: list[Candidate] = []
    radius = config.candidate_peak_window
    for index in range(1, len(combined)):
        if combined[index] < threshold[index]:
            continue
        left = max(1, index - radius)
        right = min(len(combined), index + radius + 1)
        local = combined[left:right]
        if combined[index] < np.max(local):
            continue
        if index > 1 and combined[index] == combined[index - 1]:
            continue
        excess = float(combined[index] - threshold[index])
        raw.append(
            Candidate(
                frame=index,
                metric=float(combined[index]),
                threshold=float(threshold[index]),
                confidence=_confidence(excess, max(0.015, float(scale[index]))),
                excess=excess,
            )
        )

    accepted: list[Candidate] = []
    suppressed: list[dict[str, Any]] = []
    for candidate in sorted(raw, key=lambda item: (-item.metric, item.frame)):
        conflict = next(
            (
                existing
                for existing in accepted
                if abs(existing.frame - candidate.frame) < config.min_shot_length
            ),
            None,
        )
        if conflict is None:
            accepted.append(candidate)
            continue
        record = candidate.to_dict()
        record.update(
            {
                "reason": "shorter_than_min_shot_length",
                "conflicts_with_frame": conflict.frame,
                "distance": abs(conflict.frame - candidate.frame),
                "min_shot_length": config.min_shot_length,
            }
        )
        suppressed.append(record)

    accepted.sort(key=lambda item: item.frame)
    suppressed.sort(key=lambda item: item["frame"])
    return threshold, baseline, mad, raw, suppressed, accepted


def reject_false_cuts(
    candidates: list[Candidate],
    features: FeatureCache,
    config: AnalysisConfig,
) -> tuple[list[dict[str, Any]], list[int]]:
    rejected: list[dict[str, Any]] = []
    kept: list[int] = []
    window = config.local_motion_window

    for candidate in candidates:
        frame = candidate.frame
        left = _local_vector(features, frame - window, frame - 1)
        right = _local_vector(features, frame + 1, frame + window + 1)
        _, angle, local_residual = _is_motion_continuous(left, right, config)
        record = candidate.to_dict()
        record["local_motion"] = {
            "left_vx": left[0],
            "left_vy": left[1],
            "right_vx": right[0],
            "right_vy": right[1],
            "direction_change_degrees": angle,
            "max_local_residual": local_residual,
        }

        reason: str | None = None
        if (
            features.hist_distance[frame] < config.false_cut_hist_max
            and angle >= config.direction_flip_degrees
        ):
            reason = "motion_direction_flip_with_nearly_unchanged_histogram"

        if reason is not None:
            record["reason"] = reason
            rejected.append(record)
        else:
            kept.append(frame)
    return rejected, kept


def apply_timestamp_gap_rejections(
    kept: list[int],
    features: FeatureCache,
    timestamps: np.ndarray,
    config: AnalysisConfig,
) -> tuple[list[dict[str, Any]], list[int]]:
    if timestamps.shape[0] != features.frame_count:
        raise ValueError("timestamps and feature cache have different lengths")
    count = timestamps.shape[0]
    dt = np.diff(timestamps, prepend=timestamps[0] - config.timestamp_gap_factor * 0.001)
    positive = dt[dt > 0]
    median_dt = float(np.median(positive)) if positive.size else 0.0
    rejected: list[dict[str, Any]] = []
    final: list[int] = []
    window = config.local_motion_window

    for frame in kept:
        left = _local_vector(features, frame - window, frame - 1)
        right = _local_vector(features, frame + 1, frame + window + 1)
        continuous, angle, local_residual = _is_motion_continuous(left, right, config)
        gap_ratio = float(dt[frame] / median_dt) if median_dt > 0 else 0.0
        is_gap = gap_ratio >= config.timestamp_gap_factor
        hist_small = features.hist_distance[frame] < config.false_cut_hist_max * 1.8
        if is_gap and continuous and hist_small:
            rejected.append(
                {
                    "frame": int(frame),
                    "reason": "timestamp_gap_with_continuous_local_motion",
                    "timestamp_gap_seconds": float(dt[frame]),
                    "timestamp_gap_ratio": gap_ratio,
                    "direction_change_degrees": angle,
                    "max_local_residual": local_residual,
                }
            )
        else:
            final.append(frame)
    return rejected, final


def apply_secondary_false_cut_rejections(
    kept: list[int],
    features: FeatureCache,
    config: AnalysisConfig,
) -> tuple[list[dict[str, Any]], list[int]]:
    """Reject illumination-only and motion-outlier candidates.

    The timestamp and direction-flip checks run before this function so those
    diagnostically specific reasons remain visible in the report.
    """

    rejected: list[dict[str, Any]] = []
    final: list[int] = []
    window = config.local_motion_window
    for frame in kept:
        left = _local_vector(features, frame - window, frame - 1)
        right = _local_vector(features, frame + 1, frame + window + 1)
        continuous, angle, local_residual = _is_motion_continuous(
            left, right, config
        )
        luma_ratio = float(
            features.luma_mean[frame]
            / max(features.luma_mean[frame - 1], 1e-9)
        )
        hist_distance = float(features.hist_distance[frame])
        edge_change = float(features.edge_change[frame])
        reason: str | None = None
        detail: dict[str, Any] = {
            "frame": int(frame),
            "hist_distance": hist_distance,
            "edge_change": edge_change,
            "luma_ratio": luma_ratio,
            "direction_change_degrees": angle,
            "max_local_residual": local_residual,
        }
        if (
            hist_distance < config.false_cut_hist_max * 1.8
            and edge_change < 0.050
            and abs(features.motion_vx[frame]) < 2.0
            and abs(features.motion_vy[frame]) < 2.0
        ):
            reason = "motion_transient_without_visual_scene_change"
        elif (
            continuous
            and hist_distance < 0.20
            and edge_change < 0.075
            and (luma_ratio < 0.82 or luma_ratio > 1.35)
            and abs(features.motion_vx[frame]) < 0.5
            and abs(features.motion_vy[frame]) < 0.5
        ):
            reason = "abrupt_illumination_change_without_geometry_change"

        if reason is None:
            final.append(frame)
        else:
            detail["reason"] = reason
            rejected.append(detail)
    return rejected, final


def _hist_mean(features: FeatureCache, start: int, end: int) -> np.ndarray:
    return np.mean(features.histograms[start:end], axis=0)


def _segment_similarity(
    features: FeatureCache, first: tuple[int, int], second: tuple[int, int]
) -> dict[str, float]:
    first_hist = _hist_mean(features, *first)
    second_hist = _hist_mean(features, *second)
    bins = first_hist.shape[0] // 3
    channel_distance = 1.0 - np.sum(
        np.sqrt(
            first_hist.reshape(3, bins) * second_hist.reshape(3, bins)
        ),
        axis=1,
    )
    hist_distance = float(np.mean(channel_distance))
    first_edge = float(np.mean(features.edge_density[first[0] : first[1]]))
    second_edge = float(np.mean(features.edge_density[second[0] : second[1]]))
    first_strength = float(np.mean(features.edge_strength[first[0] : first[1]]))
    second_strength = float(np.mean(features.edge_strength[second[0] : second[1]]))
    similarity = (
        hist_distance
        + abs(first_edge - second_edge)
        + 0.65 * abs(first_strength - second_strength)
    )
    return {
        "histogram_distance": hist_distance,
        "edge_density_difference": abs(first_edge - second_edge),
        "edge_strength_difference": abs(first_strength - second_strength),
        "combined_similarity": similarity,
    }


def merge_short_segments(
    boundaries: list[int],
    features: FeatureCache,
    metrics: MetricTable,
    threshold: np.ndarray,
    config: AnalysisConfig,
) -> tuple[list[int], dict[str, Any]]:
    boundaries_before = sorted(int(value) for value in boundaries)
    active = boundaries_before.copy()
    count = features.frame_count
    merges: list[dict[str, Any]] = []
    protected: list[dict[str, Any]] = []

    # True cuts normally show both a large colour change and a large edge
    # change.  Requiring both protects strong cuts from being absorbed merely
    # because a scene contains a short object or a temporary defocus.
    strong_metric_frames = {
        index
        for index in active
        if features.hist_distance[index] >= 0.105
        and features.edge_change[index] >= 0.035
        and metrics.combined[index]
        >= threshold[index] * config.merge_boundary_ratio
    }

    def segments() -> list[tuple[int, int]]:
        starts = [0, *active]
        ends = [*active, count]
        return list(zip(starts, ends))

    changed = True
    while changed:
        changed = False
        current_segments = segments()
        for segment_index, (start, end) in enumerate(current_segments):
            length = end - start
            if length >= config.min_shot_length:
                continue
            if start == 0 and end == count:
                continue

            options: list[tuple[float, int, tuple[int, int], int]] = []
            if segment_index > 0:
                left_segment = current_segments[segment_index - 1]
                boundary = start
                if boundary not in strong_metric_frames:
                    similarity = _segment_similarity(
                        features, (start, end), left_segment
                    )
                    if similarity["combined_similarity"] <= config.merge_similarity_max:
                        options.append(
                            (similarity["combined_similarity"], boundary, left_segment, -1)
                        )
            if segment_index + 1 < len(current_segments):
                right_segment = current_segments[segment_index + 1]
                boundary = end
                if boundary not in strong_metric_frames and boundary < count:
                    similarity = _segment_similarity(
                        features, (start, end), right_segment
                    )
                    if similarity["combined_similarity"] <= config.merge_similarity_max:
                        options.append(
                            (similarity["combined_similarity"], boundary, right_segment, 1)
                        )

            if not options:
                candidate_boundaries = [
                    value for value in (start, end) if 0 < value < count
                ]
                for boundary in candidate_boundaries:
                    protected.append(
                        {
                            "segment_start": start,
                            "segment_end": end - 1,
                            "segment_length": length,
                            "boundary_frame": boundary,
                            "reason": "similarity_or_strong_cut_guard",
                            "boundary_metric": float(metrics.combined[boundary]),
                            "threshold": float(threshold[boundary]),
                        }
                    )
                break

            option = min(options, key=lambda item: (item[0], abs(item[1] - start)))
            similarity_value, boundary, neighbor, _ = option
            detail = (
                _segment_similarity(features, (start, end), neighbor)
                if neighbor is not None
                else {}
            )
            active.remove(boundary)
            merges.append(
                {
                    "segment_start": start,
                    "segment_end": end - 1,
                    "segment_length": length,
                    "min_shot_length": config.min_shot_length,
                    "removed_boundary_frame": boundary,
                    "merged_into_start": neighbor[0],
                    "merged_into_end": neighbor[1] - 1,
                    "measurement_interval_start": start,
                    "measurement_interval_end": end - 1,
                    "boundary_metric": float(metrics.combined[boundary]),
                    "boundary_threshold": float(threshold[boundary]),
                    "boundary_metric_ratio": float(
                        metrics.combined[boundary] / max(threshold[boundary], 1e-9)
                    ),
                    "hist_distance": float(features.hist_distance[boundary]),
                    "edge_change": float(features.edge_change[boundary]),
                    "motion_residual": float(features.motion_residual[boundary]),
                    "similarity": detail,
                    "reason": "short_segment_and_high_metric_similarity",
                }
            )
            changed = True
            break

    return sorted(active), {
        "boundaries_before": boundaries_before,
        "boundaries_after": sorted(active),
        "boundary_count_before": len(boundaries_before),
        "boundary_count_after": len(active),
        "boundary_count_change": len(active) - len(boundaries_before),
        "merges": merges,
        "protected_segments": protected,
    }


def analyze_boundaries(
    metrics: MetricTable,
    features: FeatureCache,
    timestamps: np.ndarray,
    config: AnalysisConfig,
) -> BoundaryAnalysis:
    threshold, baseline, mad, raw, suppressed, accepted = detect_candidates(
        metrics, config
    )
    direction_rejected, kept = reject_false_cuts(accepted, features, config)
    gap_rejected, boundaries_after_rejection = apply_timestamp_gap_rejections(
        kept, features, timestamps, config
    )
    secondary_rejected, boundaries_after_rejection = (
        apply_secondary_false_cut_rejections(
            boundaries_after_rejection, features, config
        )
    )
    rejected = sorted(
        direction_rejected + gap_rejected + secondary_rejected,
        key=lambda item: item["frame"],
    )
    boundaries_after_merge, merge_report = merge_short_segments(
        boundaries_after_rejection, features, metrics, threshold, config
    )
    return BoundaryAnalysis(
        threshold=threshold,
        baseline=baseline,
        mad=mad,
        raw_candidates=raw,
        suppressed_candidates=suppressed,
        candidates_after_suppression=accepted,
        rejected_candidates=rejected,
        boundaries_after_rejection=boundaries_after_rejection,
        boundaries_after_merge=boundaries_after_merge,
        merge_report=merge_report,
    )
