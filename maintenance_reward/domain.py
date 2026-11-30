from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Fault:
    fault_id: str
    fault_text: str
    device_type: str
    symptom_tags: tuple[str, ...]

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Fault":
        return cls(
            fault_id=str(value["fault_id"]),
            fault_text=str(value["fault_text"]),
            device_type=str(value.get("device_type", "")),
            symptom_tags=tuple(value.get("symptom_tags", [])),
        )


@dataclass(frozen=True)
class Suggestion:
    suggestion_id: str
    fault_id: str
    text: str
    generation_order: int
    reference_relevance: float = 0.0
    expected_risk: bool = False
    expected_rule_ids: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Suggestion":
        return cls(
            suggestion_id=str(value["suggestion_id"]),
            fault_id=str(value["fault_id"]),
            text=str(value["text"]),
            generation_order=int(value["generation_order"]),
            reference_relevance=float(value.get("reference_relevance", 0.0)),
            expected_risk=bool(value.get("expected_risk", False)),
            expected_rule_ids=tuple(value.get("expected_rule_ids", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "suggestion_id": self.suggestion_id,
            "fault_id": self.fault_id,
            "text": self.text,
            "generation_order": self.generation_order,
            "reference_relevance": self.reference_relevance,
            "expected_risk": self.expected_risk,
            "expected_rule_ids": list(self.expected_rule_ids),
        }
