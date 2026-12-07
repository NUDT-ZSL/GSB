"""Phoneme-aligned mouth-shape verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .annotations import FramePhonemeMap
from .assets import VisemeTable
from .config import GenerationConfig
from .generation import GenerationResult


@dataclass(frozen=True)
class VerificationResult:
    low_segments: list[dict[str, Any]]
    all_scores: list[dict[str, Any]]
    skipped_segments: list[dict[str, Any]]
    config: GenerationConfig

    def to_payload(self, clip: str) -> dict[str, Any]:
        return {
            "schema": "voice-face-verification/v1",
            "clip": clip,
            "threshold": self.config.low_score_threshold,
            "checked_phoneme_count": len(self.all_scores),
            "low_score_count": len(self.low_segments),
            "skipped_phoneme_count": len(self.skipped_segments),
            "segments": self.low_segments,
            "all_phoneme_scores": self.all_scores,
            "skipped_segments": self.skipped_segments,
        }


def _interval_score(
    actual: float, expected: tuple[float, float]
) -> float:
    lower, upper = expected
    span = upper - lower
    if span <= 1e-9:
        scale = max(0.05, abs(upper))
    else:
        scale = span
    if actual < lower:
        distance = (lower - actual) / scale
    elif actual > upper:
        distance = (actual - upper) / scale
    else:
        distance = 0.0
    return float(max(0.0, 1.0 - min(1.0, distance)))


def verify_phonemes(
    clip: str,
    generated: GenerationResult,
    frame_map: FramePhonemeMap,
    visemes: VisemeTable,
    config: GenerationConfig,
) -> VerificationResult:
    openness = generated.mouth_openness()
    width = generated.mouth_width()
    low_segments: list[dict[str, Any]] = []
    all_scores: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for interval in frame_map.intervals:
        frames = np.asarray(
            frame_map.interval_frames.get(interval.index, ()), dtype=np.int64
        )
        if frames.size == 0:
            skipped.append(
                {
                    "annotation_index": interval.index,
                    "phoneme": interval.phoneme,
                    "reason": "no_mapped_frame",
                    "start_frame": None,
                    "end_frame": None,
                }
            )
            continue
        start_frame = int(np.min(frames))
        end_frame = int(np.max(frames))
        eligible = frames[
            ~(
                generated.clipped_frames[frames]
                | generated.silent_frames[frames]
            )
        ]
        excluded_count = int(frames.size - eligible.size)
        if eligible.size == 0:
            skipped.append(
                {
                    "annotation_index": interval.index,
                    "phoneme": interval.phoneme,
                    "reason": "all_frames_clipped_or_silent",
                    "start_frame": start_frame,
                    "end_frame": end_frame,
                    "excluded_frame_count": excluded_count,
                }
            )
            continue

        entry = visemes.require(interval.phoneme)
        actual_openness = float(np.mean(openness[eligible]))
        actual_width = float(np.mean(width[eligible]))
        openness_score = _interval_score(actual_openness, entry.openness)
        width_score = _interval_score(actual_width, entry.width)
        score = 0.5 * openness_score + 0.5 * width_score
        score_record: dict[str, Any] = {
            "annotation_index": interval.index,
            "phoneme": interval.phoneme,
            "start_sec": round(interval.start_sec, 6),
            "end_sec": round(interval.end_sec, 6),
            "start_frame": start_frame,
            "end_frame": end_frame,
            "frame_count": int(frames.size),
            "eligible_frame_count": int(eligible.size),
            "excluded_frame_count": excluded_count,
            "expected_openness_range": [
                round(entry.openness[0], 10),
                round(entry.openness[1], 10),
            ],
            "expected_width_range": [
                round(entry.width[0], 10),
                round(entry.width[1], 10),
            ],
            "actual_openness": round(actual_openness, 10),
            "actual_width": round(actual_width, 10),
            "openness_score": round(openness_score, 10),
            "width_score": round(width_score, 10),
            "score": round(score, 10),
        }
        all_scores.append(
            {
                "annotation_index": interval.index,
                "phoneme": interval.phoneme,
                "start_frame": start_frame,
                "end_frame": end_frame,
                "score": score_record["score"],
            }
        )
        if score < config.low_score_threshold:
            low_segments.append(score_record)

    return VerificationResult(
        low_segments=low_segments,
        all_scores=all_scores,
        skipped_segments=skipped,
        config=config,
    )
