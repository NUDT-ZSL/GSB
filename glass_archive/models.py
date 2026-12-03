from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence


@dataclass(frozen=True)
class TextRecord:
    record_id: str
    source: str
    text: str


@dataclass
class Token:
    index: int
    text: str
    pos: str
    start: int
    end: int
    abs_start: int
    abs_end: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "index": self.index,
            "text": self.text,
            "word": self.text,
            "pos": self.pos,
            "start": self.start,
            "end": self.end,
            "end_exclusive": self.end,
            "char_start": self.start,
            "char_end": self.end,
            "abs_start": self.abs_start,
            "abs_end": self.abs_end,
            "absolute_start": self.abs_start,
            "absolute_end": self.abs_end,
        }


@dataclass
class Sentence:
    index: int
    text: str
    start: int
    end: int
    tokens: List[Token] = field(default_factory=list)

    @property
    def pos_sequence(self) -> List[str]:
        return [token.pos for token in self.tokens]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "sentence_index": self.index,
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "end_exclusive": self.end,
            "char_start": self.start,
            "char_end": self.end,
            "absolute_start": self.start,
            "absolute_end": self.end,
            "tokens": [token.to_dict() for token in self.tokens],
            "pos_sequence": self.pos_sequence,
            "pos_sequence_text": " ".join(self.pos_sequence),
        }


@dataclass
class Sense:
    expansion: str
    domain: str = ""
    context_terms: List[str] = field(default_factory=list)
    section_terms: List[str] = field(default_factory=list)
    prior: float = 1.0
    catalog_ids: List[str] = field(default_factory=list)
    entry_id: str = ""
    reference: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "expansion": self.expansion,
            "domain": self.domain,
            "context_terms": list(self.context_terms),
            "section_terms": list(self.section_terms),
            "prior": self.prior,
            "catalog_ids": list(self.catalog_ids),
            "entry_id": self.entry_id,
            "reference": self.reference,
            "metadata": dict(self.metadata),
        }


@dataclass
class DictionaryEntry:
    entry_id: str
    abbreviation: str
    aliases: List[str] = field(default_factory=list)
    senses: List[Sense] = field(default_factory=list)
    note: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def all_surfaces(self) -> List[str]:
        return [self.abbreviation] + list(self.aliases)


@dataclass
class CatalogEntry:
    entry_id: str
    code: str
    canonical_name: str
    aliases: List[str] = field(default_factory=list)
    terms: List[str] = field(default_factory=list)
    record_ids: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def all_surfaces(self) -> List[str]:
        return [self.code, self.canonical_name] + list(self.aliases)

    def to_dict(self) -> Dict[str, Any]:
        result = {
            "entry_id": self.entry_id,
            "code": self.code,
            "canonical_name": self.canonical_name,
            "aliases": list(self.aliases),
            "terms": list(self.terms),
            "record_ids": list(self.record_ids),
        }
        result.update(self.metadata)
        return result


@dataclass
class Annotation:
    annotation_id: str
    record_id: str
    abbreviation: str
    correct_expansion: str
    source: Optional[str] = None
    start: Optional[int] = None
    end: Optional[int] = None
    occurrence_index: Optional[int] = None
    context: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class CueHit:
    term: str
    start: int
    end: int
    test: str
    relation: str
    distance_tokens: int


@dataclass
class ExpansionScore:
    expansion_id: str
    text: str
    domain: str
    origin: str
    entry_id: str
    prior_score: float = 0.0
    context_score: float = 0.0
    adjacency_score: float = 0.0
    domain_score: float = 0.0
    catalog_score: float = 0.0
    conflict_penalty: float = 0.0
    total_score: float = 0.0
    cue_hits: List[CueHit] = field(default_factory=list)
    matched_expansion_terms: List[str] = field(default_factory=list)
    reference: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "expansion_id": self.expansion_id,
            "text": self.text,
            "domain": self.domain,
            "origin": self.origin,
            "entry_id": self.entry_id,
            "score": round(self.total_score, 6),
            "score_components": {
                "prior": round(self.prior_score, 6),
                "context_window_cooccurrence": round(self.context_score, 6),
                "dependency_adjacency": round(self.adjacency_score, 6),
                "domain_match": round(self.domain_score, 6),
                "catalog_support": round(self.catalog_score, 6),
                "conflict_penalty": round(self.conflict_penalty, 6),
            },
            "cue_hits": [
                {
                    "term": hit.term,
                    "start": hit.start,
                    "end": hit.end,
                    "test": hit.test,
                    "relation": hit.relation,
                    "distance_tokens": hit.distance_tokens,
                }
                for hit in self.cue_hits
            ],
            "matched_expansion_terms": list(self.matched_expansion_terms),
            "reference": self.reference,
            "metadata": dict(self.metadata),
        }


@dataclass
class CandidateMatch:
    record_id: str
    source: str
    kind: str
    surface: str
    normalized: str
    start: int
    end: int
    sentence_index: int
    sentence_start: int
    occurrence_index: int
    dictionary_entry_ids: List[str] = field(default_factory=list)
    catalog_entry_ids: List[str] = field(default_factory=list)
    senses: Sequence[Sense] = field(default_factory=list)
    catalog_expansion: str = ""
    normalizable: bool = True
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AnalysisBundle:
    records: List[Dict[str, Any]]
    ordered_results: List[Dict[str, Any]]
    low_confidence: List[Dict[str, Any]]
    unregistered: List[Dict[str, Any]]
    summary: Dict[str, Any]
    annotation_check: Optional[Dict[str, Any]] = None
