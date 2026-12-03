"""Data structures shared by extraction, generation, rendering and reports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass(frozen=True)
class Interval:
    min: float
    max: float
    unit: str = "m"

    def __post_init__(self) -> None:
        if self.min > self.max:
            raise ValueError(f"interval min {self.min} is greater than max {self.max}")

    @property
    def width(self) -> float:
        return self.max - self.min

    @property
    def is_point(self) -> bool:
        return abs(self.max - self.min) <= 1e-12

    def contains(self, value: float, tol: float = 1e-9) -> bool:
        return self.min - tol <= value <= self.max + tol

    def to_dict(self) -> dict[str, Any]:
        return {"min": _round(self.min), "max": _round(self.max), "unit": self.unit}

    @classmethod
    def from_value(cls, value: Any) -> "Interval":
        if isinstance(value, Interval):
            return value
        if isinstance(value, dict):
            return cls(float(value["min"]), float(value["max"]), str(value.get("unit", "m")))
        if isinstance(value, (int, float)):
            return cls(float(value), float(value), "m")
        if isinstance(value, (list, tuple)) and len(value) == 2:
            return cls(float(value[0]), float(value[1]), "m")
        raise TypeError(f"cannot convert {value!r} to Interval")


@dataclass(frozen=True)
class Observation:
    entry_id: str
    fragment_id: str
    text: str
    value: Any

    def to_dict(self) -> dict[str, Any]:
        value = self.value
        if isinstance(value, Interval):
            value = value.to_dict()
        return {
            "entry_id": self.entry_id,
            "fragment_id": self.fragment_id,
            "text": self.text,
            "value": value,
        }


@dataclass
class Element:
    element_id: str
    kind: str
    street_id: str
    side: str
    observations: dict[str, list[Observation]] = field(default_factory=dict)
    effective: dict[str, Any] = field(default_factory=dict)
    materials: list[str] = field(default_factory=list)
    material_missing: bool = False
    features: list[str] = field(default_factory=list)
    source_fragments: list[dict[str, Any]] = field(default_factory=list)
    conflict_ids: list[str] = field(default_factory=list)
    ambiguity_ids: list[str] = field(default_factory=list)
    selection_records: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_observation(self, parameter: str, observation: Observation) -> None:
        self.observations.setdefault(parameter, []).append(observation)
        if not any(f["fragment_id"] == observation.fragment_id for f in self.source_fragments):
            self.source_fragments.append(
                {
                    "fragment_id": observation.fragment_id,
                    "entry_id": observation.entry_id,
                    "text": observation.text,
                }
            )

    def interval(self, parameter: str) -> Interval | None:
        value = self.effective.get(parameter)
        if value is None:
            return None
        return Interval.from_value(value)

    def to_dict(self) -> dict[str, Any]:
        effective: dict[str, Any] = {}
        for key, value in self.effective.items():
            effective[key] = value.to_dict() if isinstance(value, Interval) else value
        return {
            "element_id": self.element_id,
            "kind": self.kind,
            "street_id": self.street_id,
            "side": self.side,
            "geometry": effective,
            "observations": {
                key: [observation.to_dict() for observation in values]
                for key, values in sorted(self.observations.items())
            },
            "materials": list(self.materials),
            "material_missing": self.material_missing,
            "features": list(self.features),
            "source_fragments": list(self.source_fragments),
            "conflict_ids": list(self.conflict_ids),
            "ambiguity_ids": list(self.ambiguity_ids),
            "selection_records": dict(self.selection_records),
        }


@dataclass
class Street:
    street_id: str
    axis: str
    axis_label: str
    observations: dict[str, list[Observation]] = field(default_factory=dict)
    effective: dict[str, Any] = field(default_factory=dict)
    source_fragments: list[dict[str, Any]] = field(default_factory=list)
    conflict_ids: list[str] = field(default_factory=list)
    ambiguity_ids: list[str] = field(default_factory=list)
    selection_records: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_observation(self, parameter: str, observation: Observation) -> None:
        self.observations.setdefault(parameter, []).append(observation)

    def interval(self, parameter: str) -> Interval | None:
        value = self.effective.get(parameter)
        if value is None:
            return None
        return Interval.from_value(value)

    def to_dict(self) -> dict[str, Any]:
        effective: dict[str, Any] = {}
        for key, value in self.effective.items():
            effective[key] = value.to_dict() if isinstance(value, Interval) else value
        return {
            "street_id": self.street_id,
            "axis": self.effective.get("axis", self.axis),
            "axis_label": self.effective.get("axis_label", self.axis_label),
            "geometry": effective,
            "observations": {
                key: [observation.to_dict() for observation in values]
                for key, values in sorted(self.observations.items())
            },
            "source_fragments": list(self.source_fragments),
            "conflict_ids": list(self.conflict_ids),
            "ambiguity_ids": list(self.ambiguity_ids),
            "selection_records": dict(self.selection_records),
        }


@dataclass
class Conflict:
    conflict_id: str
    element_id: str
    parameter: str
    variants: list[dict[str, Any]]
    selected_variant_id: str | None = None
    selected_value: Any = None
    selected_interval: Interval | None = None
    kind: str = "parameter_interval"
    explanation: str = ""

    def to_dict(self) -> dict[str, Any]:
        selected_value = self.selected_value
        if isinstance(selected_value, Interval):
            selected_value = selected_value.to_dict()
        return {
            "conflict_id": self.conflict_id,
            "element_id": self.element_id,
            "parameter": self.parameter,
            "kind": self.kind,
            "variants": self.variants,
            "selected_variant_id": self.selected_variant_id,
            "selected_value": selected_value,
            "selected_interval": self.selected_interval.to_dict() if self.selected_interval else None,
            "explanation": self.explanation,
        }


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))


def interval_midpoint(interval: Interval) -> float:
    return (interval.min + interval.max) / 2.0


def iter_material_ids(palette: dict[str, dict[str, Any]]) -> Iterable[tuple[str, int]]:
    for name, info in palette.items():
        yield name, int(info["id"])

