from __future__ import annotations

import bisect
import math
from typing import Any

import numpy as np

from .audio import DetectionResult, energy_envelope
from .timing import TimingPlan


def build_alignment_report(
    original_samples: np.ndarray,
    retimed_samples: np.ndarray,
    detection: DetectionResult,
    plan: TimingPlan,
    alignment_band_ms: float,
    alignment_max_step_frames: int,
) -> dict[str, Any]:
    frame_length = detection.frame_length
    hop_length = detection.hop_length
    sr = detection.sample_rate
    original_energy, original_starts, _ = energy_envelope(
        original_samples, frame_length, hop_length
    )
    retimed_energy, retimed_starts, retimed_ends = energy_envelope(
        retimed_samples, frame_length, hop_length
    )
    original_count = len(original_energy)
    retimed_count = len(retimed_energy)
    if original_count == 0 or retimed_count == 0:
        return {
            "monotonic": True,
            "frame_count_original": original_count,
            "frame_count_retimed": retimed_count,
            "frame_mapping": [],
            "speech_mappings": [],
            "swallowed_speech_segments": [],
            "overlapping_speech_segments": [],
            "compensation": {"status": "unavailable", "reason": "empty_envelope"},
        }

    expected_frames = _expected_frame_mapping(
        original_starts,
        frame_length,
        len(original_samples),
        plan,
        hop_length,
        retimed_count,
    )
    band_frames = max(2, int(math.ceil(alignment_band_ms / detection.hop_ms)))
    max_step = max(
        int(alignment_max_step_frames),
        int(math.ceil(2.0 * retimed_count / max(1, original_count)) + 2),
    )
    normalized_original = _normalize(original_energy)
    normalized_retimed = _normalize(retimed_energy)
    path = _aligned_path(
        normalized_original,
        normalized_retimed,
        expected_frames,
        band_frames,
        max_step,
    )
    monotonic = all(path[index] <= path[index + 1] for index in range(len(path) - 1))
    if not monotonic:
        path = np.maximum.accumulate(np.asarray(path, dtype=np.int64))

    frame_rows: list[dict[str, Any]] = []
    deltas: list[float] = []
    for original_index, retimed_index in enumerate(path):
        delta = abs(
            float(original_energy[original_index] - retimed_energy[retimed_index])
        )
        deltas.append(delta)
        frame_rows.append(
            {
                "original_frame": original_index,
                "original_sample_start": int(original_starts[original_index]),
                "original_time_seconds": round(
                    original_starts[original_index] / sr, 9
                ),
                "original_energy_db": round(
                    float(original_energy[original_index]), 9
                ),
                "retimed_frame": int(retimed_index),
                "retimed_sample_start": int(retimed_starts[retimed_index]),
                "retimed_time_seconds": round(
                    retimed_starts[retimed_index] / sr, 9
                ),
                "retimed_energy_db": round(float(retimed_energy[retimed_index]), 9),
                "envelope_absolute_difference_db": round(delta, 9),
                "expected_retimed_frame": int(expected_frames[original_index]),
                "alignment_shift_frames": int(
                    retimed_index - expected_frames[original_index]
                ),
            }
        )

    speech_mappings = _speech_mappings(
        detection=detection,
        plan=plan,
        path=path,
        retimed_count=retimed_count,
        frame_length=frame_length,
        hop_length=hop_length,
        band_frames=band_frames,
    )
    swallowed = [
        mapping for mapping in speech_mappings if mapping["status"] == "swallowed"
    ]
    overlapping = [
        mapping
        for mapping in speech_mappings
        if mapping.get("overlap_frames", 0) > 1
    ]
    unique_retimed = sorted({int(value) for value in path})
    compensation = {
        "status": "monotonic_complete" if monotonic else "forced_monotonic",
        "alignment_method": "banded_dynamic_time_warping",
        "band_frames": band_frames,
        "maximum_step_frames": max_step,
        "mapped_original_frames": len(path),
        "unique_retimed_frames": len(unique_retimed),
        "retimed_frames_without_original_mapping": max(
            0, retimed_count - len(unique_retimed)
        ),
        "mean_abs_envelope_difference_db": round(float(np.mean(deltas)), 9),
        "max_abs_envelope_difference_db": round(float(np.max(deltas)), 9),
        "swallowed_speech_segment_count": len(swallowed),
        "overlapping_speech_segment_count": len(overlapping),
        "frame_mapping_complete": len(path) == original_count,
        "timeline_sample_consistent": len(retimed_samples) == plan.output_samples,
        "retimed_samples": len(retimed_samples),
        "retimed_frame_sample_end_max": int(retimed_ends[-1]),
    }
    return {
        "monotonic": monotonic,
        "frame_count_original": original_count,
        "frame_count_retimed": retimed_count,
        "frame_mapping": frame_rows,
        "speech_mappings": speech_mappings,
        "swallowed_speech_segments": swallowed,
        "overlapping_speech_segments": overlapping,
        "compensation": compensation,
        "parameters": {
            "frame_length_samples": frame_length,
            "hop_length_samples": hop_length,
            "frame_ms": detection.frame_ms,
            "hop_ms": detection.hop_ms,
            "alignment_band_ms": alignment_band_ms,
            "alignment_max_step_frames": alignment_max_step_frames,
        },
    }


def _normalize(values: np.ndarray) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    median = float(np.median(array))
    centered = array - median
    scale = float(np.std(centered))
    if scale <= 1e-12:
        return np.zeros_like(centered)
    return centered / scale


def _expected_frame_mapping(
    original_starts: np.ndarray,
    frame_length: int,
    original_sample_count: int,
    plan: TimingPlan,
    hop_length: int,
    retimed_count: int,
) -> np.ndarray:
    entries = plan.timeline
    starts = [entry.original_sample_start for entry in entries]
    mapping = np.empty(len(original_starts), dtype=np.int64)
    for index, frame_start in enumerate(original_starts):
        center = float(frame_start) + frame_length / 2.0
        center = min(center, max(0.0, original_sample_count - 0.5))
        position = bisect.bisect_right(starts, center) - 1
        position = min(max(position, 0), len(entries) - 1)
        entry = entries[position]
        original_length = entry.original_sample_end - entry.original_sample_start
        if original_length <= 0:
            local = 0.0
        else:
            local = (center - entry.original_sample_start) / original_length
            local = min(max(local, 0.0), 1.0)
        if entry.output_samples <= 0:
            output_position = float(entry.output_sample_start)
        else:
            output_position = entry.output_sample_start + local * (
                entry.output_samples - 1
            )
        mapped_frame = int(round(output_position / hop_length))
        mapping[index] = min(max(mapped_frame, 0), retimed_count - 1)
    return np.maximum.accumulate(mapping)


def _aligned_path(
    original: np.ndarray,
    retimed: np.ndarray,
    expected: np.ndarray,
    band_frames: int,
    max_step: int,
) -> np.ndarray:
    original_count = len(original)
    retimed_count = len(retimed)
    if original_count == 1:
        index = min(max(int(expected[0]), 0), retimed_count - 1)
        return np.asarray([index], dtype=np.int64)

    predecessors: list[dict[int, int]] = []
    previous_costs: dict[int, float] = {}
    previous_lo = 0
    for row in range(original_count):
        center = int(expected[row])
        lo = max(0, center - band_frames)
        hi = min(retimed_count - 1, center + band_frames)
        costs: dict[int, float] = {}
        back: dict[int, int] = {}
        advance_target = (
            float(expected[row] - expected[row - 1]) if row > 0 else 0.0
        )
        for retimed_index in range(lo, hi + 1):
            envelope_cost = abs(
                float(original[row]) - float(retimed[retimed_index])
            )
            center_penalty = 0.03 * abs(retimed_index - center)
            if row == 0:
                costs[retimed_index] = envelope_cost + center_penalty
                back[retimed_index] = -1
                continue
            best_cost = math.inf
            best_previous = -1
            step_lo = max(previous_lo, retimed_index - max_step)
            for previous_index in range(step_lo, retimed_index + 1):
                prior = previous_costs.get(previous_index)
                if prior is None:
                    continue
                transition = 0.10 * abs(
                    (retimed_index - previous_index) - advance_target
                )
                candidate = prior + transition
                if candidate < best_cost:
                    best_cost = candidate
                    best_previous = previous_index
            if best_previous >= 0:
                costs[retimed_index] = envelope_cost + center_penalty + best_cost
                back[retimed_index] = best_previous
        if not costs:
            best_previous = min(
                previous_costs, key=lambda item: previous_costs[item]
            )
            current_index = min(max(center, best_previous), retimed_count - 1)
            costs[current_index] = (
                abs(float(original[row]) - float(retimed[current_index])) + 0.1
            )
            back[current_index] = best_previous
            lo = current_index
            hi = current_index
        predecessors.append(back)
        previous_costs = costs
        previous_lo = lo

    final_candidates = list(previous_costs)
    final_index = min(
        final_candidates,
        key=lambda item: previous_costs[item]
        + 0.01 * abs(item - (retimed_count - 1)),
    )
    path = [final_index]
    for row in range(original_count - 1, 0, -1):
        final_index = predecessors[row][final_index]
        if final_index < 0:
            final_index = 0
        path.append(final_index)
    path.reverse()
    return np.asarray(path, dtype=np.int64)


def _speech_mappings(
    detection: DetectionResult,
    plan: TimingPlan,
    path: np.ndarray,
    retimed_count: int,
    frame_length: int,
    hop_length: int,
    band_frames: int,
) -> list[dict[str, Any]]:
    timeline_by_segment = {
        entry.segment.index: entry for entry in plan.timeline if entry.segment.kind == "speech"
    }
    mappings: list[dict[str, Any]] = []
    previous_end: int | None = None
    for speech_ordinal, segment in enumerate(detection.speech_segments):
        entry = timeline_by_segment[segment.index]
        original_frames = list(range(segment.start_frame, segment.end_frame + 1))
        original_frames = [
            index for index in original_frames if 0 <= index < len(path)
        ]
        if not original_frames:
            mapped_start = 0
            mapped_end = 0
        else:
            values = [int(path[index]) for index in original_frames]
            mapped_start = min(values)
            mapped_end = max(values)
        mapped_frames = max(1, mapped_end - mapped_start + 1)
        expected_start = min(
            retimed_count - 1, max(0, entry.output_sample_start // hop_length)
        )
        if entry.output_samples > 0:
            expected_end = min(
                retimed_count - 1,
                max(expected_start, (entry.output_sample_end - 1) // hop_length),
            )
        else:
            expected_end = expected_start
        expected_frames = max(1, expected_end - expected_start + 1)
        ratio = mapped_frames / expected_frames
        status = "mapped"
        notes: list[str] = []
        if expected_frames > 1 and mapped_frames == 1:
            status = "swallowed"
            notes.append("alignment_maps_multiple_expected_frames_to_one")
        elif ratio < 0.5:
            status = "swallowed"
            notes.append("mapped_span_less_than_half_expected_span")
        elif mapped_start > expected_end + band_frames:
            status = "swallowed"
            notes.append("mapped_span_lies_after_expected_span")
        elif mapped_end < expected_start - band_frames:
            status = "swallowed"
            notes.append("mapped_span_lies_before_expected_span")
        overlap_frames = 0
        if previous_end is not None:
            overlap_frames = max(0, previous_end - mapped_start + 1)
        mapping = {
            "speech_index": speech_ordinal,
            "segment_index": segment.index,
            "original_frame_start": segment.start_frame,
            "original_frame_end": segment.end_frame,
            "original_sample_start": segment.sample_start,
            "original_sample_end": segment.sample_end,
            "retimed_mapped_frame_start": mapped_start,
            "retimed_mapped_frame_end": mapped_end,
            "retimed_mapped_frame_count": mapped_frames,
            "expected_retimed_frame_start": expected_start,
            "expected_retimed_frame_end": expected_end,
            "expected_retimed_frame_count": expected_frames,
            "retimed_sample_start": entry.output_sample_start,
            "retimed_sample_end": entry.output_sample_end,
            "mapped_to_expected_ratio": round(ratio, 9),
            "overlap_frames": int(overlap_frames),
            "status": status,
            "notes": notes,
        }
        mappings.append(mapping)
        previous_end = mapped_end
    return mappings
