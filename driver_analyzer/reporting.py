from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .boundaries import BoundaryAnalysis
from .config import AnalysisConfig
from .events import DetectedEvent
from .features import FeatureCache, MetricTable


def json_ready(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    return value


def write_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(json_ready(value), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_shots(
    boundaries: list[int], frame_count: int
) -> list[dict[str, int]]:
    starts = [0, *boundaries]
    ends = [*boundaries, frame_count]
    return [
        {
            "shot_id": index,
            "start_frame": start,
            "end_frame": end - 1,
            "length": end - start,
        }
        for index, (start, end) in enumerate(zip(starts, ends))
        if end > start
    ]


def _metric_detail(
    frame: int,
    metrics: MetricTable,
    features: FeatureCache,
    boundary_analysis: BoundaryAnalysis,
    config: AnalysisConfig,
    confidence_override: float | None = None,
) -> dict[str, Any]:
    threshold = float(boundary_analysis.threshold[frame])
    scale = max(0.015, float(boundary_analysis.mad[frame] * 1.4826))
    excess = float(metrics.combined[frame] - threshold)
    confidence = (
        1.0 - np.exp(-max(0.0, excess) / scale) if excess > 0 else 0.0
    )
    if confidence_override is not None:
        confidence = confidence_override
    return {
        "frame": int(frame),
        "metric": float(metrics.combined[frame]),
        "threshold": threshold,
        "confidence": float(confidence),
        "excess": excess,
        "hist_distance": float(features.hist_distance[frame]),
        "edge_change": float(features.edge_change[frame]),
        "motion_residual": float(features.motion_residual[frame]),
        "weights": {
            "hist": float(metrics.weights[0]),
            "edge": float(metrics.weights[1]),
            "motion": float(metrics.weights[2]),
        },
        "trace": f"metrics.csv#frame={frame}",
    }


def build_associations(
    events: list[DetectedEvent],
    shots: list[dict[str, int]],
    boundaries: list[int],
    metrics: MetricTable,
    features: FeatureCache,
    boundary_analysis: BoundaryAnalysis,
    config: AnalysisConfig,
) -> dict[str, Any]:
    associations: list[dict[str, Any]] = []
    for event in events:
        overlapping = [
            shot
            for shot in shots
            if shot["start_frame"] <= event.end_frame
            and shot["end_frame"] >= event.start_frame
        ]
        crossed = [
            boundary
            for boundary in boundaries
            if event.start_frame < boundary <= event.end_frame
        ]
        edit_points: list[dict[str, Any]] = []
        event_start = event.start_frame
        if event_start > 0:
            point = _metric_detail(
                event_start,
                metrics,
                features,
                boundary_analysis,
                config,
                confidence_override=event.confidence,
            )
            point.update({"kind": "event_start", "event_label": event.label})
            edit_points.append(point)
        for boundary in crossed:
            point = _metric_detail(
                boundary, metrics, features, boundary_analysis, config
            )
            point.update(
                {
                    "kind": "shot_cut_inside_event",
                    "event_label": event.label,
                    "shot_before": next(
                        (
                            shot["shot_id"]
                            for shot in shots
                            if shot["end_frame"] == boundary - 1
                        ),
                        None,
                    ),
                    "shot_after": next(
                        (
                            shot["shot_id"]
                            for shot in shots
                            if shot["start_frame"] == boundary
                        ),
                        None,
                    ),
                }
            )
            edit_points.append(point)
        event_end = event.end_frame + 1
        if event_end < features.frame_count:
            point = _metric_detail(
                event_end,
                metrics,
                features,
                boundary_analysis,
                config,
                confidence_override=event.confidence,
            )
            point.update({"kind": "event_end", "event_label": event.label})
            edit_points.append(point)
        for point in edit_points:
            point["source_event_confidence"] = float(event.confidence)

        associations.append(
            {
                "event": event.to_dict(),
                "shot_ids": [shot["shot_id"] for shot in overlapping],
                "shot_ranges": [
                    {
                        "shot_id": shot["shot_id"],
                        "start_frame": shot["start_frame"],
                        "end_frame": shot["end_frame"],
                    }
                    for shot in overlapping
                ],
                "contains_shot_change": bool(crossed),
                "crossed_boundary_frames": crossed,
                "suggested_edit_points": sorted(
                    edit_points, key=lambda item: (item["frame"], item["kind"])
                ),
            }
        )

    shot_index: list[dict[str, Any]] = []
    for shot in shots:
        event_ids = [
            {
                "event_index": index,
                "label": event.label,
            }
            for index, event in enumerate(events)
            if shot["start_frame"] <= event.end_frame
            and shot["end_frame"] >= event.start_frame
        ]
        shot_index.append(
            {
                **shot,
                "events": event_ids,
                "contains_event_start": any(
                    shot["start_frame"] <= event.start_frame <= shot["end_frame"]
                    for event in events
                ),
                "contains_event_end": any(
                    shot["start_frame"] <= event.end_frame <= shot["end_frame"]
                    for event in events
                ),
            }
        )

    return {
        "associations": associations,
        "shot_index": shot_index,
        "event_count": len(events),
        "shot_count": len(shots),
    }


def _event_iou(first: dict[str, Any], second: dict[str, Any]) -> float:
    a0, a1 = int(first["start_frame"]), int(first["end_frame"])
    b0, b1 = int(second["start_frame"]), int(second["end_frame"])
    intersection = max(0, min(a1, b1) - max(a0, b0) + 1)
    union = max(a1, b1) - min(a0, b0) + 1
    return intersection / union if union > 0 else 0.0


def validate_against_truth(
    truth: dict[str, Any],
    boundaries: list[int],
    events: list[DetectedEvent],
    merge_report: dict[str, Any],
) -> dict[str, Any]:
    true_boundaries = [int(value) for value in truth.get("true_boundaries", [])]
    detected = [int(value) for value in boundaries]
    true_set = set(true_boundaries)
    detected_set = set(detected)
    true_positive = sorted(true_set & detected_set)
    false_positive = sorted(detected_set - true_set)
    false_negative = sorted(true_set - detected_set)
    precision = (
        len(true_positive) / len(detected_set) if detected_set else 1.0
    )
    recall = (
        len(true_positive) / len(true_set) if true_set else 1.0
    )
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )

    truth_events = list(truth.get("true_events", []))
    unmatched = set(range(len(truth_events)))
    event_matches: list[dict[str, Any]] = []
    for event in events:
        best_index: int | None = None
        best_iou = -1.0
        for index in unmatched:
            truth_event = truth_events[index]
            if truth_event["label"] != event.label:
                continue
            iou = _event_iou(event.to_dict(), truth_event)
            if iou > best_iou:
                best_iou = iou
                best_index = index
        if best_index is None:
            event_matches.append(
                {
                    "detected": event.to_dict(),
                    "truth": None,
                    "interval_iou": 0.0,
                    "label_match": False,
                }
            )
            continue
        unmatched.remove(best_index)
        truth_event = truth_events[best_index]
        event_matches.append(
            {
                "detected": event.to_dict(),
                "truth": truth_event,
                "interval_iou": best_iou,
                "label_match": True,
            }
        )
    for index in sorted(unmatched):
        event_matches.append(
            {
                "detected": None,
                "truth": truth_events[index],
                "interval_iou": 0.0,
                "label_match": False,
            }
        )

    anomalies = truth.get("known_non_cut_anomalies", [])
    anomaly_checks = [
        {
            "kind": anomaly["kind"],
            "frame": int(anomaly["frame"]),
            "still_present_as_boundary": int(anomaly["frame"]) in detected_set,
        }
        for anomaly in anomalies
    ]

    removed_true_cuts = [
        merge["removed_boundary_frame"]
        for merge in merge_report.get("merges", [])
        if int(merge["removed_boundary_frame"]) in true_set
    ]
    accepted_event_matches = [
        match
        for match in event_matches
        if match["detected"] is not None
        and match["truth"] is not None
        and match["interval_iou"] >= 0.55
    ]
    passed = (
        not false_positive
        and not false_negative
        and len(accepted_event_matches) == len(truth_events)
        and len(event_matches) == len(truth_events)
        and len(events) == len(truth_events)
        and not any(item["still_present_as_boundary"] for item in anomaly_checks)
        and not removed_true_cuts
    )
    return {
        "passed": bool(passed),
        "boundaries": {
            "true": true_boundaries,
            "detected": detected,
            "true_positive": true_positive,
            "false_positive": false_positive,
            "false_negative": false_negative,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        },
        "false_cut_anomalies": anomaly_checks,
        "events": event_matches,
        "merge_guard": {
            "removed_true_cut_frames": removed_true_cuts,
            "passed": not removed_true_cuts,
        },
    }


def event_frame_labels(
    events: list[DetectedEvent], frame_count: int
) -> list[str | None]:
    labels: list[str | None] = [None] * frame_count
    for event in events:
        for frame in range(event.start_frame, event.end_frame + 1):
            labels[frame] = event.label
    return labels


def shot_frame_labels(boundaries: list[int], frame_count: int) -> list[int]:
    labels = np.zeros(frame_count, dtype=np.int64)
    for shot_id, boundary in enumerate(boundaries, start=1):
        labels[boundary:] = shot_id
    return labels.tolist()


def write_metrics_csv(
    path: str | Path,
    metrics: MetricTable,
    features: FeatureCache,
    boundary_analysis: BoundaryAnalysis,
    events: list[DetectedEvent],
    boundaries: list[int],
    timestamps: np.ndarray,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    events_by_frame = event_frame_labels(events, features.frame_count)
    shots_by_frame = shot_frame_labels(boundaries, features.frame_count)
    fieldnames = [
        "frame",
        "timestamp",
        "shot_id",
        "event_label",
        "hist_distance",
        "hist_l1",
        "edge_density_previous",
        "edge_density_current",
        "edge_change",
        "motion_residual",
        "motion_vx",
        "motion_vy",
        "motion_shear",
        "lane_shift",
        "hist_score",
        "edge_score",
        "motion_score",
        "combined_metric",
        "threshold_baseline",
        "threshold_mad",
        "adaptive_threshold",
        "metric_excess",
        "weight_hist",
        "weight_edge",
        "weight_motion",
        "formula_check",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for frame in range(metrics.frame_count):
            threshold = float(boundary_analysis.threshold[frame])
            writer.writerow(
                {
                    "frame": frame,
                    "timestamp": f"{timestamps[frame]:.9f}",
                    "shot_id": shots_by_frame[frame],
                    "event_label": events_by_frame[frame] or "",
                    "hist_distance": f"{metrics.hist_distance[frame]:.9f}",
                    "hist_l1": f"{metrics.hist_l1[frame]:.9f}",
                    "edge_density_previous": f"{metrics.edge_density_previous[frame]:.9f}",
                    "edge_density_current": f"{metrics.edge_density_current[frame]:.9f}",
                    "edge_change": f"{metrics.edge_change[frame]:.9f}",
                    "motion_residual": f"{metrics.motion_residual[frame]:.9f}",
                    "motion_vx": f"{metrics.motion_vx[frame]:.9f}",
                    "motion_vy": f"{metrics.motion_vy[frame]:.9f}",
                    "motion_shear": f"{metrics.motion_shear[frame]:.9f}",
                    "lane_shift": f"{metrics.lane_shift[frame]:.9f}",
                    "hist_score": f"{metrics.hist_score[frame]:.9f}",
                    "edge_score": f"{metrics.edge_score[frame]:.9f}",
                    "motion_score": f"{metrics.motion_score[frame]:.9f}",
                    "combined_metric": f"{metrics.combined[frame]:.9f}",
                    "threshold_baseline": f"{boundary_analysis.baseline[frame]:.9f}",
                    "threshold_mad": f"{boundary_analysis.mad[frame]:.9f}",
                    "adaptive_threshold": f"{threshold:.9f}",
                    "metric_excess": f"{metrics.combined[frame] - threshold:.9f}",
                    "weight_hist": f"{metrics.weights[0]:.9f}",
                    "weight_edge": f"{metrics.weights[1]:.9f}",
                    "weight_motion": f"{metrics.weights[2]:.9f}",
                    "formula_check": (
                        f"{metrics.weights[0] * metrics.hist_score[frame] + metrics.weights[1] * metrics.edge_score[frame] + metrics.weights[2] * metrics.motion_score[frame]:.9f}"
                    ),
                }
            )


def write_histograms_csv(
    path: str | Path,
    features: FeatureCache,
    bins: int,
) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["frame", *[f"r_bin_{index}" for index in range(bins)],
                  *[f"g_bin_{index}" for index in range(bins)],
                  *[f"b_bin_{index}" for index in range(bins)]]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for frame in range(features.frame_count):
            values = features.histograms[frame]
            row = {"frame": frame}
            row.update(
                {
                    fieldnames[1 + index]: f"{values[index]:.9f}"
                    for index in range(bins * 3)
                }
            )
            writer.writerow(row)


def metric_schema(config: AnalysisConfig) -> dict[str, Any]:
    return {
        "frame_index_base": 0,
        "boundary_frame_semantics": "metric at frame t compares frame t-1 with frame t",
        "raw_files": {
            "histograms": "histograms.csv and features.npz:histograms",
            "edge_density": "metrics.csv:edge_density_current and features.npz:edge_density",
            "block_motion": "metrics.csv:motion_residual and features.npz:grid_vx/grid_vy/grid_residual",
        },
        "formulas": {
            "hist_distance": (
                "mean over RGB channels of "
                "1 - sum(sqrt(H_channel[t] * H_channel[t-1]))"
            ),
            "hist_l1": (
                "mean over RGB channels of "
                "0.5 * sum(abs(H_channel[t] - H_channel[t-1]))"
            ),
            "edge_density": f"mean(gradient_magnitude >= {config.edge_gradient_threshold})",
            "edge_change": "abs(edge_density[t] - edge_density[t-1])",
            "motion_residual": (
                "mean over non-overlapping blocks of the minimum "
                "illumination-centered SAD after block translation search"
            ),
            "hist_score": "hist_distance",
            "edge_score": f"clip(edge_change / {config.edge_reference}, 0, 1)",
            "motion_score": f"clip(motion_residual / {config.motion_reference}, 0, 1)",
            "combined_metric": (
                "weight_hist * hist_score + weight_edge * edge_score + "
                "weight_motion * motion_score"
            ),
            "adaptive_threshold": (
                "window_median + threshold_multiplier * 1.4826 * "
                "window_MAD + threshold_floor"
            ),
        },
        "components_are_pair_local": True,
        "only_threshold_uses_sliding_window": True,
        "config": config.to_dict(),
    }


def write_boundary_json(
    path: str | Path,
    analysis: BoundaryAnalysis,
    metrics: MetricTable,
    features: FeatureCache,
    config: AnalysisConfig,
) -> None:
    write_json(
        path,
        {
            "config": {
                "threshold_window": config.threshold_window,
                "threshold_multiplier": config.threshold_multiplier,
                "threshold_floor": config.threshold_floor,
                "min_shot_length": config.min_shot_length,
                "candidate_peak_window": config.candidate_peak_window,
                "timestamp_gap_factor": config.timestamp_gap_factor,
                "direction_flip_degrees": config.direction_flip_degrees,
            },
            "threshold_method": {
                "baseline": "sliding_median",
                "scale": "1.4826 * sliding_median_absolute_deviation",
                "formula": "median + threshold_multiplier * scale + floor",
            },
            "raw_candidates": [candidate.to_dict() for candidate in analysis.raw_candidates],
            "suppressed_candidates": analysis.suppressed_candidates,
            "candidates_after_suppression": [
                candidate.to_dict()
                for candidate in analysis.candidates_after_suppression
            ],
            "rejected_false_cuts": analysis.rejected_candidates,
            "removal_diff": {
                "before": [c.frame for c in analysis.candidates_after_suppression],
                "after": analysis.boundaries_after_rejection,
                "removed": [item["frame"] for item in analysis.rejected_candidates],
            },
            "boundaries_after_rejection": analysis.boundaries_after_rejection,
            "merge": analysis.merge_report,
            "boundaries_final": analysis.boundaries_after_merge,
            "boundary_records": analysis.boundary_records(metrics, features),
        },
    )


def write_analysis_report(
    path: str | Path,
    config: AnalysisConfig,
    boundaries: list[int],
    events: list[DetectedEvent],
    associations: dict[str, Any],
    validation: dict[str, Any],
    merge_report: dict[str, Any],
) -> None:
    lines = [
        "# Driver-training analysis report",
        "",
        "## Parameters",
        "",
        f"- Histogram weight: `{config.hist_weight}`",
        f"- Edge weight: `{config.edge_weight}`",
        f"- Motion weight: `{config.motion_weight}`",
        f"- Threshold multiplier: `{config.threshold_multiplier}`",
        f"- Minimum shot length: `{config.min_shot_length}`",
        "",
        "## Results",
        "",
        f"- Final boundaries: `{boundaries}`",
        f"- Shots: `{len(boundaries) + 1}`",
        f"- Operation events: `{len(events)}`",
        f"- Merged short segments: `{len(merge_report.get('merges', []))}`",
        f"- Validation passed: `{validation['passed']}`",
        "",
        "## Events",
        "",
        "| start | end | label | confidence | shots | contains cut |",
        "| ---: | ---: | :--- | ---: | :--- | :--- |",
    ]
    for association in associations["associations"]:
        event = association["event"]
        lines.append(
            f"| {event['start_frame']} | {event['end_frame']} | {event['label']} | "
            f"{event['confidence']:.3f} | {association['shot_ids']} | "
            f"{association['contains_shot_change']} |"
        )
    lines.extend(
        [
            "",
            "## Traceability",
            "",
            "Every frame in `metrics.csv` contains the three raw components, their "
            "normalized scores, the weights, the adaptive threshold and a direct "
            "formula check. Edit suggestions in `associations.json` point back to "
            "the corresponding metric row with `metrics.csv#frame=<n>`.",
            "",
            "Each raw component is pair-local: the RGB histograms and gradient "
            "edge densities of frames `t-1` and `t`, plus the adjacent-pair "
            "block matching residual, reproduce its row without fitting on other "
            "frames. Only the adaptive threshold uses a sliding window.",
            "",
        ]
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
