"""Cross-frame instance association based on mask overlap and category identity."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .categories import Category
from .model import FrameInput, InstanceInput


@dataclass
class TrackFrame:
    frame_id: str
    frame_index: int
    source_instance_id: str
    overlap_score: float
    iou: float
    gap_frames: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "frame_index": self.frame_index,
            "source_instance_id": self.source_instance_id,
            "association_overlap": round(self.overlap_score, 8),
            "association_iou": round(self.iou, 8),
            "gap_frames": self.gap_frames,
        }


@dataclass
class Track:
    instance_id: int
    track_id: str
    sequence_id: str
    category: Category
    first_frame_index: int
    last_frame_index: int
    last_mask: np.ndarray
    last_source_instance_id: str
    break_count: int = 0
    frames: list[TrackFrame] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "track_id": self.track_id,
            "panoptic_instance_id": self.instance_id,
            "sequence_id": self.sequence_id,
            "category": self.category.name,
            "category_id": self.category.category_id,
            "first_frame_index": self.first_frame_index,
            "last_frame_index": self.last_frame_index,
            "frame_count": len(self.frames),
            "break_count": self.break_count,
            "frames": [item.as_dict() for item in self.frames],
        }


@dataclass
class CandidateAssignment:
    instance: InstanceInput
    track: Track
    matched: bool
    overlap_score: float
    iou: float
    gap_frames: int
    new_track: bool


@dataclass
class AssociationResult:
    assignments: list[CandidateAssignment]
    events: list[dict[str, Any]]
    matched_tracks: int
    new_tracks: int
    missing_tracks: int
    breaks: int
    id_changes: int


def _overlap(current: np.ndarray, previous: np.ndarray) -> tuple[int, float, float]:
    intersection = int(np.count_nonzero(current & previous))
    if intersection == 0:
        return 0, 0.0, 0.0
    current_area = int(np.count_nonzero(current))
    previous_area = int(np.count_nonzero(previous))
    denominator = max(1, min(current_area, previous_area))
    union = current_area + previous_area - intersection
    return intersection, intersection / denominator, intersection / max(1, union)


class Tracker:
    """Online tracker using deterministic greedy overlap matching."""

    def __init__(self, overlap_threshold: float) -> None:
        if not 0.0 <= overlap_threshold <= 1.0:
            raise ValueError("association overlap threshold must be in [0, 1]")
        self.overlap_threshold = float(overlap_threshold)
        self.tracks: list[Track] = []
        self.events: list[dict[str, Any]] = []
        self._next_instance_id = 1

    def _new_track(
        self,
        frame: FrameInput,
        instance: InstanceInput,
        overlap_score: float,
        iou: float,
    ) -> Track:
        if self._next_instance_id > 0xFFFF:
            raise ValueError("panoptic instance ids exhausted 16-bit space")
        track = Track(
            instance_id=self._next_instance_id,
            track_id=f"T{self._next_instance_id:06d}",
            sequence_id=frame.spec.sequence_id,
            category=instance.category,
            first_frame_index=frame.spec.index,
            last_frame_index=frame.spec.index,
            last_mask=instance.mask.copy(),
            last_source_instance_id=instance.source_instance_id,
            frames=[
                TrackFrame(
                    frame_id=frame.spec.frame_id,
                    frame_index=frame.spec.index,
                    source_instance_id=instance.source_instance_id,
                    overlap_score=overlap_score,
                    iou=iou,
                    gap_frames=0,
                )
            ],
        )
        self.tracks.append(track)
        self._next_instance_id += 1
        return track

    def associate(self, frame: FrameInput) -> AssociationResult:
        events: list[dict[str, Any]] = []
        assignments: dict[int, CandidateAssignment] = {}
        used_track_ids: set[int] = set()

        candidates = sorted(frame.instances, key=lambda item: item.order)
        pairs: list[tuple[float, float, int, int, Track, InstanceInput, int, float]] = []
        for candidate in candidates:
            for track in self.tracks:
                if track.sequence_id != frame.spec.sequence_id:
                    continue
                if track.last_frame_index >= frame.spec.index:
                    continue
                if track.category != candidate.category:
                    continue
                intersection, overlap_score, iou = _overlap(
                    candidate.mask, track.last_mask
                )
                if intersection:
                    pairs.append(
                        (
                            overlap_score,
                            iou,
                            track.instance_id,
                            candidate.order,
                            track,
                            candidate,
                            intersection,
                            overlap_score,
                        )
                    )
        pairs.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))

        for overlap_score, iou, _, _, track, candidate, _, _ in pairs:
            if overlap_score < self.overlap_threshold:
                continue
            if candidate.order in assignments or track.instance_id in used_track_ids:
                continue
            gap_frames = max(0, frame.spec.index - track.last_frame_index - 1)
            if gap_frames:
                track.break_count += 1
                events.append(
                    {
                        "type": "track_gap_reused",
                        "frame_id": frame.spec.frame_id,
                        "frame_index": frame.spec.index,
                        "sequence_id": frame.spec.sequence_id,
                        "track_id": track.track_id,
                        "panoptic_instance_id": track.instance_id,
                        "category": track.category.name,
                        "gap_frames": gap_frames,
                        "break": True,
                    }
                )
            if candidate.source_instance_id != track.last_source_instance_id:
                events.append(
                    {
                        "type": "source_instance_id_changed",
                        "frame_id": frame.spec.frame_id,
                        "frame_index": frame.spec.index,
                        "sequence_id": frame.spec.sequence_id,
                        "track_id": track.track_id,
                        "panoptic_instance_id": track.instance_id,
                        "previous_source_instance_id": track.last_source_instance_id,
                        "source_instance_id": candidate.source_instance_id,
                        "number_changed": False,
                        "break": False,
                    }
                )
            assignments[candidate.order] = CandidateAssignment(
                instance=candidate,
                track=track,
                matched=True,
                overlap_score=overlap_score,
                iou=iou,
                gap_frames=gap_frames,
                new_track=False,
            )
            used_track_ids.add(track.instance_id)
            track.last_frame_index = frame.spec.index
            track.last_mask = candidate.mask.copy()
            track.last_source_instance_id = candidate.source_instance_id
            track.frames.append(
                TrackFrame(
                    frame_id=frame.spec.frame_id,
                    frame_index=frame.spec.index,
                    source_instance_id=candidate.source_instance_id,
                    overlap_score=overlap_score,
                    iou=iou,
                    gap_frames=gap_frames,
                )
            )

        new_tracks = 0
        id_changes = 0
        breaks = 0
        for candidate in candidates:
            if candidate.order in assignments:
                continue
            same_category_best: tuple[float, float, Track | None] = (0.0, 0.0, None)
            different_category_best: tuple[float, float, Track | None] = (
                0.0,
                0.0,
                None,
            )
            for track in self.tracks:
                if track.sequence_id != frame.spec.sequence_id:
                    continue
                if track.last_frame_index >= frame.spec.index:
                    continue
                _, overlap_score, iou = _overlap(candidate.mask, track.last_mask)
                if overlap_score <= 0:
                    continue
                target = (
                    same_category_best
                    if track.category == candidate.category
                    else different_category_best
                )
                if (overlap_score, iou) > (target[0], target[1]):
                    if track.category == candidate.category:
                        same_category_best = (overlap_score, iou, track)
                    else:
                        different_category_best = (overlap_score, iou, track)

            prior = same_category_best[2]
            if prior is not None:
                if prior.instance_id in used_track_ids:
                    events.append(
                        {
                            "type": "prior_track_occupied",
                            "frame_id": frame.spec.frame_id,
                            "frame_index": frame.spec.index,
                            "sequence_id": frame.spec.sequence_id,
                            "previous_track_id": prior.track_id,
                            "source_instance_id": candidate.source_instance_id,
                            "overlap": round(same_category_best[0], 8),
                            "number_changed": True,
                            "break": True,
                        }
                    )
                else:
                    events.append(
                        {
                            "type": "association_rejected_low_overlap",
                            "frame_id": frame.spec.frame_id,
                            "frame_index": frame.spec.index,
                            "sequence_id": frame.spec.sequence_id,
                            "previous_track_id": prior.track_id,
                            "panoptic_instance_id": prior.instance_id,
                            "source_instance_id": candidate.source_instance_id,
                            "overlap": round(same_category_best[0], 8),
                            "threshold": self.overlap_threshold,
                            "number_changed": True,
                            "break": True,
                        }
                    )
                breaks += 1
                id_changes += 1
            elif different_category_best[2] is not None:
                events.append(
                    {
                        "type": "category_change_blocked",
                        "frame_id": frame.spec.frame_id,
                        "frame_index": frame.spec.index,
                        "sequence_id": frame.spec.sequence_id,
                        "previous_track_id": different_category_best[2].track_id,
                        "previous_category": different_category_best[2].category.name,
                        "source_instance_id": candidate.source_instance_id,
                        "category": candidate.category.name,
                        "overlap": round(different_category_best[0], 8),
                        "number_changed": True,
                        "break": False,
                    }
                )
                id_changes += 1

            new_track = self._new_track(
                frame,
                candidate,
                same_category_best[0],
                same_category_best[1],
            )
            assignments[candidate.order] = CandidateAssignment(
                instance=candidate,
                track=new_track,
                matched=False,
                overlap_score=0.0,
                iou=0.0,
                gap_frames=0,
                new_track=True,
            )
            new_tracks += 1

        missing_tracks = 0
        for track in self.tracks:
            if track.sequence_id != frame.spec.sequence_id:
                continue
            if track.last_frame_index == frame.spec.index:
                continue
            if track.last_frame_index != frame.spec.index - 1:
                continue
            missing_tracks += 1
            events.append(
                {
                    "type": "track_missing",
                    "frame_id": frame.spec.frame_id,
                    "frame_index": frame.spec.index,
                    "sequence_id": frame.spec.sequence_id,
                    "track_id": track.track_id,
                    "panoptic_instance_id": track.instance_id,
                    "category": track.category.name,
                    "break": False,
                }
            )

        ordered_assignments = [
            assignments[candidate.order]
            for candidate in candidates
            if candidate.order in assignments
        ]
        self.events.extend(events)
        return AssociationResult(
            assignments=ordered_assignments,
            events=events,
            matched_tracks=sum(1 for item in ordered_assignments if item.matched),
            new_tracks=new_tracks,
            missing_tracks=missing_tracks,
            breaks=breaks
            + sum(1 for event in events if event["type"] == "track_gap_reused"),
            id_changes=id_changes,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "overlap_threshold": self.overlap_threshold,
            "next_panoptic_instance_id": self._next_instance_id,
            "tracks": [track.as_dict() for track in self.tracks],
            "events": self.events,
        }
