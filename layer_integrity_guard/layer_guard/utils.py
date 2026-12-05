from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: str | Path, payload: Any) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return output


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


VOLATILE_KEYS = {
    "generated_at",
    "report_id",
    "elapsed_ms",
    "check_elapsed_ms",
    "wall_elapsed_ms",
    "verification_elapsed_ms",
    "layer_check_time_sum_ms",
}


def canonicalize_for_compare(value: Any) -> Any:
    """Remove wall-clock fields so deterministic business results are compared."""
    if isinstance(value, dict):
        return {
            key: canonicalize_for_compare(child)
            for key, child in value.items()
            if key not in VOLATILE_KEYS and not key.endswith("_elapsed_ms")
        }
    if isinstance(value, list):
        return [canonicalize_for_compare(item) for item in value]
    return value


def diff_values(expected: Any, actual: Any, path: str = "$") -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    if type(expected) is not type(actual):
        differences.append(
            {"path": path, "kind": "TYPE_MISMATCH", "expected": expected, "actual": actual}
        )
        return differences
    if isinstance(expected, dict):
        keys = sorted(set(expected) | set(actual))
        for key in keys:
            child_path = f"{path}.{key}"
            if key not in expected:
                differences.append(
                    {"path": child_path, "kind": "UNEXPECTED_ACTUAL_KEY", "actual": actual[key]}
                )
            elif key not in actual:
                differences.append(
                    {"path": child_path, "kind": "MISSING_ACTUAL_KEY", "expected": expected[key]}
                )
            else:
                differences.extend(diff_values(expected[key], actual[key], child_path))
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": path,
                    "kind": "LENGTH_MISMATCH",
                    "expected_length": len(expected),
                    "actual_length": len(actual),
                }
            )
        for index, (left, right) in enumerate(zip(expected, actual)):
            differences.extend(diff_values(left, right, f"{path}[{index}]"))
    elif expected != actual:
        differences.append(
            {"path": path, "kind": "VALUE_MISMATCH", "expected": expected, "actual": actual}
        )
    return differences
