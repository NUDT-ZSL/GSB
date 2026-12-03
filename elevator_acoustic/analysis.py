"""End-to-end analysis of one generated or external recording."""

from __future__ import annotations

import numpy as np

from .classifier import analyze_detected_events
from .detector import detect_events
from .errors import BusinessError
from .evaluation import evaluate_scenario
from .evidence import build_impact_evidence
from .reference import reference_detect


def validate_audio_and_truth(
    audio: np.ndarray,
    sample_rate: int,
    truth: dict,
    analysis: dict,
    expected_sample_rate: int | None = None,
) -> None:
    truth_sample_rate = int(truth.get("sample_rate", 0))
    if sample_rate != truth_sample_rate:
        raise BusinessError(
            "E_SAMPLE_RATE_MISMATCH",
            "录音采样率与真值标注不一致",
            {
                "audio_sample_rate": sample_rate,
                "truth_sample_rate": truth_sample_rate,
            },
        )
    if expected_sample_rate is not None and sample_rate != int(expected_sample_rate):
        raise BusinessError(
            "E_SAMPLE_RATE_MISMATCH",
            "录音采样率与期望采样率不一致",
            {
                "audio_sample_rate": sample_rate,
                "expected_sample_rate": int(expected_sample_rate),
            },
        )
    declared_samples = truth.get("duration_samples")
    if not isinstance(declared_samples, int) or declared_samples != len(audio):
        raise BusinessError(
            "E_TRUTH_SAMPLES_MISMATCH",
            "标注文件采样点数与录音不一致",
            {
                "truth_duration_samples": declared_samples,
                "audio_samples": len(audio),
            },
        )
    frame_length = int(analysis["frame_length"])
    if frame_length > len(audio):
        raise BusinessError(
            "E_FRAME_LONGER_THAN_CLIP",
            "帧长大于录音片段长度",
            {"frame_length": frame_length, "audio_samples": len(audio)},
        )
    if bool(np.any(~np.isfinite(audio))):
        raise BusinessError(
            "E_AUDIO_READ", "录音包含非有限数值，无法分析", {"audio_samples": len(audio)}
        )


def analyze_signal(
    audio: np.ndarray,
    sample_rate: int,
    truth: dict,
    templates: list[dict],
    analysis: dict,
    expected_sample_rate: int | None = None,
) -> dict:
    audio = np.asarray(audio, dtype=np.float64).reshape(-1)
    validate_audio_and_truth(
        audio, sample_rate, truth, analysis, expected_sample_rate=expected_sample_rate
    )

    raw_events, features = detect_events(audio, sample_rate, analysis)
    primary_events = analyze_detected_events(
        raw_events, features, sample_rate, analysis, templates
    )
    primary_events.sort(key=lambda event: (event["start_sample"], event["end_sample"]))
    for index, event in enumerate(primary_events):
        event["timeline_order"] = index + 1

    reference_raw, reference_features = reference_detect(audio, sample_rate, analysis)
    reference_events = analyze_detected_events(
        reference_raw, reference_features, sample_rate, analysis, templates
    )
    reference_events.sort(key=lambda event: (event["start_sample"], event["end_sample"]))

    evidence = build_impact_evidence(
        primary_events, features, sample_rate, truth["noise_tier"], analysis
    )
    truth_for_eval = dict(truth)
    truth_for_eval["frame_length"] = int(analysis["frame_length"])
    evaluation = evaluate_scenario(
        truth_for_eval,
        primary_events,
        reference_events,
        features,
        reference_features,
        sample_rate,
    )
    return {
        "audio": {
            "sample_rate": sample_rate,
            "sample_count": len(audio),
            "duration_seconds": round(len(audio) / sample_rate, 6),
            "noise_tier": truth["noise_tier"],
            "noise_description": truth.get("noise", {}).get("description"),
        },
        "frame_features": features,
        "events": primary_events,
        "reference_events": reference_events,
        "impact_evidence": evidence,
        "evaluation": evaluation,
    }
