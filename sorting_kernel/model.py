"""Core normalized models and exact time helpers."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable


def fraction(value: Any, field_name: str = "time") -> Fraction:
    """Convert JSON/CLI numeric values to an exact rational logical time."""
    if value is None:
        raise ValueError(f"{field_name} 不能为空")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 不能是布尔值")
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{field_name} 必须是有限数值")
        return Fraction(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{field_name} 不能为空")
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"{field_name} 不是合法逻辑时刻: {value!r}") from exc
    raise ValueError(f"{field_name} 类型不支持: {type(value).__name__}")


def positive_fraction(value: Any, field_name: str) -> Fraction:
    result = fraction(value, field_name)
    if result <= 0:
        raise ValueError(f"{field_name} 必须为正数")
    return result


def positive_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} 必须是正整数")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float) and value.is_integer():
        result = int(value)
    elif isinstance(value, str) and value.strip().lstrip("+").isdigit():
        result = int(value.strip())
    else:
        raise ValueError(f"{field_name} 必须是正整数")
    if result <= 0:
        raise ValueError(f"{field_name} 必须为正数")
    return result


def format_time(value: Fraction | float | int | None) -> str | None:
    """Render exact rational times compactly for terminal reports."""
    if value is None:
        return None
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return str(value.numerator)
        return f"{value.numerator}/{value.denominator}"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


def json_default(value: Any) -> Any:
    if isinstance(value, Fraction):
        if value.denominator == 1:
            return value.numerator
        return float(value)
    if hasattr(value, "to_json"):
        return value.to_json()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def json_dumps(value: Any, *, indent: int = 2) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        indent=indent,
        default=json_default,
        allow_nan=False,
    )


@dataclass(frozen=True)
class Edge:
    id: str
    source: str
    target: str
    length: Fraction
    speed: Fraction
    capacity: int
    name: str = ""

    @property
    def travel_time(self) -> Fraction:
        return self.length / self.speed

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "from": self.source,
            "to": self.target,
            "length": self.length,
            "speed": self.speed,
            "capacity": self.capacity,
            "name": self.name,
            "travel_time": self.travel_time,
        }


@dataclass
class Device:
    id: str
    node_id: str
    rate: Fraction
    capacity: int = 8
    priority: int = 1
    queue_mode: str = "priority"
    name: str = ""

    @property
    def service_time(self) -> Fraction:
        return 1 / self.rate

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "node": self.node_id,
            "rate": self.rate,
            "service_time": self.service_time,
            "capacity": self.capacity,
            "priority": self.priority,
            "queue_mode": self.queue_mode,
            "name": self.name,
        }


@dataclass
class Node:
    id: str
    name: str = ""
    kind: str = "junction"
    device: Device | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "device": self.device.to_dict() if self.device else None,
        }


@dataclass
class Package:
    id: str
    release_time: Fraction
    origin: str
    destination: str
    priority: int = 3
    deadline: Fraction | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "arrival_time": self.release_time,
            "origin": self.origin,
            "destination": self.destination,
            "priority": self.priority,
            "deadline": self.deadline,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class MaintenanceEvent:
    id: str
    type: str
    device_id: str
    start: Fraction
    end: Fraction
    reason: str = ""

    @property
    def duration(self) -> Fraction:
        return self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": self.type,
            "device_id": self.device_id,
            "start": self.start,
            "end": self.end,
            "duration": self.duration,
            "reason": self.reason,
        }


@dataclass
class Scenario:
    name: str
    nodes: dict[str, Node]
    edges: dict[str, Edge]
    packages: list[Package]
    events: list[MaintenanceEvent]
    seed: int | None = None
    truth: dict[str, Any] | None = None
    source_path: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def edge_list(self) -> list[Edge]:
        return list(self.edges.values())

    def device_list(self) -> list[Device]:
        return [node.device for node in self.nodes.values() if node.device is not None]

    def device_by_id(self, device_id: str) -> Device | None:
        for node in self.nodes.values():
            if node.device is not None and node.device.id == device_id:
                return node.device
        return None

    def device_for_node(self, node_id: str) -> Device | None:
        node = self.nodes.get(node_id)
        return node.device if node else None

    def to_dict(self, *, include_truth: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "seed": self.seed,
            "nodes": [node.to_dict() for node in self.nodes.values()],
            "edges": [edge.to_dict() for edge in self.edges.values()],
            "packages": [package.to_dict() for package in self.packages],
            "events": [event.to_dict() for event in self.events],
        }
        if include_truth and self.truth is not None:
            data["truth"] = self.truth
        return data


def index_pairs(items: Iterable[Any]) -> dict[str, int]:
    return {str(item.get("id")): index for index, item in enumerate(items, start=1)}
