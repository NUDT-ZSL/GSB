"""Small JSON and hashing helpers used by every audit stage."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def json_dumps(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    ) + "\n"


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_dumps(value), encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dotted_get(value: Any, path: str) -> Any:
    """Read a canonical dot path; integer path components index lists."""

    current = value
    if path == "":
        return current
    for part in path.split("."):
        if isinstance(current, list):
            current = current[int(part)]
        else:
            current = current[part]
    return current


def first_difference(left: Any, right: Any, path: str = "") -> dict[str, Any] | None:
    """Return the first structural/value difference using a stable walk."""

    if type(left) is not type(right) and not (
        isinstance(left, (int, float))
        and not isinstance(left, bool)
        and isinstance(right, (int, float))
        and not isinstance(right, bool)
    ):
        return {"path": path or "$", "left": left, "right": right}
    if isinstance(left, dict):
        if list(left.keys()) != list(right.keys()):
            left_keys = set(left)
            right_keys = set(right)
            if left_keys != right_keys:
                missing = sorted(left_keys ^ right_keys)
                return {
                    "path": path or "$",
                    "left": f"keys={sorted(left_keys)}",
                    "right": f"keys={sorted(right_keys)}",
                    "note": f"key difference: {missing}",
                }
        for key in left:
            child = f"{path}.{key}" if path else key
            diff = first_difference(left[key], right[key], child)
            if diff is not None:
                return diff
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return {
                "path": path or "$",
                "left": f"length={len(left)}",
                "right": f"length={len(right)}",
            }
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            child = f"{path}.{index}" if path else str(index)
            diff = first_difference(left_item, right_item, child)
            if diff is not None:
                return diff
        return None
    if isinstance(left, float):
        if abs(left - right) > 1e-12:
            return {"path": path or "$", "left": left, "right": right}
        return None
    if left != right:
        return {"path": path or "$", "left": left, "right": right}
    return None

