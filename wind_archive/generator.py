from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .errors import ArchiveError
from .layout import HASH_SPACE, build_partitions, bucket_for, partition_shard_index
from .model import FORMAT_IMAGE, FORMAT_QUERY, normalize_timestamp


@dataclass(frozen=True)
class GenerateConfig:
    seed: int
    blade_start: int
    blade_end: int
    point_start: str
    point_end: str
    time_start: str
    time_end: str
    versions: int
    tombstone_ratio: float
    shard_count: int
    unavailable_shards: tuple[str, ...] = ()
    unavailable_status: str = "timeout"
    unavailable_reason: str = "simulated shard timeout"


def parse_integer_range(text: str, field: str) -> tuple[int, int]:
    if not isinstance(text, str) or ":" not in text:
        raise ArchiveError(f"{field} must use START:END inclusive syntax")
    left, right = text.split(":", 1)
    try:
        start = int(left)
        end = int(right)
    except ValueError as exc:
        raise ArchiveError(f"{field} endpoints must be integers") from exc
    if end < start:
        raise ArchiveError(f"{field} END must be >= START")
    return start, end


_NUMERIC_NAME = re.compile(r"^(.+?)(\d+)$")


def expand_named_range(text: str, field: str) -> list[str]:
    if ":" not in text:
        raise ArchiveError(f"{field} must use START:END inclusive syntax")
    left, right = text.split(":", 1)
    if left == right:
        return [left]
    left_match = _NUMERIC_NAME.match(left)
    right_match = _NUMERIC_NAME.match(right)
    if left_match is None or right_match is None:
        raise ArchiveError(
            f"{field} endpoints must have a shared text prefix plus numeric suffix"
        )
    left_prefix, left_number = left_match.groups()
    right_prefix, right_number = right_match.groups()
    if left_prefix != right_prefix:
        raise ArchiveError(f"{field} endpoints must share a text prefix")
    start_number = int(left_number)
    end_number = int(right_number)
    if end_number < start_number:
        raise ArchiveError(f"{field} END must be >= START")
    width = max(len(left_number), len(right_number))
    return [
        f"{left_prefix}{number:0{width}d}"
        for number in range(start_number, end_number + 1)
    ]


def parse_named_span(text: str, field: str) -> tuple[str, str]:
    if not isinstance(text, str) or not text:
        raise ArchiveError(f"{field} must be a non-empty point name or range")
    if ":" not in text:
        return text, text
    expanded = expand_named_range(text, field)
    return expanded[0], expanded[-1]


def _parse_utc(text: str, field: str) -> datetime:
    normalized = normalize_timestamp(text, field)
    return datetime.fromisoformat(normalized.replace("Z", "+00:00"))


def _render_timestamp(value: datetime) -> str:
    rendered = value.astimezone(timezone.utc).isoformat()
    return rendered[:-6] + "Z" if rendered.endswith("+00:00") else rendered


def _tombstone_selection(count: int, ratio: float, rng: random.Random) -> set[int]:
    if ratio <= 0 or count == 0:
        return set()
    desired = int(round(count * ratio))
    desired = max(1, min(count, desired))
    return set(rng.sample(range(count), desired))


def generate_archive(config: GenerateConfig) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(config.seed, bool) or not isinstance(config.seed, int):
        raise ArchiveError("seed must be an integer")
    if config.blade_end < config.blade_start:
        raise ArchiveError("blade END must be >= START")
    if config.versions < 1:
        raise ArchiveError("versions must be >= 1")
    if not 0 <= config.tombstone_ratio <= 1:
        raise ArchiveError("tombstone ratio must be between 0 and 1")
    if config.shard_count < 1 or config.shard_count > HASH_SPACE:
        raise ArchiveError(f"shard count must be between 1 and {HASH_SPACE}")

    start_time = _parse_utc(config.time_start, "time_start")
    end_time = _parse_utc(config.time_end, "time_end")
    if end_time < start_time:
        raise ArchiveError("time END must be >= START")
    span_seconds = int((end_time - start_time).total_seconds())

    points = expand_named_range(
        f"{config.point_start}:{config.point_end}", "point_range"
    )
    partitions = build_partitions(config.shard_count)
    shard_ids = [f"shard-{index:02d}" for index in range(config.shard_count)]
    if config.unavailable_shards:
        unknown = sorted(set(config.unavailable_shards) - set(shard_ids))
        if unknown:
            raise ArchiveError(
                "unavailable shards do not exist: " + ", ".join(unknown)
            )

    rng = random.Random(config.seed)
    key_slots: list[dict[str, Any]] = []
    pair_serial = 0
    for blade_id in range(config.blade_start, config.blade_end + 1):
        for point in points:
            slot_count = 2 if pair_serial % 3 == 0 else 1
            for slot in range(slot_count):
                offset = rng.randrange(span_seconds + 1)
                collected = start_time + timedelta(seconds=offset)
                if slot == 1 and pair_serial % 3 == 0:
                    # Keep the second acquisition time distinct where possible.
                    collected += timedelta(seconds=1)
                    if collected > end_time:
                        collected = end_time
                key_slots.append(
                    {
                        "blade_id": blade_id,
                        "point": point,
                        "collected_at": _render_timestamp(collected),
                        "pair_serial": pair_serial,
                        "slot": slot,
                    }
                )
            pair_serial += 1

    tombstone_keys = _tombstone_selection(
        len(key_slots), config.tombstone_ratio, rng
    )
    tombstone_indexes = sorted(tombstone_keys)
    for ordinal, key_index in enumerate(tombstone_indexes):
        key_slots[key_index]["tombstone_scenario"] = (
            "effective" if ordinal % 2 == 0 else "ineffective"
        )
        if config.versions == 1:
            key_slots[key_index]["tombstone_scenario"] = "effective"

    shard_records: list[list[dict[str, Any]]] = [[] for _ in range(config.shard_count)]
    logical_time = 1000

    for key_serial, slot in enumerate(key_slots):
        canonical_bucket = bucket_for(slot["blade_id"], slot["point"])
        canonical_index = partition_shard_index(partitions, canonical_bucket)
        scenario = slot.get("tombstone_scenario")
        conflict_scenario = (
            scenario is None and config.versions > 1 and key_serial % 5 == 0
        )

        writer = f"writer-{slot['pair_serial'] % 3}"
        for version_index in range(config.versions):
            tombstone = False
            if conflict_scenario:
                node = f"{writer}-{'A' if version_index % 2 == 0 else 'B'}"
                vector = {node: 1 + version_index // 2}
            elif scenario == "effective":
                vector = {writer: version_index + 1}
                tombstone = version_index == config.versions - 1
            elif scenario == "ineffective":
                vector = {writer: version_index + 1}
                tombstone = version_index == 0
            else:
                vector = {writer: version_index + 1}

            shard_index = (canonical_index + version_index) % config.shard_count
            load_value = None if tombstone else round(rng.uniform(10.0, 1000.0), 3)
            record = {
                "blade_id": slot["blade_id"],
                "point": slot["point"],
                "collected_at": slot["collected_at"],
                "load_value": load_value,
                "version_vector": vector,
                "tombstone": tombstone,
                "logical_time": logical_time,
            }
            logical_time += 1

            # The canonical hash partition assigns this blade/point pair. Historical
            # replicas and superseded versions may still be physically present on
            # another shard, which is exactly the cross-shard ambiguity under test.
            shard_records[shard_index].append(record)

    for records in shard_records:
        records.sort(
            key=lambda record: (
                record["blade_id"],
                record["point"],
                record["collected_at"],
                record["logical_time"],
            )
        )

    metadata = {
        "generator": "wind-archive-generator/v1",
        "seed": config.seed,
        "blade_id_range": {
            "start": config.blade_start,
            "end": config.blade_end,
        },
        "point_range": {
            "start": config.point_start,
            "end": config.point_end,
            "expanded": points,
        },
        "time_range": {
            "start": config.time_start,
            "end": config.time_end,
        },
        "versions": config.versions,
        "tombstone_ratio": config.tombstone_ratio,
        "shard_count": config.shard_count,
        "cross_shard_versions": True,
    }
    image = {
        "format": FORMAT_IMAGE,
        "shard_count": config.shard_count,
        "metadata": metadata,
        "shards": [
            {
                "shard_id": shard_ids[index],
                "priority": index,
                "hash_partition": partitions[index],
                "records": shard_records[index],
            }
            for index in range(config.shard_count)
        ],
    }

    unavailable_entries = [
        {
            "shard_id": shard_id,
            "status": config.unavailable_status,
            "reason": config.unavailable_reason,
        }
        for shard_id in shard_ids
        if shard_id in set(config.unavailable_shards)
    ]
    query = {
        "format": FORMAT_QUERY,
        "blade_id_range": {
            "start": config.blade_start,
            "end": config.blade_end,
        },
        "time_range": {
            "start": _render_timestamp(start_time),
            "end": _render_timestamp(end_time),
        },
        "points": points,
        "unavailable_shards": unavailable_entries,
    }
    return image, query

