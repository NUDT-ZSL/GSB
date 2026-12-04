from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .errors import KernelError
from .util import canonical_json, stable_hash


DEFAULT_AGE_GROUPS = ("18-29", "30-44", "45-59", "60+")
DEFAULT_AGE_PROBABILITIES = (0.24, 0.31, 0.27, 0.18)
DEFAULT_SCORE_MEAN = 62.0
DEFAULT_SCORE_STDDEV = 11.5


class BatchStructureError(KernelError):
    def __init__(self, message: str, node_path: str, details: dict[str, Any] | None = None):
        super().__init__(
            code="E_BATCH_STRUCT",
            message=message,
            node_path=node_path,
            details=details or {},
        )


@dataclass(frozen=True)
class TimeSlot:
    start: str
    end: str

    def as_dict(self) -> dict[str, str]:
        return {"start": self.start, "end": self.end}


@dataclass(frozen=True)
class BatchEvent:
    batch_id: str
    sequence: int
    communities: tuple[int, ...]
    time_slots: tuple[TimeSlot, ...]
    records_per_partition: int | None
    explicit_records: tuple[dict[str, Any], ...]
    source_path: str
    raw: dict[str, Any]

    @property
    def signature(self) -> str:
        return stable_hash(
            {
                "batch_id": self.batch_id,
                "sequence": self.sequence,
                "communities": list(self.communities),
                "time_slots": [slot.as_dict() for slot in self.time_slots],
                "records_per_partition": self.records_per_partition,
                "explicit_records": list(self.explicit_records),
            }
        )

    @property
    def covered_partitions(self) -> tuple[tuple[int, str, str], ...]:
        return tuple(
            (community, slot.start, slot.end)
            for community in self.communities
            for slot in self.time_slots
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "sequence": self.sequence,
            "communities": list(self.communities),
            "time_slots": [slot.as_dict() for slot in self.time_slots],
            "records_per_partition": self.records_per_partition,
            "explicit_record_count": len(self.explicit_records),
            "source_path": self.source_path,
        }


def load_batch_events(path: str | Path) -> list[BatchEvent]:
    source = Path(path)
    if not source.exists():
        raise BatchStructureError(
            f"batch input path not found: {source}",
            "$.batches",
            {"source_path": str(source)},
        )
    if source.is_dir():
        files = sorted(
            [item for item in source.rglob("*") if item.is_file() and item.suffix.lower() == ".json"],
            key=lambda item: str(item.relative_to(source)),
        )
        if not files:
            raise BatchStructureError(
                f"batch directory contains no JSON files: {source}",
                "$.batches",
            )
    else:
        files = [source]

    events: list[BatchEvent] = []
    for file in files:
        try:
            with file.open("r", encoding="utf-8") as handle:
                document = json.load(handle)
        except json.JSONDecodeError as exc:
            raise BatchStructureError(
                f"batch file is not valid JSON: {exc.msg}",
                "$.batches",
                {"source_path": str(file), "line": exc.lineno, "column": exc.colno},
            ) from exc
        raw_events: list[dict[str, Any]]
        if isinstance(document, list):
            raw_events = document
        elif isinstance(document, dict):
            if "batches" in document:
                raw_events = document["batches"]
            elif "batch_id" in document:
                raw_events = [document]
            else:
                raise BatchStructureError(
                    "batch file must contain a batches list or one batch object",
                    "$.batches",
                    {"source_path": str(file)},
                )
        else:
            raise BatchStructureError(
                "batch file root must be an object or list",
                "$.batches",
                {"source_path": str(file)},
            )
        if not isinstance(raw_events, list):
            raise BatchStructureError(
                "batches must be a list of batch event objects",
                "$.batches",
                {"source_path": str(file)},
            )
        for index, raw in enumerate(raw_events):
            if not isinstance(raw, dict):
                raise BatchStructureError(
                    "batch event must be an object",
                    f"$.batches[{index}]",
                    {"source_path": str(file)},
                )
            events.append(
                _parse_event(
                    raw,
                    f"$.batches[{index}]",
                    str(file),
                    default_sequence=len(events) + 1,
                )
            )

    events.sort(key=lambda item: (item.sequence, item.batch_id, item.source_path))
    seen_ids: set[str] = set()
    seen_sequences: dict[int, str] = {}
    for event in events:
        if event.batch_id in seen_ids:
            raise BatchStructureError(
                f"duplicate batch_id {event.batch_id!r}",
                "$.batches",
                {"batch_id": event.batch_id},
            )
        seen_ids.add(event.batch_id)
        if event.sequence in seen_sequences:
            raise BatchStructureError(
                f"duplicate batch sequence {event.sequence}",
                "$.batches",
                {
                    "batch_id": event.batch_id,
                    "other_batch_id": seen_sequences[event.sequence],
                    "sequence": event.sequence,
                },
            )
        seen_sequences[event.sequence] = event.batch_id
    if not events:
        raise BatchStructureError("batch event stream is empty", "$.batches")
    return events


def _parse_event(
    raw: dict[str, Any],
    path: str,
    source_path: str,
    default_sequence: int,
) -> BatchEvent:
    batch_id = raw.get("batch_id") or raw.get("batch") or raw.get("id")
    if not isinstance(batch_id, str) or not batch_id.strip():
        raise BatchStructureError("batch event is missing batch_id", path)
    batch_id = batch_id.strip()
    sequence_value = raw.get("sequence", raw.get("seq"))
    if sequence_value is None:
        sequence_value = default_sequence
    try:
        sequence = int(sequence_value)
    except (TypeError, ValueError) as exc:
        raise BatchStructureError(
            f"batch sequence must be an integer, got {sequence_value!r}",
            f"{path}.sequence",
        ) from exc

    explicit_records_raw = raw.get("records", [])
    if explicit_records_raw is None:
        explicit_records_raw = []
    if not isinstance(explicit_records_raw, list):
        raise BatchStructureError(
            "records must be a list of survey record objects",
            f"{path}.records",
        )
    explicit_records = tuple(
        _parse_explicit_record(item, f"{path}.records[{index}]", batch_id)
        for index, item in enumerate(explicit_records_raw)
    )

    communities_raw = raw.get("communities")
    if communities_raw is None:
        communities_raw = sorted({record["community"] for record in explicit_records})
    if not isinstance(communities_raw, (list, tuple, set)):
        communities_raw = [communities_raw]
    communities: list[int] = []
    for index, item in enumerate(communities_raw):
        try:
            communities.append(int(item))
        except (TypeError, ValueError) as exc:
            raise BatchStructureError(
                f"community id must be an integer, got {item!r}",
                f"{path}.communities[{index}]",
            ) from exc
    if not communities:
        raise BatchStructureError(
            "batch event must cover at least one community",
            f"{path}.communities",
        )
    communities = sorted(set(communities))

    slots_raw = raw.get("time_slots")
    if slots_raw is None:
        slots_raw = raw.get("slots")
    if slots_raw is None:
        slots_raw = raw.get("partitions")
    if slots_raw is None:
        slots_raw = []
    if isinstance(slots_raw, dict):
        slots_raw = [slots_raw]
    if not isinstance(slots_raw, (list, tuple)):
        raise BatchStructureError(
            "time_slots must be a list of submit-time intervals",
            f"{path}.time_slots",
        )
    slots: list[TimeSlot] = []
    for index, item in enumerate(slots_raw):
        if not isinstance(item, dict):
            raise BatchStructureError(
                "time slot must be an object with start and end",
                f"{path}.time_slots[{index}]",
            )
        start = item.get("start", item.get("from"))
        end = item.get("end", item.get("to"))
        if not isinstance(start, str) or not isinstance(end, str) or not start or not end:
            raise BatchStructureError(
                "time slot must contain non-empty start and end strings",
                f"{path}.time_slots[{index}]",
            )
        start = start.strip()
        end = end.strip()
        if start > end:
            raise BatchStructureError(
                "time slot interval bounds are inverted",
                f"{path}.time_slots[{index}]",
                {"start": start, "end": end},
            )
        if start == end:
            raise BatchStructureError(
                "time slot interval is empty",
                f"{path}.time_slots[{index}]",
                {"start": start, "end": end},
            )
        slots.append(TimeSlot(start=start, end=end))
    if not slots:
        inferred = sorted(
            {
                (record["partition_time_start"], record["partition_time_end"])
                for record in explicit_records
            }
        )
        slots = [TimeSlot(start=start, end=end) for start, end in inferred]
    if not slots:
        raise BatchStructureError(
            "batch event must cover at least one submit-time partition",
            f"{path}.time_slots",
        )

    records_per_partition: int | None = None
    count_value = raw.get("records_per_partition", raw.get("record_count_per_partition"))
    if count_value is None:
        count_value = raw.get("records_per_slot")
    if count_value is not None:
        try:
            records_per_partition = int(count_value)
        except (TypeError, ValueError) as exc:
            raise BatchStructureError(
                f"records_per_partition must be an integer, got {count_value!r}",
                f"{path}.records_per_partition",
            ) from exc
        if records_per_partition < 0:
            raise BatchStructureError(
                "records_per_partition must not be negative",
                f"{path}.records_per_partition",
            )
    if explicit_records and records_per_partition is not None:
        raise BatchStructureError(
            "batch cannot specify both explicit records and records_per_partition",
            path,
        )

    return BatchEvent(
        batch_id=batch_id,
        sequence=sequence,
        communities=tuple(communities),
        time_slots=tuple(slots),
        records_per_partition=records_per_partition,
        explicit_records=explicit_records,
        source_path=source_path,
        raw=raw,
    )


def _parse_explicit_record(raw: dict[str, Any], path: str, batch_id: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise BatchStructureError("survey record must be an object", path)
    record_id = raw.get("record_id", raw.get("id"))
    if record_id is not None and not isinstance(record_id, str):
        raise BatchStructureError("record_id must be a string", f"{path}.record_id")
    community = raw.get("community")
    if community is None:
        community = raw.get("community_id")
    try:
        community_value = int(community)
    except (TypeError, ValueError) as exc:
        raise BatchStructureError(
            f"record community must be an integer, got {community!r}",
            f"{path}.community",
        ) from exc
    age_group = raw.get("age_group")
    if not isinstance(age_group, str) or not age_group.strip():
        raise BatchStructureError("record age_group must be a non-empty string", f"{path}.age_group")
    submit_batch = raw.get("submit_batch", batch_id)
    if not isinstance(submit_batch, str) or not submit_batch.strip():
        raise BatchStructureError(
            "record submit_batch must be a non-empty string",
            f"{path}.submit_batch",
        )
    submit_time = raw.get("submit_time")
    slot_start = raw.get("partition_time_start", raw.get("time_start"))
    slot_end = raw.get("partition_time_end", raw.get("time_end"))
    if not isinstance(submit_time, str) or not isinstance(slot_start, str) or not isinstance(slot_end, str):
        raise BatchStructureError(
            "record submit_time and partition interval must be strings",
            path,
        )
    score_value = raw.get("score", raw.get("value"))
    try:
        score = float(score_value)
    except (TypeError, ValueError) as exc:
        raise BatchStructureError(
            f"record score must be numeric, got {score_value!r}",
            f"{path}.score",
        ) from exc
    return {
        "record_id": record_id,
        "community": community_value,
        "age_group": age_group.strip(),
        "submit_batch": submit_batch.strip(),
        "submit_time": submit_time,
        "partition_time_start": slot_start,
        "partition_time_end": slot_end,
        "score": score,
    }


def generate_batch_records(
    event: BatchEvent,
    seed: int,
    table_name: str = "survey",
    age_groups: Sequence[str] = DEFAULT_AGE_GROUPS,
    score_mean: float = DEFAULT_SCORE_MEAN,
    score_stddev: float = DEFAULT_SCORE_STDDEV,
) -> list[dict[str, Any]]:
    if event.explicit_records:
        return [_complete_record(record, event, table_name) for record in event.explicit_records]

    master_seed = _derive_seed(seed, event.sequence, event.batch_id)
    rng = np.random.default_rng(master_seed)
    records: list[dict[str, Any]] = []
    age_probabilities = np.asarray(DEFAULT_AGE_PROBABILITIES, dtype=float)
    age_probabilities = age_probabilities / age_probabilities.sum()
    for community in event.communities:
        for slot in event.time_slots:
            if event.records_per_partition is None:
                count = int(rng.integers(18, 33))
            else:
                count = int(event.records_per_partition)
            if count == 0:
                continue
            ages = rng.choice(
                np.asarray(list(age_groups), dtype=object),
                size=count,
                p=age_probabilities,
            )
            scores = np.clip(
                rng.normal(loc=score_mean, scale=score_stddev, size=count),
                0.0,
                100.0,
            )
            for index in range(count):
                submit_time = _interpolate_time(
                    slot.start,
                    slot.end,
                    float(rng.random()),
                )
                records.append(
                    {
                        "record_id": f"{event.batch_id}:{community}:{slot.start}:{index}",
                        "table_name": table_name,
                        "community": community,
                        "age_group": str(ages[index]),
                        "submit_batch": event.batch_id,
                        "submit_time": submit_time,
                        "partition_time_start": slot.start,
                        "partition_time_end": slot.end,
                        "score": float(scores[index]),
                    }
                )
    return records


def _complete_record(record: dict[str, Any], event: BatchEvent, table_name: str) -> dict[str, Any]:
    completed = {
        "record_id": record.get("record_id")
        or f"{event.batch_id}:{record['community']}:{record['partition_time_start']}:"
        f"{stable_hash(record)[:12]}",
        "table_name": table_name,
        "community": int(record["community"]),
        "age_group": str(record["age_group"]),
        "submit_batch": str(record["submit_batch"]),
        "submit_time": str(record["submit_time"]),
        "partition_time_start": str(record["partition_time_start"]),
        "partition_time_end": str(record["partition_time_end"]),
        "score": float(record["score"]),
    }
    return completed


def records_to_partition_versions(
    records: Iterable[dict[str, Any]],
) -> dict[tuple[str, int, str, str], int]:
    versions: dict[tuple[str, int, str, str], int] = {}
    for record in records:
        key = (
            str(record["table_name"]),
            int(record["community"]),
            str(record["partition_time_start"]),
            str(record["partition_time_end"]),
        )
        versions[key] = versions.get(key, 0)
    return versions


def _derive_seed(seed: int, sequence: int, batch_id: str) -> int:
    digest = stable_hash({"seed": seed, "sequence": sequence, "batch_id": batch_id})
    return int(digest[:16], 16)


def _interpolate_time(start: str, end: str, fraction: float) -> str:
    start_dt = _parse_datetime(start)
    end_dt = _parse_datetime(end)
    if start_dt is None or end_dt is None or end_dt <= start_dt:
        offset = int(max(0.0, min(0.999999, fraction)) * 1_000_000)
        return f"{start}+{offset}us"
    span = end_dt - start_dt
    result = start_dt + span * fraction
    return result.isoformat(timespec="seconds")


def _parse_datetime(value: str) -> dt.datetime | None:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(text)
    except ValueError:
        return None


def event_public_view(event: BatchEvent) -> dict[str, Any]:
    return {
        "batch_id": event.batch_id,
        "sequence": event.sequence,
        "communities": list(event.communities),
        "time_slots": [slot.as_dict() for slot in event.time_slots],
        "covered_partitions": [
            {"community": community, "time_start": start, "time_end": end}
            for community, start, end in event.covered_partitions
        ],
        "signature": event.signature,
        "source_path": event.source_path,
    }


def event_signature_from_json(value: Any) -> str:
    return stable_hash(value)


def event_signature_payload(event: BatchEvent) -> dict[str, Any]:
    return {
        "batch_id": event.batch_id,
        "sequence": event.sequence,
        "communities": list(event.communities),
        "time_slots": [slot.as_dict() for slot in event.time_slots],
        "records_per_partition": event.records_per_partition,
        "explicit_records": list(event.explicit_records),
    }


def debug_event(event: BatchEvent) -> str:
    return canonical_json(event_public_view(event))
