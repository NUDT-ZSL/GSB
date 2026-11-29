"""工作台共享数据类型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

LIGHT_NAMES = ("warm", "cool", "neutral")
NEUTRAL_LIGHT = "neutral"
LIGHT_LABELS = {"warm": "暖光", "cool": "冷光", "neutral": "中性光"}


@dataclass(frozen=True)
class RegionSpec:
    id: int
    name: str
    center: tuple[float, float]
    radii: tuple[float, float]
    design_lab: tuple[float, float, float]
    fault_type: str = "normal"
    recipe_shift: tuple[float, float, float] = (0.0, 0.0, 0.0)
    thickness_gain: tuple[float, float, float] = (0.0, 0.0, 0.0)


@dataclass
class GeneratedSample:
    sample_id: str
    seed: int
    width: int
    height: int
    images_srgb: dict[str, np.ndarray]
    images_linear: dict[str, np.ndarray]
    object_mask: np.ndarray
    region_mask: np.ndarray
    region_specs: list[RegionSpec]
    diffuse_linear: dict[str, np.ndarray]
    specular_linear: dict[str, np.ndarray]
    specular_mask: dict[str, np.ndarray]
    specular_truth_mask: np.ndarray
    thickness_proxy: np.ndarray
    light_color_truth: dict[str, np.ndarray]
    light_intensity_truth: dict[str, float]
    truth_region_labs: dict[int, np.ndarray]
    truth_actual_mean_lab: dict[int, np.ndarray]
    truth_fault_types: dict[int, str]
    manifest: dict[str, Any] = field(default_factory=dict)

    def image_dict(self) -> dict[str, np.ndarray]:
        return {name: self.images_srgb[name].copy() for name in LIGHT_NAMES}


@dataclass
class SampleInput:
    sample_id: str
    images_srgb: dict[str, np.ndarray]
    object_mask: np.ndarray
    region_mask: np.ndarray
    recipes: dict[int, np.ndarray]
    region_names: dict[int, str] = field(default_factory=dict)
    source_paths: dict[str, str] = field(default_factory=dict)

    @property
    def shape(self) -> tuple[int, int]:
        first = next(iter(self.images_srgb.values()))
        return first.shape[:2]


@dataclass
class RegionResult:
    region_id: int
    name: str
    area: int
    area_weight: float
    measured_lab: np.ndarray
    recipe_lab: np.ndarray
    delta_e: float
    delta_lab: np.ndarray
    confidence: float
    coverage: float
    residual_score: float
    highlight_pixels: int
    residual_pixels: int
    l_std_before: float
    l_std_after: float
    thickness_proxy: float
    l_gradient: float
    l_gradient_correlation: float
    hue_angle_deg: float
    hue_shift_deg: float
    cause: str
    cause_code: str
    evidence: list[str]
    needs_rework: bool
    needs_reshoot: bool
    over_limit: bool
    dispersion_before: float = 0.0
    dispersion_after: float = 0.0
    raw_labs: list[np.ndarray] = field(default_factory=list)
    corrected_labs: list[np.ndarray] = field(default_factory=list)

    def to_report_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "name": self.name,
            "area_px": self.area,
            "area_weight": round(self.area_weight, 6),
            "measured_lab": [round(float(v), 4) for v in self.measured_lab],
            "recipe_lab": [round(float(v), 4) for v in self.recipe_lab],
            "delta_e_00": round(float(self.delta_e), 4),
            "delta_lab": [round(float(v), 4) for v in self.delta_lab],
            "confidence": round(float(self.confidence), 4),
            "reflection_coverage": round(float(self.coverage), 6),
            "residual_reflection_score": round(float(self.residual_score), 6),
            "highlight_pixels": int(self.highlight_pixels),
            "residual_reflection_pixels": int(self.residual_pixels),
            "l_std_before": round(float(self.l_std_before), 4),
            "l_std_after": round(float(self.l_std_after), 4),
            "thickness_proxy": round(float(self.thickness_proxy), 6),
            "l_gradient": round(float(self.l_gradient), 4),
            "l_gradient_correlation": round(float(self.l_gradient_correlation), 4),
            "hue_angle_deg": round(float(self.hue_angle_deg), 4),
            "hue_shift_deg": round(float(self.hue_shift_deg), 4),
            "over_limit": bool(self.over_limit),
            "cause": self.cause,
            "cause_code": self.cause_code,
            "evidence": list(self.evidence),
            "needs_rework": bool(self.needs_rework),
            "needs_reshoot": bool(self.needs_reshoot),
            "dispersion_before": round(float(self.dispersion_before), 4),
            "dispersion_after": round(float(self.dispersion_after), 4),
        }


@dataclass
class AnalysisResult:
    sample_id: str
    shape: tuple[int, int]
    object_mask: np.ndarray
    region_mask: np.ndarray
    corrected_linear: dict[str, np.ndarray]
    corrected_srgb8: dict[str, np.ndarray]
    unified_linear: np.ndarray
    unified_srgb8: np.ndarray
    highlight_mask: np.ndarray
    residual_mask: np.ndarray
    repaired_mask: np.ndarray
    gains: dict[str, np.ndarray]
    region_results: dict[int, RegionResult]
    pixel_region_owner: np.ndarray
    warnings: list[str]
    threshold_delta_e: float
    timestamp_token: str = ""

    def sorted_over_limit(self) -> list[RegionResult]:
        return sorted(
            (result for result in self.region_results.values() if result.over_limit),
            key=lambda result: (-float(result.delta_e), result.region_id),
        )

    def rework_regions(self) -> list[int]:
        return sorted(r.region_id for r in self.region_results.values() if r.needs_rework)

    def reshoot_regions(self) -> list[int]:
        return sorted(r.region_id for r in self.region_results.values() if r.needs_reshoot)


@dataclass
class ValidationIssue:
    code: str
    message: str
    severity: str = "error"


@dataclass
class LoadedWorkspace:
    sample_id: str
    seed: int
    images: dict[str, np.ndarray]
    object_mask: np.ndarray
    region_mask: np.ndarray
    recipes: dict[int, np.ndarray]
    region_names: dict[int, str]
    manifest: dict[str, Any]
    root: Path

