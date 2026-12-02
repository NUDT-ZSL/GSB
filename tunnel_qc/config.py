"""Shared constants and configuration for the lining inspection pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "lining_qc/v1"

SAMPLE_SEED = 20261203

PANORAMA_X0 = 0
PANORAMA_WIDTH = 2075
PANORAMA_HEIGHT = 700
PIXELS_PER_METER = 5.0
ORIGIN_MILEAGE_M = 1000.0
FRAME_WIDTH = 200
FRAME_HEIGHT = PANORAMA_HEIGHT
FRAME_STARTS = [0, 150, 325, 500, 675, 850, 1025, 1200, 1375, 1550, 1725, 1900]

SEAM_Y_SPLITS = [0, 350, 700]

# scales: window size -> distortion granularity
METRIC_SCALES = (
    {"name": "fine", "window": 16, "stride": 8,
     "granularity": "fine texture / local blur / short seam kinks"},
    {"name": "medium", "window": 32, "stride": 16,
     "granularity": "seam displacement / edge misregistration"},
    {"name": "coarse", "window": 64, "stride": 32,
     "granularity": "low-frequency brightness step / illumination drift"},
)

SCALE_WEIGHTS = {"fine": 0.34, "medium": 0.40, "coarse": 0.26}

CLASS_IDS = {"clear": 0, "blur": 1, "misalignment": 2, "brightness": 3}
CLASS_NAMES = {v: k for k, v in CLASS_IDS.items()}
CLASS_COLORS = {
    "clear": (28, 32, 38),
    "blur": (54, 118, 255),
    "misalignment": (230, 48, 48),
    "brightness": (250, 196, 32),
}


DEFAULT_THRESHOLDS: dict[str, Any] = {
    "validation": {
        "pixel_tolerance": 0.25,
        "min_calibration_rows": 3,
        "calibration_residual_px": 0.35,
    },
    "metrics": {
        "psnr_cap_db": 60.0,
        "ssim_c1": 0.01,
        "ssim_c2": 0.03,
        "local_ssim_window": 8,
    },
    "classification": {
        "brightness_min_luma": 3.0,
        "brightness_full_scale": 18.0,
        "misalign_min_grad_residual": 1.8,
        "misalign_full_scale": 12.0,
        "misalign_min_ssim_drop": 0.035,
        "blur_max_hf_ratio": 0.82,
        "blur_min_drop": 0.10,
        "min_window_confidence": 0.20,
        "vote_confidence_floor": 0.08,
        "min_component_area": 280,
        "seam_band_half_width": 5,
        "seam_conflict_priority": ["misalignment", "brightness", "blur", "clear"],
    },
    "seams": {
        "normal_half_width": 12,
        "max_displacement_px": 5,
        "min_correlation_for_offset": 0.45,
        "min_offset_confidence": 0.45,
        "min_offset_px": 0.75,
        "brightness_confidence_floor": 0.30,
        "texture_peak_correlation": 0.55,
    },
    "grading": {
        "displacement_watch_px": 1.0,
        "displacement_rework_px": 2.0,
        "displacement_min_confidence": 0.45,
        "brightness_watch_luma": 6.0,
        "brightness_rework_luma": 12.0,
        "brightness_min_confidence": 0.45,
        "blur_hf_watch": 0.82,
        "blur_hf_rework": 0.62,
        "blur_min_confidence": 0.35,
        "score_weights": {"displacement": 0.55, "brightness": 0.35, "blur": 0.10},
    },
}


@dataclass
class DatasetSpec:
    """Geometry and naming contract shared by the generator and validator."""

    width: int = PANORAMA_WIDTH
    height: int = PANORAMA_HEIGHT
    frame_width: int = FRAME_WIDTH
    frame_height: int = FRAME_HEIGHT
    frame_starts: list[int] = field(default_factory=lambda: list(FRAME_STARTS))
    pixels_per_meter: float = PIXELS_PER_METER
    origin_mileage_m: float = ORIGIN_MILEAGE_M
    seed: int = SAMPLE_SEED


FRAME_DEFECTS: dict[str, dict[str, float]] = {
    # K1+240 .. K1+310: two frames shifted down by two panorama pixels.
    "F07": {"shift_y": 2, "brightness": 0, "blur_sigma": 0},
    "F08": {"shift_y": 2, "brightness": 0, "blur_sigma": 0},
    # Isolated brightness step at K1+345.
    "F10": {"shift_y": 0, "brightness": 16, "blur_sigma": 0},
    # Several softer-texture patches, including one mixed blur/offset seam.
    "F02": {"shift_y": 0, "brightness": 0, "blur_sigma": 1.1},
    "F03": {"shift_y": 1, "brightness": 0, "blur_sigma": 1.4},
    "F05": {"shift_y": 0, "brightness": 0, "blur_sigma": 2.0},
}


def default_thresholds() -> dict[str, Any]:
    """Return an independent deep-ish copy of the default threshold tree."""
    import copy

    return copy.deepcopy(DEFAULT_THRESHOLDS)


def load_thresholds(path: str | Path | None = None) -> dict[str, Any]:
    """Load a threshold JSON file, falling back to the packaged defaults."""
    import json

    cfg = default_thresholds()
    if path is None:
        return cfg
    path = Path(path)
    with path.open("r", encoding="utf-8") as fh:
        user_cfg = json.load(fh)
    _deep_update(cfg, user_cfg)
    return cfg


def _deep_update(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_update(base[key], value)
        else:
            base[key] = value

