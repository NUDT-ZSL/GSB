"""Pixel-wise instance/semantic fusion and panoptic label coding."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
from typing import Any, Iterable

import numpy as np

from .categories import Category, CategorySpace
from .model import FrameInput, InstanceInput
from .tracking import AssociationResult, CandidateAssignment, Track


CATEGORY_SHIFT = 16
INSTANCE_MASK = 0xFFFF
CATEGORY_MASK = 0xFFFF


def encode_panoptic(
    category_id: int | np.ndarray,
    instance_id: int | np.ndarray,
) -> int | np.ndarray:
    """Encode category and instance identifiers into a uint32 panoptic label.

    Layout: ``category_id << 16 | instance_id``. Instance 0 means that the
    pixel has a category label but no countable instance.
    """

    category_array = np.asarray(category_id)
    instance_array = np.asarray(instance_id)
    if np.any(category_array < 0) or np.any(category_array > CATEGORY_MASK):
        raise ValueError("category_id must be in [0, 65535]")
    if np.any(instance_array < 0) or np.any(instance_array > INSTANCE_MASK):
        raise ValueError("instance_id must be in [0, 65535]")
    encoded = (
        category_array.astype(np.uint32) << CATEGORY_SHIFT
    ) | instance_array.astype(np.uint32)
    if np.isscalar(category_id) and np.isscalar(instance_id):
        return int(encoded)
    return encoded.astype(np.uint32, copy=False)


def decode_panoptic(
    labels: int | np.ndarray,
) -> tuple[int | np.ndarray, int | np.ndarray]:
    """Reverse ``encode_panoptic`` into category and instance identifiers."""

    array = np.asarray(labels, dtype=np.uint32)
    category_ids = (array >> CATEGORY_SHIFT) & CATEGORY_MASK
    instance_ids = array & INSTANCE_MASK
    if np.isscalar(labels):
        return int(category_ids), int(instance_ids)
    return category_ids, instance_ids


def decode_panoptic_names(
    labels: np.ndarray,
    space: CategorySpace,
) -> tuple[np.ndarray, np.ndarray]:
    """Return object arrays of category names and uint16 instance ids."""

    category_ids, instance_ids = decode_panoptic(np.asarray(labels))
    names = np.empty(category_ids.shape, dtype=object)
    for category_id in np.unique(category_ids):
        category = space.by_category_id.get(int(category_id))
        mask = category_ids == category_id
        names[mask] = category.name if category is not None else None
    return names, instance_ids.astype(np.uint16)


def fused_confidence(score: float, semantic_probability_mean: float) -> float:
    """Fuse instance score and semantic agreement."""

    return float(np.clip(float(score) * float(semantic_probability_mean), 0.0, 1.0))


@dataclass
class Candidate:
    instance: InstanceInput
    assignment: CandidateAssignment
    coverage_pixels: int
    semantic_probability_mean: float
    confidence: float
    winner_pixels: int = 0
    overlap_winner_pixels: int = 0
    semantic_fallback_pixels: int = 0
    final_pixels: int = 0

    @property
    def track(self) -> Track:
        return self.assignment.track

    def mapping_record(
        self,
        frame: FrameInput,
    ) -> dict[str, Any]:
        return {
            "frame_id": frame.spec.frame_id,
            "frame_index": frame.spec.index,
            "sequence_id": frame.spec.sequence_id,
            "source_instance_id": self.instance.source_instance_id,
            "panoptic_instance_id": self.track.instance_id,
            "track_id": self.track.track_id,
            "category": self.instance.category.name,
            "category_id": self.instance.category.category_id,
            "semantic_index": self.instance.category.semantic_index,
            "color_index": self.instance.category.color_index,
            "score": round(self.instance.score, 8),
            "coverage_pixels": self.coverage_pixels,
            "semantic_probability_mean": round(
                self.semantic_probability_mean, 8
            ),
            "confidence": round(self.confidence, 8),
            "winner_pixels": self.winner_pixels,
            "overlap_winner_pixels": self.overlap_winner_pixels,
            "semantic_fallback_pixels": self.semantic_fallback_pixels,
            "final_pixels": self.final_pixels,
            "association_overlap": round(self.assignment.overlap_score, 8),
            "association_iou": round(self.assignment.iou, 8),
            "new_track": self.assignment.new_track,
        }


@dataclass
class FusionResult:
    labels: np.ndarray
    category_ids: np.ndarray
    instance_ids: np.ndarray
    candidates: list[Candidate]
    conflicts: list[dict[str, Any]]
    instance_records: list[dict[str, Any]]
    uncountable_mask: np.ndarray
    uncountable_category_ids: np.ndarray
    uncountable_by_category: list[dict[str, Any]]
    stats: dict[str, Any]


def _basis_for(
    *,
    overlap: bool,
    semantic_mismatch: bool,
    fallback: bool,
) -> str:
    if fallback:
        return "semantic_fallback_low_confidence"
    if overlap:
        return "instance_overlap_priority"
    if semantic_mismatch:
        return "instance_confidence"
    return "none"


def _candidate_side(candidate: Candidate) -> dict[str, Any]:
    return {
        "source_instance_id": candidate.instance.source_instance_id,
        "panoptic_instance_id": candidate.track.instance_id,
        "track_id": candidate.track.track_id,
        "category": candidate.instance.category.name,
        "category_id": candidate.instance.category.category_id,
        "score": round(candidate.instance.score, 8),
        "semantic_probability_mean": round(
            candidate.semantic_probability_mean, 8
        ),
        "confidence": round(candidate.confidence, 8),
    }


def fuse_frame(
    frame: FrameInput,
    space: CategorySpace,
    association: AssociationResult,
    confidence_threshold: float,
) -> FusionResult:
    """Fuse one frame using deterministic confidence/overlap ordering."""

    if not 0.0 <= confidence_threshold <= 1.0:
        raise ValueError("confidence threshold must be in [0, 1]")

    probabilities = frame.probabilities
    instances = frame.instances
    height, width = frame.height, frame.width
    pixel_count = height * width

    assignments_by_order = {
        assignment.instance.order: assignment
        for assignment in association.assignments
    }
    candidates: list[Candidate] = []
    for instance in instances:
        assignment = assignments_by_order.get(instance.order)
        if assignment is None:
            raise RuntimeError(
                f"instance {instance.source_instance_id!r} has no track assignment"
            )
        coverage_pixels = int(np.count_nonzero(instance.mask))
        semantic_values = probabilities[
            :, :, instance.category.semantic_index
        ][instance.mask]
        semantic_mean = float(np.mean(semantic_values))
        candidates.append(
            Candidate(
                instance=instance,
                assignment=assignment,
                coverage_pixels=coverage_pixels,
                semantic_probability_mean=semantic_mean,
                confidence=fused_confidence(instance.score, semantic_mean),
            )
        )

    priority = sorted(
        candidates,
        key=lambda item: (
            -item.confidence,
            -item.instance.score,
            item.instance.order,
        ),
    )

    winner_index = np.full((height, width), -1, dtype=np.int32)
    overlap_count = np.zeros((height, width), dtype=np.int16)
    for index, candidate in enumerate(priority):
        overlap_count += candidate.instance.mask.astype(np.int16)
        unclaimed = candidate.instance.mask & (winner_index < 0)
        winner_index[unclaimed] = index

    semantic_indices = np.argmax(probabilities, axis=2)
    semantic_categories: list[Category] = [
        space.by_semantic_index[int(index)] for index in range(space.channel_count)
    ]
    semantic_category_id_grid = np.asarray(
        [category.category_id for category in semantic_categories], dtype=np.uint32
    )[semantic_indices]
    semantic_probability_grid = np.take_along_axis(
        probabilities, semantic_indices[:, :, None], axis=2
    )[:, :, 0]

    instance_category_ids = np.zeros((height, width), dtype=np.uint32)
    instance_ids = np.zeros((height, width), dtype=np.uint16)
    instance_confidences = np.zeros((height, width), dtype=np.float64)
    if priority:
        priority_category_ids = np.asarray(
            [item.instance.category.category_id for item in priority],
            dtype=np.uint32,
        )
        priority_instance_ids = np.asarray(
            [item.track.instance_id for item in priority], dtype=np.uint16
        )
        priority_confidences = np.asarray(
            [item.confidence for item in priority], dtype=np.float64
        )
        has_winner = winner_index >= 0
        safe_winner = np.where(has_winner, winner_index, 0)
        instance_category_ids[has_winner] = priority_category_ids[safe_winner][
            has_winner
        ]
        instance_ids[has_winner] = priority_instance_ids[safe_winner][has_winner]
        instance_confidences[has_winner] = priority_confidences[safe_winner][
            has_winner
        ]
    else:
        has_winner = np.zeros((height, width), dtype=bool)

    semantic_mismatch = has_winner & (
        instance_category_ids != semantic_category_id_grid
    )
    fallback = semantic_mismatch & (
        instance_confidences < float(confidence_threshold)
    )
    keep_instance = has_winner & ~fallback

    final_category_ids = semantic_category_id_grid.astype(np.uint32, copy=True)
    final_instance_ids = np.zeros((height, width), dtype=np.uint16)
    final_category_ids[keep_instance] = instance_category_ids[keep_instance]
    final_instance_ids[keep_instance] = instance_ids[keep_instance]
    labels = encode_panoptic(final_category_ids, final_instance_ids).astype(
        np.uint32, copy=False
    )

    conflict_pixels = has_winner & (semantic_mismatch | (overlap_count > 1))
    conflict_coords = np.argwhere(conflict_pixels)
    conflict_records: list[dict[str, Any]] = []
    for y, x in conflict_coords:
        y_int, x_int = int(y), int(x)
        covering = [
            (candidate_index, candidate)
            for candidate_index, candidate in enumerate(priority)
            if candidate.instance.mask[y_int, x_int]
        ]
        winner_position = int(winner_index[y_int, x_int])
        winner = priority[winner_position]
        overlap = len(covering) > 1
        mismatch = bool(semantic_mismatch[y_int, x_int])
        did_fallback = bool(fallback[y_int, x_int])
        basis = _basis_for(
            overlap=overlap,
            semantic_mismatch=mismatch,
            fallback=did_fallback,
        )
        conflict_types: list[str] = []
        if mismatch:
            conflict_types.append("semantic_label_mismatch")
        if overlap:
            conflict_types.append("instance_overlap")
        if did_fallback:
            conflict_types.append("low_confidence_fallback")

        semantic_category = semantic_categories[int(semantic_indices[y_int, x_int])]
        resolved_category_id = int(final_category_ids[y_int, x_int])
        resolved_instance_id = int(final_instance_ids[y_int, x_int])
        resolved_category = space.by_category_id[resolved_category_id]
        conflict_records.append(
            {
                "frame_id": frame.spec.frame_id,
                "frame_index": frame.spec.index,
                "sequence_id": frame.spec.sequence_id,
                "pixel_index": y_int * width + x_int,
                "y": y_int,
                "x": x_int,
                "candidates": {
                    "instances": [
                        _candidate_side(candidate)
                        for _, candidate in covering
                    ],
                    "semantic": {
                        "category": semantic_category.name,
                        "category_id": semantic_category.category_id,
                        "semantic_index": semantic_category.semantic_index,
                        "probability": round(
                            float(semantic_probability_grid[y_int, x_int]), 8
                        ),
                    },
                },
                "winner": (
                    {
                        "kind": "instance",
                        "source_instance_id": winner.instance.source_instance_id,
                        "panoptic_instance_id": winner.track.instance_id,
                        "track_id": winner.track.track_id,
                        "category": winner.instance.category.name,
                        "category_id": winner.instance.category.category_id,
                        "confidence": round(winner.confidence, 8),
                    }
                    if not did_fallback
                    else {
                        "kind": "semantic",
                        "panoptic_instance_id": 0,
                        "category": semantic_category.name,
                        "category_id": semantic_category.category_id,
                        "probability": round(
                            float(semantic_probability_grid[y_int, x_int]), 8
                        ),
                    }
                ),
                "resolved": {
                    "category": resolved_category.name,
                    "category_id": resolved_category_id,
                    "panoptic_instance_id": resolved_instance_id,
                    "label": int(labels[y_int, x_int]),
                },
                "basis": basis,
                "conflict_types": conflict_types,
            }
        )

    for candidate_index, candidate in enumerate(priority):
        candidate.winner_pixels = int(
            np.count_nonzero(winner_index == candidate_index)
        )
        candidate.overlap_winner_pixels = int(
            np.count_nonzero(
                (winner_index == candidate_index) & (overlap_count > 1)
            )
        )
        candidate.semantic_fallback_pixels = int(
            np.count_nonzero(fallback & candidate.instance.mask)
        )
        candidate.final_pixels = int(
            np.count_nonzero(final_instance_ids == candidate.track.instance_id)
        )

    instance_records = [
        candidate.mapping_record(frame) for candidate in candidates
    ]
    instance_records.sort(key=lambda item: item["panoptic_instance_id"])

    uncountable_ids = {
        category.category_id for category in space.uncountable
    }
    uncountable_mask = np.isin(final_category_ids, list(uncountable_ids))
    uncountable_category_ids = np.where(
        uncountable_mask, final_category_ids, 0
    ).astype(np.uint16)

    uncountable_by_category: list[dict[str, Any]] = []
    for category in space.uncountable:
        count = int(np.count_nonzero(final_category_ids == category.category_id))
        uncountable_by_category.append(
            {
                "category": category.name,
                "category_id": category.category_id,
                "semantic_index": category.semantic_index,
                "color_index": category.color_index,
                "pixel_count": count,
                "fraction": round(count / pixel_count, 8) if pixel_count else 0.0,
            }
        )
    uncountable_pixels = int(np.count_nonzero(uncountable_mask))
    countable_instance_pixels = int(np.count_nonzero(final_instance_ids > 0))
    semantic_only_countable_pixels = int(
        np.count_nonzero((final_instance_ids == 0) & ~uncountable_mask)
    )

    basis_counts = Counter(record["basis"] for record in conflict_records)
    type_counts = Counter()
    for record in conflict_records:
        type_counts.update(record["conflict_types"])
    event_counts = Counter(event["type"] for event in association.events)
    label_bytes = labels.astype("<u4", copy=False).tobytes(order="C")

    frame_stats: dict[str, Any] = {
        "frame_id": frame.spec.frame_id,
        "frame_index": frame.spec.index,
        "sequence_id": frame.spec.sequence_id,
        "width": width,
        "height": height,
        "pixel_count": pixel_count,
        "instance_count": len(instances),
        "countable_instance_pixels": countable_instance_pixels,
        "semantic_only_countable_pixels": semantic_only_countable_pixels,
        "uncountable_pixels": uncountable_pixels,
        "uncountable_fraction": (
            round(uncountable_pixels / pixel_count, 8) if pixel_count else 0.0
        ),
        "uncountable_by_category": uncountable_by_category,
        "conflict_pixels": len(conflict_records),
        "conflict_basis_counts": {
            "instance_confidence": basis_counts.get("instance_confidence", 0),
            "instance_overlap_priority": basis_counts.get(
                "instance_overlap_priority", 0
            ),
            "semantic_fallback_low_confidence": basis_counts.get(
                "semantic_fallback_low_confidence", 0
            ),
        },
        "semantic_conflict_pixels": type_counts.get(
            "semantic_label_mismatch", 0
        ),
        "instance_overlap_pixels": type_counts.get("instance_overlap", 0),
        "low_confidence_fallback_pixels": type_counts.get(
            "low_confidence_fallback", 0
        ),
        "tracking": {
            "matched_tracks": association.matched_tracks,
            "new_tracks": association.new_tracks,
            "missing_tracks": association.missing_tracks,
            "track_breaks": association.breaks,
            "id_changes": association.id_changes,
            "events": dict(sorted(event_counts.items())),
        },
        "label_sha256": hashlib.sha256(label_bytes).hexdigest(),
    }
    return FusionResult(
        labels=labels,
        category_ids=final_category_ids,
        instance_ids=final_instance_ids,
        candidates=candidates,
        conflicts=conflict_records,
        instance_records=instance_records,
        uncountable_mask=uncountable_mask,
        uncountable_category_ids=uncountable_category_ids,
        uncountable_by_category=uncountable_by_category,
        stats=frame_stats,
    )
