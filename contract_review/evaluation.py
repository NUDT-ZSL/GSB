from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .models import Clause, Document, RelationCandidate
from .normalization import clause_number


def _metric(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
    }


def _document_map(documents: list[Document]) -> dict[str, Document]:
    mapping: dict[str, Document] = {}
    for document in documents:
        mapping[document.doc_id] = document
        mapping[document.relative_path] = document
        mapping[Path(document.relative_path).name] = document
        mapping[Path(document.relative_path).stem] = document
        for alias in document.aliases:
            mapping.setdefault(alias, document)
    return mapping


def _resolve_gold_clause(
    item: dict[str, Any],
    documents: list[Document],
    clauses: list[Clause],
) -> Clause | None:
    clause_id = item.get("clause_id") or item.get("id")
    clause_by_id = {clause.clause_id: clause for clause in clauses}
    if clause_id and clause_id in clause_by_id:
        return clause_by_id[clause_id]
    doc_value = (
        item.get("document_id")
        or item.get("document")
        or item.get("path")
        or item.get("file")
    )
    document = _document_map(documents).get(str(doc_value)) if doc_value else None
    number_raw = item.get("clause_no") or item.get("article") or item.get("number")
    number = None
    if number_raw is not None:
        match = re.search(r"([零〇○一二三四五六七八九十百两0-9]+)", str(number_raw))
        if match:
            number = clause_number(match.group(1))
    if number is None and item.get("line"):
        line = int(item["line"])
        candidates = [
            clause
            for clause in clauses
            if (document is None or clause.doc_id == document.doc_id)
            and clause.line_start <= line <= clause.line_end
        ]
        return candidates[0] if candidates else None
    if document is not None and number is not None:
        candidates = [
            clause
            for clause in clauses
            if clause.doc_id == document.doc_id and clause.ordinal == number
        ]
        return candidates[0] if candidates else None
    if number is not None:
        candidates = [clause for clause in clauses if clause.ordinal == number]
        if len(candidates) == 1:
            return candidates[0]
    return None


def _position(clause: Clause, documents: list[Document]) -> dict[str, Any]:
    document = next(doc for doc in documents if doc.doc_id == clause.doc_id)
    return {
        "clause_id": clause.clause_id,
        "document_id": clause.doc_id,
        "path": document.relative_path,
        "clause_no": clause.clause_no,
        "line": clause.line_start,
    }


def evaluate_entities(
    annotations: dict[str, Any],
    documents: list[Document],
    clauses: list[Clause],
    type_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    raw_gold = (
        annotations.get("entities")
        or annotations.get("clauses")
        or annotations.get("clause_entities")
        or []
    )
    gold: list[Clause] = []
    unresolved_gold: list[dict[str, Any]] = []
    for item in raw_gold:
        resolved = _resolve_gold_clause(item, documents, clauses)
        if resolved is None:
            unresolved_gold.append(item)
            continue
        declared_type = item.get("clause_type") or item.get("type") or resolved.clause_type
        if type_aliases:
            declared_type = type_aliases.get(str(declared_type), str(declared_type))
        gold.append(
            Clause(
                clause_id=resolved.clause_id,
                doc_id=resolved.doc_id,
                clause_no=resolved.clause_no,
                ordinal=resolved.ordinal,
                title=resolved.title,
                body=resolved.body,
                line_start=resolved.line_start,
                line_end=resolved.line_end,
                clause_type=str(declared_type),
                type_label=str(item.get("clause_type_label") or declared_type),
                topic=resolved.topic,
                type_score=0,
                matched_keywords=[],
                elements={},
                missing_elements=[],
                quote=resolved.quote,
            )
        )

    predicted_by_position = {
        (clause.doc_id, clause.ordinal): clause for clause in clauses
    }
    gold_by_position = {(clause.doc_id, clause.ordinal): clause for clause in gold}
    predicted_labels = {
        (clause.doc_id, clause.ordinal, clause.clause_type) for clause in clauses
    }
    gold_labels = {
        (clause.doc_id, clause.ordinal, clause.clause_type) for clause in gold
    }
    tp_keys = predicted_labels & gold_labels

    by_type: dict[str, dict[str, Any]] = {}
    labels = sorted({key[2] for key in predicted_labels | gold_labels})
    for label in labels:
        predicted = {key for key in predicted_labels if key[2] == label}
        expected = {key for key in gold_labels if key[2] == label}
        by_type[label] = _metric(
            len(predicted & expected),
            len(predicted - expected),
            len(expected - predicted),
        )

    false_positives: list[dict[str, Any]] = []
    false_negatives: list[dict[str, Any]] = []
    type_mismatches: list[dict[str, Any]] = []
    for key in sorted(predicted_labels - gold_labels):
        clause = predicted_by_position[(key[0], key[1])]
        expected = gold_by_position.get((key[0], key[1]))
        item = _position(clause, documents)
        item["predicted_clause_type"] = key[2]
        if expected is not None and expected.clause_type != key[2]:
            item["gold_clause_type"] = expected.clause_type
            type_mismatches.append(item)
        else:
            item["gold_clause_type"] = None
            false_positives.append(item)
    for key in sorted(gold_labels - predicted_labels):
        clause = gold_by_position[(key[0], key[1])]
        predicted = predicted_by_position.get((key[0], key[1]))
        item = _position(clause, documents)
        item["gold_clause_type"] = key[2]
        if predicted is not None and predicted.clause_type != key[2]:
            item["predicted_clause_type"] = predicted.clause_type
        else:
            item["predicted_clause_type"] = None
            false_negatives.append(item)

    return {
        "available": True,
        "gold_count": len(gold),
        "predicted_count": len(clauses),
        "overall": _metric(len(tp_keys), len(predicted_labels - gold_labels), len(gold_labels - predicted_labels)),
        "by_clause_type": by_type,
        "mismatches": {
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "type_mismatches": type_mismatches,
            "unresolved_annotations": unresolved_gold,
        },
    }


def _resolve_gold_relation_endpoint(
    value: Any,
    documents: list[Document],
    clauses: list[Clause],
    clause_by_id: dict[str, Clause],
) -> str | None:
    if isinstance(value, str):
        if value in clause_by_id:
            return value
        return None
    if isinstance(value, dict):
        resolved = _resolve_gold_clause(value, documents, clauses)
        return resolved.clause_id if resolved else None
    return None


def evaluate_relations(
    annotations: dict[str, Any],
    documents: list[Document],
    clauses: list[Clause],
    relations: list[RelationCandidate],
    relation_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    raw_gold = annotations.get("relations") or annotations.get("relation_triples") or []
    clause_by_id = {clause.clause_id: clause for clause in clauses}
    gold: set[tuple[str, str, str]] = set()
    unresolved_gold: list[dict[str, Any]] = []
    for item in raw_gold:
        source = _resolve_gold_relation_endpoint(
            item.get("source_clause_id") or item.get("subject") or item.get("source"),
            documents,
            clauses,
            clause_by_id,
        )
        target = _resolve_gold_relation_endpoint(
            item.get("target_clause_id") or item.get("object") or item.get("target"),
            documents,
            clauses,
            clause_by_id,
        )
        relation_type = (
            item.get("relation_type")
            or item.get("predicate")
            or item.get("relation")
            or item.get("type")
        )
        if source is None or target is None or not relation_type:
            unresolved_gold.append(item)
            continue
        normalized_relation_type = str(relation_type)
        if relation_aliases:
            normalized_relation_type = relation_aliases.get(
                normalized_relation_type, normalized_relation_type
            )
        gold.add((source, normalized_relation_type, target))

    predicted_items = [
        relation
        for relation in relations
        if relation.status == "confirmed"
        and relation.source_clause_id
        and relation.target_clause_id
        and relation.relation_type
    ]
    predicted = {
        (
            relation.source_clause_id or "",
            relation.relation_type or "",
            relation.target_clause_id or "",
        )
        for relation in predicted_items
    }
    by_type: dict[str, dict[str, Any]] = {}
    for relation_type in sorted({key[1] for key in predicted | gold}):
        expected = {key for key in gold if key[1] == relation_type}
        actual = {key for key in predicted if key[1] == relation_type}
        by_type[relation_type] = _metric(
            len(actual & expected),
            len(actual - expected),
            len(expected - actual),
        )

    relation_by_key = {
        (
            relation.source_clause_id,
            relation.relation_type,
            relation.target_clause_id,
        ): relation
        for relation in predicted_items
    }
    false_positives: list[dict[str, Any]] = []
    for key in sorted(predicted - gold):
        relation = relation_by_key[key]
        false_positives.append(
            {
                "relation_id": relation.relation_id,
                "source_clause_id": key[0],
                "relation_type": key[1],
                "target_clause_id": key[2],
                "source_location": relation.source_location,
                "evidence": relation.evidence,
            }
        )
    false_negatives = [
        {
            "source_clause_id": source,
            "relation_type": relation_type,
            "target_clause_id": target,
        }
        for source, relation_type, target in sorted(gold - predicted)
    ]
    return {
        "available": True,
        "gold_count": len(gold),
        "predicted_count": len(predicted),
        "overall": _metric(
            len(predicted & gold), len(predicted - gold), len(gold - predicted)
        ),
        "by_relation_type": by_type,
        "mismatches": {
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "unresolved_annotations": unresolved_gold,
        },
    }


def evaluate_annotations(
    annotations: dict[str, Any],
    documents: list[Document],
    clauses: list[Clause],
    relations: list[RelationCandidate],
    type_aliases: dict[str, str] | None = None,
    relation_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "entities": evaluate_entities(annotations, documents, clauses, type_aliases),
        "relations": evaluate_relations(
            annotations, documents, clauses, relations, relation_aliases
        ),
    }
