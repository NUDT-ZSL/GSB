from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .audio import AudioData
from .errors import EXIT_PROCESSING, AppError
from .timing import TimingPlan


@dataclass
class RetimeResult:
    samples: np.ndarray
    sample_rate: int
    speech_resampling: list[dict[str, Any]] = field(default_factory=list)

    @property
    def duration_seconds(self) -> float:
        return len(self.samples) / self.sample_rate


def retime_audio(
    audio: AudioData,
    plan: TimingPlan,
) -> RetimeResult:
    pieces: list[np.ndarray] = []
    resampling: list[dict[str, Any]] = []
    for entry in plan.timeline:
        source = audio.samples[entry.original_sample_start : entry.original_sample_end]
        if entry.segment.kind == "speech":
            output_count = plan.speech_allocations[entry.segment.index]
            transformed = _resample_linear(source, output_count)
            resampling.append(
                {
                    "segment_index": entry.segment.index,
                    "original_samples": len(source),
                    "output_samples": output_count,
                    "segment_time_scale": output_count / len(source),
                    "output_sample_start": entry.output_sample_start,
                    "output_sample_end": entry.output_sample_end,
                }
            )
        else:
            decision = entry.decision
            if decision is None:
                raise AppError(
                    marker="timing_accounting_mismatch",
                    message="时间轴缺少静音决策",
                    exit_code=EXIT_PROCESSING,
                )
            output_count = decision.retained_samples
            if decision.action == "delete":
                transformed = np.empty(0, dtype=np.float64)
            elif decision.action == "preserve":
                transformed = source
            else:
                if output_count > len(source):
                    raise AppError(
                        marker="timing_accounting_mismatch",
                        message="静音压缩保留样本超过原时长",
                        exit_code=EXIT_PROCESSING,
                        details={
                            "segment_index": entry.segment.index,
                            "original": len(source),
                            "retained": output_count,
                        },
                    )
                left = (len(source) - output_count) // 2
                transformed = source[left : left + output_count]
        if len(transformed) != entry.output_samples:
            raise AppError(
                marker="timing_accounting_mismatch",
                message="片段输出样本数与时间轴不一致",
                exit_code=EXIT_PROCESSING,
                details={
                    "segment_index": entry.segment.index,
                    "expected": entry.output_samples,
                    "actual": len(transformed),
                },
            )
        pieces.append(np.asarray(transformed, dtype=np.float64))
    if pieces:
        result = np.concatenate(pieces)
    else:
        result = np.empty(0, dtype=np.float64)
    if len(result) != plan.output_samples:
        raise AppError(
            marker="timing_accounting_mismatch",
            message="拼接音频总样本数与核算值不一致",
            exit_code=EXIT_PROCESSING,
            details={"expected": plan.output_samples, "actual": len(result)},
        )
    return RetimeResult(
        samples=result,
        sample_rate=audio.sample_rate,
        speech_resampling=resampling,
    )


def _resample_linear(source: np.ndarray, output_count: int) -> np.ndarray:
    input_count = len(source)
    if input_count <= 0:
        return np.zeros(output_count, dtype=np.float64)
    if output_count <= 0:
        return np.empty(0, dtype=np.float64)
    if output_count == input_count:
        return np.asarray(source, dtype=np.float64).copy()
    if input_count == 1:
        return np.full(output_count, float(source[0]), dtype=np.float64)
    if output_count == 1:
        return np.asarray([float(np.mean(source))], dtype=np.float64)
    source_positions = np.arange(input_count, dtype=np.float64)
    target_positions = np.linspace(
        0.0, float(input_count - 1), output_count, dtype=np.float64
    )
    return np.interp(target_positions, source_positions, source)
