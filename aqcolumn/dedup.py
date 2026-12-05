"""Realtime/backfill split, duplicate-backfill removal and aggregation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .generator import GeneratedDataset, POLLUTANT_LIMITS
from .schema import POLLUTANT_NAMES, SOURCE_BACKFILL, SOURCE_REALTIME


@dataclass(frozen=True)
class DuplicateRecord:
    arrival_id: int
    block_id: str
    batch_id: str
    duplicate_of: str
    local_rows: tuple[int, ...]
    key_count: int


def backfill_dedup_keys(
    dataset: GeneratedDataset,
) -> tuple[set[tuple[str, int, int]], list[DuplicateRecord]]:
    """First-seen (block, source flag, obs_time) keys and duplicate records.

    The block identity scopes the (source, obs_time) joint business key to one
    site/pollutant columnar block.  Physical rows flagged ``is_duplicate`` are
    repeated arrivals whose joint key was already seen on the first delivery.
    """
    seen: set[tuple[str, int, int]] = set()
    duplicate_records: list[DuplicateRecord] = []
    for row in dataset.truth:
        if row.source != SOURCE_BACKFILL:
            continue
        key = (row.block_id, row.source, row.obs_time)
        if not row.is_duplicate:
            seen.add(key)
    for event in dataset.arrivals:
        if event.kind != "backfill_duplicate":
            continue
        block_rows = {
            row.local_row: row
            for row in dataset.truth
            if row.block_id == event.block_id
        }
        keys = {
            (event.block_id, block_rows[local].source,
             block_rows[local].obs_time)
            for local in event.local_rows
        }
        duplicate_records.append(
            DuplicateRecord(
                arrival_id=event.arrival_id,
                block_id=event.block_id,
                batch_id=event.batch_id,
                duplicate_of=event.is_duplicate_of,
                local_rows=event.local_rows,
                key_count=len(keys),
            )
        )
    return seen, duplicate_records


def dedup_backfill_global_ids(dataset: GeneratedDataset) -> tuple[set[int], list[DuplicateRecord]]:
    """Global rows counted after removing duplicate backfill arrivals."""
    seen, duplicates = backfill_dedup_keys(dataset)
    kept: set[int] = set()
    # Realtime rows are always counted once; backfill rows counted only when
    # they are a first-seen physical row (repeated arrivals are flagged).
    for row in dataset.truth:
        if row.source == SOURCE_REALTIME:
            kept.add(row.global_id)
        elif not row.is_duplicate:
            assert (row.block_id, row.source, row.obs_time) in seen
            kept.add(row.global_id)
    return kept, duplicates


@dataclass
class GroupStats:
    site_id: int
    pollutant: int
    pollutant_name: str
    limit: float
    realtime_count: int
    backfill_count: int
    duplicate_rows_removed: int
    mean_concentration: float
    exceedance_count: int
    affected_by_backfill: bool
    backfill_global_rows: tuple[int, ...]


def _mean(values: np.ndarray) -> float:
    if values.size == 0:
        return float("nan")
    return float(np.mean(values))


def aggregate(
    dataset: GeneratedDataset,
    selected_global: np.ndarray,
    dedup_kept: set[int],
) -> list[GroupStats]:
    """Aggregate selected rows by site/pollutant after backfill deduplication.

    Rows selected by the filter but dropped as duplicate backfill arrivals are
    excluded from mean/exceedance statistics; their counts are reported so the
    effect of duplicate delivery remains visible.
    """
    selected_set = {int(row) for row in np.asarray(selected_global)}
    truth_by_id = {row.global_id: row for row in dataset.truth}
    groups: dict[tuple[int, int], dict[str, list[object]]] = {}

    for global_id in sorted(selected_set):
        row = truth_by_id[global_id]
        key = (row.site_id, row.pollutant)
        bucket = groups.setdefault(
            key,
            {"rt": [], "bf": [], "bf_dup": [], "all_kept": []},
        )
        if row.source == SOURCE_REALTIME:
            bucket["rt"].append(row)
            bucket["all_kept"].append(row)
        elif global_id in dedup_kept:
            bucket["bf"].append(row)
            bucket["all_kept"].append(row)
        else:
            bucket["bf_dup"].append(row)

    stats: list[GroupStats] = []
    for (site_id, pollutant), bucket in sorted(groups.items()):
        name = POLLUTANT_NAMES[pollutant]
        limit = POLLUTANT_LIMITS[name]
        kept_rows = bucket["all_kept"]
        concentrations = np.asarray(
            [row.concentration for row in kept_rows
             if not np.isnan(row.concentration)],
            dtype=np.float64,
        )
        exceedance = int(np.count_nonzero(concentrations > limit))
        stats.append(
            GroupStats(
                site_id=site_id,
                pollutant=pollutant,
                pollutant_name=name,
                limit=limit,
                realtime_count=len(bucket["rt"]),
                backfill_count=len(bucket["bf"]),
                duplicate_rows_removed=len(bucket["bf_dup"]),
                mean_concentration=_mean(concentrations),
                exceedance_count=exceedance,
                affected_by_backfill=bool(bucket["bf"]),
                backfill_global_rows=tuple(
                    sorted(row.global_id for row in bucket["bf"])
                ),
            )
        )
    return stats


def backfill_inclusion_list(
    dataset: GeneratedDataset, selected_global: np.ndarray, dedup_kept: set[int]
) -> list[dict[str, object]]:
    """Audit list of every selected backfill row and whether it was counted."""
    truth_by_id = {row.global_id: row for row in dataset.truth}
    records: list[dict[str, object]] = []
    for global_id in sorted(int(row) for row in np.asarray(selected_global)):
        row = truth_by_id[global_id]
        if row.source != SOURCE_BACKFILL:
            continue
        records.append(
            {
                "global_id": global_id,
                "block_id": row.block_id,
                "local_row": row.local_row,
                "site_id": row.site_id,
                "pollutant": POLLUTANT_NAMES[row.pollutant],
                "obs_time": row.obs_time,
                "batch_id": row.batch_id,
                "concentration": None
                if np.isnan(row.concentration)
                else row.concentration,
                "counted": global_id in dedup_kept,
            }
        )
    return records


def independent_rowwise_aggregation(
    dataset: GeneratedDataset, selected_global: np.ndarray, dedup_kept: set[int]
) -> list[GroupStats]:
    """Plain-Python recomputation used as the independent acceptance oracle."""
    truth_by_id = {row.global_id: row for row in dataset.truth}
    accum: dict[tuple[int, int], dict[str, object]] = {}
    for global_id in sorted(int(row) for row in np.asarray(selected_global)):
        row = truth_by_id[global_id]
        key = (row.site_id, row.pollutant)
        bucket = accum.setdefault(
            key,
            {
                "rt": 0,
                "bf": 0,
                "bf_dup": 0,
                "values": [],
                "bf_rows": [],
            },
        )
        if row.source == SOURCE_REALTIME:
            bucket["rt"] += 1
        elif global_id in dedup_kept:
            bucket["bf"] += 1
            bucket["bf_rows"].append(global_id)
        else:
            bucket["bf_dup"] += 1
            continue
        if not np.isnan(row.concentration):
            bucket["values"].append(row.concentration)

    result: list[GroupStats] = []
    for (site_id, pollutant), bucket in sorted(accum.items()):
        name = POLLUTANT_NAMES[pollutant]
        limit = POLLUTANT_LIMITS[name]
        values = bucket["values"]
        mean = sum(values) / len(values) if values else float("nan")
        exceedance = sum(1 for value in values if value > limit)
        result.append(
            GroupStats(
                site_id=site_id,
                pollutant=pollutant,
                pollutant_name=name,
                limit=limit,
                realtime_count=bucket["rt"],
                backfill_count=bucket["bf"],
                duplicate_rows_removed=bucket["bf_dup"],
                mean_concentration=float(mean),
                exceedance_count=exceedance,
                affected_by_backfill=bucket["bf"] > 0,
                backfill_global_rows=tuple(sorted(bucket["bf_rows"])),
            )
        )
    return result
