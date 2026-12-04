from __future__ import annotations

import hashlib
import random
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import ChromatogramBatch, canonical_json_bytes


@dataclass(frozen=True, slots=True)
class GeneratorConfig:
    seed: int = 20261205
    batch_count: int = 18
    instrument_count: int = 2
    base_timestamp: str = "2026-12-05T08:00:00+08:00"
    sample_interval_seconds: int = 20
    exact_duplicate_every: int = 4
    conflict_duplicate_every: int = 5
    completion_ratio: float = 0.35
    crash_after_fraction: float = 0.62

    def validate(self) -> None:
        if not 1 <= self.batch_count:
            raise ValueError("batch_count must be at least 1")
        if not 1 <= self.instrument_count <= self.batch_count:
            raise ValueError("instrument_count must be between 1 and batch_count")
        if self.sample_interval_seconds <= 0:
            raise ValueError("sample_interval_seconds must be positive")
        if self.exact_duplicate_every < 0:
            raise ValueError("exact_duplicate_every must be non-negative")
        if self.conflict_duplicate_every < 0:
            raise ValueError("conflict_duplicate_every must be non-negative")
        if not 0.0 <= self.completion_ratio < 1.0:
            raise ValueError("completion_ratio must be in [0, 1)")
        if not 0.1 <= self.crash_after_fraction <= 0.9:
            raise ValueError("crash_after_fraction must be in [0.1, 0.9]")
        base = datetime.fromisoformat(self.base_timestamp)
        if base.tzinfo is None:
            raise ValueError("base_timestamp must include a timezone")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _digest(*parts: Any) -> str:
    material = "|".join(str(part) for part in parts).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _conflicting_digest(digest: str) -> str:
    return hashlib.sha256(f"digest-conflict|{digest}".encode("utf-8")).hexdigest()


def generate_plan(config: GeneratorConfig) -> dict[str, Any]:
    config.validate()
    rng = random.Random(config.seed)
    base = datetime.fromisoformat(config.base_timestamp).astimezone(timezone.utc)

    batches: list[ChromatogramBatch] = []
    durations: list[timedelta] = []
    for index in range(config.batch_count):
        instrument_number = index % config.instrument_count + 1
        instrument_id = f"GC-{instrument_number:02d}"
        batch_id = f"CHR-{index + 1:06d}"
        start = base + timedelta(
            seconds=index * config.sample_interval_seconds + rng.randint(0, 3)
        )
        duration = timedelta(seconds=rng.randint(6, 18))
        end = start + duration
        data_bytes = rng.randint(1024, 16384)
        digest = _digest(
            config.seed,
            instrument_id,
            batch_id,
            start.isoformat(),
            end.isoformat(),
            data_bytes,
        )
        batches.append(
            ChromatogramBatch(
                instrument_id=instrument_id,
                batch_id=batch_id,
                start_time=start.isoformat(),
                end_time=end.isoformat(),
                data_bytes=data_bytes,
                digest=digest,
            )
        )
        durations.append(duration)

    exact_duplicate_indices = {
        index
        for index in range(config.batch_count)
        if config.exact_duplicate_every
        and (index + 1) % config.exact_duplicate_every == 0
    }
    conflict_duplicate_indices = {
        index
        for index in range(config.batch_count)
        if config.conflict_duplicate_every
        and (index + 1) % config.conflict_duplicate_every == 0
        and index not in exact_duplicate_indices
    }
    if config.batch_count >= 2 and not exact_duplicate_indices:
        exact_duplicate_indices.add(config.batch_count - 2)
    if config.batch_count >= 3 and not conflict_duplicate_indices:
        conflict_duplicate_indices.add(config.batch_count - 1)

    completion_count = min(
        config.batch_count - 1,
        max(1, round(config.batch_count * config.completion_ratio)),
    )
    completion_indices = set(rng.sample(range(config.batch_count), completion_count))

    events: list[dict[str, Any]] = []
    enqueue_event_number = 0
    completion_event_number = 0
    for index, batch in enumerate(batches):
        enqueue_event_number += 1
        events.append(
            {
                "event": "enqueue",
                "report_id": f"REPORT-{enqueue_event_number:05d}",
                "kind": "original",
                "batch": batch.to_dict(),
            }
        )

        if index in exact_duplicate_indices:
            enqueue_event_number += 1
            events.append(
                {
                    "event": "enqueue",
                    "report_id": f"REPORT-{enqueue_event_number:05d}",
                    "kind": "exact_duplicate",
                    "original_batch_id": batch.batch_id,
                    "batch": batch.to_dict(),
                }
            )

        if index in conflict_duplicate_indices:
            enqueue_event_number += 1
            conflict_batch = batch.to_dict()
            conflict_batch["digest"] = _conflicting_digest(batch.digest)
            events.append(
                {
                    "event": "enqueue",
                    "report_id": f"REPORT-{enqueue_event_number:05d}",
                    "kind": "digest_conflict",
                    "original_batch_id": batch.batch_id,
                    "existing_digest": batch.digest,
                    "batch": conflict_batch,
                }
            )

        if index in completion_indices:
            completion_event_number += 1
            completed_at = (
                datetime.fromisoformat(batch.end_time)
                + timedelta(seconds=5 + index)
            ).isoformat()
            events.append(
                {
                    "event": "completion",
                    "completion_id": f"COMPLETION-{completion_event_number:05d}",
                    "kind": "completion_receipt",
                    "batch_id": batch.batch_id,
                    "digest": batch.digest,
                    "completed_at": completed_at,
                }
            )

    if completion_indices:
        first_completed_index = min(completion_indices)
        first_completed = batches[first_completed_index]
        completion_event_number += 1
        replay_completed_at = (
            datetime.fromisoformat(first_completed.end_time)
            + timedelta(seconds=7 + first_completed_index)
        ).isoformat()
        events.append(
            {
                "event": "completion",
                "completion_id": f"COMPLETION-{completion_event_number:05d}",
                "kind": "duplicate_completion",
                "batch_id": first_completed.batch_id,
                "digest": first_completed.digest,
                "completed_at": replay_completed_at,
            }
        )

    crash_after = max(
        1,
        min(len(events) - 1, round(len(events) * config.crash_after_fraction)),
    )
    completion_event_positions = [
        index for index, event in enumerate(events) if event["event"] == "completion"
    ]
    if completion_event_positions and crash_after <= completion_event_positions[0]:
        crash_after = completion_event_positions[0] + 1
    crash_after = min(crash_after, len(events) - 1)

    original_batch_ids = [batch.batch_id for batch in batches]
    plan: dict[str, Any] = {
        "format": "chromatogram-fixed-seed-plan-v1",
        "config": config.to_dict(),
        "events": events,
        "crash": {
            "after_event_index": crash_after,
            "event_count": len(events),
            "reason": "simulated_process_interruption_after_durable_flush",
        },
        "expected_original_batch_ids": original_batch_ids,
        "expected_original_enqueue_count": len(original_batch_ids),
        "exact_duplicate_batch_ids": [
            batches[index].batch_id for index in sorted(exact_duplicate_indices)
        ],
        "conflict_duplicate_batch_ids": [
            batches[index].batch_id for index in sorted(conflict_duplicate_indices)
        ],
    }
    plan["event_stream_sha256"] = hashlib.sha256(
        canonical_json_bytes(plan)
    ).hexdigest()
    return plan


def plan_bytes(plan: dict[str, Any]) -> bytes:
    return canonical_json_bytes(plan) + b"\n"

