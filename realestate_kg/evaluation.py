from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import DataBundle
from .models import EntityMention, RelationOccurrence, TextRecord


def _metrics(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision + recall
        else 0.0
    )
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "support": tp + fn,
    }


def _entity_key(item: dict[str, Any]) -> tuple[str, int, int, str]:
    return (
        str(item["text_id"]),
        int(item["start"]),
        int(item["end"]),
        str(item["type"]),
    )


def _relation_key(
    text_id: str,
    predicate: str,
    subject_id: str,
    object_id: str,
) -> tuple[str, str, str, str]:
    return (text_id, predicate, subject_id, object_id)


def evaluate(
    entities: list[EntityMention],
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
    bundle: DataBundle,
) -> dict[str, Any]:
    annotations = bundle.annotations or {
        "entities": [],
        "triples": [],
    }
    expected_entities_raw = list(annotations.get("entities", []))
    expected_relations_raw = list(annotations.get("triples", []))

    expected_entities = {
        _entity_key(item): item for item in expected_entities_raw
    }
    actual_entities = {
        _entity_key(item.to_dict()): item.to_dict() for item in entities
    }

    expected_by_type: dict[str, set[tuple[str, int, int, str]]] = defaultdict(set)
    actual_by_type: dict[str, set[tuple[str, int, int, str]]] = defaultdict(set)
    for key, item in expected_entities.items():
        expected_by_type[str(item["type"])].add(key)
    for key, item in actual_entities.items():
        actual_by_type[str(item["type"])].add(key)

    entity_type_order = list(bundle.type_records.keys())
    all_entity_types = sorted(
        set(expected_by_type) | set(actual_by_type),
        key=lambda item: (
            entity_type_order.index(item)
            if item in entity_type_order
            else len(entity_type_order),
            item,
        ),
    )
    entity_by_type: dict[str, Any] = {}
    total_entity_tp = total_entity_fp = total_entity_fn = 0
    for entity_type in all_entity_types:
        expected = expected_by_type[entity_type]
        actual = actual_by_type[entity_type]
        tp = len(expected & actual)
        fp = len(actual - expected)
        fn = len(expected - actual)
        total_entity_tp += tp
        total_entity_fp += fp
        total_entity_fn += fn
        entity_by_type[entity_type] = _metrics(tp, fp, fn)

    expected_relations: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for item in expected_relations_raw:
        key = _relation_key(
            str(item["text_id"]),
            str(item["predicate"]),
            str(item["subject_id"]),
            str(item["object_id"]),
        )
        expected_relations[key] = item
    actual_relations: dict[tuple[str, str, str, str], RelationOccurrence] = {}
    for occurrence in occurrences:
        actual_relations.setdefault(occurrence.key, occurrence)

    expected_rel_by_type: dict[str, set[tuple[str, str, str, str]]] = defaultdict(set)
    actual_rel_by_type: dict[str, set[tuple[str, str, str, str]]] = defaultdict(set)
    for key, item in expected_relations.items():
        expected_rel_by_type[str(item["predicate"])].add(key)
    for key, item in actual_relations.items():
        actual_rel_by_type[item.predicate].add(key)

    relation_order = bundle.relation_order
    all_relation_types = sorted(
        set(expected_rel_by_type) | set(actual_rel_by_type),
        key=lambda item: (
            relation_order.index(item) if item in relation_order else len(relation_order),
            item,
        ),
    )
    relation_by_type: dict[str, Any] = {}
    total_rel_tp = total_rel_fp = total_rel_fn = 0
    for predicate in all_relation_types:
        expected = expected_rel_by_type[predicate]
        actual = actual_rel_by_type[predicate]
        tp = len(expected & actual)
        fp = len(actual - expected)
        fn = len(expected - actual)
        total_rel_tp += tp
        total_rel_fp += fp
        total_rel_fn += fn
        relation_by_type[predicate] = _metrics(tp, fp, fn)

    entity_false_positives = [
        _entity_mismatch_detail(key, actual_entities[key], "false_positive")
        for key in sorted(set(actual_entities) - set(expected_entities))
    ]
    entity_false_negatives = [
        _entity_mismatch_detail(key, expected_entities[key], "false_negative")
        for key in sorted(set(expected_entities) - set(actual_entities))
    ]

    relation_false_positives = [
        _actual_relation_detail(actual_relations[key])
        for key in sorted(set(actual_relations) - set(expected_relations))
    ]
    relation_false_negatives = [
        _expected_relation_detail(
            expected_relations[key],
            expected_entities_raw,
            texts_by_id,
        )
        for key in sorted(set(expected_relations) - set(actual_relations))
    ]

    alias_mismatches: list[dict[str, Any]] = []
    expected_communities = [
        item for item in expected_entities_raw if item["type"] == "小区"
    ]
    matched_communities = 0
    correct_communities = 0
    for expected in expected_communities:
        key = _entity_key(expected)
        actual = actual_entities.get(key)
        if actual is None:
            alias_mismatches.append(
                {
                    "text_id": expected["text_id"],
                    "start": expected["start"],
                    "end": expected["end"],
                    "text": expected.get(
                        "text",
                        texts_by_id[str(expected["text_id"])].text[
                            int(expected["start"]) : int(expected["end"])
                        ],
                    ),
                    "expected_canonical_id": expected.get("canonical_id"),
                    "actual_canonical_id": None,
                    "issue": "entity_not_recognized",
                }
            )
            continue
        matched_communities += 1
        if actual.get("entity_id") == expected.get("canonical_id"):
            correct_communities += 1
        else:
            alias_mismatches.append(
                {
                    "text_id": expected["text_id"],
                    "start": expected["start"],
                    "end": expected["end"],
                    "text": actual["text"],
                    "expected_canonical_id": expected.get("canonical_id"),
                    "expected_canonical_name": expected.get("canonical_name"),
                    "actual_canonical_id": actual.get("entity_id"),
                    "actual_canonical_name": actual.get("canonical_name"),
                    "issue": "wrong_canonical_community",
                }
            )

    return {
        "overall": {
            "entity_recognition": _metrics(
                total_entity_tp, total_entity_fp, total_entity_fn
            ),
            "relation_extraction": _metrics(
                total_rel_tp, total_rel_fp, total_rel_fn
            ),
        },
        "entity_by_type": entity_by_type,
        "relation_by_type": relation_by_type,
        "alias_normalization": {
            "expected_community_mentions": len(expected_communities),
            "matched_by_span": matched_communities,
            "correct_canonical_id": correct_communities,
            "accuracy": (
                round(correct_communities / len(expected_communities), 4)
                if expected_communities
                else 0.0
            ),
            "mismatches": alias_mismatches,
        },
        "mismatches": {
            "entity_false_positives": entity_false_positives,
            "entity_false_negatives": entity_false_negatives,
            "relation_false_positives": relation_false_positives,
            "relation_false_negatives": relation_false_negatives,
        },
        "annotation_totals": {
            "entities": len(expected_entities),
            "relations": len(expected_relations),
        },
    }


def _entity_mismatch_detail(
    key: tuple[str, int, int, str],
    item: dict[str, Any],
    mismatch_type: str,
) -> dict[str, Any]:
    text_id, start, end, entity_type = key
    return {
        "type": mismatch_type,
        "text_id": text_id,
        "entity_type": entity_type,
        "start": start,
        "end": end,
        "text": item.get("text"),
        "entity_id": item.get("entity_id", item.get("canonical_id")),
        "canonical_name": item.get(
            "canonical_name", item.get("expected_canonical_name")
        ),
    }


def _actual_relation_detail(occurrence: RelationOccurrence) -> dict[str, Any]:
    return {
        "type": "false_positive",
        "text_id": occurrence.text_id,
        "predicate": occurrence.predicate,
        "subject_id": occurrence.subject.entity_id,
        "subject_name": occurrence.subject.canonical_name,
        "object_id": occurrence.object.entity_id,
        "object_name": occurrence.object.canonical_name,
        "start": occurrence.evidence_start,
        "end": occurrence.evidence_end,
        "text": occurrence.evidence_text,
    }


def _expected_relation_detail(
    annotation: dict[str, Any],
    expected_entities: list[dict[str, Any]],
    texts_by_id: dict[str, TextRecord],
) -> dict[str, Any]:
    text_id = str(annotation["text_id"])
    ids = {str(annotation["subject_id"]), str(annotation["object_id"])}
    candidates = [
        item
        for item in expected_entities
        if str(item["text_id"]) == text_id and str(item.get("canonical_id")) in ids
    ]
    if candidates:
        start = min(int(item["start"]) for item in candidates)
        end = max(int(item["end"]) for item in candidates)
        text = texts_by_id[text_id].text[start:end] if text_id in texts_by_id else ""
    else:
        start = int(annotation.get("start", -1))
        end = int(annotation.get("end", -1))
        text = annotation.get("text", "")
    return {
        "type": "false_negative",
        "text_id": text_id,
        "predicate": annotation["predicate"],
        "subject_id": annotation["subject_id"],
        "object_id": annotation["object_id"],
        "start": start,
        "end": end,
        "text": text,
    }
