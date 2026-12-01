from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Document:
    doc_id: str
    relative_path: str
    title: str
    doc_type: str
    contract_no: str | None
    parent_contract_no: str | None
    version_label: str | None
    version_parts: list[int]
    signing_date: str | None
    effective_date: str | None
    aliases: list[str]
    metadata: dict[str, str]
    missing_metadata: list[dict[str, str]]
    content_hash: str
    raw_text: str

    @property
    def version_key(self) -> tuple[int, ...]:
        return tuple(self.version_parts or [0])

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.doc_id,
            "path": self.relative_path,
            "title": self.title,
            "document_type": self.doc_type,
            "contract_no": self.contract_no,
            "parent_contract_no": self.parent_contract_no,
            "version": self.version_label,
            "version_parts": self.version_parts,
            "signing_date": self.signing_date,
            "effective_date": self.effective_date,
            "aliases": self.aliases,
            "missing_metadata": self.missing_metadata,
            "content_hash": self.content_hash,
        }


@dataclass
class Clause:
    clause_id: str
    doc_id: str
    clause_no: str
    ordinal: int
    title: str
    body: str
    line_start: int
    line_end: int
    clause_type: str
    type_label: str
    topic: str
    type_score: int
    matched_keywords: list[str]
    elements: dict[str, Any]
    missing_elements: list[dict[str, str]]
    quote: str
    effective_start: str | None = None
    effective_end: str | None = None
    superseded_by: list[str] = field(default_factory=list)
    version_status: str = "undetermined"
    version_status_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "clause_id": self.clause_id,
            "document_id": self.doc_id,
            "clause_no": self.clause_no,
            "ordinal": self.ordinal,
            "title": self.title,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "clause_type": self.clause_type,
            "clause_type_label": self.type_label,
            "topic": self.topic,
            "classification": {
                "score": self.type_score,
                "matched_keywords": self.matched_keywords,
            },
            "elements": self.elements,
            "missing_elements": self.missing_elements,
            "effective_interval": {
                "start": self.effective_start,
                "end": self.effective_end,
                "end_inclusive": False,
            },
            "superseded_by": self.superseded_by,
            "version_status": self.version_status,
            "version_status_reason": self.version_status_reason,
            "quote": self.quote,
            "text": self.body,
        }


@dataclass
class RelationCandidate:
    relation_id: str
    source_clause_id: str | None
    target_clause_id: str | None
    relation_type: str | None
    status: str
    template_id: str
    evidence: str
    source_location: dict[str, Any]
    missing_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "relation_id": self.relation_id,
            "source_clause_id": self.source_clause_id,
            "relation_type": self.relation_type,
            "target_clause_id": self.target_clause_id,
            "status": self.status,
            "template_id": self.template_id,
            "evidence": self.evidence,
            "source_location": self.source_location,
            "missing_reasons": self.missing_reasons,
        }
        if self.status == "confirmed":
            result["triple"] = {
                "subject": self.source_clause_id,
                "predicate": self.relation_type,
                "object": self.target_clause_id,
            }
        return result


@dataclass
class TopicResolution:
    topic: str
    active_clause_ids: list[str]
    current_clause_ids: list[str]
    status: str
    reason: str
    ambiguous: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "active_clause_ids": self.active_clause_ids,
            "current_clause_ids": self.current_clause_ids,
            "status": self.status,
            "reason": self.reason,
            "ambiguous": self.ambiguous,
        }
