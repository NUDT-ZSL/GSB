"""Vectorized greedy NMS and an independent serial reference implementation."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import RunConfig, build_run_config
from .iou import IoUMatrix, compute_iou_matrices, pairwise_iou_scalar
from .synthesis import CandidateBatch

PREFILTERED = "prefiltered"
SUPPRESSED = "suppressed"
RETAINED = "retained"


@dataclass(frozen=True)
class Decision:
    candidate_id: int
    category_id: int
    status: str
    source_id: int | None = None
    iou: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "category_id": self.category_id,
            "status": self.status,
            "source_id": self.source_id,
            "iou": self.iou,
        }


@dataclass(frozen=True)
class SuppressionEntry:
    candidate_id: int
    source_id: int
    category_id: int
    iou: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "source_id": self.source_id,
            "category_id": self.category_id,
            "iou": self.iou,
        }


@dataclass
class NMSResult:
    implementation: str
    config: RunConfig
    decisions: dict[int, Decision]
    retained_ids: tuple[int, ...]
    prefiltered_ids: tuple[int, ...]
    suppression_ledger: tuple[SuppressionEntry, ...]
    iou_matrices: dict[int, IoUMatrix]
    elapsed_seconds: float
    candidate_count: int

    @property
    def prefiltered_count(self) -> int:
        return len(self.prefiltered_ids)

    @property
    def remaining_count(self) -> int:
        return self.candidate_count - self.prefiltered_count

    @property
    def retained_count(self) -> int:
        return len(self.retained_ids)

    @property
    def suppressed_count(self) -> int:
        return len(self.suppression_ledger)

    @property
    def suppressed_ids(self) -> tuple[int, ...]:
        return tuple(entry.candidate_id for entry in self.suppression_ledger)

    def retained_count_by_category(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for decision in self.decisions.values():
            if decision.status == RETAINED:
                counts[decision.category_id] = counts.get(decision.category_id, 0) + 1
        return dict(sorted(counts.items()))

    def prefiltered_count_by_category(self) -> dict[int, int]:
        counts: dict[int, int] = {}
        for decision in self.decisions.values():
            if decision.status == PREFILTERED:
                counts[decision.category_id] = counts.get(decision.category_id, 0) + 1
        return dict(sorted(counts.items()))

    def summary(self, *, include_ledgers: bool = True) -> dict[str, Any]:
        result: dict[str, Any] = {
            "implementation": self.implementation,
            "config": self.config.as_dict(),
            "candidate_count": self.candidate_count,
            "prefiltered_count": self.prefiltered_count,
            "remaining_count": self.remaining_count,
            "retained_count": self.retained_count,
            "suppressed_count": self.suppressed_count,
            "retained_count_by_category": {
                str(k): v for k, v in self.retained_count_by_category().items()
            },
            "prefiltered_count_by_category": {
                str(k): v for k, v in self.prefiltered_count_by_category().items()
            },
            "elapsed_seconds": self.elapsed_seconds,
        }
        if include_ledgers:
            result.update(
                {
                    "retained_ids": list(self.retained_ids),
                    "prefiltered_ids": list(self.prefiltered_ids),
                    "suppression_ledger": [
                        entry.as_dict() for entry in self.suppression_ledger
                    ],
                }
            )
        return result


def _resolve_config(
    batch: CandidateBatch,
    config: RunConfig | None,
    iou_threshold: float | str | None,
    confidence_min: float | str | None,
) -> RunConfig:
    if config is None and iou_threshold is None and confidence_min is None:
        config = batch.config
    if config is None:
        config = build_run_config(batch.config.seed, iou_threshold, confidence_min)
    if iou_threshold is not None or confidence_min is not None:
        config = build_run_config(
            config.seed,
            config.iou_threshold if iou_threshold is None else iou_threshold,
            config.confidence_min if confidence_min is None else confidence_min,
        )
    return config


def prefilter_candidates(
    batch: CandidateBatch,
    confidence_min: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(prefiltered_ids, remaining_ids)`` using strict `<`."""

    mask = batch.scores < float(confidence_min)
    prefiltered = np.sort(batch.candidate_ids[mask])
    remaining = np.sort(batch.candidate_ids[~mask])
    return prefiltered, remaining


def vectorized_nms(
    batch: CandidateBatch,
    config: RunConfig | None = None,
    *,
    iou_threshold: float | str | None = None,
    confidence_min: float | str | None = None,
) -> NMSResult:
    """Greedy suppression using dense, category-local IoU matrices.

    Candidates are first removed with ``score < confidence_min``. Within each
    category, the remaining candidates are ordered by descending score and then
    ascending original candidate id. A candidate is suppressed by the first
    retained candidate in that order whose IoU is ``>= iou_threshold``.
    """

    start = time.perf_counter()
    run_config = _resolve_config(batch, config, iou_threshold, confidence_min)
    threshold = run_config.iou_threshold

    decisions: dict[int, Decision] = {}
    prefilter_mask = batch.scores < run_config.confidence_min
    for row in np.flatnonzero(prefilter_mask):
        candidate_id = int(batch.candidate_ids[row])
        decisions[candidate_id] = Decision(
            candidate_id=candidate_id,
            category_id=int(batch.category_ids[row]),
            status=PREFILTERED,
        )
    prefiltered_ids = tuple(
        int(value) for value in np.sort(batch.candidate_ids[prefilter_mask])
    )

    # The dense matrices cover every generated candidate in the category, not
    # only the candidates that survived prefiltering.
    all_iou_matrices = compute_iou_matrices(
        batch.category_ids,
        batch.candidate_ids,
        batch.boxes,
    )

    for category_id, iou_matrix in all_iou_matrices.items():
        category_rows = np.flatnonzero(batch.category_ids == category_id)
        remaining_mask = ~prefilter_mask[category_rows]
        remaining_rows = category_rows[remaining_mask]
        if not len(remaining_rows):
            continue

        remaining_positions = np.flatnonzero(remaining_mask)
        sub_ids = batch.candidate_ids[remaining_rows]
        sub_scores = batch.scores[remaining_rows]
        sub_iou = iou_matrix.matrix[np.ix_(remaining_positions, remaining_positions)]
        sub_valid = iou_matrix.valid[np.ix_(remaining_positions, remaining_positions)]

        priority_order = np.lexsort((sub_ids, -sub_scores))
        kept_positions: list[int] = []

        for position in priority_order:
            source_position: int | None = None
            source_iou: float | None = None
            if kept_positions:
                kept_array = np.asarray(kept_positions, dtype=np.int64)
                candidate_iou = sub_iou[position, kept_array]
                candidate_valid = sub_valid[position, kept_array]
                matches = candidate_valid & (candidate_iou >= threshold)
                match_indices = np.flatnonzero(matches)
                if len(match_indices):
                    first_match = int(match_indices[0])
                    source_position = kept_positions[first_match]
                    source_iou = float(candidate_iou[first_match])

            candidate_id = int(sub_ids[position])
            category_value = int(category_id)
            if source_position is not None:
                decisions[candidate_id] = Decision(
                    candidate_id=candidate_id,
                    category_id=category_value,
                    status=SUPPRESSED,
                    source_id=int(sub_ids[source_position]),
                    iou=source_iou,
                )
            else:
                kept_positions.append(int(position))
                decisions[candidate_id] = Decision(
                    candidate_id=candidate_id,
                    category_id=category_value,
                    status=RETAINED,
                )

    retained_ids = tuple(
        int(value)
        for value in np.sort(
            np.asarray(
                [candidate_id for candidate_id, decision in decisions.items()
                 if decision.status == RETAINED],
                dtype=np.int64,
            )
        )
    )
    suppression_ledger = tuple(
        sorted(
            (
                SuppressionEntry(
                    candidate_id=decision.candidate_id,
                    source_id=int(decision.source_id),
                    category_id=decision.category_id,
                    iou=float(decision.iou),
                )
                for decision in decisions.values()
                if decision.status == SUPPRESSED
            ),
            key=lambda entry: entry.candidate_id,
        )
    )
    elapsed = time.perf_counter() - start

    prefiltered_set = set(prefiltered_ids)
    assert all(
        entry.source_id not in prefiltered_set for entry in suppression_ledger
    ), "a prefiltered candidate cannot be a suppression source"

    return NMSResult(
        implementation="vectorized",
        config=run_config,
        decisions=decisions,
        retained_ids=retained_ids,
        prefiltered_ids=prefiltered_ids,
        suppression_ledger=suppression_ledger,
        iou_matrices=all_iou_matrices,
        elapsed_seconds=elapsed,
        candidate_count=batch.candidate_count,
    )


def serial_nms(
    batch: CandidateBatch,
    config: RunConfig | None = None,
    *,
    iou_threshold: float | str | None = None,
    confidence_min: float | str | None = None,
) -> NMSResult:
    """Per-box reference implementation used for consistency checks."""

    start = time.perf_counter()
    run_config = _resolve_config(batch, config, iou_threshold, confidence_min)
    threshold = run_config.iou_threshold

    decisions: dict[int, Decision] = {}
    prefilter_mask = batch.scores < run_config.confidence_min
    for row in np.flatnonzero(prefilter_mask):
        candidate_id = int(batch.candidate_ids[row])
        decisions[candidate_id] = Decision(
            candidate_id=candidate_id,
            category_id=int(batch.category_ids[row]),
            status=PREFILTERED,
        )
    prefiltered_ids = tuple(
        int(value) for value in np.sort(batch.candidate_ids[prefilter_mask])
    )

    for category_id in sorted(int(value) for value in np.unique(batch.category_ids)):
        category_rows = np.flatnonzero(batch.category_ids == category_id)
        category_rows = category_rows[~prefilter_mask[category_rows]]
        if not len(category_rows):
            continue

        order = sorted(
            (int(row) for row in category_rows),
            key=lambda row: (
                -float(batch.scores[row]),
                int(batch.candidate_ids[row]),
            ),
        )
        kept_rows: list[int] = []
        for row in order:
            source_row: int | None = None
            source_iou: float | None = None
            for candidate_source in kept_rows:
                iou = pairwise_iou_scalar(
                    batch.boxes[row],
                    batch.boxes[candidate_source],
                )
                if np.isfinite(iou) and iou >= threshold:
                    source_row = candidate_source
                    source_iou = float(iou)
                    break

            candidate_id = int(batch.candidate_ids[row])
            if source_row is not None:
                decisions[candidate_id] = Decision(
                    candidate_id=candidate_id,
                    category_id=category_id,
                    status=SUPPRESSED,
                    source_id=int(batch.candidate_ids[source_row]),
                    iou=source_iou,
                )
            else:
                kept_rows.append(row)
                decisions[candidate_id] = Decision(
                    candidate_id=candidate_id,
                    category_id=category_id,
                    status=RETAINED,
                )

    retained_values = [
        int(candidate_id)
        for candidate_id, decision in decisions.items()
        if decision.status == RETAINED
    ]
    retained_ids = tuple(int(value) for value in np.sort(retained_values))
    suppression_ledger = tuple(
        sorted(
            (
                SuppressionEntry(
                    candidate_id=decision.candidate_id,
                    source_id=int(decision.source_id),
                    category_id=decision.category_id,
                    iou=float(decision.iou),
                )
                for decision in decisions.values()
                if decision.status == SUPPRESSED
            ),
            key=lambda entry: entry.candidate_id,
        )
    )
    elapsed = time.perf_counter() - start

    prefiltered_set = set(prefiltered_ids)
    assert all(
        entry.source_id not in prefiltered_set for entry in suppression_ledger
    ), "a prefiltered candidate cannot be a suppression source"

    return NMSResult(
        implementation="serial",
        config=run_config,
        decisions=decisions,
        retained_ids=retained_ids,
        prefiltered_ids=prefiltered_ids,
        suppression_ledger=suppression_ledger,
        iou_matrices={},
        elapsed_seconds=elapsed,
        candidate_count=batch.candidate_count,
    )
