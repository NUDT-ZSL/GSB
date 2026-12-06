from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any, Dict, Optional

import json


@dataclass
class ProcessingConfig:
    """All numeric thresholds are expressed in the normalized [0, 1] image domain."""

    feature_max: int = 2200
    orb_scale_factor: float = 1.2
    orb_levels: int = 8
    orb_fast_threshold: int = 9
    orb_edge_threshold: int = 14
    clahe_clip_limit: float = 2.5
    match_ratio: float = 0.76
    min_candidate_matches: int = 14
    ransac_threshold_px: float = 3.0
    ransac_max_iterations: int = 4000
    ransac_confidence: float = 0.995
    ecc_refinement: bool = True
    ecc_iterations: int = 180
    ecc_epsilon: float = 1.0e-6
    ecc_gaussian_filter: int = 3
    ecc_min_correlation: float = 0.80
    ecc_max_corner_movement_px: float = 48.0

    residual_mean_threshold: float = 0.065
    residual_p95_threshold: float = 0.175
    residual_suspicious_pixel_threshold: float = 0.20
    residual_component_min_area: int = 16

    exposure_tile: int = 32
    exposure_target: float = 0.34
    exposure_width: float = 0.26
    exposure_alpha: float = 1.15
    sharpness_sigma: float = 1.1
    sharpness_scale: float = 0.075
    sharpness_beta: float = 1.05
    weight_floor: float = 3.0e-5

    ghost_diff_threshold: float = 0.038
    ghost_confidence_threshold: float = 0.070
    ghost_min_area: int = 48
    ghost_dilate: int = 2

    region_block_size: int = 80
    dark_luma_threshold: float = 0.12
    dark_fraction_threshold: float = 0.45
    contrast_identifiable_threshold: float = 0.034
    contrast_critical_threshold: float = 0.025
    snr_identifiable_threshold: float = 1.35
    snr_critical_threshold: float = 1.05
    noise_floor: float = 0.006

    lamp_core_threshold: float = 0.88
    lamp_min_area: int = 12
    lamp_halo_excess_threshold: float = 0.018
    halo_search_factor: float = 3.0
    halo_min_radius_px: float = 5.0
    halo_max_radius_px: float = 140.0

    full_compare_tolerance: float = 2.0e-5

    @classmethod
    def from_dict(cls, data: Optional[Dict[str, Any]] = None) -> "ProcessingConfig":
        cfg = cls()
        if not data:
            return cfg
        allowed = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise ValueError(f"Unknown configuration keys: {', '.join(unknown)}")
        for key, value in data.items():
            setattr(cfg, key, value)
        return cfg

    @classmethod
    def from_file(cls, path: Optional[str | Path]) -> "ProcessingConfig":
        if path is None:
            return cls()
        with Path(path).open("r", encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle))

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def apply_overrides(self, overrides: Optional[list[str]]) -> None:
        for item in overrides or []:
            if "=" not in item:
                raise ValueError(f"Override must be key=value: {item}")
            key, raw = item.split("=", 1)
            key = key.strip()
            if not hasattr(self, key):
                raise ValueError(f"Unknown configuration key: {key}")
            current = getattr(self, key)
            if isinstance(current, bool):
                value: Any = raw.strip().lower() in {"1", "true", "yes", "on"}
            elif isinstance(current, int):
                value = int(raw)
            elif isinstance(current, float):
                value = float(raw)
            else:
                value = raw
            setattr(self, key, value)
