"""Annotation-driven dialogue gates that preserve every declared pause."""

from __future__ import annotations

import numpy as np

from .constants import (
    DEFAULT_FRAME_SIZE,
    DEFAULT_HOP_SIZE,
    DEFAULT_SAMPLE_RATE,
    db_from_amplitude,
)


def frame_starts_for_length(length: int, frame_size: int, hop_size: int) -> np.ndarray:
    if length <= 0:
        return np.zeros(0, dtype=np.int64)
    return np.arange(0, int(length), int(hop_size), dtype=np.int64)


def _sample_labels(
    length: int, annotations: list[dict], silence_intervals: list[tuple[int, int]]
) -> np.ndarray:
    """Return 0=silence, 1=voiced, 2=unvoiced for every sample."""

    labels = np.zeros(int(length), dtype=np.uint8)
    for item in annotations:
        start = max(0, int(item["start_sample"]))
        end = min(int(length), int(item["end_sample"]))
        if end <= start:
            continue
        if item["kind"] == "voiced":
            labels[start:end] = 1
        elif item["kind"] == "unvoiced":
            labels[start:end] = 2
    for start, end in silence_intervals:
        labels[max(0, start) : min(int(length), end)] = 0
    return labels


def _merge_frame_intervals(mask: np.ndarray, frame_starts: np.ndarray, hop: int) -> list[dict]:
    intervals: list[dict] = []
    indices = np.flatnonzero(mask)
    if indices.size == 0:
        return intervals
    start_index = int(indices[0])
    previous = int(indices[0])
    for raw_index in indices[1:]:
        index = int(raw_index)
        if index != previous + 1:
            intervals.append(
                {
                    "start_frame": start_index,
                    "end_frame": previous,
                    "start_sample": int(frame_starts[start_index]),
                    "end_sample": int(frame_starts[previous] + hop),
                }
            )
            start_index = index
        previous = index
    intervals.append(
        {
            "start_frame": start_index,
            "end_frame": previous,
            "start_sample": int(frame_starts[start_index]),
            "end_sample": int(frame_starts[previous] + hop),
        }
    )
    return intervals


def build_gates(
    chapter: dict,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    dialogue: np.ndarray | None = None,
) -> dict:
    """Construct frame gates directly from phoneme and pause annotations.

    Gate smoothing is deliberately not allowed to cross a silence annotation.
    The ``speech_active`` gate is the hard mask consumed by the gain solver.
    """

    length = int(chapter["duration_samples"])
    frame_starts = frame_starts_for_length(length, frame_size, hop_size)
    centers = np.minimum(
        frame_starts + frame_size // 2, np.maximum(0, length - 1)
    ).astype(np.int64)
    pauses = [
        (int(item["start_sample"]), int(item["end_sample"]))
        for item in chapter.get("pauses", [])
    ]
    labels_samples = _sample_labels(length, chapter.get("phonemes", []), pauses)
    labels = labels_samples[centers] if length else np.zeros(0, dtype=np.uint8)

    voiced = labels == 1
    unvoiced = labels == 2
    silence = labels == 0
    speech_active = voiced | unvoiced
    pause_gate = silence.copy()

    # A pause is represented explicitly so no smoothing operation can remove it.
    for start, end in pauses:
        center_in_pause = (centers >= start) & (centers < end)
        pause_gate |= center_in_pause
        speech_active &= ~center_in_pause
        voiced &= ~center_in_pause
        unvoiced &= ~center_in_pause
        silence |= center_in_pause

    if dialogue is not None:
        padded = np.zeros((frame_starts.size, frame_size), dtype=np.float64)
        for number, start in enumerate(frame_starts):
            chunk = np.asarray(dialogue[start : start + frame_size], dtype=np.float64)
            padded[number, : chunk.size] = chunk
        raw_envelope = db_from_amplitude(np.sqrt(np.mean(padded**2, axis=1)))
        raw_envelope[pause_gate] = -120.0
    else:
        raw_envelope = np.zeros(frame_starts.size, dtype=np.float64)

    duration_s = length / sample_rate
    pause_preserved = True
    pause_frame_counts: list[dict] = []
    for item in chapter.get("pauses", []):
        start = int(item["start_sample"])
        end = int(item["end_sample"])
        count = int(np.count_nonzero((centers >= start) & (centers < end) & pause_gate))
        if end - start >= max(2 * hop_size, int(0.03 * sample_rate)) and count == 0:
            pause_preserved = False
        pause_frame_counts.append(
            {
                "id": item["id"],
                "start_s": start / sample_rate,
                "end_s": end / sample_rate,
                "gate_frames": count,
            }
        )

    return {
        "frame_starts": frame_starts,
        "frame_size": int(frame_size),
        "hop_size": int(hop_size),
        "sample_rate": int(sample_rate),
        "duration_samples": length,
        "duration_s": duration_s,
        "voiced": voiced.astype(np.uint8),
        "unvoiced": unvoiced.astype(np.uint8),
        "silence": silence.astype(np.uint8),
        "speech_active": speech_active.astype(np.uint8),
        "pause": pause_gate.astype(np.uint8),
        "raw_envelope_db": raw_envelope,
        "pause_intervals": _merge_frame_intervals(pause_gate, frame_starts, hop_size),
        "pause_preserved": bool(pause_preserved),
        "pause_frame_counts": pause_frame_counts,
        "gate_source": "phoneme_annotations_hard_mask",
    }
