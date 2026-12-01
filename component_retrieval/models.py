"""Typed records used by the retrieval pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


REQUIRED_COMPONENT_FIELDS = (
    "component_id",
    "name",
    "description",
    "tags",
    "thumbnail",
    "layout_path",
    "attributes",
)


@dataclass(frozen=True)
class LayoutElement:
    role: str
    bbox: tuple[float, float, float, float]

    @property
    def area(self) -> float:
        return self.bbox[2] * self.bbox[3]

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "bbox": list(self.bbox), "area": self.area}


@dataclass(frozen=True)
class LayoutRecord:
    component_id: str
    elements: tuple[LayoutElement, ...]


@dataclass(frozen=True)
class Component:
    component_id: str
    name: str
    description: str
    tags: tuple[str, ...]
    thumbnail: str
    layout_path: str
    attributes: dict[str, Any]
    popularity: float
    layout: LayoutRecord


@dataclass
class ParseConflict:
    field: str
    text_value: Any
    screenshot_value: Any
    winner: str = "text"

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "text_value": self.text_value,
            "screenshot_value": self.screenshot_value,
            "winner": self.winner,
            "preserved_overridden_screenshot_constraint": self.screenshot_value,
        }


@dataclass
class ParsedQuery:
    query_id: str
    text: str
    normalized_text: str
    screenshot: str | None
    screenshot_constraints: dict[str, Any]
    text_constraints: dict[str, Any]
    constraints: dict[str, Any]
    conflicts: list[ParseConflict]
    disable_vision: bool
    layout_target: tuple[LayoutElement, ...] | None
    query_type: str
    parse_evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "text": self.text,
            "normalized_text": self.normalized_text,
            "screenshot": self.screenshot,
            "query_type": self.query_type,
            "component_type_intent": self.constraints.get("component_type"),
            "text_constraints": self.text_constraints,
            "screenshot_constraints": self.screenshot_constraints,
            "effective_constraints": self.constraints,
            "conflicts": [conflict.to_dict() for conflict in self.conflicts],
            "disable_vision": self.disable_vision,
            "layout_target": (
                [element.to_dict() for element in self.layout_target]
                if self.layout_target
                else None
            ),
            "parse_evidence": self.parse_evidence,
        }
