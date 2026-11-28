from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .boundaries import BoundaryAnalysis, analyze_boundaries
from .config import AnalysisConfig
from .events import DetectedEvent, detect_events
from .features import FeatureCache, MetricTable, build_metric_table, extract_features
from .reporting import (
    build_associations,
    build_shots,
    validate_against_truth,
    write_analysis_report,
    write_boundary_json,
    metric_schema,
    write_histograms_csv,
    write_json,
    write_metrics_csv,
)


@dataclass
class AnalysisResult:
    config: AnalysisConfig
    features: FeatureCache
    metrics: MetricTable
    boundary_analysis: BoundaryAnalysis
    events: list[DetectedEvent]
    shots: list[dict[str, int]]
    associations: dict[str, Any]
    validation: dict[str, Any] | None

    @property
    def boundaries(self) -> list[int]:
        return self.boundary_analysis.boundaries_after_merge


def run_analysis(
    frames: np.ndarray,
    timestamps: np.ndarray,
    config: AnalysisConfig,
    truth: dict[str, Any] | None = None,
    features: FeatureCache | None = None,
) -> AnalysisResult:
    if features is None:
        features = extract_features(frames, config)
    metrics = build_metric_table(features, config)
    boundary_analysis = analyze_boundaries(
        metrics, features, timestamps, config
    )
    shots = build_shots(boundary_analysis.boundaries_after_merge, features.frame_count)
    events = detect_events(
        features, boundary_analysis.boundaries_after_merge, config
    )
    associations = build_associations(
        events,
        shots,
        boundary_analysis.boundaries_after_merge,
        metrics,
        features,
        boundary_analysis,
        config,
    )
    validation = (
        validate_against_truth(
            truth,
            boundary_analysis.boundaries_after_merge,
            events,
            boundary_analysis.merge_report,
        )
        if truth is not None
        else None
    )
    return AnalysisResult(
        config=config,
        features=features,
        metrics=metrics,
        boundary_analysis=boundary_analysis,
        events=events,
        shots=shots,
        associations=associations,
        validation=validation,
    )


def write_standard_outputs(
    output_dir: str | Path,
    result: AnalysisResult,
    timestamps: np.ndarray,
    truth: dict[str, Any] | None,
    write_validation: bool = True,
) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "metrics": output_dir / "metrics.csv",
        "boundaries": output_dir / "boundaries.json",
        "events": output_dir / "events.json",
        "associations": output_dir / "associations.json",
        "summary": output_dir / "summary.json",
        "report": output_dir / "analysis_report.md",
        "histograms": output_dir / "histograms.csv",
        "metric_schema": output_dir / "metric_schema.json",
    }
    write_metrics_csv(
        paths["metrics"],
        result.metrics,
        result.features,
        result.boundary_analysis,
        result.events,
        result.boundaries,
        timestamps,
    )
    write_histograms_csv(
        paths["histograms"], result.features, result.config.hist_bins
    )
    write_json(paths["metric_schema"], metric_schema(result.config))
    write_boundary_json(
        paths["boundaries"],
        result.boundary_analysis,
        result.metrics,
        result.features,
        result.config,
    )
    write_json(
        paths["events"],
        {
            "config": {
                "speed_low": result.config.event_speed_low,
                "speed_high": result.config.event_speed_high,
                "deceleration": result.config.event_deceleration,
                "yaw_threshold": result.config.event_yaw_threshold,
                "lane_shift_threshold": result.config.event_lane_shift_threshold,
                "min_duration": result.config.event_min_duration,
            },
            "events": [event.to_dict() for event in result.events],
        },
    )
    write_json(paths["associations"], result.associations)
    write_analysis_report(
        paths["report"],
        result.config,
        result.boundaries,
        result.events,
        result.associations,
        result.validation or {"passed": False},
        result.boundary_analysis.merge_report,
    )
    summary = {
        "config": result.config.to_dict(),
        "frame_count": result.features.frame_count,
        "boundaries_final": result.boundaries,
        "shot_count": len(result.shots),
        "shots": result.shots,
        "event_count": len(result.events),
        "events": [event.to_dict() for event in result.events],
        "merge_count": len(result.boundary_analysis.merge_report["merges"]),
        "validation": result.validation,
        "timestamp_count": int(timestamps.shape[0]),
    }
    write_json(paths["summary"], summary)
    if write_validation and result.validation is not None:
        paths["validation"] = output_dir / "validation.json"
        write_json(paths["validation"], result.validation)
    if truth is not None:
        paths["ground_truth"] = output_dir / "ground_truth.json"
        write_json(paths["ground_truth"], truth)
    return paths
