from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


AnomalyKind = Literal["none", "zero-frame", "gain-overflow", "shadow-mismatch"]


@dataclass(slots=True)
class GenerationConfig:
    """Configuration for the repeatable synthetic thermal sequence.

    Coordinates are expressed in a normalized image frame where x and y are in
    ``[-1, 1]``. The vignette gain field peaks at ``(vignette_dx,
    vignette_dy)`` and falls radially towards the image border.
    """

    seed: int = 20251206
    component_ids: tuple[str, ...] = ("PV-01", "PV-02", "PV-03")
    frames_per_component: int = 4
    height: int = 96
    width: int = 128

    ambient_c: float = 27.5
    component_rise_c: float = 2.0
    scene_tilt_c: float = 0.18
    hotspot_delta_c: float = 5.5
    hotspot_radius: float = 0.065
    detector_noise_sigma_c: float = 0.11

    vignette_peak: float = 1.0
    vignette_drop: float = 0.28
    vignette_power: float = 2.0
    vignette_dx: float = 0.12
    vignette_dy: float = -0.08
    allowed_gain_peak_max: float = 1.25

    shadow_angle_deg: float = 90.0
    shadow_center_x: float = -0.10
    shadow_center_y: float = 0.0
    shadow_width_frac: float = 0.105
    shadow_drift_per_frame: float = 0.055
    shadow_width_wave: float = 0.018
    shadow_drop_c: float = 4.6

    nominal_power_kw: float = 100.0
    power_noise_kw: float = 0.25

    anomaly: AnomalyKind = "none"
    anomaly_component: str | None = None


@dataclass(slots=True)
class AnalysisConfig:
    morphological_kernel: int | None = None
    radial_order: int = 2
    center_grid_step: float = 0.04
    center_grid_radius: float = 0.16
    fit_residual_tolerance: float = 0.085
    gain_cap_multiplier: float = 1.2
    gain_floor: float = 0.15

    shadow_min_contrast_c: float = 1.4
    shadow_min_low_fraction: float = 0.006
    shadow_max_low_fraction: float = 0.55
    shadow_consistency_min: float = 0.34
    boundary_gradient_scale_c: float = 0.35

    std_review_mk: float = 1050.0
    range_review_mk: float = 6200.0
    skew_review_abs: float = 0.42
    hot_region_sigma: float = 2.35
    min_region_pixels: int = 7
    trend_threshold: float = 0.05

    review_levels: tuple[tuple[str, float], ...] = field(
        default_factory=lambda: (("warning", 1.0), ("urgent", 1.5))
    )
