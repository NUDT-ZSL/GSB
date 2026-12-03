"""Causal adaptive dual-threshold event detector."""

from __future__ import annotations

import numpy as np

from .features import compute_frame_features


def detect_events(
    audio: np.ndarray, sample_rate: int, analysis: dict
) -> tuple[list[dict], dict]:
    frame_length = int(analysis["frame_length"])
    hop_length = int(analysis["hop_length"])
    features = compute_frame_features(audio, sample_rate, frame_length, hop_length)
    energy_db = features["energy_db"]
    flatness = features["flatness"]
    harmonicity = features["harmonicity"]
    starts = features["starts"]
    frame_count = len(energy_db)
    if frame_count == 0:
        features.update(
            {
                "noise_floor_db": np.empty(0),
                "threshold_on_db": np.empty(0),
                "threshold_off_db": np.empty(0),
                "active": np.empty(0, dtype=bool),
            }
        )
        return [], features

    window_frames = max(1, int(round(float(analysis["noise_window_seconds"]) * sample_rate / hop_length)))
    hangover_frames = max(
        0, int(round(float(analysis["hangover_seconds"]) * sample_rate / hop_length))
    )
    noise_quantile = float(analysis["noise_quantile"])
    onset_margin = float(analysis["onset_margin_db"])
    release_margin = float(analysis["release_margin_db"])
    minimum_activity = float(analysis["minimum_activity_db"])
    flatness_gate = float(analysis["flatness_gate"])
    harmonicity_gate = float(analysis["harmonicity_gate"])
    high_energy_gate = float(analysis["high_energy_gate_db"])

    noise_floor_db = np.empty(frame_count, dtype=np.float64)
    threshold_on_db = np.empty(frame_count, dtype=np.float64)
    threshold_off_db = np.empty(frame_count, dtype=np.float64)
    active_flags = np.zeros(frame_count, dtype=bool)
    quiet_history: list[float] = []
    active_runs: list[tuple[int, int]] = []
    is_active = False
    run_start = -1
    last_above = -1
    frozen_floor = 0.0

    for frame_index in range(frame_count):
        current_energy = float(energy_db[frame_index])
        if not is_active:
            history = quiet_history[-window_frames:]
            if history:
                floor = float(np.quantile(np.asarray(history), noise_quantile))
            else:
                floor = current_energy
            onset_threshold = floor + onset_margin
            release_threshold = floor + release_margin
            tonal = (
                float(flatness[frame_index]) <= flatness_gate
                and float(harmonicity[frame_index]) >= harmonicity_gate
            )
            high_energy = current_energy >= floor + high_energy_gate
            candidate = current_energy >= onset_threshold and (tonal or high_energy)
            if candidate:
                is_active = True
                run_start = frame_index
                last_above = frame_index
                frozen_floor = floor
            else:
                quiet_history.append(current_energy)
        else:
            floor = frozen_floor
            onset_threshold = floor + onset_margin
            release_threshold = floor + release_margin
            tonal = (
                float(flatness[frame_index]) <= flatness_gate
                and float(harmonicity[frame_index]) >= harmonicity_gate
            )
            high_energy = current_energy >= floor + high_energy_gate
            above = (
                current_energy >= release_threshold + minimum_activity
                and (tonal or high_energy)
            )
            if above:
                last_above = frame_index
            if frame_index - last_above > hangover_frames:
                is_active = False
                active_runs.append((run_start, last_above))
                quiet_history.append(current_energy)
        noise_floor_db[frame_index] = floor
        threshold_on_db[frame_index] = onset_threshold
        threshold_off_db[frame_index] = release_threshold
        if is_active:
            active_flags[frame_index] = True
        elif run_start >= 0 and last_above >= 0:
            active_flags[run_start : last_above + 1] = True

    if is_active and run_start >= 0:
        active_runs.append((run_start, last_above))
        active_flags[run_start : last_above + 1] = True

    gap_frames = max(
        0, int(round(float(analysis["event_gap_seconds"]) * sample_rate / hop_length))
    )
    merged_runs: list[list[int]] = []
    for start, end in active_runs:
        if not merged_runs or start - merged_runs[-1][1] - 1 > gap_frames:
            merged_runs.append([start, end])
        else:
            merged_runs[-1][1] = max(merged_runs[-1][1], end)

    events = []
    timeline_active = np.zeros(frame_count, dtype=bool)
    event_index_per_frame = np.full(frame_count, -1, dtype=np.int32)
    for index, (start_frame, end_frame) in enumerate(merged_runs):
        if end_frame < start_frame:
            continue
        peak_frame = start_frame + int(np.argmax(energy_db[start_frame : end_frame + 1]))
        start_sample = int(starts[start_frame])
        end_sample = min(
            int(starts[end_frame] + frame_length),
            int(starts[-1] + frame_length),
        )
        events.append(
            {
                "detected_id": f"det_{index + 1:03d}",
                "start_frame": int(start_frame),
                "end_frame": int(end_frame),
                "peak_frame": int(peak_frame),
                "start_sample": start_sample,
                "end_sample": end_sample,
                "start_seconds": round(start_sample / sample_rate, 6),
                "end_seconds": round(end_sample / sample_rate, 6),
                "peak_seconds": round(int(starts[peak_frame]) / sample_rate, 6),
            }
        )
        timeline_active[start_frame : end_frame + 1] = True
        event_index_per_frame[start_frame : end_frame + 1] = index

    features.update(
        {
            "noise_floor_db": noise_floor_db,
            "threshold_on_db": threshold_on_db,
            "threshold_off_db": threshold_off_db,
            "active": active_flags,
            "timeline_active": timeline_active,
            "event_index_per_frame": event_index_per_frame,
        }
    )
    return events, features
