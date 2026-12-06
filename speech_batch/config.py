"""Configuration parsing and validation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping

from .util import NumberParseError, as_decimal, json_number


class ConfigError(ValueError):
    """A fatal configuration error with a stable business error code."""

    def __init__(self, error_code: str, field: str, value: Any, message: str):
        super().__init__(message)
        self.error_code = error_code
        self.field = field
        self.value = value
        self.message = message

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": "ERROR",
            "stage": "config",
            "error_code": self.error_code,
            "field": self.field,
            "value": self.value,
            "message": self.message,
        }


@dataclass(frozen=True)
class SchedulerConfig:
    window_length: Decimal
    cost_unit_price: Decimal
    cost_limit: Decimal
    capacity: int = 4
    cost_tolerance: Decimal = Decimal("0.000001")
    drain_windows: int = 2
    max_split_children: int = 2

    def with_overrides(self, **overrides: Any) -> "SchedulerConfig":
        values = self.to_dict()
        values.update(overrides)
        return build_config(values)

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_length": json_number(self.window_length),
            "cost_unit_price": json_number(self.cost_unit_price),
            "cost_limit": json_number(self.cost_limit),
            "capacity": self.capacity,
            "cost_tolerance": json_number(self.cost_tolerance),
            "drain_windows": self.drain_windows,
            "max_split_children": self.max_split_children,
        }


_INT_FIELDS = {"capacity", "drain_windows", "max_split_children"}


def _parse_int(value: Any, field: str) -> int:
    number = as_decimal(value, field)
    if number != number.to_integral_value():
        raise ConfigError("E_CONFIG_NOT_INTEGER", field, value, f"{field} 必须是整数")
    return int(number)


def build_config(values: Mapping[str, Any]) -> SchedulerConfig:
    window_raw = values.get("window_length")
    try:
        window_length = as_decimal(window_raw, "window_length")
    except NumberParseError as exc:
        raise ConfigError("E_WINDOW_LENGTH_INVALID", "window_length", window_raw, str(exc)) from exc
    if window_length == 0:
        raise ConfigError("E_WINDOW_LENGTH_ZERO", "window_length", json_number(window_length), "批窗长度不能为零")
    if window_length < 0:
        raise ConfigError(
            "E_WINDOW_LENGTH_NEGATIVE",
            "window_length",
            json_number(window_length),
            "批窗长度不能为负值",
        )

    price_raw = values.get("cost_unit_price", 1)
    try:
        unit_price = as_decimal(price_raw, "cost_unit_price")
    except NumberParseError as exc:
        raise ConfigError("E_COST_UNIT_PRICE_INVALID", "cost_unit_price", price_raw, str(exc)) from exc
    if unit_price < 0:
        raise ConfigError(
            "E_COST_UNIT_PRICE_NEGATIVE",
            "cost_unit_price",
            json_number(unit_price),
            "成本单价不能为负值",
        )

    limit_raw = values.get("cost_limit")
    try:
        cost_limit = as_decimal(limit_raw, "cost_limit")
    except NumberParseError as exc:
        raise ConfigError("E_COST_LIMIT_INVALID", "cost_limit", limit_raw, str(exc)) from exc
    if cost_limit < 0:
        raise ConfigError(
            "E_COST_LIMIT_NEGATIVE",
            "cost_limit",
            json_number(cost_limit),
            "成本上限不能为负值",
        )

    capacity_raw = values.get("capacity", 4)
    try:
        capacity = _parse_int(capacity_raw, "capacity")
    except NumberParseError as exc:
        raise ConfigError("E_CAPACITY_INVALID", "capacity", capacity_raw, str(exc)) from exc
    if capacity <= 0:
        raise ConfigError("E_CAPACITY_ZERO", "capacity", capacity, "批容量必须大于零")

    tolerance_raw = values.get("cost_tolerance", "0.000001")
    try:
        tolerance = as_decimal(tolerance_raw, "cost_tolerance")
    except NumberParseError as exc:
        raise ConfigError("E_COST_TOLERANCE_INVALID", "cost_tolerance", tolerance_raw, str(exc)) from exc
    if tolerance < 0:
        raise ConfigError(
            "E_COST_TOLERANCE_NEGATIVE",
            "cost_tolerance",
            json_number(tolerance),
            "成本守恒容差不能为负值",
        )

    drain_raw = values.get("drain_windows", 2)
    try:
        drain_windows = _parse_int(drain_raw, "drain_windows")
    except NumberParseError as exc:
        raise ConfigError("E_DRAIN_WINDOWS_INVALID", "drain_windows", drain_raw, str(exc)) from exc
    if drain_windows < 0:
        raise ConfigError(
            "E_DRAIN_WINDOWS_NEGATIVE",
            "drain_windows",
            drain_windows,
            "排空窗口数不能为负值",
        )

    children_raw = values.get("max_split_children", 2)
    try:
        max_split_children = _parse_int(children_raw, "max_split_children")
    except NumberParseError as exc:
        raise ConfigError(
            "E_MAX_SPLIT_CHILDREN_INVALID",
            "max_split_children",
            children_raw,
            str(exc),
        ) from exc
    if max_split_children <= 0:
        raise ConfigError(
            "E_MAX_SPLIT_CHILDREN_ZERO",
            "max_split_children",
            max_split_children,
            "单候选批最大拆分子批数必须大于零",
        )

    return SchedulerConfig(
        window_length=window_length,
        cost_unit_price=unit_price,
        cost_limit=cost_limit,
        capacity=capacity,
        cost_tolerance=tolerance,
        drain_windows=drain_windows,
        max_split_children=max_split_children,
    )

