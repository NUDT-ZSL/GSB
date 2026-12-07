"""Core records shared by ingestion, estimation, ranking, and persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class QueryFamily:
    family_id: str
    query_raw: str
    query_normalized: str
    source_lang: str
    target_lang: str


@dataclass
class Exposure:
    exposure_id: str
    session_id: str
    family_id: str
    query_raw: str
    query_normalized: str
    source_lang: str
    target_lang: str
    document_id: str
    position: int
    clicked: bool | None
    skipped: bool | None
    click_missing: bool
    skip_missing: bool
    random_exposure: bool
    true_relevance: float | None
    relevance_source: str
    true_propensity: float | None
    raw_record: dict[str, Any] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        return {
            "exposure_id": self.exposure_id,
            "session_id": self.session_id,
            "family_id": self.family_id,
            "query_raw": self.query_raw,
            "query_normalized": self.query_normalized,
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "document_id": self.document_id,
            "position": self.position,
            "clicked": self.clicked,
            "skipped": self.skipped,
            "click_missing": self.click_missing,
            "skip_missing": self.skip_missing,
            "is_random_exposure": self.random_exposure,
            "true_relevance": self.true_relevance,
            "relevance_source": self.relevance_source,
            "true_propensity": self.true_propensity,
        }


@dataclass
class Document:
    document_id: str
    document: dict[str, Any]
    judgments: dict[str, float]


@dataclass
class PreparedDataset:
    families: dict[str, QueryFamily]
    documents: dict[str, Document]
    exposures: list[Exposure]

    @property
    def random_exposures(self) -> list[Exposure]:
        return [record for record in self.exposures if record.random_exposure]
