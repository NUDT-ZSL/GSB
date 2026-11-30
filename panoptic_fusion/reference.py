"""Independent, deliberately simple per-pixel reference implementation.

The reference does not call the fusion kernel. It is used to verify the kernel's
labels, instance pixel counts, conflicts, and uncountable masks.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .categories import CategorySpace, load_category_space
from .io import load_frame_input, load_manifest
from .model import FrameInput
from .output import unpack_label_rgba


@dataclass
class ReferenceCandidate:
    source_instance_id: str
    category_name: str
    category_id: int
    semantic_index: int
    score: float
    coverage_pixels: int
    semantic_probability_mean: float
    confidence: float
    order: int
    panoptic_instance_id: int
    winner_pixels: int
    overlap_winner_pixels: int
    semantic_fallback_pixels: int
    final_pixels: int


@dataclass
class ReferenceResult:
    labels: np.ndarray
    category_ids: np.ndarray
    instance_ids: np.ndarray
    candidates: list[ReferenceCandidate]
    conflicts: list[dict[str, Any]]
    uncountable_mask: np.ndarray
    uncountable_category_ids: np.ndarray


def _encode(category_id: int, instance_id: int) -> int:
    if not 0 <= category_id <= 0xFFFF:
        raise ValueError("category id outside 16-bit range")
    if not 0 <= instance_id <= 0xFFFF:
        raise ValueError("instance id outside 16-bit range")
    return (int(category_id) << 16) | int(instance_id)


def reference_fuse(
    frame: FrameInput,
    space: CategorySpace,
    panoptic_instance_ids: Mapping[str, int],
    confidence_threshold: float,
) -> ReferenceResult:
    """Fuse a frame with explicit nested pixel loops."""

    height, width = frame.height, frame.width
    probability = frame.probabilities
    semantic_index_grid = np.argmax(probability, axis=2)
    semantic_categories = [
        space.by_semantic_index[index] for index in range(space.channel_count)
    ]

    candidates: list[ReferenceCandidate] = []
    for instance in frame.instances:
        if instance.source_instance_id not in panoptic_instance_ids:
            raise ValueError(
                f"missing panoptic id for {instance.source_instance_id!r}"
            )
        values = probability[:, :, instance.category.semantic_index][instance.mask]
        mean = float(np.mean(values))
        confidence = max(0.0, min(1.0, float(instance.score) * mean))
        candidates.append(
            ReferenceCandidate(
                source_instance_id=instance.source_instance_id,
                category_name=instance.category.name,
                category_id=instance.category.category_id,
                semantic_index=instance.category.semantic_index,
                score=float(instance.score),
                coverage_pixels=int(np.count_nonzero(instance.mask)),
                semantic_probability_mean=mean,
                confidence=confidence,
                order=instance.order,
                panoptic_instance_id=int(
                    panoptic_instance_ids[instance.source_instance_id]
                ),
                winner_pixels=0,
                overlap_winner_pixels=0,
                semantic_fallback_pixels=0,
                final_pixels=0,
            )
        )

    category_grid = np.zeros((height, width), dtype=np.uint32)
    instance_grid = np.zeros((height, width), dtype=np.uint16)
    conflicts: list[dict[str, Any]] = []

    for y in range(height):
        for x in range(width):
            covering = [
                candidate
                for candidate in candidates
                if frame.instances[candidate.order].mask[y, x]
            ]
            covering.sort(
                key=lambda candidate: (
                    -candidate.confidence,
                    -candidate.score,
                    candidate.order,
                )
            )
            semantic_category = semantic_categories[
                int(semantic_index_grid[y, x])
            ]
            semantic_probability = float(probability[y, x, semantic_category.semantic_index])
            winner = covering[0] if covering else None
            mismatch = winner is not None and (
                winner.category_id != semantic_category.category_id
            )
            fallback = (
                mismatch
                and winner is not None
                and winner.confidence < float(confidence_threshold)
            )
            overlap = len(covering) > 1

            if winner is not None and not fallback:
                category_id = winner.category_id
                instance_id = winner.panoptic_instance_id
            else:
                category_id = semantic_category.category_id
                instance_id = 0
            if winner is not None:
                winner.winner_pixels += 1
                if overlap:
                    winner.overlap_winner_pixels += 1
            if fallback and winner is not None:
                for candidate in covering:
                    candidate.semantic_fallback_pixels += 1

            category_grid[y, x] = category_id
            instance_grid[y, x] = instance_id
            if not (mismatch or overlap):
                continue

            if fallback:
                basis = "semantic_fallback_low_confidence"
            elif overlap:
                basis = "instance_overlap_priority"
            else:
                basis = "instance_confidence"
            conflict_types = []
            if mismatch:
                conflict_types.append("semantic_label_mismatch")
            if overlap:
                conflict_types.append("instance_overlap")
            if fallback:
                conflict_types.append("low_confidence_fallback")
            resolved_label = _encode(category_id, instance_id)
            conflicts.append(
                {
                    "frame_id": frame.spec.frame_id,
                    "y": y,
                    "x": x,
                    "basis": basis,
                    "conflict_types": conflict_types,
                    "instance_candidates": [
                        candidate.source_instance_id for candidate in covering
                    ],
                    "semantic_category": semantic_category.name,
                    "winner_kind": "semantic" if fallback else "instance",
                    "winner_source_instance_id": (
                        None
                        if fallback or winner is None
                        else winner.source_instance_id
                    ),
                    "resolved_label": resolved_label,
                    "semantic_probability": semantic_probability,
                }
            )

    labels = (
        category_grid.astype(np.uint32) << 16
    ) | instance_grid.astype(np.uint32)

    for candidate in candidates:
        candidate.final_pixels = int(
            np.count_nonzero(instance_grid == candidate.panoptic_instance_id)
        )
    uncountable_ids = [category.category_id for category in space.uncountable]
    uncountable_mask = np.isin(category_grid, uncountable_ids)
    uncountable_category_ids = np.where(
        uncountable_mask, category_grid, 0
    ).astype(np.uint16)
    return ReferenceResult(
        labels=labels.astype(np.uint32),
        category_ids=category_grid,
        instance_ids=instance_grid,
        candidates=candidates,
        conflicts=conflicts,
        uncountable_mask=uncountable_mask,
        uncountable_category_ids=uncountable_category_ids,
    )


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _first_difference(actual: np.ndarray, expected: np.ndarray) -> str:
    coordinates = np.argwhere(actual != expected)
    if len(coordinates) == 0:
        return "none"
    y, x = (int(value) for value in coordinates[0])
    return (
        f"first difference at (y={y}, x={x}): "
        f"actual={actual[y, x]!r}, expected={expected[y, x]!r}"
    )


def _normalize_actual_conflict(record: Mapping[str, Any]) -> tuple[Any, ...]:
    instances = record["candidates"]["instances"]
    return (
        record["frame_id"],
        int(record["y"]),
        int(record["x"]),
        record["basis"],
        tuple(record["conflict_types"]),
        tuple(item["source_instance_id"] for item in instances),
        record["candidates"]["semantic"]["category"],
        record["winner"]["kind"],
        (
            record["winner"].get("source_instance_id")
            if record["winner"]["kind"] == "instance"
            else None
        ),
        int(record["resolved"]["label"]),
    )


def _normalize_reference_conflict(record: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        record["frame_id"],
        int(record["y"]),
        int(record["x"]),
        record["basis"],
        tuple(record["conflict_types"]),
        tuple(record["instance_candidates"]),
        record["semantic_category"],
        record["winner_kind"],
        record["winner_source_instance_id"],
        int(record["resolved_label"]),
    )


def verify_output(
    manifest_path: str | Path,
    categories_path: str | Path,
    output_dir: str | Path,
    confidence_threshold: float | None = None,
) -> dict[str, Any]:
    """Compare saved outputs with the independent reference."""

    output = Path(output_dir)
    space = load_category_space(categories_path)
    frames = load_manifest(manifest_path)
    mappings = _read_json(output / "instance_mappings.json")
    stats = _read_json(output / "cross_frame_stats.json")
    actual_threshold = float(stats["config"]["confidence_threshold"])
    threshold = (
        actual_threshold
        if confidence_threshold is None
        else float(confidence_threshold)
    )
    if threshold != actual_threshold:
        return {
            "ok": False,
            "frames_checked": 0,
            "pixel_comparisons": 0,
            "mismatches": [
                "requested confidence threshold differs from output configuration"
            ],
        }

    mapping_frames = mappings.get("frames", {})
    conflicts_by_frame: dict[str, list[dict[str, Any]]] = {}
    conflicts_path = output / "conflicts.jsonl"
    if conflicts_path.exists():
        with conflicts_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                record = json.loads(line)
                conflicts_by_frame.setdefault(record["frame_id"], []).append(record)
    stats_by_frame = {
        item["frame_id"]: item for item in stats.get("frames", [])
    }

    mismatches: list[str] = []
    pixel_comparisons = 0
    frames_checked = 0
    skipped_frames = 0
    for spec in frames:
        if spec.frame_id not in mapping_frames:
            skipped_frames += 1
            continue
        frame = load_frame_input(spec, space)
        mapping_frame = mapping_frames[spec.frame_id]
        instance_ids = {
            item["source_instance_id"]: int(item["panoptic_instance_id"])
            for item in mapping_frame["instances"]
        }
        if len(instance_ids) != len(frame.instances):
            mismatches.append(
                f"frame {spec.frame_id}: mapping instance count "
                f"{len(instance_ids)} != input {len(frame.instances)}"
            )
        for item in mapping_frame["instances"]:
            category = space.by_name.get(item["category"])
            if category is None or not category.countable:
                mismatches.append(
                    f"frame {spec.frame_id}: mapping contains non-countable or "
                    f"unknown category {item['category']!r}"
                )

        reference = reference_fuse(frame, space, instance_ids, threshold)
        raw_path = output / "panoptic" / f"{spec.frame_id}.npy"
        packed_path = output / "panoptic" / f"{spec.frame_id}_label.png"
        if not raw_path.exists():
            mismatches.append(f"frame {spec.frame_id}: missing {raw_path.name}")
            continue
        actual_labels = np.load(raw_path, allow_pickle=False)
        if actual_labels.shape != reference.labels.shape:
            mismatches.append(
                f"frame {spec.frame_id}: label shape {actual_labels.shape} != "
                f"{reference.labels.shape}"
            )
        elif not np.array_equal(actual_labels, reference.labels):
            mismatches.append(
                f"frame {spec.frame_id}: panoptic labels differ; "
                f"{_first_difference(actual_labels, reference.labels)}"
            )
        else:
            pixel_comparisons += int(actual_labels.size)

        from PIL import Image

        if packed_path.exists():
            with Image.open(packed_path) as image:
                packed = unpack_label_rgba(np.asarray(image))
            if not np.array_equal(packed, reference.labels):
                mismatches.append(
                    f"frame {spec.frame_id}: packed PNG labels differ from reference"
                )
        else:
            mismatches.append(f"frame {spec.frame_id}: missing {packed_path.name}")

        actual_records = {
            item["source_instance_id"]: item
            for item in mapping_frame["instances"]
        }
        for expected in reference.candidates:
            actual = actual_records.get(expected.source_instance_id)
            if actual is None:
                mismatches.append(
                    f"frame {spec.frame_id}: missing mapping for "
                    f"{expected.source_instance_id!r}"
                )
                continue
            comparisons = {
                "panoptic_instance_id": expected.panoptic_instance_id,
                "category": expected.category_name,
                "coverage_pixels": expected.coverage_pixels,
                "winner_pixels": expected.winner_pixels,
                "overlap_winner_pixels": expected.overlap_winner_pixels,
                "semantic_fallback_pixels": expected.semantic_fallback_pixels,
                "final_pixels": expected.final_pixels,
            }
            for field, expected_value in comparisons.items():
                if actual.get(field) != expected_value:
                    mismatches.append(
                        f"frame {spec.frame_id}: instance "
                        f"{expected.source_instance_id!r} {field}="
                        f"{actual.get(field)!r}, reference={expected_value!r}"
                    )
            actual_confidence = float(actual.get("confidence", -1.0))
            if abs(actual_confidence - expected.confidence) > 1e-7:
                mismatches.append(
                    f"frame {spec.frame_id}: instance "
                    f"{expected.source_instance_id!r} confidence mismatch"
                )
            actual_mean = float(actual.get("semantic_probability_mean", -1.0))
            if abs(actual_mean - expected.semantic_probability_mean) > 1e-7:
                mismatches.append(
                    f"frame {spec.frame_id}: instance "
                    f"{expected.source_instance_id!r} semantic mean mismatch"
                )

        actual_conflicts = conflicts_by_frame.get(spec.frame_id, [])
        actual_normalized = sorted(
            (_normalize_actual_conflict(item) for item in actual_conflicts),
            key=lambda item: (item[1], item[2]),
        )
        expected_normalized = sorted(
            (
                _normalize_reference_conflict(item)
                for item in reference.conflicts
            ),
            key=lambda item: (item[1], item[2]),
        )
        if actual_normalized != expected_normalized:
            for index, (actual_item, expected_item) in enumerate(
                zip(actual_normalized, expected_normalized)
            ):
                if actual_item != expected_item:
                    mismatches.append(
                        f"frame {spec.frame_id}: conflict record {index} differs: "
                        f"actual={actual_item!r}, expected={expected_item!r}"
                    )
                    break
            if len(actual_normalized) != len(expected_normalized):
                mismatches.append(
                    f"frame {spec.frame_id}: conflict count "
                    f"{len(actual_normalized)} != reference "
                    f"{len(expected_normalized)}"
                )

        uncountable_path = output / "uncountable" / f"{spec.frame_id}.npz"
        if not uncountable_path.exists():
            mismatches.append(
                f"frame {spec.frame_id}: missing uncountable NPZ"
            )
        else:
            with np.load(uncountable_path, allow_pickle=False) as archive:
                actual_uncat_mask = archive["mask"].astype(bool)
                actual_uncat_ids = archive["category_id"].astype(np.uint16)
            if not np.array_equal(actual_uncat_mask, reference.uncountable_mask):
                mismatches.append(
                    f"frame {spec.frame_id}: uncountable mask differs"
                )
            if not np.array_equal(
                actual_uncat_ids, reference.uncountable_category_ids
            ):
                mismatches.append(
                    f"frame {spec.frame_id}: uncountable category ids differ"
                )

        frame_stats = stats_by_frame.get(spec.frame_id)
        if frame_stats is None:
            mismatches.append(f"frame {spec.frame_id}: missing frame statistics")
        else:
            if frame_stats["conflict_pixels"] != len(reference.conflicts):
                mismatches.append(
                    f"frame {spec.frame_id}: stats conflict_pixels "
                    f"{frame_stats['conflict_pixels']} != reference "
                    f"{len(reference.conflicts)}"
                )
            expected_uncat = int(np.count_nonzero(reference.uncountable_mask))
            if frame_stats["uncountable_pixels"] != expected_uncat:
                mismatches.append(
                    f"frame {spec.frame_id}: stats uncountable_pixels "
                    f"{frame_stats['uncountable_pixels']} != reference "
                    f"{expected_uncat}"
                )
        frames_checked += 1

    return {
        "ok": not mismatches,
        "frames_checked": frames_checked,
        "skipped_frames": skipped_frames,
        "pixel_comparisons": pixel_comparisons,
        "confidence_threshold": threshold,
        "mismatches": mismatches,
    }
