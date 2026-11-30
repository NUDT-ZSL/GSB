from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TextRecord:
    text_id: str
    text: str
    kind: str
    content_key: str
    input_index: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "text_id": self.text_id,
            "kind": self.kind,
            "text": self.text,
            "content_fingerprint": self.content_key,
        }


@dataclass
class EntityMention:
    text_id: str
    start: int
    end: int
    type: str
    text: str
    entity_id: str
    canonical_name: str
    lexicon_score: float
    match_method: str
    status: str = "resolved"
    normalization: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def span_key(self) -> tuple[str, int, int, str]:
        return (self.text_id, self.start, self.end, self.type)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "text_id": self.text_id,
            "type": self.type,
            "entity_id": self.entity_id,
            "canonical_name": self.canonical_name,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "status": self.status,
            "match_method": self.match_method,
            "lexicon_score": round(self.lexicon_score, 4),
        }
        if self.normalization is not None:
            result["normalization"] = self.normalization
        if self.metadata:
            result["metadata"] = self.metadata
        return result


@dataclass
class RelationOccurrence:
    text_id: str
    predicate: str
    subject: EntityMention
    object: EntityMention
    template_id: str
    template_completeness: float
    dependency_path: str
    evidence_start: int
    evidence_end: int
    evidence_text: str
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.text_id, self.predicate, self.subject.entity_id, self.object.entity_id)

    def to_occurrence_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "text_id": self.text_id,
            "predicate": self.predicate,
            "subject_id": self.subject.entity_id,
            "subject_name": self.subject.canonical_name,
            "object_id": self.object.entity_id,
            "object_name": self.object.canonical_name,
            "template_id": self.template_id,
            "template_completeness": round(self.template_completeness, 4),
            "dependency_path": self.dependency_path,
            "evidence_span": {"start": self.evidence_start, "end": self.evidence_end},
            "evidence_text": self.evidence_text,
        }
        if self.metadata:
            result["metadata"] = self.metadata
        return result
