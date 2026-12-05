from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray


FloatArray = NDArray[np.float32]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.int32]


@dataclass(slots=True)
class FrameTruth:
    component_id: str
    frame_index: int
    raw_c: FloatArray
    raw_mk: IntArray
    gain_truth: FloatArray
    shadow_truth: BoolArray
    shadow_annotation: BoolArray
    power_kw: float
    vignette_peak_truth: float
    vignette_offset_truth: tuple[float, float]
    shadow_drop_truth_c: float
    shadow_angle_truth_deg: float
    zero_frame: bool = False
    annotation_mismatch: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class FrameResult:
    truth: FrameTruth
    background_mk: FloatArray
    gain_field: FloatArray
    correction_params: dict[str, Any]
    fit_fallback: bool
    corrected_mk: IntArray
    shadow_mask: BoolArray
    shadow_polygon: list[tuple[int, int]]
    shadow_drop_est_c: float
    shadow_direction_deg: float
    shadow_profile: FloatArray
    shadow_diagnostics: dict[str, Any]
    deshadowed_mk: IntArray
    shadow_hit_rate: float
    power_low: bool
    zero_frame: bool = False


@dataclass(slots=True)
class ReviewItem:
    component_id: str
    category: str
    polygon: list[tuple[int, int]]
    metrics_breached: list[str]
    severity: float
    level: str
    region_pixels: int
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "category": self.category,
            "polygon": [[int(x), int(y)] for x, y in self.polygon],
            "metrics_breached": list(self.metrics_breached),
            "severity": round(float(self.severity), 6),
            "level": self.level,
            "region_pixels": int(self.region_pixels),
            "detail": self.detail,
        }


@dataclass(slots=True)
class ComponentResult:
    component_id: str
    frames: list[FrameResult]
    corrected_mean_mk: IntArray
    deshadowed_mean_mk: IntArray
    metrics: dict[str, float]
    gain_parameters: dict[str, Any]
    validation: dict[str, Any]
    review_items: list[ReviewItem]
    shadow_summaries: list[dict[str, Any]]
    fallback_frames: int
    zero_frames: int
    reused: bool = False

    def review_dicts(self) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.review_items]


@dataclass(slots=True)
class SequenceBundle:
    seed: int
    config: Any
    frames: list[FrameTruth]

    @property
    def component_ids(self) -> list[str]:
        return sorted({frame.component_id for frame in self.frames})
