from __future__ import annotations

from typing import Any, Iterable, Mapping

from .baseline import build_reference
from .io_utils import canonical_json
from .model import FORMAT_VERIFICATION, FORMAT_RESULT, QuerySpec, normalize_query
from .query_engine import load_image, run_query


def _check(name: str, passed: bool, detail: Any) -> dict[str, Any]:
    return {"name": name, "passed": bool(passed), "detail": detail}


def _key_tuple(value: Mapping[str, Any]) -> tuple[Any, ...]:
    return (value["blade_id"], value["point"], value["collected_at"])


def _ledger_fields() -> tuple[str, ...]:
    return (
        "candidate_rows",
        "result_rows",
        "version_eliminated_rows",
        "tombstone_filtered_rows",
        "total_accounted_rows",
    )


def verify_query(
    image: Mapping[str, Any],
    query: QuerySpec | Mapping[str, Any],
    *,
    unavailable_overrides: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    loaded = load_image(image)
    spec = query if isinstance(query, QuerySpec) else normalize_query(query)
    first = run_query(
        loaded, spec, unavailable_overrides=unavailable_overrides
    )
    second = run_query(
        loaded, spec, unavailable_overrides=unavailable_overrides
    )
    reference = build_reference(
        loaded, spec, unavailable_overrides=unavailable_overrides
    )

    checks: list[dict[str, Any]] = []
    checks.append(
        _check(
            "result_format",
            first.get("format") == FORMAT_RESULT,
            {"actual": first.get("format"), "expected": FORMAT_RESULT},
        )
    )
    checks.append(
        _check(
            "deterministic_repeated_query_bytes",
            canonical_json(first) == canonical_json(second),
            "two repeated in-process executions serialize identically",
        )
    )
    checks.append(
        _check(
            "multiway_merge_matches_independent_linear_baseline",
            first["results"] == reference["results"],
            {
                "merged_rows": len(first["results"]),
                "reference_rows": len(reference["results"]),
            },
        )
    )
    checks.append(
        _check(
            "merged_key_sequence_matches_reference",
            first["merged_keys"] == reference["merged_keys"],
            {
                "merged_keys": len(first["merged_keys"]),
                "reference_keys": len(reference["merged_keys"]),
            },
        )
    )

    merged_tuples = [_key_tuple(item) for item in first["merged_keys"]]
    result_tuples = [
        _key_tuple(item["index_key"]) for item in first["results"]
    ]
    checks.append(
        _check(
            "merged_key_sequence_is_strictly_ordered",
            merged_tuples == sorted(merged_tuples)
            and len(merged_tuples) == len(set(merged_tuples)),
            {"key_count": len(merged_tuples)},
        )
    )
    checks.append(
        _check(
            "visible_results_are_unique_and_ordered",
            result_tuples == sorted(result_tuples)
            and len(result_tuples) == len(set(result_tuples)),
            {"result_count": len(result_tuples)},
        )
    )
    checks.append(
        _check(
            "merge_reports_no_key_order_gap",
            first["summary"]["merge_order_valid"]
            and not any(
                merged_tuples[index] > merged_tuples[index + 1]
                for index in range(len(merged_tuples) - 1)
            ),
            first["summary"]["merge_order_valid"],
        )
    )

    available_rows = [
        item
        for item in first["shard_contributions"]
        if item["status"] == "available"
    ]
    candidate_sum = sum(item["candidate_rows"] for item in available_rows)
    result_sum = sum(item["result_rows"] for item in available_rows)
    eliminated_sum = sum(
        item["version_eliminated_rows"] for item in available_rows
    )
    filtered_sum = sum(
        item["tombstone_filtered_rows"] for item in available_rows
    )
    checks.append(
        _check(
            "candidate_rows_equal_sum_of_shard_contributions",
            candidate_sum == first["summary"]["candidate_rows"],
            {
                "candidate_rows": candidate_sum,
                "summary_candidate_rows": first["summary"]["candidate_rows"],
            },
        )
    )
    checks.append(
        _check(
            "per_shard_ledgers_conserve",
            all(item["conserved"] for item in available_rows)
            and all(
                item["candidate_rows"]
                == item["result_rows"]
                + item["version_eliminated_rows"]
                + item["tombstone_filtered_rows"]
                for item in available_rows
            ),
            {"available_shards": len(available_rows)},
        )
    )
    checks.append(
        _check(
            "global_ledger_conserves",
            first["accounting"]["conserved"]
            and candidate_sum == result_sum + eliminated_sum + filtered_sum,
            {
                "candidate": candidate_sum,
                "result": result_sum,
                "version_eliminated": eliminated_sum,
                "tombstone_filtered": filtered_sum,
            },
        )
    )
    checks.append(
        _check(
            "final_result_rows_equal_visible_winners",
            len(first["results"])
            == result_sum
            == first["summary"]["final_result_rows"]
            == first["summary"]["visible_winner_rows"],
            {
                "serialized_results": len(first["results"]),
                "result_rows": result_sum,
                "summary_rows": first["summary"]["final_result_rows"],
            },
        )
    )
    checks.append(
        _check(
            "winning_rows_include_filtered_tombstone_winners",
            first["summary"]["winning_rows"]
            == result_sum + filtered_sum,
            {
                "winning_rows": first["summary"]["winning_rows"],
                "result_plus_tombstone_filters": result_sum + filtered_sum,
            },
        )
    )

    eliminated_in_resolutions = sum(
        len(item["eliminated"]) for item in first["version_resolutions"]
    )
    checks.append(
        _check(
            "every_version_elimination_is_reported",
            eliminated_in_resolutions == eliminated_sum,
            {
                "resolution_eliminations": eliminated_in_resolutions,
                "ledger_eliminations": eliminated_sum,
            },
        )
    )
    checks.append(
        _check(
            "duplicate_key_resolution_count_matches_summary",
            len(first["version_resolutions"])
            == first["summary"]["resolved_duplicate_keys"],
            {"resolved_duplicate_keys": len(first["version_resolutions"])},
        )
    )
    checks.append(
        _check(
            "tombstone_filter_ledger_matches_filter_records",
            len(first["tombstone_filters"]) == filtered_sum,
            {
                "tombstone_filters": len(first["tombstone_filters"]),
                "ledger_filtered_rows": filtered_sum,
            },
        )
    )
    checks.append(
        _check(
            "eliminated_versions_identify_source_shards",
            all(
                item.get("source_shard")
                for resolution in first["version_resolutions"]
                for item in resolution["eliminated"]
            ),
            "all eliminated candidates contain source_shard",
        )
    )

    query_ledger = {
        item["shard_id"]: item for item in first["shard_contributions"]
    }
    reference_ledger = {
        item["shard_id"]: item for item in reference["shard_contributions"]
    }
    ledger_fields = _ledger_fields()
    ledger_match = all(
        query_ledger[shard_id]["status"] == reference_ledger[shard_id]["status"]
        and all(
            query_ledger[shard_id][field] == reference_ledger[shard_id][field]
            for field in ledger_fields
        )
        for shard_id in reference_ledger
    )
    checks.append(
        _check(
            "shard_ledger_matches_independent_baseline",
            ledger_match,
            {"shards_compared": len(reference_ledger)},
        )
    )

    missing_ids = [item["shard_id"] for item in first["missing_shards"]]
    checks.append(
        _check(
            "partial_result_matches_missing_shard_set",
            first["partial"] == bool(missing_ids)
            and missing_ids == reference["missing_shard_ids"],
            {
                "partial": first["partial"],
                "missing_shards": missing_ids,
            },
        )
    )
    shard_map = {
        shard["shard_id"]: shard for shard in loaded["shards"]
    }
    missing_entries_well_formed = all(
        item["hash_partition"] == shard_map[item["shard_id"]]["hash_partition"]
        and item["affected_query_keys"]["selection"].startswith(
            "all query keys whose sha256"
        )
        for item in first["missing_shards"]
    )
    checks.append(
        _check(
            "missing_shards_expose_responsible_hash_partition",
            missing_entries_well_formed,
            {"missing_shards": len(missing_ids)},
        )
    )
    contributions_for_missing = [
        item
        for item in first["shard_contributions"]
        if item["shard_id"] in set(missing_ids)
    ]
    checks.append(
        _check(
            "unavailable_shards_are_not_reported_as_empty_success",
            all(
                item["status"] == "unavailable"
                and all(item[field] is None for field in ledger_fields)
                for item in contributions_for_missing
            ),
            {"missing_shards": len(contributions_for_missing)},
        )
    )
    checks.append(
        _check(
            "no_visible_result_comes_from_a_missing_shard",
            all(
                row["source_shard"] not in set(missing_ids)
                for row in first["results"]
            ),
            {"result_rows": len(first["results"])},
        )
    )
    checks.append(
        _check(
            "all_image_shards_appear_in_ledger",
            len(first["shard_contributions"]) == loaded["shard_count"],
            {
                "ledger_shards": len(first["shard_contributions"]),
                "image_shards": loaded["shard_count"],
            },
        )
    )

    passed = all(item["passed"] for item in checks)
    return {
        "format": FORMAT_VERIFICATION,
        "passed": passed,
        "checks": checks,
        "summary": {
            "check_count": len(checks),
            "failed_checks": [
                item["name"] for item in checks if not item["passed"]
            ],
            "query_summary": first["summary"],
            "baseline_summary": reference["summary"],
            "partial": first["partial"],
            "missing_shards": missing_ids,
        },
    }

