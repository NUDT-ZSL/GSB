"""Deterministic sample data and query generation."""

from __future__ import annotations

from dataclasses import dataclass
import math
import random

from .models import AppendBatch, Dataset, MonitoringRecord, QueryRequest


DEFAULT_BASE_TS = 1_767_225_600  # 2026-01-01T00:00:00Z

SCENARIOS = (
    "mixed",
    "low_repetition",
    "high_repetition",
    "resend",
    "missing",
)

_PROFILES_FOR_MIXED = (
    "low_repetition",
    "high_repetition",
    "resend",
    "missing",
    "high_repetition",
    "low_repetition",
)

_HIGH_REPETITION_VALUES = {
    "dissolved_oxygen": (5.2, 6.1, 7.0, 8.3),
    "temperature": (22.0, 23.5, 25.0, 26.5),
    "ph": (7.0, 7.2, 7.4, 7.6),
}


@dataclass(frozen=True, slots=True)
class _MetricProfile:
    name: str
    high_repetition: bool = False
    with_resend: bool = False
    with_missing: bool = False


def _profile_for(name: str) -> _MetricProfile:
    return _MetricProfile(
        name=name,
        high_repetition=name in {"high_repetition", "resend"},
        with_resend=name == "resend",
        with_missing=name == "missing",
    )


def _metric_values(
    rng: random.Random, profile: _MetricProfile, missing_rate: float
) -> tuple[float | None, float | None, float | None]:
    if profile.high_repetition:
        dissolved_oxygen = rng.choice(_HIGH_REPETITION_VALUES["dissolved_oxygen"])
        temperature = rng.choice(_HIGH_REPETITION_VALUES["temperature"])
        ph = rng.choice(_HIGH_REPETITION_VALUES["ph"])
    else:
        dissolved_oxygen = round(rng.uniform(4.0, 9.5), 3)
        temperature = round(rng.uniform(18.0, 31.0), 3)
        ph = round(rng.uniform(6.3, 8.8), 3)

    values: list[float | None] = [dissolved_oxygen, temperature, ph]
    if profile.with_missing:
        for index in range(3):
            if rng.random() < missing_rate:
                values[index] = None
    return values[0], values[1], values[2]


def _timestamp_for_slot(
    base_ts: int, window_seconds: int, window_index: int, slot: int, slots: int
) -> int:
    span = max(1, window_seconds - 2)
    offset = 1 + int(((slot + 0.5) / max(1, slots)) * span)
    offset = min(offset, window_seconds - 1)
    return base_ts + window_index * window_seconds + offset


def generate_dataset(
    *,
    seed: int = 20_261_202,
    scenario: str = "mixed",
    pools: int = 6,
    records_per_pool: int = 80,
    window_seconds: int = 600,
    append_batches: int = 2,
    missing_rate: float = 0.22,
    base_ts: int = DEFAULT_BASE_TS,
) -> Dataset:
    """Generate a deterministic dataset covering all required distributions.

    Base records occupy four query windows. Append batches add fresh records in
    additional windows and include a correction batch for the resend profile.
    The resend rule is latest-arrival-wins for the same ``(pool_id, timestamp)``.
    """

    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of: {', '.join(SCENARIOS)}")
    if pools <= 0:
        raise ValueError("pools must be positive")
    if records_per_pool <= 0:
        raise ValueError("records_per_pool must be positive")
    if window_seconds <= 1:
        raise ValueError("window_seconds must be greater than 1")
    if append_batches < 0:
        raise ValueError("append_batches must not be negative")
    if not 0.0 <= missing_rate <= 1.0:
        raise ValueError("missing_rate must be between 0 and 1")

    rng = random.Random(seed)
    pool_ids = [f"P{index + 1:02d}" for index in range(pools)]
    profiles = {
        pool_id: (
            _PROFILES_FOR_MIXED[index % len(_PROFILES_FOR_MIXED)]
            if scenario == "mixed"
            else scenario
        )
        for index, pool_id in enumerate(pool_ids)
    }

    slots_per_window = max(1, math.ceil(records_per_pool / 4))
    records: list[MonitoringRecord] = []
    originals_by_pool: dict[str, list[MonitoringRecord]] = {key: [] for key in pool_ids}

    for pool_id in pool_ids:
        profile = _profile_for(profiles[pool_id])
        for row_index in range(records_per_pool):
            window_index = row_index % 4
            slot = row_index // 4
            timestamp = _timestamp_for_slot(
                base_ts,
                window_seconds,
                window_index,
                slot,
                slots_per_window,
            )
            dissolved_oxygen, temperature, ph = _metric_values(
                rng, profile, missing_rate
            )
            record = MonitoringRecord(
                record_id=f"{pool_id}-R{row_index + 1:05d}",
                pool_id=pool_id,
                timestamp=timestamp,
                dissolved_oxygen=dissolved_oxygen,
                temperature=temperature,
                ph=ph,
                resend=False,
            )
            records.append(record)
            originals_by_pool[pool_id].append(record)

    next_arrival = len(records)
    resend_records: list[MonitoringRecord] = []
    for pool_id in pool_ids:
        if not _profile_for(profiles[pool_id]).with_resend:
            continue
        originals = originals_by_pool[pool_id]
        for index, original in enumerate(originals):
            if index % 7 != 0:
                continue
            dissolved_oxygen, temperature, ph = _metric_values(
                rng, _MetricProfile(name=profiles[pool_id], high_repetition=True), 0.0
            )
            resend_records.append(
                MonitoringRecord(
                    record_id=f"{pool_id}-C{index + 1:05d}",
                    pool_id=pool_id,
                    timestamp=original.timestamp,
                    dissolved_oxygen=dissolved_oxygen,
                    temperature=temperature,
                    ph=ph,
                    resend=True,
                    arrival_order=next_arrival,
                )
            )
            next_arrival += 1

    records.extend(resend_records)
    for index, record in enumerate(records):
        if record.arrival_order == 0:
            records[index] = MonitoringRecord(
                record_id=record.record_id,
                pool_id=record.pool_id,
                timestamp=record.timestamp,
                dissolved_oxygen=record.dissolved_oxygen,
                temperature=record.temperature,
                ph=record.ph,
                resend=record.resend,
                arrival_order=index,
            )

    query = QueryRequest(
        query_id=f"{scenario}-seed-{seed}",
        window_seconds=window_seconds,
        start_ts=base_ts,
        end_ts=base_ts + max(6, 5 + append_batches) * window_seconds,
        pool_ids=tuple(pool_ids),
    )

    batches: list[AppendBatch] = []
    for batch_index in range(append_batches):
        batch_records: list[MonitoringRecord] = []
        window_index = 4 + batch_index
        for pool_index, pool_id in enumerate(pool_ids):
            profile = _profile_for(profiles[pool_id])
            count = 4 if batch_index == 0 else 2
            for item_index in range(count):
                timestamp = _timestamp_for_slot(
                    base_ts,
                    window_seconds,
                    window_index,
                    item_index,
                    count,
                )
                dissolved_oxygen, temperature, ph = _metric_values(
                    rng, profile, missing_rate
                )
                batch_records.append(
                    MonitoringRecord(
                        record_id=(
                            f"{pool_id}-A{batch_index + 1}{pool_index + 1:02d}"
                            f"{item_index + 1:03d}"
                        ),
                        pool_id=pool_id,
                        timestamp=timestamp,
                        dissolved_oxygen=dissolved_oxygen,
                        temperature=temperature,
                        ph=ph,
                        resend=False,
                        arrival_order=next_arrival,
                    )
                )
                next_arrival += 1
        if batch_index == 1:
            for pool_id in pool_ids:
                if not _profile_for(profiles[pool_id]).with_resend:
                    continue
                original = originals_by_pool[pool_id][
                    min(3, len(originals_by_pool[pool_id]) - 1)
                ]
                dissolved_oxygen, temperature, ph = _metric_values(
                    rng, _MetricProfile(name=profiles[pool_id], high_repetition=True), 0.0
                )
                batch_records.append(
                    MonitoringRecord(
                        record_id=f"{pool_id}-A2C001",
                        pool_id=pool_id,
                        timestamp=original.timestamp,
                        dissolved_oxygen=dissolved_oxygen,
                        temperature=temperature,
                        ph=ph,
                        resend=True,
                        arrival_order=next_arrival,
                    )
                )
                next_arrival += 1
        batches.append(
            AppendBatch(batch_id=f"append-{batch_index + 1}", records=tuple(batch_records))
        )

    return Dataset(
        records=tuple(records),
        query=query,
        seed=int(seed),
        scenario=scenario,
        append_batches=tuple(batches),
        profiles=profiles,
    )
