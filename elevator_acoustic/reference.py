"""Independent percentile-envelope reference detector."""

from __future__ import annotations

import numpy as np

from .features import compute_frame_features


def reference_detect(
    audio: np.ndarray, sample_rate: int, analysis: dict
) -> tuple[list[dict], dict]:
    """Detect activity with a global percentile baseline and envelope hysteresis.

    This intentionally does not use the causal rolling floor or tonal gate of the
    primary detector. It serves as an independent boundary cross-check.
    """

    frame_length = int(analysis["frame_length"])
    hop_length = int(analysis["hop_length"])
    features = compute_frame_features(audio, sample_rate, frame_length, hop_length)
    energy = features["energy_db"]
    starts = features["starts"]
    if len(energy) == 0:
        features.update(
            {
                "reference_floor_db": np.empty(0),
                "reference_on_db": np.empty(0),
                "reference_off_db": np.empty(0),
                "active": np.empty(0, dtype=bool),
            }
        )
        return [], features

    baseline = float(np.quantile(energy, 0.12))
    on_db = baseline + 6.5
    off_db = baseline + 2.8
    flatness_gate = float(analysis["flatness_gate"])
    harmonicity_gate = float(analysis["harmonicity_gate"])
    hangover_frames = max(
        1, int(round(0.18 * sample_rate / hop_length))
    )
    gap_frames = max(
        1, int(round(float(analysis["event_gap_seconds"]) * sample_rate / hop_length))
    )

    active_flags = np.zeros(len(energy), dtype=bool)
    runs: list[list[int]] = []
    current_start: int | None = None
    last_above = -1
    for index, value in enumerate(energy):
        threshold = on_db if current_start is None else off_db
        tonal = (
            float(features["flatness"][index]) <= flatness_gate
            and float(features["harmonicity"][index]) >= harmonicity_gate
        )
        above = value >= threshold and tonal
        if current_start is None:
            if above:
                current_start = index
                last_above = index
        elif above:
            last_above = index
        elif index - last_above > hangover_frames:
            runs.append([current_start, last_above])
            current_start = None
    if current_start is not None:
        runs.append([current_start, last_above])

    merged: list[list[int]] = []
    for start, end in runs:
        if not merged or start - merged[-1][1] - 1 > gap_frames:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    events = []
    for index, (start_frame, end_frame) in enumerate(merged):
        peak_frame = start_frame + int(np.argmax(energy[start_frame : end_frame + 1]))
        start_sample = int(starts[start_frame])
        end_sample = min(
            int(starts[end_frame] + frame_length),
            int(starts[-1] + frame_length),
        )
        events.append(
            {
                "detected_id": f"ref_{index + 1:03d}",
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
        active_flags[start_frame : end_frame + 1] = True

    features.update(
        {
            "noise_floor_db": np.full(len(energy), baseline),
            "reference_floor_db": np.full(len(energy), baseline),
            "reference_on_db": np.full(len(energy), on_db),
            "reference_off_db": np.full(len(energy), off_db),
            "active": active_flags,
        }
    )
    return events, features
