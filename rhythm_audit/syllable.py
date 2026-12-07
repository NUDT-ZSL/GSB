"""发音段内音节切分（能量谷 + 谱平坦度变化）与逐音节参考偏移判定。"""

from __future__ import annotations

from typing import Any

import numpy as np

from .vad import frame_signal

STATUS_EARLY = "early_out_of_tolerance"
STATUS_LATE = "late_out_of_tolerance"
STATUS_WITHIN = "within_tolerance"


def segment_syllables(
    samples: np.ndarray,
    sample_rate: int,
    voiced_segments: list[dict[str, int]],
    annotation: dict[str, Any],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    """按题目音节序列在每个发音段内切出音节边界并计算参考偏移。"""
    tolerance_ms = float(config["syllable"]["offset_tolerance_ms"])
    tolerance_samples = int(round(sample_rate * tolerance_ms / 1000.0))
    min_duration = int(round(sample_rate * float(config["syllable"]["min_duration_ms"]) / 1000.0))
    valley_depth = float(config["syllable"]["valley_min_depth_db"])

    expected_syllables = [
        item for sentence in annotation["sentences"] for item in sentence["syllables"]
    ]
    results: list[dict[str, Any]] = []
    measured = _measure_all_syllables(
        samples, sample_rate, voiced_segments, min_duration, valley_depth, config
    )
    matched = _align_dynamic_time_warping(measured, expected_syllables, sample_rate)
    for measured_syllable, syllable in matched:
        start_sample = measured_syllable["start_sample"]
        end_sample = measured_syllable["end_sample"]
        segment_index = measured_syllable["voiced_segment_index"]
        segment_start = measured_syllable["segment_start"]
        segment_end = measured_syllable["segment_end"]
        reference_start = int(round(sample_rate * syllable["start_ms"] / 1000.0))
        reference_end = int(round(sample_rate * syllable["end_ms"] / 1000.0))
        offset = start_sample - reference_start
        if offset < -tolerance_samples:
            status = STATUS_EARLY
        elif offset > tolerance_samples:
            status = STATUS_LATE
        else:
            status = STATUS_WITHIN
        results.append(
            {
                "syllable_id": f"{syllable['sentence_id']}:{syllable['index_in_sentence']}",
                "sentence_id": syllable["sentence_id"],
                "index_in_sentence": syllable["index_in_sentence"],
                "word": syllable["word"],
                "voiced_segment_index": segment_index,
                "start_sample": int(start_sample),
                "end_sample": int(end_sample),
                "reference_start_sample": int(reference_start),
                "reference_end_sample": int(reference_end),
                "start_offset_samples": int(offset),
                "start_offset_ms": round(offset / sample_rate * 1000.0, 3),
                "measured_duration_ms": round(
                    (end_sample - start_sample) / sample_rate * 1000.0, 3
                ),
                "reference_duration_ms": round(
                    (reference_end - reference_start) / sample_rate * 1000.0, 3
                ),
                "status": status,
                "tolerance_ms": tolerance_ms,
                "boundary_evidence": {
                    "segment_start_sample": int(segment_start),
                    "segment_end_sample": int(segment_end),
                    "valley_start_sample": int(start_sample),
                    "valley_end_sample": int(end_sample),
                },
            }
        )
    return results


def _measure_all_syllables(
    samples: np.ndarray,
    sample_rate: int,
    voiced_segments: list[dict[str, int]],
    min_duration: int,
    valley_depth: float,
    config: dict[str, Any],
) -> list[dict[str, int]]:
    """纯能量谷检测确定每个发音段内实测音节，不参考题目时间窗。"""
    measured: list[dict[str, int]] = []
    for segment_index, segment in enumerate(voiced_segments):
        region = samples[segment["start_sample"] : segment["end_sample"]]
        frames = frame_signal(region, sample_rate, config)
        hop = int(frames["hop"])
        valley_frames = _detect_valley_frames(
            frames["energy_db"], frames["spectral_flatness"], min_duration, hop, valley_depth
        )
        boundaries = [segment["start_sample"]]
        envelope = _energy_envelope(region, hop)
        for frame_index in valley_frames:
            rough = int(frames["frame_start"][frame_index])
            refined = _refine_boundary(envelope, rough, hop)
            candidate = segment["start_sample"] + refined
            if candidate > boundaries[-1] + min_duration // 2:
                boundaries.append(min(candidate, segment["end_sample"] - 1))
        boundaries.append(segment["end_sample"])
        boundaries = sorted(set(boundaries))
        for index in range(len(boundaries) - 1):
            measured.append(
                {
                    "voiced_segment_index": segment_index,
                    "start_sample": boundaries[index],
                    "end_sample": boundaries[index + 1],
                    "segment_start": segment["start_sample"],
                    "segment_end": segment["end_sample"],
                }
            )
    return measured


def _align_dynamic_time_warping(
    measured: list[dict[str, int]],
    expected_syllables: list[dict[str, Any]],
    sample_rate: int,
) -> list[tuple[dict[str, int], dict[str, Any]]]:
    """带锚点约束的保序 1:1 对齐；实测多余音节仅作证据，不重复占用参考序号。"""
    reference_starts = [
        int(round(sample_rate * syllable["start_ms"] / 1000.0)) for syllable in expected_syllables
    ]

    chosen = _pick_monotonic(measured, reference_starts, sample_rate)
    pairs: list[tuple[dict[str, int], dict[str, Any]]] = []
    for expected_index, measured_index in enumerate(chosen):
        if measured_index is None:
            measured_index = _nearest_measured(measured, reference_starts[expected_index])
        pairs.append((measured[measured_index], expected_syllables[expected_index]))
    return pairs


def _pick_monotonic(
    measured: list[dict[str, int]],
    reference_starts: list[int],
    sample_rate: int,
) -> list[int | None]:
    """动态规划选择与参考等长、严格保序的实测下标序列。"""
    measured_count = len(measured)
    expected_count = len(reference_starts)
    if measured_count < expected_count:
        return [index if index < measured_count else None for index in range(expected_count)]

    infinity = float("inf")
    cost = np.full((expected_count, measured_count), infinity)
    back = np.full((expected_count, measured_count), -1, dtype=int)
    window = int(sample_rate * 0.5)

    for measured_index, item in enumerate(measured):
        cost[0, measured_index] = abs(item["start_sample"] - reference_starts[0])

    for expected_index in range(1, expected_count):
        for measured_index in range(expected_index, measured_count):
            distance = abs(
                measured[measured_index]["start_sample"] - reference_starts[expected_index]
            )
            if distance > window:
                continue
            previous = cost[expected_index - 1, :measured_index]
            best_previous = int(np.argmin(previous))
            if np.isfinite(previous[best_previous]):
                cost[expected_index, measured_index] = previous[best_previous] + distance
                back[expected_index, measured_index] = best_previous

    chosen: list[int | None] = [None] * expected_count
    last = int(np.argmin(cost[expected_count - 1]))
    if not np.isfinite(cost[expected_count - 1, last]):
        return list(range(min(expected_count, measured_count))) + [None] * max(
            0, expected_count - measured_count
        )
    for expected_index in range(expected_count - 1, -1, -1):
        chosen[expected_index] = last
        if expected_index > 0:
            last = back[expected_index, last]
    return chosen


def _nearest_measured(measured: list[dict[str, int]], reference_start: int) -> int:
    return int(
        np.argmin([abs(item["start_sample"] - reference_start) for item in measured])
    )


def _detect_valley_frames(
    energy_db: np.ndarray,
    flatness: np.ndarray,
    min_duration: int,
    hop: int,
    valley_depth: float,
) -> list[int]:
    min_gap_frames = max(1, int(round(min_duration / hop)))
    candidates: list[tuple[int, float]] = []
    for index in range(1, len(energy_db) - 1):
        is_local_min = (
            energy_db[index] <= energy_db[index - 1]
            and energy_db[index] <= energy_db[index + 1]
        )
        if not is_local_min:
            continue
        left_peak = float(np.max(energy_db[max(0, index - min_gap_frames) : index + 1]))
        right_peak = float(np.max(energy_db[index : index + min_gap_frames + 1]))
        depth = min(left_peak, right_peak) - energy_db[index]
        if depth < valley_depth:
            continue
        score = depth + float(flatness[index]) * 3.0
        candidates.append((index, score))

    candidates.sort(key=lambda item: item[1], reverse=True)
    selected: list[int] = []
    for frame_index, _ in candidates:
        if all(abs(frame_index - kept) >= min_gap_frames for kept in selected):
            selected.append(frame_index)
    return sorted(selected)


def _energy_envelope(region: np.ndarray, hop: int) -> np.ndarray:
    """样本级滑动 RMS 能量包络，用于把帧级谷点细化到具体采样点。"""
    window = max(8, hop)
    squared = region**2
    kernel = np.ones(window, dtype=np.float64) / window
    convolved = np.convolve(squared, kernel, mode="same")
    return np.sqrt(np.maximum(convolved, 1e-12))


def _refine_boundary(envelope: np.ndarray, rough: int, hop: int) -> int:
    """在帧级谷点附近一个帧移窗口内取包络最低点。"""
    lower = max(0, rough - hop)
    upper = min(len(envelope), rough + hop)
    return int(lower + np.argmin(envelope[lower:upper]))

