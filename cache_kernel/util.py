"""Small deterministic helpers used by every kernel module."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


def canonical_json(value: Any) -> str:
    """Return stable JSON with sorted object keys and no insignificant whitespace."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_canonical(value: Any) -> str:
    return sha256_text(canonical_json(value))


def short_hash(digest: str, length: int = 12) -> str:
    return digest[:length]


def write_json(path: str | os.PathLike[str], value: Any) -> Path:
    """Write pretty JSON deterministically with a trailing newline."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
    os.replace(tmp, target)
    return target


def read_json(path: str | os.PathLike[str]) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def stable_id(prefix: str, *parts: Any) -> str:
    return f"{prefix}-{short_hash(sha256_canonical(parts), 16)}"
