from __future__ import annotations

import hashlib
from typing import Any, Iterable

from .errors import ArchiveError


HASH_SPACE = 4096
HASH_ALGORITHM = "sha256"
HASH_DOMAIN = "blade_id:point"
HASH_SEPARATOR = "\x1f"


def bucket_for(blade_id: int, point: str) -> int:
    material = f"{blade_id}{HASH_SEPARATOR}{point}".encode("utf-8")
    digest = hashlib.sha256(material).hexdigest()
    return int(digest[:8], 16) % HASH_SPACE


def build_partitions(shard_count: int) -> list[dict[str, Any]]:
    if isinstance(shard_count, bool) or not isinstance(shard_count, int):
        raise ArchiveError("shard_count must be an integer")
    if shard_count < 1 or shard_count > HASH_SPACE:
        raise ArchiveError(f"shard_count must be between 1 and {HASH_SPACE}")
    partitions: list[dict[str, Any]] = []
    for index in range(shard_count):
        start = index * HASH_SPACE // shard_count
        end = (index + 1) * HASH_SPACE // shard_count
        partitions.append(
            {
                "algorithm": HASH_ALGORITHM,
                "domain": HASH_DOMAIN,
                "separator": "U+001F",
                "space": HASH_SPACE,
                "start": start,
                "end": end,
                "end_inclusive": False,
            }
        )
    return partitions


def validate_partition(partition: Any, shard_id: str) -> dict[str, Any]:
    if not isinstance(partition, dict):
        raise ArchiveError(f"shard {shard_id} requires a hash_partition object")
    required = ("algorithm", "domain", "space", "start", "end")
    for field in required:
        if field not in partition:
            raise ArchiveError(f"shard {shard_id} hash_partition missing {field!r}")
    if partition["algorithm"] != HASH_ALGORITHM:
        raise ArchiveError(f"shard {shard_id} supports only sha256 partitions")
    if partition["domain"] != HASH_DOMAIN:
        raise ArchiveError(
            f"shard {shard_id} hash partition domain must be {HASH_DOMAIN!r}"
        )
    if partition["space"] != HASH_SPACE:
        raise ArchiveError(
            f"shard {shard_id} hash partition space must be {HASH_SPACE}"
        )
    for field in ("start", "end"):
        value = partition[field]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ArchiveError(
                f"shard {shard_id} hash_partition.{field} must be an integer"
            )
    if not 0 <= partition["start"] < partition["end"] <= HASH_SPACE:
        raise ArchiveError(f"shard {shard_id} has an invalid hash partition")
    if partition.get("end_inclusive", False) is not False:
        raise ArchiveError("hash partitions use half-open [start, end) intervals")
    return {
        "algorithm": HASH_ALGORITHM,
        "domain": HASH_DOMAIN,
        "separator": "U+001F",
        "space": HASH_SPACE,
        "start": partition["start"],
        "end": partition["end"],
        "end_inclusive": False,
    }


def partition_shard_index(partitions: Iterable[dict[str, Any]], bucket: int) -> int:
    for index, partition in enumerate(partitions):
        if partition["start"] <= bucket < partition["end"]:
            return index
    raise ArchiveError(f"hash bucket {bucket} is not covered by any shard")

