"""Core data structures shared by generation, simulation, and revision."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


Point = tuple[float, float]


@dataclass
class RouteSegment:
    id: str
    points: list[Point]
    label: str = ""


@dataclass
class TriggerPoint:
    id: str
    segment_id: str
    at_mileage_m: float
    local_mileage_m: float
    window_before_m: float
    window_after_m: float
    trigger_type: str
    event_kind: str
    priority: int
    delay_frames: int
    duration_frames: int
    device_id: str
    audio_channels: int
    light_fixtures: int
    lighting_scene_id: str | None = None
    response_zone_id: str | None = None
    label: str = ""


@dataclass
class DeviceCapability:
    id: str
    label: str
    max_audio_channels: int
    max_light_fixtures: int
    max_response_latency_frames: int


@dataclass
class ResponseZone:
    id: str
    segment_id: str
    local_anchor_mileage_m: float
    center_along_offset_m: float
    center_lateral_offset_m: float
    half_length_m: float
    half_width_m: float
    perception_radius_m: float
    min_coverage_ratio: float
    label: str = ""


@dataclass
class LightingScene:
    id: str
    trigger_id: str
    response_zone_id: str
    fixture_count: int
    beam_angle_deg: float
    install_height_m: float
    fixture_spacing_m: float
    along_offset_m: float
    label: str = ""


@dataclass
class ConflictDeclaration:
    id: str
    key: str
    trigger_ids: tuple[str, str]
    policy: str
    winner_trigger_id: str | None = None
    label: str = ""


@dataclass
class AudienceDensitySlice:
    id: str
    start_frame: int
    end_frame: int
    density_level: str
    estimated_people: int


@dataclass
class ParadeProject:
    schema_version: str
    seed: int
    speed_m_per_frame: float
    route_segments: list[RouteSegment]
    triggers: list[TriggerPoint]
    devices: list[DeviceCapability]
    response_zones: list[ResponseZone]
    lighting_scenes: list[LightingScene]
    conflicts: list[ConflictDeclaration]
    audience_slices: list[AudienceDensitySlice]
    fingerprint: str = ""


@dataclass
class BusinessError:
    code: str
    message: str
    path: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
            "path": self.path,
        }
        if self.details:
            payload["details"] = self.details
        return payload


@dataclass
class RouteFrameState:
    frame: int
    requested_mileage_m: float
    mileage_m: float
    position: Point
    segment_id: str
    segment_index: int
    segment_local_mileage_m: float
    warnings: list[dict[str, Any]]
    audience: AudienceDensitySlice


@dataclass
class EventOccurrence:
    event_id: str
    trigger_id: str
    trigger_type: str
    event_kind: str
    trigger_frame: int
    trigger_mileage_m: float
    effective_frame: int
    end_frame: int
    priority: int
    device_id: str
    audio_channels: int
    light_fixtures: int
    lighting_scene_id: str | None
    response_zone_id: str | None
    label: str
    effective_frame_count: int = 0
    suppressed_frame_count: int = 0
    suppression_records: list[dict[str, Any]] = field(default_factory=list)

    @property
    def delay_frames(self) -> int:
        return self.effective_frame - self.trigger_frame

    @property
    def suppressed(self) -> bool:
        return self.suppressed_frame_count > 0 and self.effective_frame_count == 0

    @property
    def mixed(self) -> bool:
        return self.suppressed_frame_count > 0 and self.effective_frame_count > 0


@dataclass
class Resolution:
    accepted: list[EventOccurrence]
    suppressed: list[EventOccurrence]
    adjudications: list[dict[str, Any]]
    effective_by_frame: dict[int, list[EventOccurrence]] = field(default_factory=dict)
    suppressed_by_frame: dict[int, list[EventOccurrence]] = field(default_factory=dict)
    errors: list[BusinessError] = field(default_factory=list)


@dataclass
class SceneMetrics:
    scene_id: str
    zone_id: str
    fixture_centers: list[Point]
    fixture_footprints: list[list[Point]]
    coverage_polygon_count: int
    coverage_area_m2: float
    response_polygon: list[Point]
    response_area_m2: float
    overlap_area_m2: float
    uncovered_area_m2: float
    coverage_ratio: float
    coverage_centroid: Point
    response_centroid: Point
    centroid_distance_m: float
    perception_radius_m: float
    misalignment_m: float
    response_to_route_offset_m: float
    fully_uncovered: bool


@dataclass
class CompiledProject:
    project: ParadeProject
    route_frames: list[RouteFrameState]
    occurrences: list[EventOccurrence]
    resolution: Resolution
    scene_metrics: dict[str, SceneMetrics]
    frames: list[dict[str, Any]]
    interaction_episodes: list[dict[str, Any]]
    interaction_segments: list[dict[str, Any]]
    validation_errors: list[BusinessError] = field(default_factory=list)
    occurrence_warnings: list[dict[str, Any]] = field(default_factory=list)
    recomputed_trigger_ids: list[str] = field(default_factory=list)
    reused_trigger_ids: list[str] = field(default_factory=list)
    recomputed_scene_ids: list[str] = field(default_factory=list)
    reused_scene_ids: list[str] = field(default_factory=list)


TRIGGER_EVENT_KINDS = {
    "music": "music_sequence",
    "lighting": "lighting_scene",
    "interaction": "audience_interaction",
    "announcement": "audio_announcement",
    "combined": "combined_show",
}

DENSITY_COVERAGE_FACTORS = {
    "low": 0.85,
    "medium": 1.0,
    "high": 1.15,
    "very_high": 1.30,
}

CAUSE_ORDER = (
    "priority_suppression",
    "response_offset",
    "lighting_coverage_gap",
)
