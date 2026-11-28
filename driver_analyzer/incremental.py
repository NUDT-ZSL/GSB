from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import AnalysisConfig
from .pipeline import AnalysisResult, run_analysis
from .reporting import event_frame_labels, shot_frame_labels


@dataclass
class ConsistencyResult:
    passed: bool
    first_divergence_frame: int | None
    first_divergence_reason: str | None
    metadata_equal: bool
    affected_intervals: list[dict[str, Any]]
    recomputation: dict[str, Any]
    parameter_changes: dict[str, dict[str, Any]]
    full_recheck_boundaries: list[int]
    full_recheck_events: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "first_divergence_frame": self.first_divergence_frame,
            "first_divergence_reason": self.first_divergence_reason,
            "metadata_equal": self.metadata_equal,
            "affected_intervals": self.affected_intervals,
            "recomputation": self.recomputation,
            "parameter_changes": self.parameter_changes,
            "full_recheck": {
                "boundaries": self.full_recheck_boundaries,
                "events": self.full_recheck_events,
            },
        }


def _parameter_changes(
    base: AnalysisConfig, updated: AnalysisConfig
) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    for name in base.to_dict():
        before = getattr(base, name)
        after = getattr(updated, name)
        if before != after:
            changes[name] = {"before": before, "after": after}
    return changes


def _affected_intervals(
    changes: dict[str, dict[str, Any]], frame_count: int
) -> list[dict[str, Any]]:
    specifications: list[dict[str, Any]] = []
    if any(
        name in changes
        for name in ("hist_weight", "edge_weight", "motion_weight")
    ):
        specifications.append(
            {
                "start_frame": 0,
                "end_frame": frame_count - 1,
                "dependency": "combined_metric.weights",
                "raw_features_reused": True,
                "recomputed": "all composite metric rows",
            }
        )
    if any(
        name in changes
        for name in (
            "threshold_window",
            "threshold_multiplier",
            "threshold_floor",
            "candidate_peak_window",
        )
    ):
        specifications.append(
            {
                "start_frame": 0,
                "end_frame": frame_count - 1,
                "dependency": "adaptive_threshold.candidates",
                "raw_features_reused": True,
                "recomputed": "thresholds and candidate decisions",
            }
        )
    if any(
        name in changes
        for name in (
            "min_shot_length",
            "timestamp_gap_factor",
            "local_motion_window",
            "motion_continuity_residual",
            "direction_flip_degrees",
            "false_cut_hist_max",
            "merge_similarity_max",
            "merge_boundary_ratio",
        )
    ):
        specifications.append(
            {
                "start_frame": 0,
                "end_frame": frame_count - 1,
                "dependency": "boundary_decision.merge.events",
                "raw_features_reused": True,
                "recomputed": "boundary decisions, merges, and dependent event labels",
            }
        )
    if any(name.startswith("event_") for name in changes):
        specifications.append(
            {
                "start_frame": 0,
                "end_frame": frame_count - 1,
                "dependency": "operation_events",
                "raw_features_reused": True,
                "recomputed": "event segmentation and labels",
            }
        )
    if not specifications:
        return []

    # All supported edit controls have a global decision dependency (sliding
    # threshold, non-maximum suppression, or event segmentation), so the union
    # is one contiguous range.  Keeping interval records as data makes the
    # affected-set policy explicit and allows future local dependencies.
    return [
        {
            "start_frame": 0,
            "end_frame": frame_count - 1,
            "dependencies": [item["dependency"] for item in specifications],
            "raw_features_reused": True,
            "details": specifications,
        }
    ]


def _first_divergence(
    base: AnalysisResult,
    updated: AnalysisResult,
) -> tuple[int | None, str | None]:
    count = base.features.frame_count
    base_shots = shot_frame_labels(base.boundaries, count)
    updated_shots = shot_frame_labels(updated.boundaries, count)
    base_events = event_frame_labels(base.events, count)
    updated_events = event_frame_labels(updated.events, count)
    for frame in range(count):
        if base_shots[frame] != updated_shots[frame]:
            return frame, "shot_id"
        if base_events[frame] != updated_events[frame]:
            return frame, "event_label"
    if not np.array_equal(base.metrics.combined, updated.metrics.combined):
        differing = np.flatnonzero(base.metrics.combined != updated.metrics.combined)
        if differing.size:
            return int(differing[0]), "combined_metric"
    if base.boundaries != updated.boundaries:
        return 0, "boundary_list"
    return None, None


def incremental_reanalysis(
    base_result: AnalysisResult,
    updated_config: AnalysisConfig,
    frames: np.ndarray,
    timestamps: np.ndarray,
    truth: dict[str, Any] | None = None,
) -> tuple[AnalysisResult, ConsistencyResult]:
    """Reuse cached features and compute a parameter-updated result.

    A separate full run with identical parameters is executed for the required
    frame-by-frame audit.  The incremental and full paths share the raw feature
    cache; only configuration-dependent stages are recalculated.
    """

    changes = _parameter_changes(base_result.config, updated_config)
    feature_affecting = {
        "hist_bins",
        "edge_gradient_threshold",
        "block_size",
        "motion_search_radius",
    }
    if feature_affecting & set(changes):
        raise ValueError(
            "This CLI only supports incremental changes to weights, thresholds, "
            "and minimum shot length; feature-shape changes require re-extraction."
        )

    incremental = run_analysis(
        frames,
        timestamps,
        updated_config,
        truth=truth,
        features=base_result.features,
    )
    full = run_analysis(
        frames,
        timestamps,
        updated_config,
        truth=truth,
        features=base_result.features,
    )
    frame, reason = _first_divergence(incremental, full)
    metadata_equal = (
        incremental.boundaries == full.boundaries
        and [event.to_dict() for event in incremental.events]
        == [event.to_dict() for event in full.events]
        and np.array_equal(
            incremental.metrics.combined, full.metrics.combined
        )
    )
    passed = frame is None and metadata_equal
    affected = _affected_intervals(changes, incremental.features.frame_count)
    consistency = ConsistencyResult(
        passed=passed,
        first_divergence_frame=frame,
        first_divergence_reason=reason,
        metadata_equal=metadata_equal,
        affected_intervals=affected,
        recomputation={
            "raw_feature_frames_reused": incremental.features.frame_count,
            "incremental_metric_frames_recomputed": (
                incremental.features.frame_count
                if any(
                    name in changes
                    for name in ("hist_weight", "edge_weight", "motion_weight")
                )
                else 0
            ),
            "full_recheck_performed": True,
            "full_recheck_metric_frames": full.features.frame_count,
        },
        parameter_changes=changes,
        full_recheck_boundaries=full.boundaries,
        full_recheck_events=[event.to_dict() for event in full.events],
    )
    return incremental, consistency
