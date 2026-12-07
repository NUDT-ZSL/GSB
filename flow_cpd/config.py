"""Detect configurations and sensitivity presets.

Every numeric knob lives here so that residual scales, change points and
classifications can be recomputed deterministically from one config object.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class DetectConfig:
    name: str = "balanced"
    # Rolling median baseline / trend.
    trend_window: int = 7
    # Robust residual scale (MAD -> normal-consistent sigma).
    scale_trim_fraction: float = 0.1
    mad_consistency: float = 1.4826
    # PELT segmentation on robust z residuals.
    min_segment: int = 6
    penalty_scale: float = 0.8
    max_candidates: int = 12
    # Single isolated outlier guard: a short run shorter than this is folded.
    outlier_guard_len: int = 3
    outlier_guard_z: float = 3.0
    # Merge neighbouring segments whose statistics are nearly identical.
    merge_mean_z: float = 0.22
    merge_sd_ratio: float = 1.1
    # Drift vs burst classification thresholds.
    burst_min_z: float = 4.2
    drift_min_slope: float = 0.08
    drift_min_duration: int = 8
    # A segment is flagged "shift" when its mean moves but it is neither
    # burst nor drift; ambiguous band between these magnitudes.
    ambiguous_low_z: float = 0.75
    ambiguous_high_z: float = 2.2
    # Caliber event proximity (months) for boundary-vs-interior labelling.
    caliber_boundary_months: int = 2

    def to_dict(self) -> dict:
        return asdict(self)


SENSITIVITY_PRESETS: dict[str, DetectConfig] = {
    # High sensitivity: short segments, low penalty -> more change points.
    "high": DetectConfig(
        name="high",
        min_segment=4,
        penalty_scale=0.4,
        outlier_guard_len=2,
        burst_min_z=3.8,
        drift_min_slope=0.06,
        drift_min_duration=5,
        ambiguous_low_z=0.6,
        ambiguous_high_z=1.8,
    ),
    "balanced": DetectConfig(name="balanced"),
    # Low sensitivity: long segments, heavy penalty -> only strong shifts.
    "low": DetectConfig(
        name="low",
        min_segment=9,
        penalty_scale=1.6,
        outlier_guard_len=4,
        burst_min_z=5.2,
        drift_min_slope=0.12,
        drift_min_duration=10,
        ambiguous_low_z=1.0,
        ambiguous_high_z=2.6,
    ),
}


def get_config(name: str = "balanced") -> DetectConfig:
    if name not in SENSITIVITY_PRESETS:
        raise KeyError(f"unknown sensitivity preset: {name!r}")
    return SENSITIVITY_PRESETS[name]
