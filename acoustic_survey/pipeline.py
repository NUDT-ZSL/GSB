from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .classify import CategoryLadder, extract_switch_candidates, stabilize_category_sequence
from .events import build_global_timeline, detect_station_events
from .features import compute_frame_features, feature_row
from .grid import build_beat_grid
from .loader import load_survey, recording_inventory_rows
from .localize import build_adjacency, localize_event
from .report import write_markdown_report
from .rhythm import build_station_rhythm, diagnose_rhythm
from .summary import assess_source_groups, build_bar_summary, cluster_source_groups
from .utils import REPO_ROOT, dump_json, read_wav, write_csv


DEFAULT_CONFIG = REPO_ROOT / "config" / "survey_config.json"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    from .utils import load_json

    return load_json(path or DEFAULT_CONFIG)


def _candidate_csv_row(row: dict[str, Any]) -> dict[str, Any]:
    result = {key: value for key, value in row.items() if key not in {"station_phase", "segments"}}
    result["station_phase_json"] = json.dumps(row.get("station_phase", []), ensure_ascii=False, sort_keys=True)
    result["segments_json"] = json.dumps(row.get("segments", []), ensure_ascii=False, sort_keys=True)
    return result


def _timeline_csv_row(event: dict[str, Any]) -> dict[str, Any]:
    localization = event.get("localization") or {}
    return {
        "event_id": event["event_id"],
        "start_s": event["start_s"],
        "end_s": event["end_s"],
        "duration_s": event["duration_s"],
        "bar_number": event["bar_number"],
        "bar_start_s": event.get("bar_start_s"),
        "bar_end_s": event.get("bar_end_s"),
        "crossed_bar_numbers": ";".join(map(str, event.get("crossed_bar_numbers", []))),
        "bar_conflict_stations": ";".join(event.get("bar_conflict_stations", [])),
        "bar_conflict_resolution": event.get("bar_conflict_resolution"),
        "dominant_category": event.get("dominant_category"),
        "representative_category": event.get("representative_category"),
        "category_by_station_json": json.dumps(event.get("category_by_station", {}), ensure_ascii=False, sort_keys=True),
        "centroid_mean_hz": event.get("centroid_mean_hz"),
        "hf_lf_ratio_mean": event.get("hf_lf_ratio_mean"),
        "member_station_ids": ";".join(event.get("member_station_ids", [])),
        "station_count": event.get("station_count"),
        "azimuth_deg": localization.get("azimuth_deg"),
        "azimuth_math_deg": localization.get("azimuth_math_deg"),
        "source_x_m": localization.get("source_x_m"),
        "source_y_m": localization.get("source_y_m"),
        "azimuth_reliable": localization.get("azimuth_reliable"),
        "localization_residual_s": localization.get("residual_rms_s"),
        "n_reliable_pairs": localization.get("n_reliable_pairs"),
        "snr_min_db": localization.get("snr_min_db"),
        "periodic_ambiguity": localization.get("periodic_ambiguity"),
        "low_snr": localization.get("low_snr"),
        "reliability_reasons": ";".join(localization.get("reliability_reasons", [])),
    }


def run_pipeline(
    data_dir: str | Path = REPO_ROOT / "data",
    output_dir: str | Path = REPO_ROOT / "outputs",
    config: dict[str, Any] | None = None,
    config_path: str | Path | None = None,
    write_report: bool = True,
) -> dict[str, Any]:
    config = config or load_config(config_path)
    data_root = Path(data_dir)
    output_root = Path(output_dir)
    for subdir in ["loading", "features", "classification", "rhythm", "grid", "events", "localization", "summary"]:
        (output_root / subdir).mkdir(parents=True, exist_ok=True)

    survey = load_survey(data_root, config)
    issue_rows = survey.issue_dicts()
    dump_json(output_root / "loading" / "loading_errors.json", {"error_count": sum(i["severity"] == "error" for i in issue_rows), "issues": issue_rows})
    write_csv(output_root / "loading" / "loading_errors.csv", issue_rows, ["code", "severity", "field_path", "station_id", "message"])
    inventory = recording_inventory_rows(survey)
    write_csv(output_root / "loading" / "recording_inventory.csv", inventory)
    station_inventory = [
        {
            "station_id": station.station_id,
            "x_m": station.x_m,
            "y_m": station.y_m,
            "height_m": station.height_m,
            "role": station.role,
            "notes": station.notes,
            "audio_path": survey.recordings[station.station_id].relative_audio_path if station.station_id in survey.recordings else None,
        }
        for station_id, station in sorted(survey.stations.items())
    ]
    write_csv(output_root / "loading" / "station_inventory.csv", station_inventory)

    ladder = CategoryLadder.from_config(config)
    waveforms: dict[str, np.ndarray] = {}
    frame_rows: list[dict[str, Any]] = []
    switch_rows: list[dict[str, Any]] = []
    station_rhythms: list[Any] = []
    station_feature_data: dict[str, dict[str, Any]] = {}
    station_events_by_station: dict[str, list[dict[str, Any]]] = {}
    station_event_rows: list[dict[str, Any]] = []
    durations = {station_id: survey.recordings[station_id].duration_s for station_id in survey.recordings}

    for station_id in sorted(survey.recordings):
        recording = survey.recordings[station_id]
        audio, sample_rate, channels = read_wav(recording.audio_path)
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        waveforms[station_id] = audio
        features = compute_frame_features(audio, station_id, config)
        raw_indices, stable_indices, smoothed_centroid = stabilize_category_sequence(features.centroid_hz, ladder, config)
        features.stable_categories = stable_indices
        switches = extract_switch_candidates(features, stable_indices, ladder)
        station_events = detect_station_events(
            station_id,
            features,
            survey.levels.get(station_id),
            config,
            durations[station_id],
        )
        station_events_by_station[station_id] = station_events
        for station_event in station_events:
            row = dict(station_event)
            row["category_counts_json"] = json.dumps(station_event["category_counts_by_index"], ensure_ascii=False, sort_keys=True)
            station_event_rows.append(row)
        event_onset_times = np.asarray([event["start_s"] for event in station_events], dtype=float)
        station_rhythm = build_station_rhythm(
            station_id,
            features,
            stable_indices,
            switches,
            event_onset_times=event_onset_times,
        )
        station_rhythms.append(station_rhythm)

        for frame_index in range(features.n_frames):
            frame_rows.append(
                feature_row(
                    features,
                    frame_index,
                    ladder.codes[int(raw_indices[frame_index])],
                    ladder.codes[int(stable_indices[frame_index])],
                    float(smoothed_centroid[frame_index]),
                )
            )
        switch_rows.extend(switch.as_dict() for switch in switches)
        station_feature_data[station_id] = {
            "features": features,
            "stable_indices": stable_indices,
            "switches": switches,
            "events": station_events,
        }

    write_csv(
        output_root / "features" / "frame_features.csv",
        frame_rows,
        [
            "station_id", "frame_index", "time_s", "centroid_hz", "centroid_smoothed_hz",
            "low_fraction", "mid_fraction", "high_fraction", "hf_lf_ratio", "rms_db",
            "raw_category", "stable_category",
        ],
    )
    write_csv(
        output_root / "classification" / "category_switches.csv",
        switch_rows,
        ["station_id", "switch_index", "frame_index", "time_s", "from_category", "to_category", "from_index", "to_index", "centroid_before_hz", "centroid_after_hz", "confidence"],
    )
    dump_json(output_root / "classification" / "category_switches.json", switch_rows)

    rhythm_result = diagnose_rhythm(station_rhythms, config)
    dump_json(output_root / "rhythm" / "diagnostic_periods.json", rhythm_result)
    write_csv(
        output_root / "rhythm" / "diagnostic_periods.csv",
        [_candidate_csv_row(row) for row in rhythm_result["candidates"]],
        [
            "candidate_id", "rank", "cycle_period_s", "cycle_relation", "cycle_beats", "beat_period_s",
            "phase_consistency_mean", "phase_consistency_min", "phase_residual_rms_s",
            "interval_alignment_support", "autocorrelation_strength", "cycle_support_count",
            "marker_count", "source", "score", "selected", "station_phase_json", "segments_json",
        ],
    )
    phase_rows: list[dict[str, Any]] = []
    for candidate in rhythm_result["candidates"]:
        for station_phase in candidate.get("station_phase", []):
            phase_rows.append({"candidate_id": candidate["candidate_id"], "beat_period_s": candidate["beat_period_s"], **station_phase})
    write_csv(output_root / "rhythm" / "phase_consistency.csv", phase_rows)
    write_csv(output_root / "rhythm" / "interval_histogram.csv", rhythm_result["interval_histogram"])
    dump_json(output_root / "rhythm" / "beat_interval_distribution.json", rhythm_result["beat_interval_distribution"])
    dump_json(output_root / "rhythm" / "station_markers.json", rhythm_result["station_markers"])

    durations = {station_id: survey.recordings[station_id].duration_s for station_id in survey.recordings}
    grid = build_beat_grid(rhythm_result, station_rhythms, durations, config)
    dump_json(output_root / "grid" / "beat_grid.json", grid)
    station_grid_rows = []
    anchor_rows = []
    residual_rows = []
    for station_id, station_grid in sorted(grid["station_grids"].items()):
        station_grid_rows.append(
            {
                "station_id": station_id,
                "shift_s": station_grid.get("shift_s"),
                "relative_shift_s": station_grid.get("relative_shift_s"),
                "phase_s": station_grid.get("phase_s"),
                "rms_residual_s": station_grid.get("rms_residual_s"),
                "median_abs_residual_s": station_grid.get("median_abs_residual_s"),
                "max_abs_residual_s": station_grid.get("max_abs_residual_s"),
                "quality": station_grid.get("quality"),
                "n_markers": station_grid.get("n_markers"),
                "n_anchors": len(station_grid.get("anchor_times_s", [])),
            }
        )
        for beat_index, anchor_time in zip(station_grid.get("anchor_beat_indices", []), station_grid.get("anchor_times_s", [])):
            anchor_rows.append({"scope": "station", "station_id": station_id, "beat_index": beat_index, "anchor_s": anchor_time})
        for marker_time, beat_index, residual in zip(
            station_grid.get("marker_times_s", []),
            station_grid.get("marker_beat_indices", []),
            station_grid.get("residuals_s", []),
        ):
            residual_rows.append({"station_id": station_id, "marker_time_s": marker_time, "marker_beat_index": beat_index, "residual_s": residual})
    for beat_index, anchor_time in zip(grid["canonical_beat_indices"], grid["canonical_beat_anchors_s"]):
        anchor_rows.append({"scope": "canonical", "station_id": "", "beat_index": beat_index, "anchor_s": anchor_time})
    write_csv(output_root / "grid" / "station_grid.csv", station_grid_rows)
    write_csv(output_root / "grid" / "grid_anchors.csv", anchor_rows)
    write_csv(output_root / "grid" / "grid_residuals.csv", residual_rows)

    write_csv(
        output_root / "events" / "station_events.csv",
        station_event_rows,
        [
            "station_id", "station_event_index", "start_s", "end_s", "duration_s", "first_frame", "last_frame",
            "dominant_category_index", "category_counts_json", "centroid_mean_hz", "hf_lf_ratio_mean",
            "rms_db_mean", "rms_db_peak", "level_db_mean", "level_db_peak", "detection_source",
        ],
    )

    timeline, bar_assignment_rows = build_global_timeline(station_events_by_station, grid, ladder.codes, config)
    bar_csv_rows = []
    for row in bar_assignment_rows:
        bar_csv_rows.append({**row, "station_bar_overlaps_json": json.dumps(row["station_bar_overlaps_json"], ensure_ascii=False, sort_keys=True)})
    write_csv(
        output_root / "events" / "bar_assignments.csv",
        bar_csv_rows,
        [
            "cluster_index", "station_id", "station_event_index", "station_start_s", "station_end_s",
            "station_duration_s", "grid_shift_s", "canonical_start_s", "canonical_end_s", "dominant_category",
            "centroid_mean_hz", "hf_lf_ratio_mean", "level_db_peak", "station_primary_bar",
            "station_crossed_bars", "station_bar_overlaps_json",
        ],
    )

    adjacency = build_adjacency(survey, config)
    write_csv(output_root / "localization" / "adjacent_pairs.csv", adjacency)
    pair_rows_all: list[dict[str, Any]] = []
    localization_summary_rows: list[dict[str, Any]] = []
    for event in timeline:
        loc_row, pair_rows = localize_event(event, waveforms, survey, grid, adjacency, config)
        pair_rows_all.extend(pair_rows)
        localization_summary_rows.append(loc_row)
    write_csv(output_root / "localization" / "tdoa_pairs.csv", pair_rows_all)
    write_csv(output_root / "localization" / "event_localization.csv", localization_summary_rows)

    source_group_map = cluster_source_groups(timeline, radius_m=float(config.get("summary", {}).get("source_cluster_radius_m", 18.0)))
    assessments, regular_sources = assess_source_groups(timeline, source_group_map, grid, rhythm_result, config)
    bar_summary = build_bar_summary(timeline, frame_rows, grid, rhythm_result, config, source_group_map)

    write_csv(output_root / "summary" / "bar_summary.csv", bar_summary)
    dump_json(output_root / "summary" / "bar_summary.json", bar_summary)
    source_rows = []
    for assessment in assessments:
        source_rows.append(
            {
                "source_group_id": assessment["source_group_id"],
                "stable_group_id": assessment["stable_group_id"],
                "label": assessment["label"],
                "regularity_score": assessment["regularity_score"],
                "event_count": assessment["event_count"],
                "bar_numbers": ";".join(map(str, assessment["bar_numbers"])),
                "event_ids": ";".join(assessment["event_ids"]),
                "category_counts_json": json.dumps(assessment["category_counts"], ensure_ascii=False, sort_keys=True),
                "construction_category_ratio": assessment["construction_category_ratio"],
                "bar_quantization_ratio": assessment["bar_quantization_ratio"],
                "normalized_start_interval_cv": assessment["normalized_start_interval_cv"],
                "phase_consistency_mean": assessment["phase_consistency_mean"],
                "grid_residual_rms_s": assessment["grid_residual_rms_s"],
                "azimuth_circular_mean_deg": assessment["azimuth_circular_mean_deg"],
                "source_x_median_m": assessment["source_x_median_m"],
                "source_y_median_m": assessment["source_y_median_m"],
                "azimuth_from_coordinates_deg": assessment["azimuth_from_coordinates_deg"],
                "centroid_mean_hz": assessment["centroid_mean_hz"],
                "reliable_localization_count": assessment["reliable_localization_count"],
                "checks_json": json.dumps(assessment["checks"], ensure_ascii=False, sort_keys=True),
                "evidence_json": json.dumps(assessment["evidence"], ensure_ascii=False),
            }
        )
    write_csv(output_root / "summary" / "source_regularity.csv", source_rows)
    dump_json(output_root / "summary" / "source_regularity.json", assessments)
    dump_json(output_root / "summary" / "regular_sources.json", regular_sources)

    timeline_csv_rows = [_timeline_csv_row(event) for event in timeline]
    write_csv(output_root / "events" / "event_timeline.csv", timeline_csv_rows)
    dump_json(output_root / "events" / "event_timeline.json", timeline)

    pipeline_result = {
        "data_dir": str(data_root),
        "output_dir": str(output_root),
        "issue_count": len(issue_rows),
        "error_count": sum(issue["severity"] == "error" for issue in issue_rows),
        "station_count": len(survey.recordings),
        "frame_count": len(frame_rows),
        "switch_count": len(switch_rows),
        "station_event_count": len(station_event_rows),
        "timeline_event_count": len(timeline),
        "selected_beat_period_s": rhythm_result.get("selected_beat_period_s"),
        "selected_cycle_period_s": rhythm_result.get("selected_cycle_period_s"),
        "grid_residual_rms_s": grid.get("grid_residual_rms_s"),
        "regular_source_count": len(regular_sources),
        "regular_source_ids": [item["stable_group_id"] for item in regular_sources],
        "reliable_azimuth_event_count": sum(1 for event in timeline if (event.get("localization") or {}).get("azimuth_reliable")),
        "pair_measurement_count": len(pair_rows_all),
    }
    dump_json(output_root / "pipeline_result.json", pipeline_result)

    context = {
        "issues": issue_rows,
        "inventory": inventory,
        "frame_rows": frame_rows,
        "rhythm_result": rhythm_result,
        "grid": grid,
        "timeline": timeline,
        "bar_summary": bar_summary,
        "assessments": assessments,
        "regular_sources": regular_sources,
        "acceptance": None,
    }
    if write_report:
        write_markdown_report(output_root, context)

    return {
        "survey": survey,
        "config": config,
        "frame_rows": frame_rows,
        "switch_rows": switch_rows,
        "rhythm_result": rhythm_result,
        "grid": grid,
        "station_events": station_events_by_station,
        "timeline": timeline,
        "bar_summary": bar_summary,
        "assessments": assessments,
        "regular_sources": regular_sources,
        "pipeline_result": pipeline_result,
        "context": context,
    }
