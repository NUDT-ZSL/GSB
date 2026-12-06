"""Small deterministic helpers shared by the arbitration kernel."""

from __future__ import annotations

import hashlib
import json
from typing import Any


ERROR_KEY_INVALID = "E_KEY_INVALID"


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def digest_of(value: Any, prefix: str = "sha256:") -> str:
    return prefix + sha256_text(canonical_json(value))


def as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value != 0
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on", "t", "y"}:
            return True
        if lowered in {"0", "false", "no", "off", "f", "n", ""}:
            return False
    return default


def first_value(record: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in record:
            return record[key]
    return default


def make_version_id(
    segment_id: str,
    epoch_id: str,
    object_key: str,
    term: int,
    commit_seq: int,
    tombstone: bool,
    content_digest: str | None,
    parent_version: str | None,
) -> str:
    """Return a stable, readable version identifier.

    The short hash binds all identity fields, including the parent pointer.
    Callers must use the exact same tuple while validating parent references.
    """

    identity = {
        "segment_id": segment_id,
        "epoch_id": epoch_id,
        "object_key": object_key,
        "term": term,
        "commit_seq": commit_seq,
        "tombstone": bool(tombstone),
        "content_digest": None if tombstone else content_digest,
        "parent_version": parent_version,
    }
    short = sha256_text(canonical_json(identity))[:12]
    marker = "T" if tombstone else "D"
    digest_label = "nil" if tombstone else (content_digest or "nil")
    return f"v:{term}:{commit_seq}:{marker}:{digest_label}:{short}"


def majority_size(replica_count: int) -> int:
    return replica_count // 2 + 1


def stable_sort_key(values: list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    return tuple(sorted(values or ()))


def public_record(record: dict[str, Any]) -> dict[str, Any]:
    """Strip internal keys before emitting an input record."""

    return {key: value for key, value in record.items() if not key.startswith("_")}

