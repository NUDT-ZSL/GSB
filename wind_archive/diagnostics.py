from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

from .baseline import _unavailable_ids
from .model import FORMAT_DIAGNOSTIC, IndexKey, QuerySpec, normalize_query
from .query_engine import load_image, run_query
from .versioning import Candidate, candidate_view, resolve_group


def _match_query_outcome(
    key: IndexKey, result: Mapping[str, Any]
) -> tuple[str, list[str]]:
    for row in result["results"]:
        if row["index_key"] == key.as_dict():
            return "visible", [row["source_shard"]]
    for item in result["tombstone_filters"]:
        if item["index_key"] == key.as_dict():
            return "tombstone_filtered", list(item["source_shards"])
    return "not_returned", []


def build_diagnostic(
    image: Mapping[str, Any],
    query: QuerySpec | Mapping[str, Any],
    blade_id: int,
    point: str,
    *,
    unavailable_overrides: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    loaded = load_image(image)
    spec = query if isinstance(query, QuerySpec) else normalize_query(query)
    if isinstance(blade_id, bool) or not isinstance(blade_id, int):
        raise ValueError("blade_id must be an integer")
    if not isinstance(point, str) or not point:
        raise ValueError("point must be a non-empty string")
    unavailable = _unavailable_ids(loaded, spec, unavailable_overrides)
    query_result = run_query(
        loaded, spec, unavailable_overrides=unavailable_overrides
    )

    groups: dict[IndexKey, list[Candidate]] = defaultdict(list)
    shard_presence: dict[IndexKey, set[str]] = defaultdict(set)
    for shard in loaded["shards"]:
        for sequence, record in enumerate(shard["records"]):
            if record["blade_id"] != blade_id or record["point"] != point:
                continue
            key = IndexKey.from_record(record)
            groups[key].append(
                Candidate(
                    source_shard=shard["shard_id"],
                    shard_priority=shard["priority"],
                    key=key,
                    record=record,
                    sequence=sequence,
                )
            )
            shard_presence[key].add(shard["shard_id"])

    keys: list[dict[str, Any]] = []
    for key in sorted(groups):
        candidates = groups[key]
        resolution = resolve_group(candidates)
        winner: Candidate = resolution["winner"]
        present = [
            {
                "shard_id": shard["shard_id"],
                "priority": shard["priority"],
                "query_status": (
                    unavailable[shard["shard_id"]]["status"]
                    if shard["shard_id"] in unavailable
                    else "available"
                ),
            }
            for shard in loaded["shards"]
            if shard["shard_id"] in shard_presence[key]
        ]
        query_outcome, query_sources = _match_query_outcome(key, query_result)
        keys.append(
            {
                "index_key": key.as_dict(),
                "present_shards": present,
                "matches_query_filter": spec.matches(winner.record),
                "local_image_decision": resolution["outcome"],
                "local_image_basis": resolution["basis"],
                "winner": candidate_view(winner),
                "query_outcome": query_outcome,
                "query_source_shards": query_sources,
                "candidates": [
                    candidate_view(candidate) for candidate in resolution["ordered"]
                ],
                "comparisons": resolution["comparisons"],
                "eliminated": resolution["eliminated"],
                "tombstones": resolution["tombstones"],
            }
        )

    return {
        "format": FORMAT_DIAGNOSTIC,
        "target": {"blade_id": blade_id, "point": point},
        "query": query_result["query"],
        "note": (
            "local_image_decision inspects every physically stored version. "
            "query_outcome reflects only shards available to the partial query."
        ),
        "keys": keys,
        "summaries": {
            "key_count": len(keys),
            "visible_keys": sum(
                1 for item in keys if item["query_outcome"] == "visible"
            ),
            "tombstone_filtered_keys": sum(
                1
                for item in keys
                if item["query_outcome"] == "tombstone_filtered"
            ),
        },
        "partial": query_result["partial"],
        "missing_shards": query_result["missing_shards"],
        "shard_contributions": query_result["shard_contributions"],
        "accounting": query_result["accounting"],
    }

