from __future__ import annotations

import math
from typing import Any

from .errors import KernelError


NORMALIZATION_RULES: dict[str, str] = {
    "year": (
        "null/blank -> UNKNOWN_YEAR; integer or integer-like string -> canonical decimal "
        "without leading zeros; other values -> INVALID_YEAR"
    ),
    "retention": (
        "null/blank -> UNKNOWN_RETENTION; 30 and '30' and '30年' -> '30年'; "
        "'永久' is preserved; other values -> 'OTHER:<trimmed text>'"
    ),
}


def normalize_group_value(rule: str | None, value: Any) -> Any:
    if rule is None:
        return value
    if rule == "year":
        if value is None:
            return "UNKNOWN_YEAR"
        if isinstance(value, bool):
            return "INVALID_YEAR"
        if isinstance(value, int):
            return str(value)
        if isinstance(value, float):
            if value.is_integer():
                return str(int(value))
            return "INVALID_YEAR"
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return "UNKNOWN_YEAR"
            if text.isdigit():
                return str(int(text))
            return "INVALID_YEAR"
        return "INVALID_YEAR"
    if rule == "retention":
        if value is None:
            return "UNKNOWN_RETENTION"
        if isinstance(value, bool):
            return "OTHER:true" if value else "OTHER:false"
        if isinstance(value, int):
            return f"{value}年"
        if isinstance(value, float):
            if value.is_integer():
                return f"{int(value)}年"
            return "OTHER:" + str(value)
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return "UNKNOWN_RETENTION"
            if text == "永久":
                return text
            digits = text[:-1] if text.endswith("年") else text
            if digits.isdigit():
                return f"{int(digits)}年"
            return f"OTHER:{text}"
        return f"OTHER:{str(value)}"
    raise ValueError(f"unknown normalization rule: {rule}")


def numeric_value(value: Any, *, query: str, field: str) -> int | float:
    if value is None:
        return 0
    if isinstance(value, bool):
        raise KernelError(
            "E_AGG_VALUE",
            f"cannot sum boolean value {value!r}",
            query=query,
            field=field,
        )
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise KernelError(
                "E_AGG_VALUE",
                f"cannot sum non-finite value {value!r}",
                query=query,
                field=field,
            )
        return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                number = float(text)
            except ValueError as exc:
                raise KernelError(
                    "E_AGG_VALUE",
                    f"cannot sum non-numeric value {value!r}",
                    query=query,
                    field=field,
                ) from exc
            if not math.isfinite(number):
                raise KernelError(
                    "E_AGG_VALUE",
                    f"cannot sum non-finite value {value!r}",
                    query=query,
                    field=field,
                )
            return number
    raise KernelError(
        "E_AGG_VALUE",
        f"cannot sum value of type {type(value).__name__}",
        query=query,
        field=field,
    )
