from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class AssetAnnotation:
    asset_id: str
    mp4_path: Path | None
    frames_dir: Path | None
    location: str
    capture_date: str
    time_slot: str
    species: tuple[str, ...]
    annotated_tier: str
    quality: float
    bitrate_kbps: int | None
    fps: float | None
    width: int | None
    height: int | None
    frame_count: int | None
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "mp4_path": str(self.mp4_path) if self.mp4_path else None,
            "frames_dir": str(self.frames_dir) if self.frames_dir else None,
            "location": self.location,
            "capture_date": self.capture_date,
            "time_slot": self.time_slot,
            "species": list(self.species),
            "annotated_tier": self.annotated_tier,
            "quality": self.quality,
            "bitrate_kbps": self.bitrate_kbps,
            "fps": self.fps,
            "width": self.width,
            "height": self.height,
            "frame_count": self.frame_count,
            "notes": self.notes,
        }


@dataclass
class AssetStatus:
    annotation: AssetAnnotation
    usable: bool = True
    error_codes: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    frame_files: list[Path] = field(default_factory=list)
    mp4_frame_count: int | None = None
    source_duration_s: float | None = None

    def fail(self, code: str, message: str) -> None:
        self.usable = False
        if code not in self.error_codes:
            self.error_codes.append(code)
        self.messages.append(message)


@dataclass(frozen=True)
class Classification:
    asset_id: str
    predicted_tier: str
    confidence: float
    scores: dict[str, float]
    features: dict[str, float]
    annotated_tier: str
    label_match: bool
    classifier_version: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "asset_id": self.asset_id,
            "predicted_tier": self.predicted_tier,
            "confidence": self.confidence,
            "scores": self.scores,
            "feature_summary": self.features,
            "annotated_tier_reference": self.annotated_tier,
            "label_match": self.label_match,
            "classifier_version": self.classifier_version,
        }


@dataclass(frozen=True)
class Requirement:
    requirement_id: str
    zone_id: str
    tier: str
    species: str
    priority: int
    min_shots: int
    target_duration_s: float
    rotation_entry_id: str

    def signature(self) -> dict[str, Any]:
        return {
            "requirement_id": self.requirement_id,
            "zone_id": self.zone_id,
            "tier": self.tier,
            "species": self.species,
            "priority": self.priority,
            "min_shots": self.min_shots,
            "target_duration_s": self.target_duration_s,
            "rotation_entry_id": self.rotation_entry_id,
        }


@dataclass
class ZoneDesign:
    zone_id: str
    name: str
    total_duration_limit_s: float
    min_shot_duration_s: float
    preferred_time_slots: tuple[str, ...] = ()
    requirements: list[Requirement] = field(default_factory=list)
    unresolved_requirements: list[dict[str, Any]] = field(default_factory=list)
    map_data: dict[str, Any] = field(default_factory=dict)

    def signature(self) -> dict[str, Any]:
        return {
            "zone_id": self.zone_id,
            "name": self.name,
            "total_duration_limit_s": self.total_duration_limit_s,
            "min_shot_duration_s": self.min_shot_duration_s,
            "preferred_time_slots": list(self.preferred_time_slots),
            "requirements": [requirement.signature() for requirement in self.requirements],
            "unresolved_requirements": list(self.unresolved_requirements),
        }


@dataclass
class DesignBundle:
    design_id: str
    design_version: str
    rotation_version: str
    tier_order: tuple[str, ...]
    zones: list[ZoneDesign]
    rotation_entries: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    transition_duration_s: float
    source_paths: dict[str, str]


@dataclass(frozen=True)
class CandidateShot:
    asset_id: str
    requirement_id: str
    zone_id: str
    tier: str
    species: tuple[str, ...]
    start_frame: int
    end_frame: int
    source_fps: float
    quality: float
    target_fit: float
    time_slot: str
    time_fit: float

    @property
    def duration_s(self) -> float:
        return (self.end_frame - self.start_frame) / self.source_fps

    def selection_signature(self) -> dict[str, Any]:
        return {
            "zone_id": self.zone_id,
            "requirement_id": self.requirement_id,
            "asset_id": self.asset_id,
            "start_frame": self.start_frame,
            "end_frame": self.end_frame,
            "source_fps": self.source_fps,
            "time_slot": self.time_slot,
            "time_fit": self.time_fit,
        }


@dataclass
class PlannedShot:
    candidate: CandidateShot
    classified_tier: str
    confidence: float
    annotated_quality: float
    reason: str


@dataclass
class ZonePlan:
    zone: ZoneDesign
    shots: list[PlannedShot]
    feasible: bool
    conflicts: list[dict[str, Any]]
    selected_duration_s: float = 0.0
    timeline_duration_s: float = 0.0
    objective: dict[str, Any] = field(default_factory=dict)
