"""Candidate loading, validation, scoring and deterministic ranking."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import ErrorCollector
from .graph import (
    EdgeKey,
    MergedEdge,
    SourceEvidence,
    _as_sources,
    _extract_types,
    _validate_entity_types,
    validate_record_structure,
)
from .io_utils import read_records
from .model import EmbeddingModel
from .negatives import sample_negatives
from .ontology import EntityDef, Ontology


@dataclass
class Candidate:
    key: EdgeKey
    sources: dict[str, SourceEvidence] = field(default_factory=dict)
    source_record_indexes: list[int] = field(default_factory=list)

    @property
    def confidence(self) -> float:
        return max((source.confidence for source in self.sources.values()), default=0.0)


@dataclass(frozen=True)
class ScoringWeights:
    embedding: float
    confidence: float
    source_coverage: float
    negative_penalty: float


def load_candidates(
    paths: list[str],
    *,
    ontology: Ontology,
    entities: Mapping[str, EntityDef],
    errors: ErrorCollector,
) -> dict[EdgeKey, Candidate]:
    candidates: dict[EdgeKey, Candidate] = {}
    for path in paths:
        records = read_records(
            path,
            record_type="candidate",
            preferred_key="candidates",
            errors=errors,
        )
        for index, record in records:
            key = validate_record_structure(
                record, record_type="candidate", index=index, errors=errors
            )
            if key is None:
                continue
            assert isinstance(record, dict)
            relation_name = ontology.canonical_relation(key.relation)
            relation_def = ontology.relations.get(relation_name)
            if relation_def is None:
                errors.add(
                    "E1007",
                    f"候选关系 {key.relation} 未在本体声明",
                    "candidate",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": key.relation, "path": path},
                )
                continue
            if relation_def.domain_missing:
                errors.add(
                    "E1002",
                    f"候选关系 {relation_name} 缺少定义域",
                    "candidate",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": relation_name, "path": path},
                )
                continue
            if relation_def.range_missing:
                errors.add(
                    "E1009",
                    f"候选关系 {relation_name} 缺少值域",
                    "candidate",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": relation_name, "path": path},
                )
                continue

            if key.head not in entities:
                errors.add(
                    "E1004",
                    f"候选头实体 {key.head} 不存在",
                    "candidate",
                    record_index=index,
                    field_name="head",
                    record=record,
                    detail={"entity_id": key.head, "path": path},
                )
                continue
            if key.tail not in entities:
                errors.add(
                    "E1004",
                    f"候选尾实体 {key.tail} 不存在",
                    "candidate",
                    record_index=index,
                    field_name="tail",
                    record=record,
                    detail={"entity_id": key.tail, "path": path},
                )
                continue

            invalid_type = False
            for side, type_field in (("head", "head_type"), ("tail", "tail_type")):
                entity_id = getattr(key, side)
                error_count_before_type = len(errors.items)
                declared_types = _extract_types(
                    record.get(type_field),
                    field_name=type_field,
                    entity_id=entity_id,
                    index=index,
                    record_type="candidate",
                    errors=errors,
                )
                if len(errors.items) > error_count_before_type:
                    invalid_type = True
                    continue
                if declared_types and not _validate_entity_types(
                    ontology,
                    entity_id=entity_id,
                    types=declared_types,
                    record_type="candidate",
                    index=index,
                    field_name=type_field,
                    record=record,
                    errors=errors,
                ):
                    invalid_type = True
                    continue
                effective_types = declared_types or entities[entity_id].types
                allowed = relation_def.domain if side == "head" else relation_def.range
                if not set(effective_types).intersection(allowed):
                    errors.add(
                        "E1008",
                        f"候选{('头' if side == 'head' else '尾')}实体 {entity_id} 类型不满足关系 {relation_name}",
                        "candidate",
                        record_index=index,
                        record=record,
                        detail={"entity_id": entity_id, "path": path},
                    )
                    invalid_type = True
            if invalid_type:
                continue

            error_count_before_sources = len(errors.items)
            sources = _as_sources(record, index, "candidate", errors)
            if not sources and len(errors.items) > error_count_before_sources:
                continue
            canonical_key = EdgeKey(key.head, relation_name, key.tail)
            candidate = candidates.get(canonical_key)
            if candidate is None:
                candidate = Candidate(key=canonical_key)
                candidates[canonical_key] = candidate
            candidate.source_record_indexes.append(index)
            for source in sources:
                previous = candidate.sources.get(source.doc_id)
                if previous is None or source.confidence > previous.confidence:
                    candidate.sources[source.doc_id] = source
    return candidates


def merge_evidence_sources(
    candidate: Candidate,
    graph_edge: MergedEdge | None,
) -> list[SourceEvidence]:
    merged = dict(candidate.sources)
    if graph_edge is not None:
        for doc_id, source in graph_edge.sources.items():
            previous = merged.get(doc_id)
            if previous is None or source.confidence > previous.confidence:
                merged[doc_id] = source
    return [merged[doc_id] for doc_id in sorted(merged)]


def score_candidate(
    candidate: Candidate,
    *,
    model: EmbeddingModel,
    graph_edges: Mapping[EdgeKey, MergedEdge],
    entities: Mapping[str, EntityDef],
    ontology: Ontology,
    seed: int,
    negative_count: int,
    margin: float,
    weights: ScoringWeights,
) -> dict[str, Any]:
    positive_embedding_score = model.score_key(candidate.key)
    graph_edge = graph_edges.get(candidate.key)
    sources = merge_evidence_sources(candidate, graph_edge)
    confidence = max((source.confidence for source in sources), default=0.0)
    source_coverage = math.log1p(len(sources))

    embedding_component = weights.embedding * positive_embedding_score
    confidence_component = weights.confidence * confidence
    coverage_component = weights.source_coverage * source_coverage
    positive_total = embedding_component + confidence_component + coverage_component

    negative_samples = sample_negatives(
        candidate.key,
        edges=graph_edges,
        entities=entities,
        ontology=ontology,
        count=negative_count,
        seed=seed,
        purpose="candidate_scoring",
    )
    negative_terms: list[dict[str, Any]] = []
    negative_penalty = 0.0
    for sample in sorted(
        negative_samples,
        key=lambda item: (item.key.head, item.key.relation, item.key.tail, item.side),
    ):
        negative_embedding_score = model.score_key(sample.key)
        margin_violation = max(
            0.0, margin + negative_embedding_score - positive_embedding_score
        )
        contribution = weights.negative_penalty * margin_violation
        negative_penalty += contribution
        negative_terms.append(
            {
                "side": sample.side,
                "replacement": sample.replacement,
                "negative_triple": sample.key.as_dict(),
                "negative_embedding_score": negative_embedding_score,
                "margin_violation": margin_violation,
                "contribution": contribution,
            }
        )

    final_score = positive_total - negative_penalty
    return {
        "score": final_score,
        "sources": [source.to_dict() for source in sources],
        "confidence": confidence,
        "evidence_complete": bool(sources),
        "decomposition": {
            "positive_term": {
                "embedding_score": positive_embedding_score,
                "embedding_weighted": embedding_component,
                "confidence": confidence,
                "confidence_weighted": confidence_component,
                "source_coverage_weighted": coverage_component,
                "total": positive_total,
            },
            "negative_terms": negative_terms,
            "negative_penalty": negative_penalty,
            "final_score": final_score,
        },
    }


