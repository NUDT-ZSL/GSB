"""Small deterministic helpers shared by the kernel."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any


def deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def rounded(value: float, digits: int = 6) -> float:
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def vector_length_xy(values: list[int] | tuple[int, int]) -> float:
    return math.hypot(float(values[0]), float(values[1]))


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


def first_difference(left: Any, right: Any, path: str = "$") -> list[dict[str, Any]]:
    """Return a deterministic, field-level structural diff."""
    differences: list[dict[str, Any]] = []
    _diff(left, right, path, differences)
    return differences


def _diff(left: Any, right: Any, path: str, output: list[dict[str, Any]]) -> None:
    if type(left) is not type(right):
        output.append({"path": path, "left": left, "right": right})
        return
    if isinstance(left, dict):
        for key in sorted(set(left) | set(right)):
            child = f"{path}.{key}"
            if key not in left:
                output.append({"path": child, "left": None, "right": right[key]})
            elif key not in right:
                output.append({"path": child, "left": left[key], "right": None})
            else:
                _diff(left[key], right[key], child, output)
        return
    if isinstance(left, list):
        if len(left) != len(right):
            output.append({"path": path + ".length", "left": len(left), "right": len(right)})
        for index, (a, b) in enumerate(zip(left, right)):
            _diff(a, b, f"{path}[{index}]", output)
        return
    if isinstance(left, float) and isinstance(right, float):
        if not math.isclose(left, right, rel_tol=0.0, abs_tol=1e-9):
            output.append({"path": path, "left": left, "right": right})
        return
    if left != right:
        output.append({"path": path, "left": left, "right": right})
