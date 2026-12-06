"""Small numeric and serialization helpers shared by the project."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

ZERO = Decimal("0")
ONE = Decimal("1")


class NumberParseError(ValueError):
    """Raised when a value cannot be represented as a finite Decimal."""


def as_decimal(value: Any, field: str = "value") -> Decimal:
    """Convert a JSON-ish scalar to a finite Decimal without binary-float drift."""
    if isinstance(value, bool):
        raise NumberParseError(f"{field} must be a number, not a boolean")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise NumberParseError(f"{field} must be a finite number")
        number = Decimal(str(value))
    elif isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation as exc:
            raise NumberParseError(f"{field} is not a valid decimal number") from exc
    else:
        raise NumberParseError(f"{field} must be a number")
    if not number.is_finite():
        raise NumberParseError(f"{field} must be a finite number")
    return number


def json_number(value: Decimal | int | float) -> int | float:
    """Return a compact JSON number while retaining exact integral values."""
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        value = Decimal(str(value))
    if value == 0:
        return 0
    if value.as_tuple().exponent >= 0 or value == value.to_integral_value():
        return int(value)
    return float(value)


def quantized_number(value: Decimal, places: int = 12) -> int | float:
    quantum = Decimal(1).scaleb(-places)
    value = value.quantize(quantum, rounding=ROUND_HALF_UP)
    return json_number(value)


def decimal_text(value: Decimal) -> str:
    """Canonical decimal text used for stable IDs and fingerprints."""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def json_default(value: Any) -> Any:
    if isinstance(value, Decimal):
        return json_number(value)
    if hasattr(value, "to_dict"):
        return value.to_dict()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=json_default,
    )


def safe_json_value(value: Any) -> Any:
    """Turn arbitrary input scalars into deterministic JSON-safe values."""
    if isinstance(value, Decimal):
        return json_number(value)
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return str(value)
        return value
    if isinstance(value, dict):
        return {str(k): safe_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [safe_json_value(v) for v in value]
    return str(value)


def reason_text(code: str | None) -> str | None:
    reasons = {
        "COST_OVERFLOW_DEFERRED": "成本超限顺延：保留该作业会使所属批次填充成本超过上限。",
        "PRIORITY_EVICTION": "优先级挤出：更高优先级作业占用了当前成本额度或成员容量。",
        "CAPACITY_SHORTAGE": "容量不足：候选批超过成员容量，已按到达先后切分子批。",
        "WINDOW_CLOSED": "批窗关闭：排空窗口结束时该作业仍未能在有效批窗内安排。",
    }
    return reasons.get(code)


def ratio(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator == 0:
        return ZERO
    return numerator / denominator

