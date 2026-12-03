"""Configuration loading with stable defaults."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "frame": {
        "length": 8192,
        "hop": 512,
        "window": "hann",
        "min_rms": 0.0015,
    },
    "f0": {
        "min_hz": 55.0,
        "max_hz": 1200.0,
        "clarity_threshold": 0.28,
        "autocorrelation_octave_guard": 0.88,
    },
    "pitch": {
        "unstable_jump_cents": 15.0,
        "silence_rms": 0.0015,
    },
    "harmonics": {
        "max_harmonics": 24,
        "search_fraction_of_f0": 0.16,
        "min_search_hz": 6.0,
        "max_search_hz": 18.0,
        "floor_db": -80.0,
        "relative_dynamic_range_db": 38.0,
        "upper_harmonic_start": 4,
    },
    "formants": {
        "grid_min_hz": 50.0,
        "grid_max_hz": 8000.0,
        "grid_step_hz": 2.5,
        "lifter_ms": 7.0,
        "min_peak_prominence_db": 0.35,
        "min_peak_spacing_hz": 25.0,
        "min_bandwidth_hz": 20.0,
        "max_bandwidth_hz": 900.0,
        "required_peaks": 3,
        "peak_search_span_hz": 180.0,
        "harmonic_notch_fraction_of_f0": 0.12,
        "harmonic_notch_min_hz": 5.0,
        "min_harmonics_for_tracking": 5,
    },
    "diagnosis": {
        "panel_thickness_tolerance_mm": 0.12,
        "moisture_tolerance_pct": 0.7,
        "formant_offset_tolerance_pct": 0.65,
        "formant_offset_tolerance_hz": 4.0,
        "harmonic_decay_tolerance_db_per_harmonic": 0.55,
        "high_harmonic_energy_tolerance_db": 1.4,
        "reference_note_matching_hz": 12.0,
    },
    "evaluation": {
        "pitch_cents_tolerance": 3.0,
        "formant_hz_tolerance": 18.0,
        "decay_db_per_harmonic_tolerance": 1.5,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_config(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return copy.deepcopy(DEFAULT_CONFIG)
    with path.open("r", encoding="utf-8") as handle:
        user_config = json.load(handle)
    if not isinstance(user_config, dict):
        raise ValueError(f"配置文件必须是 JSON 对象: {path}")
    return _deep_merge(DEFAULT_CONFIG, user_config)

