"""Validated domain models used by the audit pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Box:
    box_id: str
    photo_id: str
    annotator_id: str
    label: str
    x1: float
    y1: float
    x2: float
    y2: float
    record_id: str | None = None

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x1 + self.x2) / 2.0, (self.y1 + self.y2) / 2.0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "box_id": self.box_id,
            "photo_id": self.photo_id,
            "annotator_id": self.annotator_id,
            "label": self.label,
            "x1": self.x1,
            "y1": self.y1,
            "x2": self.x2,
            "y2": self.y2,
            "record_id": self.record_id,
        }


@dataclass(frozen=True)
class Photo:
    photo_id: str
    width: float
    height: float
    image_path: str | None = None
    captured_at: str | None = None
    appearance_probabilities: dict[str, float] = field(default_factory=dict)
    appearance_uncertainty: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HistoryRecord:
    annotator_id: str
    reviewed_boxes: int = 0
    matched_boxes: int = 0
    accepted_as_baseline: int = 0
    isolated_boxes: int = 0

    @property
    def consistency_rate(self) -> float | None:
        if self.reviewed_boxes <= 0:
            return None
        return self.matched_boxes / self.reviewed_boxes

    def as_dict(self) -> dict[str, Any]:
        return {
            "annotator_id": self.annotator_id,
            "reviewed_boxes": self.reviewed_boxes,
            "matched_boxes": self.matched_boxes,
            "accepted_as_baseline": self.accepted_as_baseline,
            "isolated_boxes": self.isolated_boxes,
            "consistency_rate": self.consistency_rate,
        }


@dataclass
class Dataset:
    batch_id: str
    classes: tuple[str, ...]
    declared_annotators: tuple[str, ...]
    photos: dict[str, Photo]
    boxes_by_photo: dict[str, list[Box]]
    valid_annotators_by_photo: dict[str, list[str]]
    loaded_annotator_ids: tuple[str, ...]
    history: dict[str, HistoryRecord]
    anomalies: list[dict[str, Any]]
    source_paths: dict[str, str]
    manifest: dict[str, Any]

    @property
    def boxes(self) -> list[Box]:
        return [box for photo_id in sorted(self.boxes_by_photo) for box in self.boxes_by_photo[photo_id]]

    @property
    def loaded_photo_ids(self) -> list[str]:
        return [
            photo_id
            for photo_id in sorted(self.photos)
            if self.boxes_by_photo.get(photo_id)
        ]

    @property
    def loaded_annotators(self) -> list[str]:
        return sorted(set(self.loaded_annotator_ids) | {box.annotator_id for box in self.boxes})


@dataclass(frozen=True)
class MatchResult:
    photo_id: str
    baseline_annotator: str
    peer_annotator: str
    baseline_box: Box
    peer_box: Box
    label: str
    iou: float
    pair_id: str


@dataclass(frozen=True)
class PairMatch:
    photo_id: str
    baseline_annotator: str
    peer_annotator: str
    matches: list[MatchResult]
    baseline_unmatched: list[Box]
    peer_unmatched: list[Box]
    confusion_candidates: list[dict[str, Any]]
