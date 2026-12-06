from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class Instance:
    frame: int
    index: int
    mask: np.ndarray
    bbox: tuple[int, int, int, int]
    centroid: tuple[float, float]
    area: int
    circularity: float
    class_label: str
    confidence: float
    basis: dict[str, Any]
    features: dict[str, float]
    descriptor: np.ndarray

    @property
    def centroid_x(self) -> float:
        return self.centroid[0]

    @property
    def centroid_y(self) -> float:
        return self.centroid[1]

    @property
    def mask_crop(self) -> np.ndarray:
        x0, y0, x1, y1 = self.bbox
        return self.mask[y0:y1, x0:x1]

    def to_feature_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame,
            "instance_index": self.index,
            "class_label": self.class_label,
            "confidence": self.confidence,
            "centroid_x": self.centroid_x,
            "centroid_y": self.centroid_y,
            "bbox": list(self.bbox),
            "area": self.area,
            "circularity": self.circularity,
            "features": self.features,
            "basis": self.basis,
        }


@dataclass
class Observation:
    frame: int
    instance: Instance
    match_method: str
    iou: float = 0.0
    displacement: float = 0.0
    area_change_ratio: float = 0.0
    cost: float = 0.0
    predicted_x: float | None = None
    predicted_y: float | None = None
    position_distance: float | None = None
    descriptor_distance: float | None = None
    recovery_gap_frames: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass
class TrackState:
    track_id: str
    class_label: str
    first_frame: int
    last_frame: int
    observations: dict[int, Observation] = field(default_factory=dict)
    parent_track_id: str | None = None
    origin: str = "initial"
    division_count: int = 0
    occlusion_count: int = 0
    event_ids: list[str] = field(default_factory=list)
    non_continuation: list[dict[str, Any]] = field(default_factory=list)

    def center_at(self, frame: int) -> tuple[float, float]:
        return self.observations[frame].instance.centroid

    def recent_velocity(self, frame: int) -> tuple[float, float]:
        frames = sorted(f for f in self.observations if f <= frame)
        if len(frames) < 2:
            return 0.0, 0.0
        last_frame = frames[-1]
        previous_frame = frames[-2]
        if last_frame == previous_frame:
            return 0.0, 0.0
        last = self.center_at(last_frame)
        previous = self.center_at(previous_frame)
        delta = last_frame - previous_frame
        return (last[0] - previous[0]) / delta, (last[1] - previous[1]) / delta

    def predict_center(self, frame: int) -> tuple[float, float]:
        last_frame = max(self.observations)
        last_center = self.center_at(last_frame)
        vx, vy = self.recent_velocity(last_frame)
        delta = frame - last_frame
        return last_center[0] + vx * delta, last_center[1] + vy * delta


@dataclass
class EventRecord:
    event_type: str
    frame_index: int
    track_id: str | None
    key_frames: list[int]
    evidence: dict[str, Any]
    transition_frame: int | None = None
    parent_track_id: str | None = None
    child_track_ids: list[str] = field(default_factory=list)
    related_track_ids: list[str] = field(default_factory=list)
    confidence: float = 0.9
    event_code: str = ""
    evidence_masks: list[np.ndarray] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_code": self.event_code,
            "event_type": self.event_type,
            "frame_index": self.frame_index,
            "transition_frame": self.transition_frame,
            "key_frames": self.key_frames,
            "track_id": self.track_id,
            "parent_track_id": self.parent_track_id,
            "child_track_ids": self.child_track_ids,
            "related_track_ids": self.related_track_ids,
            "confidence": self.confidence,
            "evidence": self.evidence,
        }


@dataclass
class ConsistencyIssue:
    check_code: str
    severity: str
    message: str
    suggested_action: str
    frame_index: int | None = None
    track_id: str | None = None
    instance_index: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_code": self.check_code,
            "severity": self.severity,
            "frame_index": self.frame_index,
            "track_id": self.track_id,
            "instance_index": self.instance_index,
            "message": self.message,
            "suggested_action": self.suggested_action,
            "details": self.details,
        }


@dataclass
class PipelineResult:
    config: PipelineConfig
    bright_frames: list[np.ndarray]
    fluor_frames: list[np.ndarray]
    instances_by_frame: dict[int, list[Instance]]
    tracks: dict[str, TrackState]
    events: list[EventRecord]
    issues: list[ConsistencyIssue]
    ground_truth: dict[str, Any]
    acceptance: dict[str, Any] = field(default_factory=dict)
