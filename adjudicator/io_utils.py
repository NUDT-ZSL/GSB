"""Small deterministic JSON/JSONL and filesystem helpers."""

from __future__ import annotations

import json
import os
from typing import Any, Iterator


def ensure_directory(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def relative_posix(root: str, path: str) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def write_json(path: str, value: Any) -> int:
    data = json.dumps(
        value, ensure_ascii=False, sort_keys=True, indent=2
    ).encode("utf-8") + b"\n"
    with open(path, "wb") as handle:
        handle.write(data)
    return len(data)


def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def json_line(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )


def write_jsonl(path: str, values) -> tuple[int, int]:
    count = 0
    byte_count = 0
    with open(path, "wb") as handle:
        for value in values:
            line = json_line(value)
            handle.write(line)
            count += 1
            byte_count += len(line)
    return count, byte_count


def iter_jsonl(path: str) -> Iterator[Any]:
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)
