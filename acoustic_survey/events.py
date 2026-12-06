from __future__ import annotations

from typing import Any

import numpy as np

from .features import FrameFeatures
from .grid import assign_bar_interval
from .utils import moving_average


def _threshold_crossing_time(
    times: np.ndarray,
    curve: np.ndarray,
    frame_index: int,
    threshold: float,
    side: str,
) -> float:
    if side == "start" and frame_index > 0:
        left_index = frame_index - 1
        right_index = frame_index
    elif side == "end" and frame_index + 1 < len(times):
        left_index = frame_index
        right_index = frame_index + 1
    else:
        return float(times[int(np.clip(frame_index, 0, len(times) - 1))])
    y_left = float(curve[left_index])
    y_right = float(curve[right_index])
    if abs(y_right - y_left) < 1e-12:
        return float(times[right_index if side == "start" else left_index])
    fraction = float(np.clip((threshold - y_left) / (y_right - y_left), 0.0, 1.0))
    return float(times[left_index] + fraction * (times[right_index] - times[left_index]))


def detect_station_events(
    station_id: str,
    features: FrameFeatures,
    level_series: dict[str, np.ndarray] | None,
    config: dict[str, Any],
    recording_duration_s: float,
) -> list[dict[str, Any]]:
    event_cfg = config.get("events", {})
    smooth_frames = int(event_cfg.get("smooth_frames", 5))
    min_duration = float(event_cfg.get("min_duration_s", 0.45))
    merge_gap_s = float(event_cfg.get("merge_gap_s", 0.32))
    floor_percentile = float(event_cfg.get("noise_floor_percentile", 20.0))
    threshold_db = float(event_cfg.get("threshold_db_above_floor", 5.5))
    boundary_db = float(event_cfg.get("boundary_db_above_floor", max(2.0, threshold_db - 2.0)))
    hop_s = features.hop_length / float(features.sample_rate)
    frame_half_s = features.frame_length / (2.0 * features.sample_rate)

    energy_smooth = moving_average(features.rms_db, smooth_frames)
    energy_floor = float(np.percentile(energy_smooth, floor_percentile))
    energy_threshold = energy_floor + threshold_db
    boundary_threshold = energy_floor + boundary_db
    energy_mask = energy_smooth > energy_threshold

    level_mask = np.zeros(len(features.times_s), dtype=bool)
    level_values_at_frames: np.ndarray | None = None
    if level_series is not None and len(level_series.get("time_s", np.zeros(0))):
        level_times = np.asarray(level_series["time_s"], dtype=float)
        level_db = np.asarray(level_series["laeq_db"], dtype=float)
        level_values_at_frames = np.interp(features.times_s, level_times, level_db)
        level_smooth = moving_average(level_values_at_frames, smooth_frames)
        level_floor = float(np.percentile(level_smooth, max(10.0, floor_percentile - 5.0)))
        level_mask = level_smooth > (level_floor + threshold_db * 0.85)

    mask = energy_mask | level_mask
    merge_gap_frames = max(1, int(round(merge_gap_s / hop_s)))
    cleaned = mask.copy()
    runs: list[tuple[int, int]] = []
    index = 0
    while index < len(cleaned):
        if not cleaned[index]:
            index += 1
            continue
        start = index
        while index < len(cleaned) and cleaned[index]:
            index += 1
        end = index - 1
        runs.append([start, end])  # type: ignore[list-item]

    merged_runs: list[list[int]] = []
    for run in runs:
        start, end = int(run[0]), int(run[1])
        if merged_runs and start - merged_runs[-1][1] - 1 <= merge_gap_frames:
            merged_runs[-1][1] = end
        else:
            merged_runs.append([start, end])

    events: list[dict[str, Any]] = []
    for event_index, (first_frame, last_frame) in enumerate(merged_runs, start=1):
        start_s = max(
            0.0,
            _threshold_crossing_time(features.times_s, energy_smooth, first_frame, boundary_threshold, "start"),
        )
        end_s = min(
            recording_duration_s,
            _threshold_crossing_time(features.times_s, energy_smooth, last_frame, boundary_threshold, "end"),
        )
        if end_s <= start_s:
            start_s = max(0.0, first_frame * hop_s)
            end_s = min(recording_duration_s, (last_frame * features.hop_length + features.frame_length) / features.sample_rate)
        duration_s = end_s - start_s
        if duration_s < min_duration:
            continue
        slice_energy = features.power[first_frame : last_frame + 1].sum(axis=1) if features.power is not None else None
        if slice_energy is not None and slice_energy.sum() > 0:
            weighted_centroid = float(
                np.average(features.centroid_hz[first_frame : last_frame + 1], weights=slice_energy)
            )
        else:
            weighted_centroid = float(np.mean(features.centroid_hz[first_frame : last_frame + 1]))

        stable_slice = features.stable_categories[first_frame : last_frame + 1] if hasattr(features, "stable_categories") else None
        if stable_slice is None:
            stable_slice = np.asarray([], dtype=int)
        if len(stable_slice):
            values, counts = np.unique(stable_slice, return_counts=True)
            dominant_index = int(values[np.argmax(counts)])
            category_counts = {str(int(value)): int(count) for value, count in zip(values, counts)}
        else:
            dominant_index = -1
            category_counts = {}

        level_mean = None
        level_peak = None
        if level_values_at_frames is not None:
            level_slice = level_values_at_frames[first_frame : last_frame + 1]
            level_mean = round(float(np.mean(level_slice)), 3)
            level_peak = round(float(np.max(level_slice)), 3)

        events.append(
            {
                "station_id": station_id,
                "station_event_index": event_index,
                "start_s": round(start_s, 6),
                "end_s": round(end_s, 6),
                "duration_s": round(duration_s, 6),
                "first_frame": int(first_frame),
                "last_frame": int(last_frame),
                "dominant_category_index": dominant_index,
                "category_counts_by_index": category_counts,
                "centroid_mean_hz": round(weighted_centroid, 3),
                "hf_lf_ratio_mean": round(float(np.mean(features.hf_lf_ratio[first_frame : last_frame + 1])), 6),
                "rms_db_mean": round(float(np.mean(energy_smooth[first_frame : last_frame + 1])), 3),
                "rms_db_peak": round(float(np.max(energy_smooth[first_frame : last_frame + 1])), 3),
                "level_db_mean": level_mean,
                "level_db_peak": level_peak,
                "detection_source": "audio_energy+sound_level",
            }
        )
    return events


def _intervals_close(left: dict[str, Any], right: dict[str, Any], config: dict[str, Any]) -> bool:
    event_cfg = config.get("events", {})
    center_tol = float(event_cfg.get("cluster_center_tolerance_s", 1.15))
    gap_tol = float(event_cfg.get("cluster_gap_s", 0.55))
    left_start, left_end = float(left["canonical_start_s"]), float(left["canonical_end_s"])
    right_start, right_end = float(right["canonical_start_s"]), float(right["canonical_end_s"])
    overlap_or_gap = min(left_end, right_end) - max(left_start, right_start)
    left_center = 0.5 * (left_start + left_end)
    right_center = 0.5 * (right_start + right_end)
    return overlap_or_gap >= -gap_tol and abs(left_center - right_center) <= center_tol


def build_global_timeline(
    station_events_by_station: dict[str, list[dict[str, Any]]],
    grid: dict[str, Any],
    ladder_codes: list[str],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    beat_period = float(grid["shared_beat_period_s"])
    bar_period = float(grid["bar_period_s"])

    detections: list[dict[str, Any]] = []
    for station_id, events in station_events_by_station.items():
        shift = float(grid["station_grids"][station_id]["shift_s"] or 0.0)
        for event in events:
            detection = dict(event)
            detection["grid_shift_s"] = round(shift, 6)
            detection["canonical_start_s"] = round(float(event["start_s"]) - shift, 6)
            detection["canonical_end_s"] = round(float(event["end_s"]) - shift, 6)
            detections.append(detection)

    detections.sort(key=lambda item: (float(item["canonical_start_s"]), item["station_id"], int(item["station_event_index"])))
    parent = list(range(len(detections)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for left_index in range(len(detections)):
        for right_index in range(left_index + 1, len(detections)):
            if _intervals_close(detections[left_index], detections[right_index], config):
                union(left_index, right_index)

    clusters: dict[int, list[int]] = {}
    for index in range(len(detections)):
        clusters.setdefault(find(index), []).append(index)

    timeline: list[dict[str, Any]] = []
    bar_assignment_rows: list[dict[str, Any]] = []
    for cluster_index, member_indices in enumerate(sorted(clusters.values(), key=lambda members: min(float(detections[i]["canonical_start_s"]) for i in members)), start=1):
        members = [detections[index] for index in member_indices]
        starts = np.asarray([float(member["canonical_start_s"]) for member in members])
        ends = np.asarray([float(member["canonical_end_s"]) for member in members])
        start_s = float(np.median(starts))
        end_s = float(np.median(ends))
        if end_s < start_s:
            start_s, end_s = end_s, start_s

        category_votes: dict[str, float] = {}
        station_interval_rows: list[dict[str, Any]] = []
        station_bar_conflicts: list[dict[str, Any]] = []
        representative = max(
            members,
            key=lambda item: float(item.get("level_db_peak") if item.get("level_db_peak") is not None else item.get("rms_db_peak", -999)),
        )
        for member in sorted(members, key=lambda item: item["station_id"]):
            station_id = member["station_id"]
            dominant_index = int(member.get("dominant_category_index", -1))
            category_code = ladder_codes[dominant_index] if 0 <= dominant_index < len(ladder_codes) else "UNKNOWN"
            vote_weight = max(1.0, float(member.get("level_db_peak") or member.get("rms_db_peak") or 0.0) + 100.0)
            category_votes[category_code] = category_votes.get(category_code, 0.0) + vote_weight
            station_grid = grid["station_grids"][station_id]
            station_shift = float(station_grid["shift_s"] or 0.0)
            station_bar = assign_bar_interval(
                float(member["start_s"]),
                float(member["end_s"]),
                bar_period,
                shift_s=station_shift,
                beats_per_bar=int(grid["beats_per_bar"]),
            )
            row = {
                "cluster_index": cluster_index,
                "station_id": station_id,
                "station_event_index": member["station_event_index"],
                "station_start_s": member["start_s"],
                "station_end_s": member["end_s"],
                "station_duration_s": member["duration_s"],
                "grid_shift_s": member["grid_shift_s"],
                "canonical_start_s": member["canonical_start_s"],
                "canonical_end_s": member["canonical_end_s"],
                "dominant_category": category_code,
                "centroid_mean_hz": member["centroid_mean_hz"],
                "hf_lf_ratio_mean": member["hf_lf_ratio_mean"],
                "level_db_peak": member.get("level_db_peak"),
                "station_primary_bar": station_bar["primary_bar"],
                "station_crossed_bars": ";".join(map(str, station_bar["crossed_bar_numbers"])),
                "station_bar_overlaps_json": station_bar["bar_overlaps"],
            }
            station_interval_rows.append(row)
            bar_assignment_rows.append(row)

        bar_end_pad_s = float(config.get("grid", {}).get("bar_end_pad_s", 0.0))
        global_bar = assign_bar_interval(
            start_s,
            end_s + bar_end_pad_s,
            bar_period,
            shift_s=0.0,
            beats_per_bar=int(grid["beats_per_bar"]),
        )
        primary_bar_overlap = next(
            (item for item in global_bar["bar_overlaps"] if item["bar_number"] == global_bar["primary_bar"]),
            global_bar["bar_overlaps"][0] if global_bar["bar_overlaps"] else None,
        )
        global_category = max(category_votes, key=category_votes.get) if category_votes else "UNKNOWN"
        conflicting_stations = [
            row["station_id"]
            for row in station_interval_rows
            if int(row["station_primary_bar"]) != global_bar["primary_bar"]
        ]
        if conflicting_stations:
            station_bar_conflicts.append(
                {
                    "event_cluster": cluster_index,
                    "global_primary_bar": global_bar["primary_bar"],
                    "conflicting_station_ids": conflicting_stations,
                    "resolution": "corrected station propagation shift and maximum-overlap canonical bar lattice",
                }
            )

        event_id = f"EVT-{cluster_index:03d}"
        timeline.append(
            {
                "event_id": event_id,
                "cluster_index": cluster_index,
                "start_s": round(start_s, 6),
                "end_s": round(end_s, 6),
                "duration_s": round(end_s - start_s, 6),
                "bar_number": int(global_bar["primary_bar"]),
                "bar_start_s": primary_bar_overlap["bar_start_s"] if primary_bar_overlap else None,
                "bar_end_s": primary_bar_overlap["bar_end_s"] if primary_bar_overlap else None,
                "bar_assignment_end_pad_s": round(bar_end_pad_s, 3),
                "crossed_bar_numbers": global_bar["crossed_bar_numbers"],
                "bar_overlaps": global_bar["bar_overlaps"],
                "bar_conflict_stations": conflicting_stations,
                "bar_conflict_resolution": "canonical shared bar grid after per-station shift correction" if conflicting_stations else "no conflict",
                "dominant_category": global_category,
                "representative_category": ladder_codes[int(representative["dominant_category_index"])]
                if 0 <= int(representative.get("dominant_category_index", -1)) < len(ladder_codes)
                else "UNKNOWN",
                "category_by_station": {
                    row["station_id"]: row["dominant_category"] for row in station_interval_rows
                },
                "category_votes": {key: round(value, 3) for key, value in category_votes.items()},
                "centroid_mean_hz": representative["centroid_mean_hz"],
                "hf_lf_ratio_mean": representative["hf_lf_ratio_mean"],
                "member_station_ids": sorted(member["station_id"] for member in members),
                "station_count": len(members),
                "station_intervals": station_interval_rows,
                "localization": None,
            }
        )

    timeline.sort(key=lambda item: item["start_s"])
    for new_index, event in enumerate(timeline, start=1):
        event["event_id"] = f"EVT-{new_index:03d}"
        event["cluster_index"] = new_index
    return timeline, bar_assignment_rows
