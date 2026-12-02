from __future__ import annotations

from typing import Any

import numpy as np

from .audio import AudioDetectionResult
from .dataset import Dataset
from .util import clean_number, round_ms
from .video import VideoDetectionResult


MIN_ANCHORS_REQUIRED = 2
MAX_CORRELATION_LAG_MS = 160
CORRELATION_KERNEL_SIGMA_MS = 2.0


def build_audio_consensus(
    audio_results: dict[str, AudioDetectionResult],
) -> list[dict[str, Any]]:
    by_beat: dict[int, list[dict[str, Any]]] = {}
    for result in audio_results.values():
        for anchor in result.anchors:
            by_beat.setdefault(int(anchor["beat_index"]), []).append(anchor)
    consensus: list[dict[str, Any]] = []
    for beat_index in sorted(by_beat):
        events = sorted(by_beat[beat_index], key=lambda row: row["time_exact_ms"])
        times = [float(event["time_exact_ms"]) for event in events]
        median = float(np.median(times))
        segment_id = str(events[0]["segment_id"])
        spread = max(times) - min(times) if len(times) > 1 else 0.0
        consensus.append(
            {
                "event_id": f"consensus_beat_{beat_index:04d}",
                "event_type": "audio_beat_consensus",
                "segment_id": segment_id,
                "beat_index": int(beat_index),
                "time_exact_ms": clean_number(median),
                "time_ms": round_ms(median),
                "source_track_ids": [str(event["track_id"]) for event in events],
                "source_count": len(events),
                "inter_track_spread_ms": clean_number(spread),
            }
        )
    consensus.sort(key=lambda row: (row["time_exact_ms"], row["beat_index"]))
    return consensus


def _event_train(
    times_ms: list[float],
    segment_start_ms: int,
    length_ms: int,
) -> np.ndarray:
    train = np.zeros(length_ms + 1, dtype=np.float64)
    radius = int(np.ceil(CORRELATION_KERNEL_SIGMA_MS * 3.0))
    offsets = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(
        -0.5 * np.square(offsets / CORRELATION_KERNEL_SIGMA_MS)
    )
    for time_ms in times_ms:
        index = int(round(time_ms - segment_start_ms))
        begin = max(0, index - radius)
        end = min(length_ms + 1, index + radius + 1)
        kernel_begin = begin - (index - radius)
        kernel_end = kernel_begin + (end - begin)
        train[begin:end] += kernel[kernel_begin:kernel_end]
    return train


def cross_correlation_delay(
    audio_times_ms: list[float],
    video_times_ms: list[float],
    segment_start_ms: int,
    segment_end_ms: int,
    max_lag_ms: int = MAX_CORRELATION_LAG_MS,
) -> tuple[float, float]:
    length_ms = max(1, int(segment_end_ms - segment_start_ms))
    audio_train = _event_train(audio_times_ms, segment_start_ms, length_ms)
    video_train = _event_train(video_times_ms, segment_start_ms, length_ms)
    scores: dict[int, float] = {}
    for lag in range(-max_lag_ms, max_lag_ms + 1):
        if lag >= 0:
            score = float(np.dot(audio_train[: length_ms + 1 - lag], video_train[lag:]))
        else:
            score = float(np.dot(audio_train[-lag:], video_train[: length_ms + 1 + lag]))
        scores[lag] = score
    best_lag = max(scores, key=lambda lag: scores[lag])
    left = scores.get(best_lag - 1, scores[best_lag])
    right = scores.get(best_lag + 1, scores[best_lag])
    denominator = left - 2.0 * scores[best_lag] + right
    if abs(denominator) > 1e-12:
        refined = best_lag + 0.5 * (left - right) / denominator
    else:
        refined = float(best_lag)
    return float(refined), float(scores[best_lag])


def _pair_anchors(
    audio: list[dict[str, Any]],
    video: list[dict[str, Any]],
    coarse_delay_ms: float,
) -> list[dict[str, Any]]:
    candidates: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
    for video_anchor in video:
        for audio_anchor in audio:
            offset = float(video_anchor["time_exact_ms"]) - float(
                audio_anchor["time_exact_ms"]
            )
            distance = abs(offset - coarse_delay_ms)
            if distance <= 90.0:
                candidates.append((distance, audio_anchor, video_anchor))
    candidates.sort(key=lambda item: item[0])
    used_audio: set[str] = set()
    used_video: set[str] = set()
    pairs: list[dict[str, Any]] = []
    for _distance, audio_anchor, video_anchor in candidates:
        audio_id = str(audio_anchor["event_id"])
        video_id = str(video_anchor["event_id"])
        if audio_id in used_audio or video_id in used_video:
            continue
        used_audio.add(audio_id)
        used_video.add(video_id)
        offset = float(video_anchor["time_exact_ms"]) - float(
            audio_anchor["time_exact_ms"]
        )
        pairs.append(
            {
                "audio_event_id": audio_id,
                "video_event_id": video_id,
                "audio_time_exact_ms": clean_number(audio_anchor["time_exact_ms"]),
                "video_time_exact_ms": clean_number(video_anchor["time_exact_ms"]),
                "offset_ms": clean_number(offset),
            }
        )
    pairs.sort(key=lambda row: row["offset_ms"])
    return pairs


def _direction(delay_ms: float) -> tuple[str, str]:
    if delay_ms > 0.0005:
        return "audio_leads", "音频超前"
    if delay_ms < -0.0005:
        return "video_leads", "画面超前"
    return "aligned", "对齐"


def measure_segment_camera(
    audio_anchors: list[dict[str, Any]],
    video_anchors: list[dict[str, Any]],
    segment: dict[str, Any],
    camera_id: str,
    *,
    phase: str,
) -> dict[str, Any]:
    if len(audio_anchors) < MIN_ANCHORS_REQUIRED or len(video_anchors) < MIN_ANCHORS_REQUIRED:
        return {
            "segment_id": segment["id"],
            "camera_id": camera_id,
            "segment_start_ms": int(segment["start_ms"]),
            "segment_end_ms": int(segment["end_ms"]),
            "phase": phase,
            "measurable": False,
            "status": "unmeasurable_insufficient_anchors",
            "audio_anchor_count": len(audio_anchors),
            "video_anchor_count": len(video_anchors),
            "minimum_anchors_required": MIN_ANCHORS_REQUIRED,
            "bias_ms": None,
            "bias_float_ms": None,
            "correction_ms": None,
            "direction": "unmeasurable",
            "direction_zh": "不可量测",
            "paired_anchor_count": 0,
            "anchor_dispersion_ms": None,
            "cross_correlation_lag_ms": None,
            "cross_correlation_peak": None,
            "note": "未插值、未强行赋值",
        }

    audio_times = [float(anchor["time_exact_ms"]) for anchor in audio_anchors]
    video_times = [float(anchor["time_exact_ms"]) for anchor in video_anchors]
    coarse_delay, peak = cross_correlation_delay(
        audio_times,
        video_times,
        int(segment["start_ms"]),
        int(segment["end_ms"]),
    )
    pairs = _pair_anchors(audio_anchors, video_anchors, coarse_delay)
    if len(pairs) < MIN_ANCHORS_REQUIRED:
        return {
            "segment_id": segment["id"],
            "camera_id": camera_id,
            "segment_start_ms": int(segment["start_ms"]),
            "segment_end_ms": int(segment["end_ms"]),
            "phase": phase,
            "measurable": False,
            "status": "unmeasurable_pairing_failed",
            "audio_anchor_count": len(audio_anchors),
            "video_anchor_count": len(video_anchors),
            "minimum_anchors_required": MIN_ANCHORS_REQUIRED,
            "bias_ms": None,
            "bias_float_ms": None,
            "correction_ms": None,
            "direction": "unmeasurable",
            "direction_zh": "不可量测",
            "paired_anchor_count": len(pairs),
            "anchor_dispersion_ms": None,
            "cross_correlation_lag_ms": clean_number(coarse_delay),
            "cross_correlation_peak": clean_number(peak),
            "note": "互相关粗估后无法稳定配对锚点，未插值",
        }

    offsets = np.array([float(pair["offset_ms"]) for pair in pairs], dtype=np.float64)
    delay = float(np.median(offsets))
    residuals = offsets - delay
    dispersion = float(np.sqrt(np.mean(np.square(residuals))))
    direction, direction_zh = _direction(delay)
    return {
        "segment_id": segment["id"],
        "camera_id": camera_id,
        "segment_start_ms": int(segment["start_ms"]),
        "segment_end_ms": int(segment["end_ms"]),
        "phase": phase,
        "measurable": True,
        "status": "measured",
        "audio_anchor_count": len(audio_anchors),
        "video_anchor_count": len(video_anchors),
        "minimum_anchors_required": MIN_ANCHORS_REQUIRED,
        "bias_ms": round_ms(delay),
        "bias_float_ms": clean_number(delay),
        "direction": direction,
        "direction_zh": direction_zh,
        "paired_anchor_count": len(pairs),
        "anchor_dispersion_ms": clean_number(dispersion),
        "anchor_residuals_ms": [clean_number(value) for value in residuals],
        "pairs": pairs,
        "cross_correlation_lag_ms": clean_number(coarse_delay),
        "cross_correlation_peak": clean_number(peak),
        "correction_ms": round_ms(-delay),
    }


def measure_all_segments(
    dataset: Dataset,
    audio_results: dict[str, AudioDetectionResult],
    video_results: dict[str, VideoDetectionResult],
    *,
    phase: str = "initial",
) -> dict[str, Any]:
    consensus = build_audio_consensus(audio_results)
    measurements: list[dict[str, Any]] = []
    segment_summaries: list[dict[str, Any]] = []
    for segment in dataset.segments:
        segment_id = str(segment["id"])
        segment_audio = [
            anchor
            for anchor in consensus
            if anchor["segment_id"] == segment_id
        ]
        camera_rows: list[dict[str, Any]] = []
        for camera in dataset.cameras:
            camera_id = str(camera["id"])
            segment_video = [
                anchor
                for anchor in video_results[camera_id].anchors
                if anchor["segment_id"] == segment_id
            ]
            row = measure_segment_camera(
                segment_audio,
                segment_video,
                segment,
                camera_id,
                phase=phase,
            )
            measurements.append(row)
            camera_rows.append(
                {
                    "camera_id": camera_id,
                    "measurable": row["measurable"],
                    "bias_ms": row["bias_ms"],
                    "correction_ms": row.get("correction_ms"),
                    "direction": row["direction"],
                }
            )
        segment_summaries.append(
            {
                "segment_id": segment_id,
                "start_ms": int(segment["start_ms"]),
                "end_ms": int(segment["end_ms"]),
                "audio_anchor_count": len(segment_audio),
                "cameras": camera_rows,
            }
        )
    return {
        "schema": "sync_measurements",
        "unit": "millisecond",
        "phase": phase,
        "minimum_anchors_required": MIN_ANCHORS_REQUIRED,
        "cross_correlation": {
            "event_train_unit_ms": 1,
            "kernel_sigma_ms": CORRELATION_KERNEL_SIGMA_MS,
            "max_lag_ms": MAX_CORRELATION_LAG_MS,
            "refinement": "one-to-one nearest-anchor pairing after coarse lag",
        },
        "consensus_audio_anchors": consensus,
        "segments": segment_summaries,
        "measurements": measurements,
    }


def corrections_from_measurements(
    measurements: dict[str, Any],
) -> dict[tuple[str, str], int]:
    result: dict[tuple[str, str], int] = {}
    for row in measurements["measurements"]:
        if row.get("measurable") and row.get("correction_ms") is not None:
            result[(str(row["camera_id"]), str(row["segment_id"]))] = int(
                row["correction_ms"]
            )
    return result


def build_corrected_timebase(
    mapping: dict[str, Any],
    corrections: dict[tuple[str, str], int],
) -> dict[str, Any]:
    segment_rows: list[dict[str, Any]] = []
    for segment in mapping["segments"]:
        segment_id = str(segment["segment_id"])
        values: list[dict[str, Any]] = []
        for camera_row in segment["camera_timebase"]:
            camera_id = str(camera_row["camera_id"])
            correction = int(corrections.get((camera_id, segment_id), 0))
            row = dict(camera_row)
            row["correction_ms"] = correction
            if camera_row.get("mapped_start_ms") is not None:
                row["corrected_start_ms"] = int(camera_row["mapped_start_ms"]) + correction
                row["corrected_end_ms"] = int(camera_row["mapped_end_ms"]) + correction
            else:
                row["corrected_start_ms"] = None
                row["corrected_end_ms"] = None
            values.append(row)
        segment_rows.append(
            {
                "segment_id": segment_id,
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "camera_timebase": values,
            }
        )
    return {
        "schema": "corrected_unified_timebase",
        "unit": "millisecond",
        "segments": segment_rows,
    }


def evaluate_recheck(
    initial: dict[str, Any],
    recheck: dict[str, Any],
    tolerance_ms: float,
) -> dict[str, Any]:
    if not initial.get("measurable") or not recheck.get("measurable"):
        return {
            "segment_id": initial["segment_id"],
            "camera_id": initial["camera_id"],
            "segment_start_ms": initial.get("segment_start_ms"),
            "segment_end_ms": initial.get("segment_end_ms"),
            "measurable": False,
            "status": recheck.get("status", "unmeasurable"),
            "initial_bias_ms": initial.get("bias_float_ms"),
            "correction_ms": initial.get("correction_ms"),
            "recheck_error_ms": None,
            "recheck_bias_ms": None,
            "recheck_direction": "unmeasurable",
            "anchor_dispersion_ms": None,
            "tolerance_ms": clean_number(tolerance_ms),
            "within_tolerance": None,
            "over_tolerance": False,
            "over_by_ms": None,
            "cause": "unmeasurable",
            "cause_zh": "不可量测",
        }
    error = float(recheck["bias_float_ms"])
    dispersion = float(recheck.get("anchor_dispersion_ms") or 0.0)
    abs_error = abs(error)
    effective = max(abs_error, dispersion)
    over = effective > float(tolerance_ms) + 1e-9
    if abs_error > tolerance_ms and dispersion > tolerance_ms:
        cause = "mixed_systematic_and_anchor_discrete"
        cause_zh = "系统性偏移与片段内锚点离散并存"
    elif abs_error > tolerance_ms:
        cause = "systematic_offset"
        cause_zh = "系统性偏移"
    elif dispersion > tolerance_ms:
        cause = "anchor_discrete"
        cause_zh = "片段内锚点离散"
    else:
        cause = "none"
        cause_zh = "无超差"
    direction, direction_zh = _direction(error)
    return {
        "segment_id": initial["segment_id"],
        "camera_id": initial["camera_id"],
        "segment_start_ms": initial.get("segment_start_ms"),
        "segment_end_ms": initial.get("segment_end_ms"),
        "measurable": True,
        "status": "rechecked",
        "initial_bias_ms": initial["bias_float_ms"],
        "initial_direction": initial["direction"],
        "initial_direction_zh": initial["direction_zh"],
        "correction_ms": initial["correction_ms"],
        "recheck_error_ms": clean_number(effective),
        "recheck_bias_ms": clean_number(error),
        "recheck_error_signed_ms": clean_number(error),
        "recheck_error_rounded_ms": round_ms(error),
        "recheck_direction": direction,
        "recheck_direction_zh": direction_zh,
        "recheck_anchor_dispersion_ms": clean_number(dispersion),
        "effective_sync_error_ms": clean_number(effective),
        "tolerance_ms": clean_number(tolerance_ms),
        "within_tolerance": not over,
        "over_tolerance": over,
        "over_by_ms": clean_number(effective - tolerance_ms) if over else 0.0,
        "cause": cause,
        "cause_zh": cause_zh,
    }


def build_result_tables(
    initial_measurements: dict[str, Any],
    recheck_measurements: dict[str, Any],
    tolerance_ms: float,
) -> dict[str, Any]:
    initial_by_key = {
        (row["camera_id"], row["segment_id"]): row
        for row in initial_measurements["measurements"]
    }
    recheck_by_key = {
        (row["camera_id"], row["segment_id"]): row
        for row in recheck_measurements["measurements"]
    }
    evaluations: list[dict[str, Any]] = []
    for key in initial_by_key:
        evaluations.append(
            evaluate_recheck(initial_by_key[key], recheck_by_key[key], tolerance_ms)
        )
    evaluations.sort(key=lambda row: (row["segment_id"], row["camera_id"]))
    over_tolerance = [
        row for row in evaluations if row.get("over_tolerance")
    ]
    unmeasurable = [
        row for row in evaluations if not row.get("measurable")
    ]
    return {
        "schema": "sync_correction_and_recheck",
        "unit": "millisecond",
        "tolerance_ms": clean_number(tolerance_ms),
        "initial_measurements": initial_measurements,
        "recheck_measurements": recheck_measurements,
        "segment_camera_results": evaluations,
        "over_tolerance": over_tolerance,
        "unmeasurable": unmeasurable,
        "summary": {
            "segment_camera_count": len(evaluations),
            "measurable_count": sum(1 for row in evaluations if row["measurable"]),
            "unmeasurable_count": sum(1 for row in evaluations if not row["measurable"]),
            "within_tolerance_count": sum(
                1
                for row in evaluations
                if row["measurable"] and row["within_tolerance"]
            ),
            "over_tolerance_count": len(over_tolerance),
        },
    }

