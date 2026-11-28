from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .config import AnalysisConfig
from .features import FeatureCache


@dataclass
class DetectedEvent:
    start_frame: int
    end_frame: int
    label: str
    confidence: float
    features: dict[str, float]

    @property
    def duration(self) -> int:
        return self.end_frame - self.start_frame + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_frame": int(self.start_frame),
            "end_frame": int(self.end_frame),
            "duration": int(self.duration),
            "label": self.label,
            "confidence": float(self.confidence),
            "features": {key: float(value) for key, value in self.features.items()},
        }


def _rolling_mean(values: np.ndarray, window: int = 5) -> np.ndarray:
    if window <= 1:
        return values.copy()
    half = window // 2
    padded = np.pad(values, half, mode="edge")
    kernel = np.ones(window, dtype=np.float64) / window
    return np.convolve(padded, kernel, mode="valid")


def _central_difference(values: np.ndarray, radius: int = 3) -> np.ndarray:
    padded = np.pad(values, radius, mode="edge")
    return (padded[2 * radius :] - padded[: -2 * radius]) / (2.0 * radius)


def _interpolate_masked(values: np.ndarray, boundaries: Iterable[int]) -> np.ndarray:
    cleaned = values.astype(np.float64, copy=True)
    count = cleaned.shape[0]
    masked = np.zeros(count, dtype=bool)
    for boundary in boundaries:
        masked[max(0, boundary - 2) : min(count, boundary + 3)] = True
    if not np.any(masked):
        return cleaned
    valid = ~masked
    if not np.any(valid):
        return np.zeros_like(cleaned)
    indices = np.arange(count)
    cleaned[masked] = np.interp(indices[masked], indices[valid], cleaned[valid])
    return cleaned


def _runs(mask: np.ndarray, min_duration: int, merge_gap: int) -> list[tuple[int, int]]:
    indices = np.flatnonzero(mask)
    if indices.size == 0:
        return []
    runs: list[list[int]] = [[int(indices[0]), int(indices[0])]]
    for value in indices[1:]:
        value = int(value)
        if value - runs[-1][1] - 1 <= merge_gap:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    return [
        (start, end)
        for start, end in runs
        if end - start + 1 >= min_duration
    ]


def _expand_interval(
    start: int, end: int, left: int, right: int, count: int
) -> tuple[int, int]:
    return max(0, start - left), min(count - 1, end + right)


def _clip(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return float(min(high, max(low, value)))


def _event_features(
    start: int,
    end: int,
    speed: np.ndarray,
    acceleration: np.ndarray,
    lateral: np.ndarray,
    lateral_trend: np.ndarray,
    lane_shift: np.ndarray,
    shear: np.ndarray,
    residual: np.ndarray,
) -> dict[str, float]:
    sl = slice(start, end + 1)
    return {
        "mean_forward_speed": float(np.mean(speed[sl])),
        "max_forward_speed": float(np.max(speed[sl])),
        "mean_acceleration": float(np.mean(acceleration[sl])),
        "min_acceleration": float(np.min(acceleration[sl])),
        "lateral_displacement": float(np.sum(lateral[sl])),
        "max_abs_lateral_trend": float(np.max(np.abs(lateral_trend[sl]))),
        "max_lane_shift": float(np.max(lane_shift[sl])),
        "mean_lane_shift": float(np.mean(lane_shift[sl])),
        "mean_abs_shear": float(np.mean(np.abs(shear[sl]))),
        "max_abs_shear": float(np.max(np.abs(shear[sl]))),
        "mean_forward_motion_residual": float(np.mean(residual[sl])),
        "min_forward_motion_residual": float(np.min(residual[sl])),
    }


def detect_events(
    features: FeatureCache,
    boundaries: list[int],
    config: AnalysisConfig,
) -> list[DetectedEvent]:
    """Classify operation intervals from frame motion, independent of truth."""

    count = features.frame_count
    speed = _rolling_mean(_interpolate_masked(features.motion_vy, boundaries), 9)
    lateral = _rolling_mean(_interpolate_masked(features.motion_vx, boundaries), 9)
    lane_shift = _rolling_mean(
        _interpolate_masked(features.lane_shift, boundaries), 9
    )
    shear = _rolling_mean(
        _interpolate_masked(features.motion_shear, boundaries), 9
    )
    residual = _rolling_mean(
        _interpolate_masked(features.motion_residual, boundaries), 9
    )
    lateral_trend = np.convolve(
        np.pad(lateral, 4, mode="edge"),
        np.ones(9, dtype=np.float64),
        mode="valid",
    )
    acceleration = _central_difference(speed, 3)

    moving = speed > config.event_speed_high
    cruise_level = float(np.quantile(speed[moving], 0.55)) if np.any(moving) else 1.0
    acceleration_threshold = config.event_deceleration * 0.83
    merge_gap = max(config.event_merge_gap, 5)

    start_mask = (
        (acceleration > acceleration_threshold)
        & (speed > config.event_speed_low * 0.35)
        & (speed < cruise_level * 0.96)
        & (np.abs(residual) < 0.16)
    )
    stop_mask = (
        (acceleration < -config.event_deceleration * 1.17)
        & (speed > config.event_speed_low * 0.30)
        & (speed < cruise_level * 1.08)
        & (residual < 0.024)
    )
    turn_mask = (
        (np.abs(shear) > config.event_yaw_threshold * 1.20)
        & (np.abs(lateral_trend) > 0.10)
        & (speed > config.event_speed_high)
    )
    lane_reference_mask = (
        (speed > config.event_speed_high) & (np.abs(shear) < 0.16)
    )
    if np.any(lane_reference_mask):
        lane_baseline = float(np.quantile(lane_shift[lane_reference_mask], 0.20))
    else:
        lane_baseline = float(np.median(lane_shift))
    lane_deviation = lane_shift - lane_baseline
    lane_mask = (
        (np.abs(lane_deviation) > config.event_lane_shift_threshold * 0.04)
        & (np.abs(shear) < 0.16)
        & (speed > config.event_speed_high)
    )

    candidates: list[DetectedEvent] = []

    for start, end in _runs(start_mask, config.event_min_duration, merge_gap):
        start, end = _expand_interval(start, end, 2, 0, count)
        event_features = _event_features(
            start,
            end,
            speed,
            acceleration,
            lateral,
            lateral_trend,
            lane_shift,
            shear,
            residual,
        )
        confidence = _clip(
            0.55 + 0.45 * (event_features["mean_acceleration"] / max(0.02, acceleration_threshold * 2.0))
        )
        candidates.append(
            DetectedEvent(start, end, "start", confidence, event_features)
        )

    for start, end in _runs(stop_mask, config.event_min_duration, merge_gap):
        start, end = _expand_interval(start, end, 0, 5, count)
        event_features = _event_features(
            start,
            end,
            speed,
            acceleration,
            lateral,
            lateral_trend,
            lane_shift,
            shear,
            residual,
        )
        deceleration = max(0.0, -event_features["mean_acceleration"])
        confidence = _clip(0.55 + 0.45 * deceleration / 0.035)
        candidates.append(
            DetectedEvent(start, end, "stop", confidence, event_features)
        )

    for start, end in _runs(turn_mask, config.event_min_duration, merge_gap):
        start, end = _expand_interval(start, end, 8, 4, count)
        event_features = _event_features(
            start,
            end,
            speed,
            acceleration,
            lateral,
            lateral_trend,
            lane_shift,
            shear,
            residual,
        )
        confidence = _clip(
            0.55
            + 0.45
            * event_features["max_abs_shear"]
            / max(config.event_yaw_threshold, 1e-6)
        )
        candidates.append(
            DetectedEvent(start, end, "turn", confidence, event_features)
        )

    for start, end in _runs(lane_mask, config.event_min_duration, merge_gap):
        if any(abs(center - (start + end) / 2) < 12 for center in (
            item.start_frame + item.end_frame for item in candidates if item.label == "turn"
        )):
            continue
        start, end = _expand_interval(start, end, 0, 0, count)
        event_features = _event_features(
            start,
            end,
            speed,
            acceleration,
            lateral,
            lateral_trend,
            lane_shift,
            shear,
            residual,
        )
        confidence = _clip(
            0.55
            + 0.45
            * event_features["max_abs_lateral_trend"]
            / 8.0
        )
        candidates.append(
            DetectedEvent(start, end, "lane_change", confidence, event_features)
        )

    # Resolve only genuinely overlapping intervals.  Priority follows the
    # operation's causal strength: stopping/starting before steering classes.
    priority = {"stop": 4, "start": 3, "turn": 2, "lane_change": 1}
    candidates.sort(
        key=lambda item: (-priority[item.label], item.start_frame, item.end_frame)
    )
    occupied = np.zeros(count, dtype=bool)
    selected: list[DetectedEvent] = []
    for event in candidates:
        interval = np.arange(event.start_frame, event.end_frame + 1)
        if np.mean(occupied[interval]) > 0.35:
            continue
        occupied[interval] = True
        selected.append(event)

    selected.sort(key=lambda item: item.start_frame)
    return selected
