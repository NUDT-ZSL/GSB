"""Small deterministic helpers shared by the planner modules."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def clone(value: Any) -> Any:
    return copy.deepcopy(value)


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def as_number(value: Any) -> float | None:
    if not is_number(value):
        return None
    return float(value)


def clean_number(value: float | int) -> float | int:
    """Return ints for integral values so JSON stays stable and readable."""
    if isinstance(value, bool):
        raise TypeError("boolean is not a numeric measurement")
    rounded = round(float(value), 6)
    if rounded == 0:
        rounded = 0.0
    if rounded.is_integer():
        return int(rounded)
    return rounded


def round6(value: float) -> float | int:
    return clean_number(value)


def safe_mean(values: Iterable[float]) -> float:
    values = list(values)
    if not values:
        raise ValueError("cannot average an empty sequence")
    return math.fsum(values) / len(values)


def ratio(numerator: float, denominator: float, default: float = 0.0) -> float:
    if denominator <= 0:
        return default
    return numerator / denominator


def deep_merge(base: Any, override: Any) -> Any:
    """Merge dictionaries recursively; non-dict values from ``override`` win."""
    if isinstance(base, dict) and isinstance(override, dict):
        merged = clone(base)
        for key, value in override.items():
            if key in merged:
                merged[key] = deep_merge(merged[key], value)
            else:
                merged[key] = clone(value)
        return merged
    return clone(override)


def first_value(mapping: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return default


def sorted_unique(values: Iterable[Any], key=None) -> list[Any]:
    if key is None:
        key = lambda item: (type(item).__name__, item)
    return sorted(set(values), key=key)


def public_raw(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Return a copy of a raw record without internal keys beginning with '_'."""
    if not raw:
        return {}
    return {key: clone(value) for key, value in raw.items() if not key.startswith("_")}
