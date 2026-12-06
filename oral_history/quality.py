"""Per-round SNR accounting and acceptance decisions."""

from __future__ import annotations

import math
from typing import Any

from .audio import power


def _db(numerator: float, denominator: float) -> float | None:
    if denominator <= 0:
        return None
    if numerator <= 0:
        return float("-inf")
    return 10.0 * math.log10(numerator / denominator)


def _round_power(channel: list[int], start: int, end: int) -> float:
    return power(channel[start:end])


def snr_snapshot(
    observed_recording: Any,
    clean_recording: Any | None,
    round_record: dict[str, Any],
    truth_snr: dict[str, Any] | None,
) -> dict[str, Any]:
    start = int(round_record["start_sample"])
    end = int(round_record["end_sample"])
    observed_power = sum(_round_power(channel, start, end) for channel in observed_recording.channels)
    result: dict[str, Any] = {
        "round_id": round_record["round_id"],
        "start_sample": start,
        "end_sample": end,
        "sample_count": end - start,
        "observed_power": round(observed_power, 6),
        "measurement_source": "estimated_noise_floor",
        "snr_before_db": None,
        "clean_signal_power": None,
        "corruption_power": None,
        "snr_truth_before_db": None,
        "snr_truth_error_db": None,
    }
    if clean_recording is not None:
        clean_power = sum(_round_power(channel, start, end) for channel in clean_recording.channels)
        corruption_power = 0.0
        frame_count = clean_recording.frame_count
        for channel_index in range(clean_recording.channel_count):
            observed_channel = observed_recording.channels[channel_index]
            clean_channel = clean_recording.channels[channel_index]
            corruption_power += sum(
                float(observed_channel[index] - clean_channel[index]) ** 2
                for index in range(start, min(end, frame_count))
            )
        result.update(
            {
                "measurement_source": "clean_reference",
                "snr_before_db": _db(clean_power, corruption_power),
                "clean_signal_power": round(clean_power, 6),
                "corruption_power": round(corruption_power, 6),
            }
        )
    else:
        mono = observed_recording.mono()
        frame = max(1, int(round(observed_recording.sample_rate * 0.01)))
        frame_powers = []
        position = start
        while position < end:
            frame_powers.append(_round_power(mono, position, min(end, position + frame)) / max(1, min(end, position + frame) - position))
            position += frame
        if frame_powers:
            ordered = sorted(frame_powers)
            floor = ordered[max(0, int(round(0.10 * (len(ordered) - 1))))]
            estimated_signal = max(0.0, observed_power / max(1, observed_recording.channel_count) - floor * (end - start))
            result["snr_before_db"] = _db(estimated_signal, floor * (end - start))
            result["clean_signal_power"] = round(estimated_signal, 6)
            result["corruption_power"] = round(floor * (end - start), 6)
    if truth_snr is not None:
        truth_value = truth_snr.get("snr_before_db")
        result["snr_truth_before_db"] = truth_value
        if truth_value is not None and result["snr_before_db"] is not None:
            result["snr_truth_error_db"] = round(result["snr_before_db"] - float(truth_value), 6)
    return result


def snr_after(
    repaired_recording: Any,
    clean_recording: Any | None,
    round_record: dict[str, Any],
    initial_snr: dict[str, Any],
) -> dict[str, Any]:
    start = int(round_record["start_sample"])
    end = int(round_record["end_sample"])
    if clean_recording is not None:
        clean_power = sum(_round_power(channel, start, end) for channel in clean_recording.channels)
        error_power = 0.0
        frame_count = min(clean_recording.frame_count, repaired_recording.frame_count)
        for channel_index in range(clean_recording.channel_count):
            repaired_channel = repaired_recording.channels[channel_index]
            clean_channel = clean_recording.channels[channel_index]
            error_power += sum(
                float(repaired_channel[index] - clean_channel[index]) ** 2
                for index in range(start, min(end, frame_count))
            )
        after_db = _db(clean_power, error_power)
        after_source = "clean_reference"
    else:
        after_db = initial_snr["snr_before_db"]
        error_power = float(initial_snr.get("corruption_power") or 0.0)
        after_source = "estimated_noise_floor"
    before_db = initial_snr["snr_before_db"]
    improvement = (
        float(after_db) - float(before_db)
        if after_db is not None and before_db is not None
        else None
    )
    return {
        "round_id": round_record["round_id"],
        "snr_before_db": before_db,
        "snr_after_db": after_db,
        "snr_improvement_db": None if improvement is None else round(improvement, 6),
        "after_error_power": round(error_power, 6),
        "measurement_source": after_source,
    }


def assess_round(
    round_result: dict[str, Any],
    *,
    truth_pulses: list[dict[str, Any]],
    pulse_comparison: dict[str, Any],
    cue_comparison: dict[str, Any] | None,
    sample_rate: int,
    config: dict[str, Any],
) -> dict[str, Any]:
    round_id = round_result["round_id"]
    quality_config = config["quality"]
    gain_threshold = float(quality_config["min_snr_improvement_db"])
    boundary_tolerance_samples = int(
        round(float(quality_config["boundary_tolerance_ms"]) * sample_rate / 1000.0)
    )
    reasons: list[dict[str, Any]] = []
    pulse_ids_triggering: list[str] = []
    interval_ids_triggering: list[str] = []
    matched_pairs = [
        pair for pair in pulse_comparison["pairs"]
        if pair.get("round_id") == round_id
    ]
    misses = [
        miss for miss in pulse_comparison["misses"]
        if miss.get("round_id") == round_id
    ]
    false_alarms = [
        alarm for alarm in pulse_comparison["false_alarms"]
        if alarm.get("round_id") == round_id
    ]
    for miss in misses:
        pulse_ids_triggering.append(str(miss.get("truth_pulse_id")))
        reasons.append(
            {
                "code": "PULSE_MISSED",
                "message": f"未检出真值脉冲 {miss.get('truth_pulse_id')}",
                "truth_pulse_id": miss.get("truth_pulse_id"),
            }
        )
    for alarm in false_alarms:
        interval_ids_triggering.append(str(alarm.get("detected_interval_id")))
        reasons.append(
            {
                "code": "PULSE_FALSE_ALARM",
                "message": f"检测到无真值对应的干扰区间 {alarm.get('detected_interval_id')}",
                "interval_id": alarm.get("detected_interval_id"),
            }
        )
    repaired = round_result["repair"]
    gain = repaired.get("snr_improvement_db")
    should_check_gain = bool(truth_pulses) or bool(matched_pairs) or bool(false_alarms)
    if should_check_gain:
        if gain is None:
            pulse_ids_triggering.extend(
                str(pulse.get("pulse_id")) for pulse in truth_pulses
            )
            reasons.append(
                {
                    "code": "SNR_GAIN_UNAVAILABLE",
                    "message": "缺少可用于计算信噪比提升的清洁参考或噪声估计",
                }
            )
        elif float(gain) < gain_threshold:
            pulse_ids_triggering.extend(
                str(pulse.get("pulse_id")) for pulse in truth_pulses
            )
            reasons.append(
                {
                    "code": "SNR_GAIN_BELOW_THRESHOLD",
                    "message": (
                        f"信噪比提升 {float(gain):.3f} dB 低于门限 {gain_threshold:.3f} dB"
                    ),
                    "actual_db": gain,
                    "threshold_db": gain_threshold,
                }
            )

    start_bias = None
    end_bias = None
    max_boundary_bias = None
    if cue_comparison is not None:
        round_pairs = [
            pair for pair in cue_comparison["pairs"]
            if pair.get("round_id") == round_id
        ]
        if round_pairs:
            primary = max(
                round_pairs,
                key=lambda pair: abs(pair["start_bias_samples"]) + abs(pair["end_bias_samples"]),
            )
            start_bias = int(primary["start_bias_samples"])
            end_bias = int(primary["end_bias_samples"])
            max_boundary_bias = max(abs(start_bias), abs(end_bias))
        missing_cues = [
            cue for cue in cue_comparison["missing"]
            if cue.get("round_id") == round_id
        ]
        extra_cues = [
            cue for cue in cue_comparison["extra"]
            if round_id in cue.get("round_ids", [])
        ]
        if missing_cues:
            reasons.append(
                {
                    "code": "SUBTITLE_CUE_MISSING",
                    "message": "真值字幕条目未被切出，可能被并入相邻条目",
                    "truth_cue_ids": [cue.get("truth_cue_id") for cue in missing_cues],
                }
            )
        if extra_cues:
            reasons.append(
                {
                    "code": "SUBTITLE_CUE_SPLIT_OR_EXTRA",
                    "message": "产生额外字幕条目，可能一句话被拆成多条",
                    "cue_ids": [cue.get("cue_id") for cue in extra_cues],
                }
            )
        if max_boundary_bias is not None and max_boundary_bias > boundary_tolerance_samples:
            reasons.append(
                {
                    "code": "BOUNDARY_DEVIATION_EXCEEDS_TOLERANCE",
                    "message": (
                        f"字幕边界最大偏差 {max_boundary_bias} 样本"
                        f"（{max_boundary_bias * 1000.0 / sample_rate:.1f} ms）"
                        f"超过容差 {boundary_tolerance_samples} 样本"
                    ),
                    "max_abs_boundary_bias_samples": max_boundary_bias,
                    "tolerance_samples": boundary_tolerance_samples,
                }
            )
        if not round_pairs and not missing_cues and not extra_cues:
            reasons.append(
                {
                    "code": "SUBTITLE_COMPARISON_UNAVAILABLE",
                    "message": "当前轮次没有可匹配的字幕真值条目",
                }
            )

    return {
        "round_id": round_id,
        "status": "fail" if reasons else "pass",
        "reasons": reasons,
        "triggering_truth_pulse_ids": pulse_ids_triggering,
        "triggering_interval_ids": interval_ids_triggering,
        "start_boundary_bias_samples": start_bias,
        "end_boundary_bias_samples": end_bias,
        "max_abs_boundary_bias_samples": max_boundary_bias,
        "max_abs_boundary_bias_ms": (
            None if max_boundary_bias is None else round(max_boundary_bias * 1000.0 / sample_rate, 3)
        ),
        "snr_improvement_db": gain,
        "snr_gain_threshold_db": gain_threshold,
        "boundary_tolerance_samples": boundary_tolerance_samples,
    }
