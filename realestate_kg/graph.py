from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import DataBundle
from .models import EntityMention, RelationOccurrence, TextRecord
from .util import mean, round_float, stable_id


def _best_by_content(
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
) -> dict[str, list[RelationOccurrence]]:
    grouped: dict[str, list[RelationOccurrence]] = defaultdict(list)
    for occurrence in occurrences:
        content_key = texts_by_id[occurrence.text_id].content_key
        grouped[content_key].append(occurrence)
    return grouped


def build_triples(
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
    bundle: DataBundle,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[RelationOccurrence]] = defaultdict(list)
    for occurrence in occurrences:
        grouped[
            (
                occurrence.predicate,
                occurrence.subject.entity_id,
                occurrence.object.entity_id,
            )
        ].append(occurrence)

    confidence_config = bundle.relation_patterns.get("confidence", {})
    weights = confidence_config.get(
        "weights",
        {
            "dictionary_hit": 0.45,
            "template_completeness": 0.35,
            "source_support": 0.2,
        },
    )
    saturation = int(confidence_config.get("source_support_saturation", 3))
    round_digits = int(confidence_config.get("round_digits", 4))
    relation_rank = {label: index for index, label in enumerate(bundle.relation_order)}

    triples: list[dict[str, Any]] = []
    for (predicate, subject_id, object_id), bucket in grouped.items():
        by_content = _best_by_content(bucket, texts_by_id)
        unique_source_count = len(by_content)
        source_support = min(1.0, unique_source_count / float(saturation))

        best_occurrences: list[RelationOccurrence] = []
        source_entries: list[dict[str, Any]] = []
        ordered_content_keys = sorted(
            by_content,
            key=lambda key: (
                min(item.text_id for item in by_content[key]),
                key,
            ),
        )
        for content_key in ordered_content_keys:
            content_occurrences = sorted(
                by_content[content_key],
                key=lambda item: (
                    item.text_id,
                    -item.template_completeness,
                    item.evidence_start,
                    item.evidence_end,
                ),
            )
            best = content_occurrences[0]
            best_occurrences.append(best)
            text_ids = sorted({item.text_id for item in by_content[content_key]})
            source_entries.append(
                {
                    "text_id": text_ids[0],
                    "observed_text_ids": text_ids,
                    "content_fingerprint": content_key,
                    "template_id": best.template_id,
                    "template_completeness": round_float(
                        best.template_completeness, round_digits
                    ),
                    "evidence_span": {
                        "start": best.evidence_start,
                        "end": best.evidence_end,
                    },
                    "evidence_text": best.evidence_text,
                }
            )

        dictionary_scores = [
            (item.subject.lexicon_score + item.object.lexicon_score) / 2.0
            for item in best_occurrences
        ]
        dictionary_score = mean(dictionary_scores)
        template_score = mean(
            item.template_completeness for item in best_occurrences
        )
        confidence = (
            float(weights["dictionary_hit"]) * dictionary_score
            + float(weights["template_completeness"]) * template_score
            + float(weights["source_support"]) * source_support
        )

        first = best_occurrences[0]
        all_text_ids = sorted({item.text_id for item in bucket})
        representative_text_ids = sorted(
            {entry["text_id"] for entry in source_entries}
        )
        duplicate_text_ids = sorted(
            set(all_text_ids) - set(representative_text_ids)
        )
        template_observations = [
            {
                "text_id": entry["text_id"],
                "template_id": entry["template_id"],
                "completeness": entry["template_completeness"],
            }
            for entry in source_entries
        ]
        triple = {
            "triple_id": stable_id(
                "TRP_", f"{predicate}|{subject_id}|{object_id}", 12
            ),
            "subject_id": subject_id,
            "subject_name": first.subject.canonical_name,
            "predicate": predicate,
            "object_id": object_id,
            "object_name": first.object.canonical_name,
            "source_text_ids": representative_text_ids,
            "observed_text_ids": all_text_ids,
            "duplicate_content_text_ids": duplicate_text_ids,
            "source_count": unique_source_count,
            "sources": source_entries,
            "confidence": round_float(confidence, round_digits),
            "confidence_breakdown": {
                "dictionary_hit": {
                    "score": round_float(dictionary_score, round_digits),
                    "endpoint_observations": [
                        {
                            "text_id": source["text_id"],
                            "subject_lexicon_score": round_float(
                                item.subject.lexicon_score, round_digits
                            ),
                            "object_lexicon_score": round_float(
                                item.object.lexicon_score, round_digits
                            ),
                            "combination": "mean(subject, object)",
                        }
                        for source, item in zip(source_entries, best_occurrences)
                    ],
                    "basis": "每个唯一内容来源的端点词法命中分取均值；词典精确命中最高，未登录小区最低",
                },
                "template_completeness": {
                    "score": round_float(template_score, round_digits),
                    "observations": template_observations,
                    "basis": "每个唯一内容来源选取得分最高的关系模板，再对模板完整度取均值",
                },
                "source_support": {
                    "score": round_float(source_support, round_digits),
                    "unique_content_source_count": unique_source_count,
                    "saturation": saturation,
                    "formula": confidence_config.get(
                        "source_support_formula",
                        "min(1, unique_content_source_count / source_support_saturation)",
                    ),
                    "basis": "按去除空白后的文本内容指纹去重，重复文本不重复累加来源数",
                },
                "weights": weights,
                "formula": "dictionary_hit*w_dictionary + template_completeness*w_template + source_support*w_source",
            },
        }
        if predicate == "价格":
            triple["metadata"] = {
                "price_kind": first.metadata.get("price_kind"),
                "value_type": first.metadata.get("value_type"),
                "amount_min": first.metadata.get("amount_min"),
                "amount_max": first.metadata.get("amount_max"),
            }
        triples.append(triple)

    triples.sort(
        key=lambda item: (
            relation_rank.get(item["predicate"], len(relation_rank)),
            item["subject_id"],
            item["predicate"],
            item["object_id"],
            item["triple_id"],
        )
    )
    return triples


def build_knowledge_graph(
    entities: list[EntityMention],
    triples: list[dict[str, Any]],
    bundle: DataBundle,
) -> dict[str, Any]:
    grouped_nodes: dict[tuple[str, str], list[EntityMention]] = defaultdict(list)
    for entity in entities:
        grouped_nodes[(entity.entity_id, entity.type)].append(entity)

    type_order = {
        label: index for index, label in enumerate(bundle.type_records.keys())
    }
    nodes: list[dict[str, Any]] = []
    for (entity_id, entity_type), mentions in grouped_nodes.items():
        mentions_sorted = sorted(
            mentions, key=lambda item: (item.text_id, item.start, item.end)
        )
        first = mentions_sorted[0]
        aliases = sorted({item.text for item in mentions_sorted})
        source_text_ids = sorted({item.text_id for item in mentions_sorted})
        status = (
            "pending_review"
            if any(item.status == "pending_review" for item in mentions_sorted)
            else "resolved"
        )
        node = {
            "node_id": entity_id,
            "entity_id": entity_id,
            "type": entity_type,
            "canonical_name": first.canonical_name,
            "aliases": aliases,
            "status": status,
            "source_text_ids": source_text_ids,
            "occurrence_count": len(mentions_sorted),
            "lexicon_score": round_float(
                max(item.lexicon_score for item in mentions_sorted), 4
            ),
        }
        if entity_type == "价格":
            node["metadata"] = {
                key: first.metadata.get(key)
                for key in (
                    "price_kind",
                    "value_type",
                    "amount_min",
                    "amount_max",
                    "currency",
                    "unit",
                )
            }
        nodes.append(node)

    nodes.sort(
        key=lambda item: (
            type_order.get(item["type"], len(type_order)),
            item["node_id"],
        )
    )
    edges = []
    for triple in triples:
        edge = {
            "edge_id": "EDGE_" + triple["triple_id"][4:],
            "subject_id": triple["subject_id"],
            "subject_name": triple["subject_name"],
            "predicate": triple["predicate"],
            "object_id": triple["object_id"],
            "object_name": triple["object_name"],
            "source_text_ids": triple["source_text_ids"],
            "observed_text_ids": triple["observed_text_ids"],
            "duplicate_content_text_ids": triple["duplicate_content_text_ids"],
            "source_count": triple["source_count"],
            "sources": triple["sources"],
            "confidence": triple["confidence"],
            "confidence_breakdown": triple["confidence_breakdown"],
        }
        if "metadata" in triple:
            edge["metadata"] = triple["metadata"]
        edges.append(edge)

    return {
        "nodes": nodes,
        "edges": edges,
        "summary": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "type_counts": {
                label: sum(1 for node in nodes if node["type"] == label)
                for label in bundle.type_records
            },
            "relation_counts": {
                label: sum(1 for edge in edges if edge["predicate"] == label)
                for label in bundle.relation_order
            },
        },
    }
