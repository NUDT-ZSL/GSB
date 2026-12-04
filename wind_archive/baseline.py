from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable, Mapping

from .errors import ArchiveError
from .model import FORMAT_BASELINE, IndexKey, QuerySpec, normalize_query
from .query_engine import load_image
from .versioning import Candidate, candidate_sort_key, candidate_view, compare_vectors


def _unavailable_ids(
    image: Mapping[str, Any],
    query: QuerySpec,
    overrides: Iterable[Mapping[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    known = {shard["shard_id"] for shard in image["shards"]}
    unavailable = {item["shard_id"]: dict(item) for item in query.unavailable_shards}
    for item in overrides or ():
        if not isinstance(item, Mapping):
            raise ArchiveError("unavailable shard override must be an object")
        shard_id = item.get("shard_id")
        if not isinstance(shard_id, str) or not shard_id:
            raise ArchiveError("unavailable shard override requires shard_id")
        unavailable[shard_id] = {
            "shard_id": shard_id,
            "status": item.get("status", "unavailable"),
            "reason": item.get("reason", "shard marked unavailable"),
        }
    for shard_id in unavailable:
        if shard_id not in known:
            raise ArchiveError(f"unknown unavailable shard: {shard_id}")
    return unavailable


def _reference_row(candidate: Candidate) -> dict[str, Any]:
    return {
        "index_key": candidate.key.as_dict(),
        "load_value": candidate.record["load_value"],
        "version_vector": dict(candidate.version_vector),
        "tombstone": False,
        "logical_time": candidate.logical_time,
        "source_shard": candidate.source_shard,
        "shard_priority": candidate.shard_priority,
    }


def _reference_resolve(candidates: list[Candidate]) -> tuple[Candidate, bool]:
    # Deliberately linear and merge-free: scan every candidate against every other
    # candidate, then apply the priority/logical-time conflict rule.
    maximal: list[Candidate] = []
    for candidate in candidates:
        dominated = False
        for other in candidates:
            if other is candidate:
                continue
            if (
                compare_vectors(other.version_vector, candidate.version_vector)
                == "left_dominates"
            ):
                dominated = True
                break
        if not dominated:
            maximal.append(candidate)
    winner = min(maximal, key=candidate_sort_key)
    return winner, winner.tombstone


def build_reference(
    image: Mapping[str, Any],
    query: QuerySpec | Mapping[str, Any],
    *,
    unavailable_overrides: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    loaded = load_image(image)
    spec = query if isinstance(query, QuerySpec) else normalize_query(query)
    unavailable = _unavailable_ids(loaded, spec, unavailable_overrides)

    groups: dict[IndexKey, list[Candidate]] = defaultdict(list)
    contributions: dict[str, dict[str, Any]] = {}
    for shard in loaded["shards"]:
        shard_id = shard["shard_id"]
        if shard_id in unavailable:
            contributions[shard_id] = {
                "shard_id": shard_id,
                "priority": shard["priority"],
                "status": "unavailable",
                "candidate_rows": None,
                "result_rows": None,
                "version_eliminated_rows": None,
                "tombstone_filtered_rows": None,
                "total_accounted_rows": None,
                "conserved": None,
            }
            continue
        candidate_rows = 0
        for sequence, record in enumerate(shard["records"]):
            if not spec.matches(record):
                continue
            candidate_rows += 1
            candidate = Candidate(
                source_shard=shard_id,
                shard_priority=shard["priority"],
                key=IndexKey.from_record(record),
                record=record,
                sequence=sequence,
            )
            groups[candidate.key].append(candidate)
        contributions[shard_id] = {
            "shard_id": shard_id,
            "priority": shard["priority"],
            "status": "available",
            "candidate_rows": candidate_rows,
            "result_rows": 0,
            "version_eliminated_rows": 0,
            "tombstone_filtered_rows": 0,
            "total_accounted_rows": 0,
            "conserved": True,
        }

    results: list[dict[str, Any]] = []
    merged_keys: list[dict[str, Any]] = []
    filtered_keys: list[dict[str, Any]] = []
    for key in sorted(groups):
        candidates = groups[key]
        winner, filtered = _reference_resolve(candidates)
        merged_keys.append(key.as_dict())
        source_shard = winner.source_shard
        if filtered:
            contributions[source_shard]["tombstone_filtered_rows"] += 1
            filtered_keys.append(key.as_dict())
        else:
            results.append(_reference_row(winner))
            contributions[source_shard]["result_rows"] += 1
        for candidate in candidates:
            if candidate is winner:
                continue
            contributions[candidate.source_shard]["version_eliminated_rows"] += 1

    for item in contributions.values():
        if item["status"] == "available":
            item["total_accounted_rows"] = (
                item["result_rows"]
                + item["version_eliminated_rows"]
                + item["tombstone_filtered_rows"]
            )
            item["conserved"] = (
                item["candidate_rows"] == item["total_accounted_rows"]
            )

    ordered = [contributions[shard["shard_id"]] for shard in loaded["shards"]]
    candidate_rows = sum(
        item["candidate_rows"]
        for item in ordered
        if item["status"] == "available"
    )
    result_rows = sum(
        item["result_rows"] for item in ordered if item["status"] == "available"
    )
    filtered_rows = sum(
        item["tombstone_filtered_rows"]
        for item in ordered
        if item["status"] == "available"
    )
    eliminated_rows = sum(
        item["version_eliminated_rows"]
        for item in ordered
        if item["status"] == "available"
    )
    effective_query = spec.as_dict()
    effective_query["unavailable_shards"] = [
        dict(unavailable[shard["shard_id"]])
        for shard in loaded["shards"]
        if shard["shard_id"] in unavailable
    ]
    return {
        "format": FORMAT_BASELINE,
        "partial": bool(unavailable),
        "query": effective_query,
        "results": results,
        "merged_keys": merged_keys,
        "filtered_keys": filtered_keys,
        "missing_shard_ids": [
            shard["shard_id"]
            for shard in loaded["shards"]
            if shard["shard_id"] in unavailable
        ],
        "shard_contributions": ordered,
        "summary": {
            "candidate_rows": candidate_rows,
            "merged_key_count": len(merged_keys),
            "final_result_rows": len(results),
            "tombstone_filtered_rows": filtered_rows,
            "version_eliminated_rows": eliminated_rows,
            "accounting_conserved": (
                candidate_rows == result_rows + eliminated_rows + filtered_rows
                and all(
                    item["conserved"]
                    for item in ordered
                    if item["status"] == "available"
                )
            ),
        },
    }

