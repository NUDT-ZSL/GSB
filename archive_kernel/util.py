from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_bytes(value: Any) -> bytes:
    return canonical_json(value).encode("utf-8")


def row_bytes(value: Any) -> int:
    return len(canonical_bytes(value))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_bytes(canonical_bytes(value))


def stable_hash_int(namespace: str, value: Any, digest_bytes: int = 8) -> int:
    payload = canonical_bytes([namespace, value])
    digest = hashlib.sha256(payload).digest()
    if digest_bytes < 1 or digest_bytes > len(digest):
        raise ValueError("digest_bytes must be between 1 and 32")
    return int.from_bytes(digest[:digest_bytes], "big")


def read_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(
            value,
            handle,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        handle.write("\n")
    os.replace(temporary, target)


def write_jsonl(path: str | os.PathLike[str], rows: Iterable[Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(canonical_json(row))
            handle.write("\n")
    os.replace(temporary, target)


def group_token(values: list[Any]) -> str:
    return canonical_json(values)


def group_dict(group_names: list[str], values: list[Any]) -> dict[str, Any]:
    return dict(zip(group_names, values))


def sort_groups(groups: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [groups[token]["group"] | groups[token].get("metrics", {}) for token in sorted(groups)]


def ensure_directory(path: str | os.PathLike[str]) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target
