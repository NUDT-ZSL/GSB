from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .audio import DetectionResult, Segment
from .errors import EXIT_PROCESSING, AppError


@dataclass
class SilenceDecision:
    segment: Segment
    silence_index: int
    action: str
    original_samples: int
    retained_samples: int
    output_sample_start: int | None = None
    output_sample_end: int | None = None

    @property
    def removed_samples(self) -> int:
        return self.original_samples - self.retained_samples

    def as_dict(self, sample_rate: int) -> dict[str, Any]:
        original_seconds = self.original_samples / sample_rate
        retained_seconds = self.retained_samples / sample_rate
        difference_seconds = retained_seconds - original_seconds
        return {
            "silence_index": self.silence_index,
            "segment_index": self.segment.index,
            "start_frame": self.segment.start_frame,
            "end_frame": self.segment.end_frame,
            "sample_start": self.segment.sample_start,
            "sample_end": self.segment.sample_end,
            "decision": self.action,
            "original_samples": self.original_samples,
            "retained_samples": self.retained_samples,
            "removed_samples": self.removed_samples,
            "original_duration_ms": round(original_seconds * 1000.0, 6),
            "retained_duration_ms": round(retained_seconds * 1000.0, 6),
            "duration_difference_ms": round(difference_seconds * 1000.0, 6),
            "removed_duration_ms": round(-difference_seconds * 1000.0, 6),
            "output_sample_start": self.output_sample_start,
            "output_sample_end": self.output_sample_end,
        }


@dataclass
class TimelineEntry:
    segment: Segment
    decision: SilenceDecision | None
    output_samples: int
    output_sample_start: int
    output_sample_end: int
    original_sample_start: int
    original_sample_end: int

    def as_dict(self, sample_rate: int) -> dict[str, Any]:
        return {
            "segment_index": self.segment.index,
            "kind": self.segment.kind,
            "original_sample_start": self.original_sample_start,
            "original_sample_end": self.original_sample_end,
            "output_sample_start": self.output_sample_start,
            "output_sample_end": self.output_sample_end,
            "original_duration_seconds": round(
                (self.original_sample_end - self.original_sample_start) / sample_rate,
                9,
            ),
            "output_duration_seconds": round(self.output_samples / sample_rate, 9),
            "silence_decision": (
                self.decision.action if self.decision is not None else None
            ),
        }


@dataclass
class TimingPlan:
    sample_rate: int
    window_seconds: float
    speech_original_samples: int
    silence_original_samples: int
    silence_retained_samples: int
    speech_output_samples: int
    output_samples: int
    requested_time_scale: float
    time_scale: float
    effective_time_scale: float
    playback_speed_factor: float
    scale_min: float
    scale_max: float
    constraint: str
    unreachable: bool
    exact_window_fit: bool
    window_satisfied: bool
    window_infeasible: bool
    closest_reachable_seconds: float
    explanation: str
    speech_allocations: dict[int, int] = field(default_factory=dict)
    timeline: list[TimelineEntry] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        sr = self.sample_rate
        return {
            "target_window_seconds": round(self.window_seconds, 9),
            "speech_original_samples": self.speech_original_samples,
            "speech_original_seconds": round(self.speech_original_samples / sr, 9),
            "silence_original_samples": self.silence_original_samples,
            "silence_original_seconds": round(self.silence_original_samples / sr, 9),
            "original_accounted_samples": (
                self.speech_original_samples + self.silence_original_samples
            ),
            "silence_retained_samples": self.silence_retained_samples,
            "silence_retained_seconds": round(self.silence_retained_samples / sr, 9),
            "silence_reduction_samples": (
                self.silence_original_samples - self.silence_retained_samples
            ),
            "silence_reduction_seconds": round(
                (self.silence_original_samples - self.silence_retained_samples) / sr,
                9,
            ),
            "speech_output_samples": self.speech_output_samples,
            "speech_output_seconds": round(self.speech_output_samples / sr, 9),
            "accounted_output_samples": self.output_samples,
            "accounted_output_seconds": round(self.output_samples / sr, 9),
            "accounting_formula": (
                "output_seconds = speech_original_seconds * time_scale "
                "+ silence_retained_seconds"
            ),
            "requested_time_scale_formula": (
                "(target_window_seconds - silence_retained_seconds) "
                "/ speech_original_seconds"
            ),
            "scale_bounds": {
                "min": self.scale_min,
                "max": self.scale_max,
                "semantics": "output_speech_duration / original_speech_duration",
            },
            "requested_time_scale": round(self.requested_time_scale, 12),
            "time_scale": round(self.time_scale, 12),
            "effective_time_scale": round(self.effective_time_scale, 12),
            "playback_speed_factor": round(self.playback_speed_factor, 12),
            "constraint": self.constraint,
            "unreachable": self.unreachable,
            "exact_window_fit": self.exact_window_fit,
            "window_satisfied": self.window_satisfied,
            "window_infeasible": self.window_infeasible,
            "window_slack_seconds": round(
                self.window_seconds - self.output_samples / sr, 9
            ),
            "closest_reachable_seconds": round(self.closest_reachable_seconds, 9),
            "explanation": self.explanation,
            "timeline": [entry.as_dict(sr) for entry in self.timeline],
        }


def decide_silence(
    detection: DetectionResult,
    policy: dict[str, Any],
) -> list[SilenceDecision]:
    decisions: list[SilenceDecision] = []
    sr = detection.sample_rate
    for silence_index, segment in enumerate(detection.silence_segments):
        action, retained = _silence_action(
            segment=segment,
            policy=policy,
            sample_rate=sr,
        )
        decisions.append(
            SilenceDecision(
                segment=segment,
                silence_index=silence_index,
                action=action,
                original_samples=segment.duration_samples,
                retained_samples=retained,
            )
        )
    return decisions


def _silence_action(
    segment: Segment,
    policy: dict[str, Any],
    sample_rate: int,
) -> tuple[str, int]:
    original = segment.duration_samples
    duration_ms = segment.duration_ms
    rules = policy.get("rules")
    if isinstance(rules, list) and rules:
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            minimum = float(rule.get("min_ms", 0.0))
            maximum = float(rule.get("max_ms", math.inf))
            if minimum <= duration_ms < maximum:
                action = str(rule.get("action", "preserve")).strip().lower()
                retain_ms = rule.get("retain_ms")
                if retain_ms is None:
                    retain_ms = rule.get("retained_ms", policy["retain_ms"])
                return _apply_raw_action(action, original, float(retain_ms), sample_rate)
    mode = policy["mode"]
    if mode == "custom":
        raise AppError(
            marker="invalid_silence_policy",
            message="自定义静音策略没有匹配当前静音段的规则",
            exit_code=EXIT_PROCESSING,
            details={"duration_ms": round(duration_ms, 6)},
        )
    if mode == "preserve":
        return "preserve", original
    if mode == "delete":
        return "delete", 0
    if mode == "compress":
        return _apply_raw_action("compress", original, policy["retain_ms"], sample_rate)
    if mode in {"adaptive", "delete_long"}:
        if duration_ms <= policy["preserve_upto_ms"]:
            return "preserve", original
        action = (
            "delete"
            if mode == "delete_long" or policy["long_action"] == "delete"
            else "preserve"
            if policy["long_action"] == "preserve"
            else "compress"
        )
        return _apply_raw_action(action, original, policy["retain_ms"], sample_rate)
    raise AppError(
        marker="invalid_silence_policy",
        message="静音策略无法执行",
        exit_code=EXIT_PROCESSING,
        details={"mode": mode},
    )


def _apply_raw_action(
    action: str, original_samples: int, retain_ms: float, sample_rate: int
) -> tuple[str, int]:
    normalized = str(action).strip().lower()
    if normalized in {"preserve", "keep", "保留"}:
        return "preserve", original_samples
    if normalized in {"delete", "remove", "drop", "删除"}:
        return "delete", 0
    if normalized not in {"compress", "压缩"}:
        raise AppError(
            marker="invalid_silence_policy",
            message="未知静音处理动作",
            exit_code=EXIT_PROCESSING,
            details={"action": action},
        )
    target = max(0, _round_half_up(max(0.0, retain_ms) * sample_rate / 1000.0))
    target = min(original_samples, target)
    if target <= 0:
        return "delete", 0
    if target >= original_samples:
        return "preserve", original_samples
    return "compress", target


def plan_timing(
    detection: DetectionResult,
    decisions: list[SilenceDecision],
    window_seconds: float,
    scale_min: float,
    scale_max: float,
) -> TimingPlan:
    sr = detection.sample_rate
    speech_original = detection.speech_samples
    if speech_original <= 0:
        raise AppError(
            marker="empty_speech_segments",
            message="检测结果中没有语音段",
            exit_code=EXIT_PROCESSING,
            details={"speech_samples": speech_original},
        )
    decision_by_segment = {decision.segment.index: decision for decision in decisions}
    silence_original = sum(decision.original_samples for decision in decisions)
    silence_retained = sum(decision.retained_samples for decision in decisions)
    requested = (window_seconds * sr - silence_retained) / speech_original
    requested = max(0.0, requested)
    constraint = "within_bounds"
    applied = requested
    closest_reachable = requested
    if requested < scale_min:
        applied = scale_min
        constraint = "below_configured_minimum"
        closest_reachable = scale_min
    elif requested > scale_max:
        applied = scale_max
        constraint = "above_configured_maximum"
        closest_reachable = scale_max

    speech_output = max(1, _round_half_up(speech_original * applied))
    output_samples = speech_output + silence_retained
    closest_output = _round_half_up(speech_original * closest_reachable) + silence_retained
    closest_seconds = closest_output / sr
    effective_scale = speech_output / speech_original
    if speech_output < len(detection.speech_segments):
        raise AppError(
            marker="time_scale_too_small",
            message="伸缩下限过小，无法为每个语音段保留至少一个样本",
            exit_code=EXIT_PROCESSING,
            details={
                "speech_output_samples": speech_output,
                "speech_segments": len(detection.speech_segments),
                "scale_min": scale_min,
            },
        )

    window_samples_float = window_seconds * sr
    exact_difference = abs(output_samples - window_samples_float)
    exact_fit = exact_difference <= 0.5000001
    completion_possible = output_samples <= window_samples_float + 1e-9
    unreachable = constraint != "within_bounds"
    infeasible = constraint == "below_configured_minimum" and not completion_possible
    if constraint == "below_configured_minimum":
        if infeasible:
            explanation = (
                "目标窗口短于伸缩下限可达时长；已按 scale_min 生成完整音频，"
                "输出会超出窗口，未截断任何语音段。"
            )
        else:
            explanation = (
                "请求伸缩因子低于 scale_min，已采用 scale_min；完整音频在窗口内。"
            )
    elif constraint == "above_configured_maximum":
        explanation = (
            "请求伸缩因子高于 scale_max，已采用 scale_max；完整音频早于窗口结束，"
            "未为填满窗口而进一步加速。"
        )
    else:
        explanation = "请求伸缩因子位于配置区间内，语音时长按目标窗口精确核算。"

    speech_segments = detection.speech_segments
    ordinal_allocations = _allocate_speech_samples(
        [segment.duration_samples for segment in speech_segments],
        speech_output,
    )
    allocations = {
        segment.index: ordinal_allocations[ordinal]
        for ordinal, segment in enumerate(speech_segments)
    }
    timeline: list[TimelineEntry] = []
    output_cursor = 0
    for segment in detection.segments:
        if segment.kind == "speech":
            output_count = allocations[segment.index]
            decision = None
        else:
            decision = decision_by_segment[segment.index]
            output_count = decision.retained_samples
            decision.output_sample_start = output_cursor
            decision.output_sample_end = output_cursor + output_count
        timeline.append(
            TimelineEntry(
                segment=segment,
                decision=decision,
                output_samples=output_count,
                output_sample_start=output_cursor,
                output_sample_end=output_cursor + output_count,
                original_sample_start=segment.sample_start,
                original_sample_end=segment.sample_end,
            )
        )
        output_cursor += output_count
    if output_cursor != output_samples:
        raise AppError(
            marker="timing_accounting_mismatch",
            message="逐段样本核算与总输出样本不一致",
            exit_code=EXIT_PROCESSING,
            details={"planned": output_samples, "assembled": output_cursor},
        )
    return TimingPlan(
        sample_rate=sr,
        window_seconds=window_seconds,
        speech_original_samples=speech_original,
        silence_original_samples=silence_original,
        silence_retained_samples=silence_retained,
        speech_output_samples=speech_output,
        output_samples=output_samples,
        requested_time_scale=requested,
        time_scale=applied,
        effective_time_scale=effective_scale,
        playback_speed_factor=1.0 / applied if applied > 0 else math.inf,
        scale_min=scale_min,
        scale_max=scale_max,
        constraint=constraint,
        unreachable=unreachable,
        exact_window_fit=exact_fit,
        window_satisfied=completion_possible,
        window_infeasible=infeasible,
        closest_reachable_seconds=closest_seconds,
        explanation=explanation,
        speech_allocations=allocations,
        timeline=timeline,
    )


def _allocate_speech_samples(lengths: list[int], total_output: int) -> dict[int, int]:
    if not lengths:
        return {}
    total_input = sum(lengths)
    if total_output < len(lengths):
        raise AppError(
            marker="time_scale_too_small",
            message="输出语音样本不足以为每个语音段分配样本",
            exit_code=EXIT_PROCESSING,
            details={
                "total_output": total_output,
                "speech_segments": len(lengths),
            },
        )
    cumulative = np.cumsum(np.asarray(lengths, dtype=np.float64))
    rounded = np.floor(cumulative * total_output / total_input + 0.5).astype(np.int64)
    counts = np.diff(np.concatenate(([0], rounded))).astype(np.int64)
    for index in np.where(counts <= 0)[0]:
        donor = int(np.argmax(counts))
        if counts[donor] <= 1:
            break
        counts[donor] -= 1
        counts[index] = 1
    counts = counts + (total_output - int(np.sum(counts)))
    if np.any(counts <= 0):
        raise AppError(
            marker="time_scale_too_small",
            message="无法分配非空语音段输出样本",
            exit_code=EXIT_PROCESSING,
            details={"lengths": lengths, "total_output": total_output},
        )
    return {index: int(count) for index, count in enumerate(counts)}


def _round_half_up(value: float) -> int:
    return int(math.floor(float(value) + 0.5))
