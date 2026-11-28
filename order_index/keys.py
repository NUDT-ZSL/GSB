from __future__ import annotations

import hashlib
import json
from typing import Any, Sequence

from .config import IndexDefinition


def canonical_key(key: Sequence[Any], definition: IndexDefinition) -> str:
    normalized: list[Any] = []
    for value, column in zip(key, definition.key_columns):
        if isinstance(value, str):
            if column.collation == "NOCASE":
                value = value.lower()
            elif column.collation == "RTRIM":
                value = value.rstrip(" ")
        normalized.append(value)
    return json.dumps(normalized, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def display_key(key: Sequence[Any]) -> str:
    return json.dumps(list(key), ensure_ascii=False, separators=(",", ":"))


def partition_for_key(key: Sequence[Any], definition: IndexDefinition) -> int:
    payload = canonical_key(key, definition).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") % definition.partition_count


def parse_key_json(payload: str) -> list[Any]:
    value = json.loads(payload)
    if not isinstance(value, list):
        raise ValueError("key JSON must contain an array")
    return value


def key_matches_sql(key: Sequence[Any], definition: IndexDefinition) -> tuple[str, list[Any]]:
    conditions: list[str] = []
    parameters: list[Any] = []
    for position, (value, column) in enumerate(zip(key, definition.key_columns)):
        conditions.append(f'"k{position}" = ? COLLATE {column.collation}')
        parameters.append(value)
    return " AND ".join(conditions), parameters
