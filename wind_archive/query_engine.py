from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Any, Iterable, Mapping, Sequence

from .errors import ArchiveError
from .layout import bucket_for, validate_partition
from .model import (
    FORMAT_IMAGE,
    FORMAT_RESULT,
    IndexKey,
    QuerySpec,
    normalize_query,
    normalize_record,
)
from .versioning import (
    Candidate,
    candidate_view,
    compare_vectors,
    resolve_group,
    result_row,
)


def load_image(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ArchiveError("shard image must be a JSON object")
    fmt = raw.get("format")
    if fmt != FORMAT_IMAGE:
        raise ArchiveError(f"unsupported shard image format: {fmt!r}")
    shards_raw = raw.get("shards")
    if not isinstance(shards_raw, list) or not shards_raw:
        raise ArchiveError("shard image field 'shards' must be a non-empty array")
    shard_count = raw.get("shard_count")
    if isinstance(shard_count, bool) or not isinstance(shard_count, int):
        raise ArchiveError("shard image field 'shard_count' must be an integer")
    if shard_count != len(shards_raw):
        raise ArchiveError(
            f"shard_count={shard_count} does not match {len(shards_raw)} shard entries"
        )

    shards: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    partitions: list[tuple[int, int, str]] = []
    for raw_shard in shards_raw:
        if not isinstance(raw_shard, Mapping):
            raise ArchiveError("each shard must be a JSON object")
        shard_id = raw_shard.get("shard_id")
        if not isinstance(shard_id, str) or not shard_id:
            raise ArchiveError("shard_id must be a non-empty string")
        if shard_id in seen_ids:
            raise ArchiveError(f"duplicate shard_id: {shard_id}")
        seen_ids.add(shard_id)
        priority = raw_shard.get("priority")
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise ArchiveError(f"shard {shard_id} priority must be an integer")
        partition = validate_partition(raw_shard.get("hash_partition"), shard_id)
        partitions.append((partition["start"], partition["end"], shard_id))

        records_raw = raw_shard.get("records")
        if not isinstance(records_raw, list):
            raise ArchiveError(f"shard {shard_id} records must be an array")
        records: list[dict[str, Any]] = []
        previous_key: IndexKey | None = None
        for index, raw_record in enumerate(records_raw):
            record = normalize_record(raw_record)
            key = IndexKey.from_record(record)
            if previous_key is not None and key < previous_key:
                raise ArchiveError(
                    f"shard {shard_id} record {index} is out of index-key order"
                )
            previous_key = key
            records.append(record)
        shards.append(
            {
                "shard_id": shard_id,
                "priority": priority,
                "hash_partition": partition,
                "records": records,
            }
        )

    partitions.sort()
    expected_start = 0
    for start, end, shard_id in partitions:
        if start != expected_start:
            raise ArchiveError(
                f"hash partitions overlap or leave a gap before shard {shard_id}"
            )
        expected_start = end
    if expected_start != partitions[0][1] and len(partitions) == 1:
        expected_start = partitions[0][1]
    if expected_start <= 0:
        raise ArchiveError("hash partition coverage is invalid")
    # The image may legally use a smaller space only if every partition says so,
    # but validate_partition currently fixes the space at 4096.
    if partitions[-1][1] != 4096:
        raise ArchiveError("hash partitions must cover all 4096 buckets")

    result = {
        "format": FORMAT_IMAGE,
        "shard_count": shard_count,
        "shards": shards,
    }
    if isinstance(raw.get("metadata"), Mapping):
        result["metadata"] = dict(raw["metadata"])
    return result


def _normalize_overrides(
    overrides: Iterable[Mapping[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for item in overrides or ():
        if not isinstance(item, Mapping):
            raise ArchiveError("unavailable shard override must be an object")
        shard_id = item.get("shard_id")
        if not isinstance(shard_id, str) or not shard_id:
            raise ArchiveError("unavailable shard override requires shard_id")
        status = item.get("status", "unavailable")
        reason = item.get("reason", "shard marked unavailable")
        if not isinstance(status, str) or not status:
            raise ArchiveError("unavailable shard status must be a non-empty string")
        if not isinstance(reason, str) or not reason:
            raise ArchiveError("unavailable shard reason must be a non-empty string")
        result[shard_id] = {
            "shard_id": shard_id,
            "status": status,
            "reason": reason,
        }
    return result


def _unavailable_map(
    image: Mapping[str, Any],
    query: QuerySpec,
    overrides: Iterable[Mapping[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    known_ids = {shard["shard_id"] for shard in image["shards"]}
    result: dict[str, dict[str, Any]] = {}
    for item in query.unavailable_shards:
        if item["shard_id"] not in known_ids:
            raise ArchiveError(f"query names unknown shard: {item['shard_id']}")
        result[item["shard_id"]] = dict(item)
    for shard_id, item in _normalize_overrides(overrides).items():
        if shard_id not in known_ids:
            raise ArchiveError(f"unavailable override names unknown shard: {shard_id}")
        result[shard_id] = item
    return result


def _affected_key_ranges(
    query: QuerySpec, partition: Mapping[str, Any]
) -> dict[str, Any]:
    point_ranges: list[dict[str, Any]] = []
    affected_points: list[str] = []
    all_affected_blades: list[int] = []
    for point in query.points:
        runs: list[list[int]] = []
        run_start: int | None = None
        previous: int | None = None
        for blade_id in range(query.blade_start, query.blade_end + 1):
            bucket = bucket_for(blade_id, point)
            affected = partition["start"] <= bucket < partition["end"]
            if affected:
                all_affected_blades.append(blade_id)
                if run_start is None:
                    run_start = blade_id
                elif previous is not None and blade_id != previous + 1:
                    runs.append([run_start, previous])
                    run_start = blade_id
                previous = blade_id
            elif run_start is not None:
                runs.append([run_start, previous])
                run_start = None
                previous = None
        if run_start is not None and previous is not None:
            runs.append([run_start, previous])
        if runs:
            affected_points.append(point)
            point_ranges.append({"point": point, "blade_id_ranges": runs})

    if all_affected_blades:
        blade_bounds: dict[str, int] | None = {
            "start": min(all_affected_blades),
            "end": max(all_affected_blades),
        }
    else:
        blade_bounds = None
    return {
        "selection": (
            "all query keys whose sha256(blade_id + U+001F + point) digest mod "
            "4096 falls in [hash_partition.start, hash_partition.end)"
        ),
        "blade_id_bounds": blade_bounds,
        "point_keys": affected_points,
        "key_ranges": point_ranges,
    }


def _missing_shard_report(
    shard: Mapping[str, Any],
    unavailable: Mapping[str, Any],
    query: QuerySpec,
) -> dict[str, Any]:
    return {
        "shard_id": shard["shard_id"],
        "status": unavailable.get("status", "unavailable"),
        "reason": unavailable.get("reason", "shard marked unavailable"),
        "priority": shard["priority"],
        "hash_partition": dict(shard["hash_partition"]),
        "affected_query_keys": _affected_key_ranges(
            query, shard["hash_partition"]
        ),
    }


def _filter_candidate_stream(
    shard: Mapping[str, Any], query: QuerySpec
) -> list[Candidate]:
    candidates: list[Candidate] = []
    for sequence, record in enumerate(shard["records"]):
        if query.matches(record):
            candidates.append(
                Candidate(
                    source_shard=shard["shard_id"],
                    shard_priority=shard["priority"],
                    key=IndexKey.from_record(record),
                    record=record,
                    sequence=sequence,
                )
            )
    return candidates


def _heap_merge(streams: Sequence[Sequence[Candidate]]) -> list[Candidate]:
    heap: list[tuple[Any, ...]] = []
    positions = [0] * len(streams)
    for stream_index, stream in enumerate(streams):
        if stream:
            candidate = stream[0]
            heapq.heappush(
                heap,
                (
                    candidate.key.blade_id,
                    candidate.key.point,
                    candidate.key.collected_at,
                    candidate.shard_priority,
                    candidate.source_shard,
                    candidate.sequence,
                    stream_index,
                    candidate,
                ),
            )
    merged: list[Candidate] = []
    while heap:
        (
            _blade_id,
            _point,
            _collected_at,
            _priority,
            _source_shard,
            _sequence,
            stream_index,
            candidate,
        ) = heapq.heappop(heap)
        merged.append(candidate)
        positions[stream_index] += 1
        next_index = positions[stream_index]
        if next_index < len(streams[stream_index]):
            following = streams[stream_index][next_index]
            heapq.heappush(
                heap,
                (
                    following.key.blade_id,
                    following.key.point,
                    following.key.collected_at,
                    following.shard_priority,
                    following.source_shard,
                    following.sequence,
                    stream_index,
                    following,
                ),
            )
    return merged


def _tombstone_filter_reason(
    resolution: Mapping[str, Any], winner: Candidate
) -> tuple[str, list[Candidate]]:
    live_candidates = [
        candidate for candidate in resolution["ordered"] if not candidate.tombstone
    ]
    concurrent_maxima = resolution["basis"].startswith("concurrent_conflict")
    if not live_candidates:
        return "latest winning tombstone suppresses an all-tombstone key", []
    dominated_live: list[Candidate] = []
    for live in live_candidates:
        if compare_vectors(winner.version_vector, live.version_vector) == "left_dominates":
            dominated_live.append(live)
    if concurrent_maxima:
        return (
            "winning tombstone beats concurrent live versions by shard priority "
            "and logical time",
            dominated_live,
        )
    if len(dominated_live) == len(live_candidates):
        return "tombstone version dominates all live versions", dominated_live
    return "winning tombstone suppresses the index key", dominated_live


def _account_conservation(contributions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    available = [item for item in contributions if item["status"] == "available"]
    candidate_rows = sum(item["candidate_rows"] for item in available)
    result_rows = sum(item["result_rows"] for item in available)
    eliminated_rows = sum(item["version_eliminated_rows"] for item in available)
    filtered_rows = sum(item["tombstone_filtered_rows"] for item in available)
    accounted_rows = result_rows + eliminated_rows + filtered_rows
    return {
        "available_shards": len(available),
        "candidate_rows_sum": candidate_rows,
        "result_rows_sum": result_rows,
        "version_eliminated_rows_sum": eliminated_rows,
        "tombstone_filtered_rows_sum": filtered_rows,
        "accounted_rows_sum": accounted_rows,
        "candidate_equals_accounted": candidate_rows == accounted_rows,
        "per_shard_conserved": all(item["conserved"] for item in available),
        "conserved": candidate_rows == accounted_rows
        and all(item["conserved"] for item in available),
    }


def run_query(
    image: Mapping[str, Any],
    query: QuerySpec | Mapping[str, Any],
    *,
    unavailable_overrides: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    loaded = load_image(image)
    spec = query if isinstance(query, QuerySpec) else normalize_query(query)
    unavailable = _unavailable_map(loaded, spec, unavailable_overrides)

    contributions: dict[str, dict[str, Any]] = {}
    streams: list[list[Candidate]] = []
    missing_reports: list[dict[str, Any]] = []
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
                "missing_status": unavailable[shard_id]["status"],
                "missing_reason": unavailable[shard_id]["reason"],
            }
            missing_reports.append(
                _missing_shard_report(shard, unavailable[shard_id], spec)
            )
            continue
        stream = _filter_candidate_stream(shard, spec)
        streams.append(stream)
        contributions[shard_id] = {
            "shard_id": shard_id,
            "priority": shard["priority"],
            "status": "available",
            "candidate_rows": len(stream),
            "result_rows": 0,
            "version_eliminated_rows": 0,
            "tombstone_filtered_rows": 0,
            "total_accounted_rows": 0,
            "conserved": True,
        }

    merged = _heap_merge(streams)

    results: list[dict[str, Any]] = []
    version_resolutions: list[dict[str, Any]] = []
    tombstone_filters: list[dict[str, Any]] = []
    tombstone_resolutions: list[dict[str, Any]] = []
    merged_keys: list[dict[str, Any]] = []
    gaps: list[str] = []
    current_key: IndexKey | None = None
    group: list[Candidate] = []

    def consume_group(candidates: list[Candidate]) -> None:
        resolution = resolve_group(candidates)
        winner: Candidate = resolution["winner"]
        merged_keys.append(winner.key.as_dict())
        if resolution["outcome"] == "visible":
            results.append(result_row(winner))
            contributions[winner.source_shard]["result_rows"] += 1
        else:
            contributions[winner.source_shard]["tombstone_filtered_rows"] += 1
            reason, dominated_live = _tombstone_filter_reason(resolution, winner)
            tombstone_filters.append(
                {
                    "index_key": winner.key.as_dict(),
                    "source_shards": [winner.source_shard],
                    "tombstone": candidate_view(winner),
                    "reason": reason,
                    "covered_live_versions": [
                        candidate_view(candidate) for candidate in dominated_live
                    ],
                }
            )

        for candidate in resolution["ordered"]:
            if candidate is winner:
                continue
            contributions[candidate.source_shard]["version_eliminated_rows"] += 1

        if len(candidates) > 1:
            version_resolutions.append(resolution["resolution"])
        if resolution["tombstones"]:
            tombstone_resolutions.append(
                {
                    "index_key": winner.key.as_dict(),
                    "effective": resolution["outcome"] == "tombstone_filtered",
                    "winner_source_shard": winner.source_shard,
                    "tombstones": resolution["tombstones"],
                }
            )

    for candidate in merged:
        if current_key is not None and candidate.key != current_key:
            consume_group(group)
            group = []
        if current_key is not None and candidate.key < current_key:
            gaps.append(
                f"{current_key.as_dict()!r} -> {candidate.key.as_dict()!r}"
            )
        current_key = candidate.key
        group.append(candidate)
    if group:
        consume_group(group)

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

    ordered_contributions = [
        contributions[shard["shard_id"]] for shard in loaded["shards"]
    ]
    conservation = _account_conservation(ordered_contributions)
    candidate_rows = conservation["candidate_rows_sum"]
    tombstone_filtered_rows = conservation["tombstone_filtered_rows_sum"]
    partial = bool(missing_reports)

    summary = {
        "shard_count": loaded["shard_count"],
        "partial": partial,
        "completeness": "partial" if partial else "complete",
        "available_shard_count": len(streams),
        "missing_shard_count": len(missing_reports),
        "candidate_rows": candidate_rows,
        "merged_key_count": len(merged_keys),
        "final_result_rows": len(results),
        "visible_winner_rows": len(results),
        "winning_rows": len(results) + tombstone_filtered_rows,
        "filtered_tombstone_rows": tombstone_filtered_rows,
        "filtered_tombstone_keys": len(tombstone_filters),
        "resolved_duplicate_keys": len(version_resolutions),
        "version_eliminated_rows": conservation["version_eliminated_rows_sum"],
        "tombstone_filtered_rows": tombstone_filtered_rows,
        "accounting_conserved": conservation["conserved"],
        "merge_order_valid": not gaps,
    }

    effective_query = spec.as_dict()
    effective_query["unavailable_shards"] = [
        dict(unavailable[shard["shard_id"]])
        for shard in loaded["shards"]
        if shard["shard_id"] in unavailable
    ]
    return {
        "format": FORMAT_RESULT,
        "partial": partial,
        "query": effective_query,
        "results": results,
        "merged_keys": merged_keys,
        "version_resolutions": version_resolutions,
        "tombstone_filters": tombstone_filters,
        "tombstone_resolutions": tombstone_resolutions,
        "missing_shards": missing_reports,
        "shard_contributions": ordered_contributions,
        "accounting": conservation,
        "summary": summary,
    }

