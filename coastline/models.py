from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class SketchPoint:
    id: str
    x: float
    y: float
    source_index: int
    role: str = "control"


@dataclass
class SegmentAnnotation:
    id: str
    start_vertex: str
    end_vertex: str
    morphology: str | None
    horizontal_band: tuple[float, float] = (-20.0, 20.0)
    vertical_band: tuple[float, float] = (-20.0, 20.0)
    response_channels: tuple[str, ...] = ("tide", "wave")
    process_bias_px: float = 0.0
    source_index: int = 0


@dataclass
class CoastSection:
    id: str
    start_vertex_id: str
    end_vertex_id: str
    vertex_ids: tuple[str, ...]
    start_index: int
    end_index: int
    morphology: str | None
    horizontal_band: tuple[float, float]
    vertical_band: tuple[float, float]
    response_channels: tuple[str, ...]
    process_bias_px: float
    length_px: float
    geometry_valid: bool
    morphology_valid: bool
    generated: bool
    sparse: bool
    invalid_reasons: list[str] = field(default_factory=list)
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    annotation_id: str | None = None
    auto_created: bool = False

    def key_vertex_ids(self) -> list[str]:
        if len(self.vertex_ids) <= 2:
            return list(self.vertex_ids)
        return [self.start_vertex_id, *self.vertex_ids[1:-1], self.end_vertex_id]


@dataclass
class SketchParseResult:
    points: list[SketchPoint]
    sections: list[CoastSection]
    vertex_metrics: list[dict[str, Any]]
    sketch_issues: list[dict[str, Any]]
    raw_points: list[dict[str, Any]]


@dataclass
class Observations:
    tide_level_m: float
    tide_range_m: tuple[float, float]
    wave_direction_deg: float
    wave_energy: float
    wave_period_s: float = 8.0
    observed_at: str = "unknown"


@dataclass
class SectionConstraint:
    section: CoastSection
    baseline_x: Any
    baseline_y: Any
    tangent_x: Any
    tangent_y: Any
    normal_x: Any
    normal_y: Any
    allowed_min: Any
    allowed_max: Any
    local_wave_incidence_deg: Any
    local_tide_normalized: Any


@dataclass
class ConditionVector:
    tide_level_m: float
    tide_normalized: float
    tide_min_m: float
    tide_max_m: float
    wave_direction_deg: float
    wave_sin: float
    wave_cos: float
    wave_energy: float
    wave_period_s: float

    def as_list(self) -> list[float]:
        return [
            self.tide_level_m,
            self.tide_normalized,
            self.tide_min_m,
            self.tide_max_m,
            self.wave_direction_deg,
            self.wave_sin,
            self.wave_cos,
            self.wave_energy,
            self.wave_period_s,
        ]
