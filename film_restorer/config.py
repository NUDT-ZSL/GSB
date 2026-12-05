"""Configuration loading and project-wide defaults."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "sample.json"
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "outputs"


DEFAULT_TOLERANCES: dict[str, float] = {
    "period_frames": 0.25,
    "amplitude_abs": 1.25,
    "amplitude_rel": 0.06,
    "pure_sine_residual_amplitude": 0.35,
    "audio_sample": 32,
    "anchor_sample": 64,
    "max_delivery_flicker_residual": 0.75,
    "incremental_abs": 0.0,
}

DEFAULT_PROCESSING: dict[str, Any] = {
    "silence_abs_threshold_counts": 24,
    "min_silence_samples": 256,
    "pop_threshold_counts": 8000,
    "pop_merge_gap_samples": 96,
    "pop_min_separation_samples": 512,
    "max_fill_samples": 6000,
    "anchor_search_radius_samples": 70000,
    "fill_context_samples": 2048,
    "fill_min_correlation": 0.80,
    "notch_harmonics": 1,
    "notch_width_bins": 1,
}


def load_config(path: Path | str = DEFAULT_CONFIG) -> dict[str, Any]:
    """Load the JSON scenario config and apply stable defaults."""

    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    if not isinstance(config.get("seed"), int):
        raise ValueError("config seed must be an integer")
    if config.get("fps", 0) <= 0 or config.get("sample_rate", 0) <= 0:
        raise ValueError("fps and sample_rate must be positive")
    if not config.get("shots"):
        raise ValueError("config must define at least one shot")

    tolerances = dict(DEFAULT_TOLERANCES)
    tolerances.update(config.get("tolerances", {}))
    config["tolerances"] = tolerances

    processing = dict(DEFAULT_PROCESSING)
    processing.update(config.get("processing", {}))
    config["processing"] = processing
    return config


def resolve_path(path: str | Path | None, default: Path) -> Path:
    """Resolve a CLI path relative to the current working directory."""

    if path is None:
        return default
    candidate = Path(path)
    return candidate if candidate.is_absolute() else (Path.cwd() / candidate)


def samples_per_frame(config: dict[str, Any]) -> float:
    return float(config["sample_rate"]) / float(config["fps"])

