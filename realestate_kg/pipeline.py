from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .config import DataBundle, load_bundle
from .conflicts import detect_conflicts
from .entities import EntityExtractor
from .evaluation import evaluate
from .graph import build_knowledge_graph, build_triples
from .models import EntityMention, RelationOccurrence, TextRecord
from .quality import build_warnings_and_partials
from .relations import RelationExtractor
from .util import sha1_text, stable_json_dump


SCHEMA_VERSION = 1


def _input_fingerprint(bundle: DataBundle) -> str:
    payload = [
        {
            "text_id": item.text_id,
            "content_fingerprint": item.content_key,
            "kind": item.kind,
        }
        for item in sorted(bundle.texts, key=lambda record: record.text_id)
    ]
    return sha1_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )


def _metadata(bundle: DataBundle) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "input_fingerprint": _input_fingerprint(bundle),
        "text_count": len(bundle.texts),
        "text_ids": [item.text_id for item in bundle.texts],
        "ordering": "text_id, then entity span/type or relation schema order",
        "duplicate_content_rule": (
            "source_count uses unique normalized-content fingerprints; "
            "duplicate text ids are retained only in observed_text_ids"
        ),
    }


def _entities_output(
    bundle: DataBundle,
    entities: list[EntityMention],
) -> dict[str, Any]:
    alias_normalizations = []
    for entity in entities:
        if entity.type != "小区" or entity.normalization is None:
            continue
        normalization = entity.normalization
        alias_normalizations.append(
            {
                "text_id": entity.text_id,
                "entity_id": entity.entity_id,
                "canonical_name": entity.canonical_name,
                "surface": entity.text,
                "start": entity.start,
                "end": entity.end,
                "status": entity.status,
                "resolved": bool(normalization.get("resolved")),
                "method": normalization.get("method"),
                "matched_base": normalization.get("matched_base"),
                "modifier_suffix": normalization.get("modifier_suffix"),
                "basis": normalization.get("basis", []),
            }
        )
    alias_normalizations.sort(
        key=lambda item: (
            item["text_id"],
            item["start"],
            item["end"],
            item["entity_id"],
        )
    )
    return {
        "metadata": {
            **_metadata(bundle),
            "entity_count": len(entities),
            "community_alias_count": len(alias_normalizations),
        },
        "entities": [item.to_dict() for item in entities],
        "alias_normalizations": alias_normalizations,
    }


def _triples_output(
    bundle: DataBundle,
    triples: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "metadata": {
            **_metadata(bundle),
            "triple_count": len(triples),
            "confidence_formula": (
                "0.45*dictionary_hit + 0.35*template_completeness + "
                "0.20*source_support"
            ),
        },
        "triples": triples,
    }


def _warnings_output(
    bundle: DataBundle,
    warnings: list[dict[str, Any]],
) -> dict[str, Any]:
    counts = Counter(item["code"] for item in warnings)
    return {
        "metadata": {
            **_metadata(bundle),
            "warning_count": len(warnings),
            "counts_by_code": dict(sorted(counts.items())),
        },
        "warnings": warnings,
    }


def _partials_output(
    bundle: DataBundle,
    partials: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "metadata": {
            **_metadata(bundle),
            "partial_record_count": len(partials),
            "missing_value_convention": (
                "Missing fields use status=missing and value=null/[]; "
                "no default values are inserted"
            ),
        },
        "partial_extractions": partials,
    }


def run_pipeline(
    base_dir: Path,
    output_dir: Path,
    *,
    texts_path: Path | None = None,
    annotations_path: Path | None = None,
    order: str = "sorted",
    seed: int = 0,
) -> dict[str, Any]:
    bundle = load_bundle(
        base_dir,
        texts_path=texts_path,
        annotations_path=annotations_path,
        order=order,
        seed=seed,
    )
    texts_by_id: dict[str, TextRecord] = {
        item.text_id: item for item in bundle.texts
    }

    entity_extractor = EntityExtractor(bundle)
    entities = entity_extractor.extract_all()
    entities_by_text: dict[str, list[EntityMention]] = {
        item.text_id: [] for item in bundle.texts
    }
    for entity in entities:
        entities_by_text[entity.text_id].append(entity)
    for text_entities in entities_by_text.values():
        text_entities.sort(key=lambda item: (item.start, item.end, item.type))

    relation_extractor = RelationExtractor(bundle)
    occurrences = relation_extractor.extract_all(entities_by_text)
    relations_by_text: dict[str, list[RelationOccurrence]] = {
        item.text_id: [] for item in bundle.texts
    }
    for occurrence in occurrences:
        relations_by_text[occurrence.text_id].append(occurrence)

    triples = build_triples(occurrences, texts_by_id, bundle)
    graph = build_knowledge_graph(entities, triples, bundle)
    conflicts = detect_conflicts(occurrences, texts_by_id, bundle)
    warnings, partials = build_warnings_and_partials(
        entities_by_text, relations_by_text, texts_by_id
    )
    evaluation = evaluate(entities, occurrences, texts_by_id, bundle)

    metadata = _metadata(bundle)
    graph_output = {
        "metadata": {
            **metadata,
            "node_count": len(graph["nodes"]),
            "edge_count": len(graph["edges"]),
        },
        **graph,
    }
    conflicts_output = {
        "metadata": {
            **metadata,
            "conflict_count": len(conflicts),
            "total_price_threshold": bundle.config.get("conflicts", {}).get(
                "total_price_relative_difference_threshold", 0.15
            ),
        },
        "conflicts": conflicts,
    }
    evaluation_output = {
        "metadata": {
            **metadata,
            "evaluation_source": "configured annotations file (default: data/annotations.json)",
        },
        **evaluation,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    stable_json_dump(output_dir / "entities.json", _entities_output(bundle, entities))
    stable_json_dump(output_dir / "triples.json", _triples_output(bundle, triples))
    stable_json_dump(output_dir / "knowledge_graph.json", graph_output)
    stable_json_dump(output_dir / "conflicts.json", conflicts_output)
    stable_json_dump(output_dir / "warnings.json", _warnings_output(bundle, warnings))
    stable_json_dump(
        output_dir / "partial_extractions.json",
        _partials_output(bundle, partials),
    )
    stable_json_dump(output_dir / "evaluation.json", evaluation_output)

    return {
        "entities": entities,
        "occurrences": occurrences,
        "triples": triples,
        "graph": graph_output,
        "conflicts": conflicts,
        "warnings": warnings,
        "partials": partials,
        "evaluation": evaluation_output,
        "output_dir": output_dir,
    }
