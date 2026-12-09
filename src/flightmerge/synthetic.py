"""Deterministic local telemetry fixtures."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .io import save_transactions_npz
from .types import FEATURE_DIM, InputError, SegmentTransaction, SparseStep


@dataclass(frozen=True)
class GeneratorConfig:
    segments: int = 128
    seed: int = 20261210
    min_steps: int = 8
    max_steps: int = 64
    min_entries: int = 32
    max_entries: int = 128
    feature_dim: int = FEATURE_DIM
    total_entries_cap: int = 2_000_000
    duplicate_ratio: float = 0.0
    arrival_mode: str = "shuffled"
    include_boundaries: bool = True
    missing_rate: float = 0.08

    def __post_init__(self) -> None:
        if self.segments <= 0:
            raise InputError("segments must be positive")
        if self.min_steps <= 0 or self.max_steps < self.min_steps:
            raise InputError("step range is invalid")
        if self.min_entries <= 0 or self.max_entries < self.min_entries:
            raise InputError("entry range is invalid")
        if self.feature_dim <= 0:
            raise InputError("feature_dim must be positive")
        if self.min_entries > self.feature_dim:
            raise InputError("min_entries cannot exceed feature_dim")
        if not 0.0 <= self.duplicate_ratio < 1.0:
            raise InputError("duplicate_ratio must be in [0, 1)")
        if self.arrival_mode not in ("report", "shuffled"):
            raise InputError("arrival_mode must be report or shuffled")
        minimum_entries = self.segments * self.min_steps * self.min_entries
        if minimum_entries > self.total_entries_cap:
            raise InputError("minimum telemetry size exceeds total_entries_cap")


def duplicate_ratio_tag(ratio: float) -> str:
    if ratio <= 0.005:
        return "0%"
    if abs(ratio - 0.10) <= 0.035:
        return "10%"
    if abs(ratio - 0.25) <= 0.035:
        return "25%"
    return f"{ratio * 100:.2f}%"


def _build_unique_transactions(
    config: GeneratorConfig,
    *,
    entry_budget: int | None = None,
) -> list[SegmentTransaction]:
    rng = np.random.default_rng(config.seed)
    budget = config.total_entries_cap if entry_budget is None else int(entry_budget)
    if budget < config.segments * config.min_steps * config.min_entries:
        raise InputError("unique-segment generation budget is below the configured minimum")
    # Keep the worst-case total under the explicit sparse-entry budget while
    # respecting the configured per-step minimum.
    worst_per_step = max(
        config.min_entries,
        min(
            config.max_entries,
            budget // max(config.segments * config.max_steps, 1),
        ),
    )
    transactions: list[SegmentTransaction] = []
    generated_entries = 0

    for segment_index in range(config.segments):
        label = int(rng.integers(0, 2))
        n_steps = int(rng.integers(config.min_steps, config.max_steps + 1))
        steps: list[SparseStep] = []
        for step_index in range(n_steps):
            remaining = budget - generated_entries
            remaining_steps = n_steps - step_index
            upper_from_budget = max(config.min_entries, remaining // max(remaining_steps, 1))
            n_entries = int(
                rng.integers(
                    config.min_entries,
                    min(worst_per_step, upper_from_budget) + 1,
                )
            )
            n_entries = min(n_entries, config.feature_dim)
            indices = np.sort(rng.choice(config.feature_dim, size=n_entries, replace=False))
            values = rng.normal(0.0, 1.0, size=n_entries).astype(np.float64)
            valid = rng.random(n_entries) >= config.missing_rate
            if not np.any(valid):
                valid[int(rng.integers(0, n_entries))] = True

            if config.include_boundaries:
                if segment_index == 0:
                    # Exactly one valid telemetry instant.
                    valid = np.zeros(n_entries, dtype=bool)
                    if step_index == 0:
                        valid[:] = True
                elif segment_index == 1:
                    # Fully masked payload.
                    valid = np.zeros(n_entries, dtype=bool)
                elif segment_index == 2:
                    # More than 80% missing but still represented at every step.
                    valid = np.zeros(n_entries, dtype=bool)
                    keep = max(1, n_entries // 10)
                    valid[:keep] = True

            steps.append(SparseStep(indices=indices, values=values, valid=valid))
            generated_entries += n_entries

        transactions.append(
            SegmentTransaction(
                transaction_id=f"tx-{segment_index:06d}",
                segment_id=f"seg-{segment_index:06d}",
                task_card_id=f"card-{segment_index % 32:03d}",
                report_seq=segment_index,
                arrival_seq=segment_index,
                label=label,
                steps=tuple(steps),
            )
        )
    return transactions


def remix_arrivals(
    transactions: list[SegmentTransaction],
    *,
    duplicate_ratio: float,
    arrival_mode: str,
    seed: int,
) -> list[SegmentTransaction]:
    """Clone the same unique segments with changed duplicate/arrival order."""

    if not 0.0 <= duplicate_ratio < 1.0:
        raise InputError("duplicate_ratio must be in [0, 1)")
    if arrival_mode not in ("report", "shuffled"):
        raise InputError("arrival_mode must be report or shuffled")
    rng = np.random.default_rng(seed)
    unique = [
        replace(txn, transaction_id=f"tx-{index:06d}", arrival_seq=index)
        for index, txn in enumerate(
            sorted(
                transactions,
                key=lambda item: (item.report_seq, item.segment_id, item.transaction_id),
            )
        )
        if txn.transaction_id
    ]
    # Deduplicate any already duplicated input by segment id, keeping the first.
    deduplicated: list[SegmentTransaction] = []
    seen_segments: set[str] = set()
    for txn in unique:
        if txn.segment_id in seen_segments:
            continue
        seen_segments.add(txn.segment_id)
        deduplicated.append(txn)

    if not deduplicated:
        raise InputError("cannot remix an empty transaction set")
    duplicate_count = int(round(len(deduplicated) * duplicate_ratio / (1.0 - duplicate_ratio)))
    source_indices = rng.choice(len(deduplicated), size=duplicate_count, replace=False)
    combined = list(deduplicated)
    for duplicate_ordinal, source_index in enumerate(source_indices.tolist()):
        source = deduplicated[source_index]
        combined.append(
            replace(
                source,
                transaction_id=f"dup-{duplicate_ordinal:06d}",
                arrival_seq=0,
            )
        )

    if arrival_mode == "shuffled":
        permutation = rng.permutation(len(combined))
    else:
        permutation = np.arange(len(combined))
    ordered = [combined[int(index)] for index in permutation.tolist()]
    return [
        replace(txn, arrival_seq=arrival_ordinal)
        for arrival_ordinal, txn in enumerate(ordered)
    ]


def generate_transactions(config: GeneratorConfig) -> tuple[list[SegmentTransaction], dict[str, Any]]:
    duplicate_count_estimate = int(
        round(config.segments * config.duplicate_ratio / (1.0 - config.duplicate_ratio))
    )
    transactions: list[SegmentTransaction] = []
    unique: list[SegmentTransaction] = []
    budget = config.total_entries_cap
    for _attempt in range(12):
        unique = _build_unique_transactions(config, entry_budget=budget)
        transactions = remix_arrivals(
            unique,
            duplicate_ratio=config.duplicate_ratio,
            arrival_mode=config.arrival_mode,
            seed=config.seed + 7919,
        )
        total_entries = sum(txn.entry_count for txn in transactions)
        if total_entries <= config.total_entries_cap:
            break
        scaled_budget = int(budget * config.total_entries_cap / total_entries * 0.98)
        if scaled_budget >= budget:
            scaled_budget = budget - 1
        budget = scaled_budget
    else:
        raise InputError("unable to fit generated telemetry under total_entries_cap")
    actual_duplicate_count = len(transactions) - len(unique)
    if actual_duplicate_count != duplicate_count_estimate:
        raise InputError("duplicate count changed during deterministic generation")
    actual_ratio = (len(transactions) - len(unique)) / len(transactions)
    metadata = {
        "schema": "flightmerge.generator.v1",
        "config": {
            "segments": int(config.segments),
            "seed": int(config.seed),
            "min_steps": int(config.min_steps),
            "max_steps": int(config.max_steps),
            "min_entries": int(config.min_entries),
            "max_entries": int(config.max_entries),
            "feature_dim": int(config.feature_dim),
            "duplicate_ratio_requested": config.duplicate_ratio,
            "duplicate_ratio_tag": duplicate_ratio_tag(actual_ratio),
            "arrival_mode": config.arrival_mode,
            "include_boundaries": bool(config.include_boundaries),
        },
        "counts": {
            "unique_segments": len(unique),
            "transactions": len(transactions),
            "duplicates": len(transactions) - len(unique),
            "total_sparse_entries": sum(txn.entry_count for txn in transactions),
            "max_sparse_entries": config.total_entries_cap,
        },
    }
    return transactions, metadata


def generate_to_npz(
    path: str,
    config: GeneratorConfig,
) -> dict[str, Any]:
    transactions, metadata = generate_transactions(config)
    save_transactions_npz(path, transactions, feature_dim=config.feature_dim)
    return metadata

