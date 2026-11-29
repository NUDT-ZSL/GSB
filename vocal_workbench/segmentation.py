from __future__ import annotations

import math
from typing import Any

import numpy as np


def _interval_contains(intervals: list[dict[str, Any]], center: int) -> dict[str, Any] | None:
    for interval in intervals:
        if interval["start_sample"] <= center < interval["end_sample"]:
            return interval
    return None


def _split_indices(
    indices: np.ndarray,
    frames: list[dict[str, Any]],
    jump_threshold: float,
) -> list[tuple[int, int]]:
    if indices.size == 0:
        return []
    runs: list[tuple[int, int]] = []
    run_start = int(indices[0])
    previous = int(indices[0])
    for current_value in indices[1:]:
        current = int(current_value)
        f0_prev = float(frames[previous]["f0_hz"])
        f0_cur = float(frames[current]["f0_hz"])
        semitone_jump = abs(12.0 * math.log2(max(f0_cur, 1e-9) / max(f0_prev, 1e-9)))
        confidence_drop = float(frames[previous]["confidence"]) - float(
            frames[current]["confidence"]
        )
        energy_drop = float(frames[previous]["energy_db"]) - float(
            frames[current]["energy_db"]
        )
        if (
            semitone_jump > jump_threshold
            or confidence_drop > 0.48
            or (energy_drop > 15.0 and semitone_jump > 0.45)
        ):
            runs.append((run_start, previous))
            run_start = current
        previous = current
    runs.append((run_start, int(indices[-1])))
    return runs


def segment_notes(
    signal: np.ndarray,
    sample_rate: int,
    pitch_analysis: dict[str, Any],
    annotations: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Segment vowel voicing into notes constrained by phoneme vowel intervals."""
    config = config or {}
    jump_threshold = float(config.get("note_pitch_jump_semitones", 1.35))
    frames = pitch_analysis["frames"]
    vowels = list(annotations.get("vowels", []))
    truth_notes = {
        item["note_id"]: item for item in annotations.get("truth_notes", [])
    }
    reference = {
        item["note_id"]: item for item in annotations.get("reference_pitch", [])
    }
    durations = {
        item["note_id"]: float(item["target_duration_seconds"])
        for item in annotations.get("target_durations", [])
    }
    notes: list[dict[str, Any]] = []

    for vowel in vowels:
        note_hint = vowel.get("note_id")
        frame_indices = np.asarray(
            [
                item["index"]
                for item in frames
                if item["voiced"]
                and vowel["start_sample"]
                <= int(item["center_sample"])
                < vowel["end_sample"]
                and float(item["energy_db"]) > -50.0
            ],
            dtype=np.int64,
        )
        if frame_indices.size == 0:
            continue
        runs = _split_indices(frame_indices, frames, jump_threshold)
        for run_number, (start_index, end_index) in enumerate(runs):
            run_frames = [frames[index] for index in range(start_index, end_index + 1)]
            voiced_f0 = np.asarray(
                [item["f0_hz"] for item in run_frames if item["voiced"]], dtype=np.float64
            )
            voiced_f0 = voiced_f0[voiced_f0 > 0]
            if voiced_f0.size == 0:
                continue
            representative = float(np.median(voiced_f0))
            voiced_ratio = float(
                np.mean([bool(item["voiced"]) for item in run_frames])
            )
            if run_number == 0:
                start_sample = int(vowel["start_sample"])
            else:
                start_sample = max(
                    int(vowel["start_sample"]),
                    int(frames[start_index]["center_sample"]) - 128,
                )
            if run_number == len(runs) - 1:
                end_sample = int(vowel["end_sample"])
            else:
                end_sample = min(
                    int(vowel["end_sample"]),
                    int(frames[end_index]["center_sample"]) + 128,
                )
            if end_sample - start_sample < 1024:
                continue
            note_id = (
                str(note_hint)
                if note_hint and len(runs) == 1
                else f"{note_hint or 'N'}-{run_number + 1}"
            )
            truth = truth_notes.get(str(note_hint), {})
            ref = reference.get(str(note_hint), {})
            notes.append(
                {
                    "note_id": note_id,
                    "source_note_id": str(note_hint) if note_hint else note_id,
                    "start_sample": start_sample,
                    "end_sample": end_sample,
                    "duration_samples": end_sample - start_sample,
                    "start_s": start_sample / sample_rate,
                    "end_s": end_sample / sample_rate,
                    "first_voiced_frame": int(run_frames[0]["index"]),
                    "last_voiced_frame": int(run_frames[-1]["index"]),
                    "first_voiced_center_sample": int(run_frames[0]["center_sample"]),
                    "last_voiced_center_sample": int(run_frames[-1]["center_sample"]),
                    "representative_f0_hz": representative,
                    "voiced_ratio": voiced_ratio,
                    "boundary_start_kind": (
                        "sequence_start" if run_number == 0 else "pitch_or_energy_drop"
                    ),
                    "boundary_end_kind": (
                        "voicing_transition"
                        if run_number == len(runs) - 1
                        else "pitch_or_energy_drop"
                    ),
                    "vowel_start_sample": int(vowel["start_sample"]),
                    "vowel_end_sample": int(vowel["end_sample"]),
                    "reference_f0_hz": float(ref.get("f0_hz", truth.get("reference_f0_hz", 0.0))),
                    "reference_midi": float(ref.get("midi", truth.get("midi", 0.0))),
                    "target_duration_seconds": float(
                        durations.get(str(note_hint), 0.0)
                    ),
                    "expected_formants_hz": list(truth.get("formants_hz", [])),
                    "frame_indices": [
                        int(item["index"]) for item in run_frames
                    ],
                }
            )
    notes.sort(key=lambda item: item["start_sample"])
    for index, note in enumerate(notes, start=1):
        note["index"] = index
    return notes


def validate_segmentation(
    notes: list[dict[str, Any]],
    annotations: dict[str, Any],
    pitch_analysis: dict[str, Any],
) -> dict[str, Any]:
    voiced_centers = [
        frame["center_sample"]
        for frame in pitch_analysis["frames"]
        if frame["voiced"]
    ]
    intervals = [(note["start_sample"], note["end_sample"]) for note in notes]
    all_covered = all(
        any(start <= center < end for start, end in intervals)
        for center in voiced_centers
    )
    vowel_intervals = [
        (item["start_sample"], item["end_sample"])
        for item in annotations.get("vowels", [])
    ]
    inside_vowels = all(
        any(v_start <= note["start_sample"] and note["end_sample"] <= v_end
            for v_start, v_end in vowel_intervals)
        for note in notes
    )
    monotonic = True
    previous_end = -1
    for note in notes:
        if note["start_sample"] < previous_end:
            monotonic = False
        previous_end = note["end_sample"]
    silence_ok = True
    for note in notes:
        for phoneme in annotations.get("phonemes", []):
            if phoneme["type"] == "silence" and not (
                note["end_sample"] <= phoneme["start_sample"]
                or note["start_sample"] >= phoneme["end_sample"]
            ):
                silence_ok = False
    return {
        "all_voiced_frames_covered": bool(all_covered),
        "notes_inside_vowel_intervals": bool(inside_vowels),
        "vowel_note_order_monotonic": bool(monotonic),
        "silence_not_merged": bool(silence_ok),
    }
