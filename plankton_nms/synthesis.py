"""Deterministic synthetic plankton candidate generation.

The generator plants several ground-truth objects per category and view. Each
object contributes one high-confidence box and one or more same-category
duplicates that are guaranteed to overlap at or above the configured IoU
threshold. Cross-category boxes intentionally share image regions, while
low-confidence singleton noise is placed below the configured confidence
lower bound.

The truth retained set is derived from the planted object/group structure and
the deterministic `(score descending, candidate id ascending)` winner rule. It
does not call the NMS operator, so it remains an independent audit basis.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import RunConfig, build_run_config

CLASS_NAMES = (
    "Bacillariophyceae",
    "Dinoflagellata",
    "Cyanobacteria",
    "Chlorophyta",
    "Haptophyta",
    "Radiolaria",
)

# Long-tail category frequencies. The last categories are intentionally rare.
_CATEGORY_PROBABILITIES = np.asarray(
    [0.72, 0.58, 0.46, 0.33, 0.20, 0.11], dtype=np.float64
)
_NOISE_CATEGORY_PROBABILITIES = np.asarray(
    [0.31, 0.24, 0.18, 0.13, 0.09, 0.05], dtype=np.float64
)
_GRID_SIZE = 2
_CELL_SIZE = 180.0
_VIEW_STRIDE = _GRID_SIZE * _CELL_SIZE + 1000.0


@dataclass(frozen=True)
class CandidateBatch:
    candidate_ids: np.ndarray
    boxes: np.ndarray
    scores: np.ndarray
    category_ids: np.ndarray
    view_ids: np.ndarray
    group_ids: np.ndarray
    truth_ids: dict[int, tuple[int, ...]]
    class_names: tuple[str, ...]
    config: RunConfig

    @property
    def candidate_count(self) -> int:
        return int(len(self.candidate_ids))

    @property
    def category_count(self) -> int:
        return int(len(np.unique(self.category_ids)))

    def truth_count_by_category(self) -> dict[int, int]:
        return {int(k): len(v) for k, v in sorted(self.truth_ids.items())}

    def candidate_row(self, candidate_id: int) -> int:
        matches = np.flatnonzero(self.candidate_ids == int(candidate_id))
        if len(matches) != 1:
            raise KeyError(f"candidate id {candidate_id} not found")
        return int(matches[0])

    def metadata(self, *, views: int | None = None) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "config": self.config.as_dict(),
            "candidate_count": self.candidate_count,
            "category_count": self.category_count,
            "class_names": list(self.class_names),
            "truth_ids": {
                str(category_id): list(ids)
                for category_id, ids in sorted(self.truth_ids.items())
            },
            "truth_count_by_category": {
                str(category_id): count
                for category_id, count in self.truth_count_by_category().items()
            },
        }
        if views is not None:
            metadata["views"] = int(views)
        return metadata


def _box_at_center(
    center_x: float,
    center_y: float,
    width: float,
    height: float,
) -> np.ndarray:
    return np.asarray(
        [
            center_x - width / 2.0,
            center_y - height / 2.0,
            width,
            height,
        ],
        dtype=np.float64,
    )


def synthesize_candidates(
    seed: int | str = 20261204,
    iou_threshold: float | str | None = None,
    confidence_min: float | str | None = None,
    *,
    views: int = 32,
    noise_per_view: int = 3,
) -> CandidateBatch:
    """Create a deterministic candidate tensor for the supplied parameters."""

    config = build_run_config(seed, iou_threshold, confidence_min)
    if views <= 0:
        raise ValueError("views must be a positive integer")
    if noise_per_view < 0:
        raise ValueError("noise_per_view must be >= 0")

    rng = np.random.default_rng(config.seed)
    records: list[tuple[int, int, np.ndarray, float, int, bool]] = []
    next_group_id = 0

    # Duplicate scales are chosen so that every pair within a planted object
    # has IoU >= threshold. At thresholds close to 1, exact copies are used.
    scale_floor = float(np.sqrt(min(1.0, config.iou_threshold + 0.02)))
    scale_floor = max(0.0, min(1.0, scale_floor))

    for view_id in range(views):
        origin_x = float(view_id) * _VIEW_STRIDE
        origin_y = float(view_id) * _VIEW_STRIDE
        shared_cross_category_box: np.ndarray | None = None

        for category_id, category_probability in enumerate(_CATEGORY_PROBABILITIES):
            group_count = 1 + int(rng.binomial(3, float(category_probability)))
            for group_index in range(group_count):
                group_id = next_group_id
                next_group_id += 1

                if group_index == 0 and shared_cross_category_box is not None:
                    canonical_box = shared_cross_category_box.copy()
                    width = float(canonical_box[2])
                    height = float(canonical_box[3])
                    center_x = float(canonical_box[0] + width / 2.0)
                    center_y = float(canonical_box[1] + height / 2.0)
                else:
                    column = group_index % _GRID_SIZE
                    row = group_index // _GRID_SIZE
                    center_x = (
                        origin_x
                        + (column + 0.5) * _CELL_SIZE
                        + float(rng.uniform(-8.0, 8.0))
                    )
                    center_y = (
                        origin_y
                        + (row + 0.5) * _CELL_SIZE
                        + float(rng.uniform(-8.0, 8.0))
                    )
                    width = float(rng.uniform(14.0, 68.0))
                    height = float(rng.uniform(14.0, 68.0))
                    canonical_box = _box_at_center(
                        center_x,
                        center_y,
                        width,
                        height,
                    )
                    if category_id == 0 and group_index == 0:
                        shared_cross_category_box = canonical_box.copy()
                canonical_score = float(rng.uniform(0.70, 0.995))
                records.append(
                    (
                        category_id,
                        view_id,
                        canonical_box,
                        canonical_score,
                        group_id,
                        False,
                    )
                )

                duplicate_count = int(rng.integers(1, 4))
                for duplicate_index in range(duplicate_count):
                    if scale_floor >= 1.0:
                        scale = 1.0
                    else:
                        scale = float(rng.uniform(scale_floor, 1.0))
                    duplicate_box = _box_at_center(
                        center_x,
                        center_y,
                        width * scale,
                        height * scale,
                    )
                    duplicate_score = max(
                        0.001,
                        canonical_score - float(rng.uniform(0.0125, 0.18)),
                    )
                    # A deterministic tie exercises the candidate-id tie-break
                    # without changing the planted group's winner contract.
                    if duplicate_index == 0 and rng.random() < 0.07:
                        duplicate_score = canonical_score
                    records.append(
                        (
                            category_id,
                            view_id,
                            duplicate_box,
                            duplicate_score,
                            group_id,
                            False,
                        )
                    )

        # Low-confidence noise is always strictly below confidence_min when
        # that bound is positive. It is filtered before NMS and is not part of
        # the truth set.
        if config.confidence_min > 0.0 and noise_per_view:
            next_below = float(np.nextafter(config.confidence_min, 0.0))
            score_ceiling = max(0.0, next_below)
            for _ in range(noise_per_view):
                category_id = int(
                    rng.choice(
                        len(_NOISE_CATEGORY_PROBABILITIES),
                        p=_NOISE_CATEGORY_PROBABILITIES,
                    )
                )
                box_width = float(rng.uniform(8.0, 45.0))
                box_height = float(rng.uniform(8.0, 45.0))
                box_x = origin_x + float(rng.uniform(0.0, _GRID_SIZE * _CELL_SIZE))
                box_y = origin_y + float(rng.uniform(0.0, _GRID_SIZE * _CELL_SIZE))
                box = np.asarray([box_x, box_y, box_width, box_height], dtype=np.float64)
                score = float(rng.uniform(0.0, score_ceiling))
                records.append(
                    (
                        category_id,
                        view_id,
                        box,
                        score,
                        next_group_id,
                        True,
                    )
                )
                next_group_id += 1

    # The final tuple element of a record is "is_noise". Noise gets an
    # isolated group id so it can never win a planted object's truth slot.
    if not records:
        raise RuntimeError("the synthesizer produced no candidates")

    count = len(records)
    permutation = rng.permutation(count)
    candidate_ids = np.arange(count, dtype=np.int64)
    boxes = np.empty((count, 4), dtype=np.float64)
    scores = np.empty(count, dtype=np.float64)
    category_ids = np.empty(count, dtype=np.int64)
    view_ids = np.empty(count, dtype=np.int64)
    group_ids = np.empty(count, dtype=np.int64)
    noise_mask = np.zeros(count, dtype=bool)

    for output_row, record_index in enumerate(permutation):
        category_id, view_id, box, score, group_id, is_noise = records[
            int(record_index)
        ]
        boxes[output_row] = box
        scores[output_row] = score
        category_ids[output_row] = category_id
        view_ids[output_row] = view_id
        group_ids[output_row] = group_id
        noise_mask[output_row] = is_noise

    truth_ids: dict[int, list[int]] = {
        int(category_id): [] for category_id in np.unique(category_ids)
    }

    if config.iou_threshold <= 0.0:
        # At a zero threshold every same-category pair is suppressive, so the
        # planted-group winner rule collapses to one winner per category.
        for category_id in np.unique(category_ids):
            eligible_rows = np.flatnonzero(
                (category_ids == category_id)
                & (scores >= config.confidence_min)
                & (~noise_mask)
            )
            if len(eligible_rows):
                winner_row = min(
                    eligible_rows,
                    key=lambda index: (
                        -float(scores[index]),
                        int(candidate_ids[index]),
                    ),
                )
                truth_ids[int(category_id)].append(int(candidate_ids[winner_row]))
    else:
        for group_id in np.unique(group_ids):
            group_rows = np.flatnonzero(
                (group_ids == group_id)
                & (~noise_mask)
                & (scores >= config.confidence_min)
            )
            if not len(group_rows):
                continue
            winner_row = min(
                group_rows,
                key=lambda index: (
                    -float(scores[index]),
                    int(candidate_ids[index]),
                ),
            )
            category_id = int(category_ids[winner_row])
            truth_ids[category_id].append(int(candidate_ids[winner_row]))

    stable_truth = {
        category_id: tuple(sorted(ids)) for category_id, ids in sorted(truth_ids.items())
    }
    return CandidateBatch(
        candidate_ids=candidate_ids,
        boxes=boxes,
        scores=scores,
        category_ids=category_ids,
        view_ids=view_ids,
        group_ids=group_ids,
        truth_ids=stable_truth,
        class_names=CLASS_NAMES,
        config=config,
    )


def save_batch(path: str | Path, batch: CandidateBatch) -> Path:
    """Persist the candidate tensor in a deterministic, pickle-free NPZ."""

    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    metadata = {
        "config": batch.config.as_dict(),
        "class_names": list(batch.class_names),
        "truth_ids": {
            str(category_id): list(ids)
            for category_id, ids in sorted(batch.truth_ids.items())
        },
    }
    np.savez_compressed(
        output,
        candidate_ids=batch.candidate_ids,
        boxes=batch.boxes,
        scores=batch.scores,
        category_ids=batch.category_ids,
        view_ids=batch.view_ids,
        group_ids=batch.group_ids,
        metadata_json=np.asarray(json.dumps(metadata, sort_keys=True)),
    )
    return output


def load_batch(path: str | Path) -> CandidateBatch:
    """Load a candidate tensor previously written by :func:`save_batch`."""

    with np.load(Path(path), allow_pickle=False) as data:
        candidate_ids = np.asarray(data["candidate_ids"], dtype=np.int64)
        boxes = np.asarray(data["boxes"], dtype=np.float64)
        scores = np.asarray(data["scores"], dtype=np.float64)
        category_ids = np.asarray(data["category_ids"], dtype=np.int64)
        view_ids = np.asarray(data["view_ids"], dtype=np.int64)
        group_ids = np.asarray(data["group_ids"], dtype=np.int64)
        metadata = json.loads(str(data["metadata_json"].item()))

    config = build_run_config(
        metadata["config"]["seed"],
        metadata["config"]["iou_threshold"],
        metadata["config"]["confidence_min"],
    )
    truth_ids = {
        int(category_id): tuple(int(value) for value in ids)
        for category_id, ids in metadata["truth_ids"].items()
    }
    class_names = tuple(str(name) for name in metadata["class_names"])
    count = len(candidate_ids)
    if (
        boxes.shape != (count, 4)
        or scores.shape != (count,)
        or category_ids.shape != (count,)
        or view_ids.shape != (count,)
        or group_ids.shape != (count,)
    ):
        raise ValueError("candidate NPZ contains inconsistent array shapes")
    return CandidateBatch(
        candidate_ids=candidate_ids,
        boxes=boxes,
        scores=scores,
        category_ids=category_ids,
        view_ids=view_ids,
        group_ids=group_ids,
        truth_ids=truth_ids,
        class_names=class_names,
        config=config,
    )
