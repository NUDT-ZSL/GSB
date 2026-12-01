"""Canonical per-shard comparison between full and local recomputation."""

from __future__ import annotations

from typing import Any


def first_difference(expected: Any, actual: Any, path: str = "") -> dict | None:
    """Return the first structural difference in deterministic insertion order."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key, expected_value in expected.items():
            current_path = f"{path}.{key}" if path else str(key)
            if key not in actual:
                return {
                    "field": current_path,
                    "expected": expected_value,
                    "actual": "<missing>",
                }
            difference = first_difference(expected_value, actual[key], current_path)
            if difference:
                return difference
        for key in actual:
            if key not in expected:
                current_path = f"{path}.{key}" if path else str(key)
                return {"field": current_path, "expected": "<missing>", "actual": actual[key]}
        return None

    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            return {
                "field": path or "$",
                "expected_length": len(expected),
                "actual_length": len(actual),
                "expected": expected[:5],
                "actual": actual[:5],
            }
        for index, (expected_item, actual_item) in enumerate(zip(expected, actual)):
            difference = first_difference(
                expected_item, actual_item, f"{path}[{index}]" if path else f"[{index}]"
            )
            if difference:
                return difference
        return None

    if expected != actual:
        return {"field": path or "$", "expected": expected, "actual": actual}
    return None


def shard_snapshot(result: dict, shard_id: str) -> dict:
    """Extract the shard-facing ranking, chain, node account and failures."""
    metric = next(
        (item for item in result.get("shard_metrics", []) if item.get("shard_id") == shard_id),
        None,
    )
    if metric is None:
        metric = {}

    metric_fields = {
        field: metric.get(field)
        for field in (
            "access_count",
            "attributed_access_count",
            "hit_count",
            "origin_count",
            "marker_conflict_count",
            "origin_ratio",
            "origin_ratio_exact",
            "rank",
            "hot_tier",
            "window_evidence",
        )
    }

    chain = sorted(
        (item for item in result.get("attribution_chain", []) if item.get("shard_id") == shard_id),
        key=lambda item: (str(item.get("job_id")), str(item.get("node_id"))),
    )
    chain_view = [
        {
            "job_id": item.get("job_id"),
            "node_id": item.get("node_id"),
            "event_count": item.get("event_count"),
            "source_seq_min": item.get("source_seq_min"),
            "source_seq_max": item.get("source_seq_max"),
            "source_seq_ranges": item.get("source_seq_ranges"),
        }
        for item in chain
    ]

    node_accounts: dict[str, dict] = {}
    for account in result.get("node_accounts", []):
        shard_account = next(
            (
                item
                for item in account.get("shard_accounts", [])
                if item.get("shard_id") == shard_id
            ),
            None,
        )
        if shard_account is not None:
            node_accounts[account["node_id"]] = {
                "access_count": shard_account.get("access_count"),
                "hit_count": shard_account.get("hit_count"),
                "origin_count": shard_account.get("origin_count"),
                "capacity_mbps": account.get("capacity_mbps"),
                "capacity_bytes_per_load_window": account.get(
                    "capacity_bytes_per_load_window"
                ),
            }

    failures = sorted(
        (
            item
            for item in result.get("failure_classifications", [])
            if item.get("shard_id") == shard_id
        ),
        key=lambda item: str(item.get("event_id")),
    )
    failure_view = [
        {
            "event_id": item.get("event_id"),
            "classification": item.get("classification"),
            "node_id": item.get("node_id"),
            "evidence": item.get("evidence"),
        }
        for item in failures
    ]

    return {
        "hot_ranking_metric": metric_fields,
        "attribution_chain": chain_view,
        "node_accounts": node_accounts,
        "failure_classifications": failure_view,
    }


def compare_shard_results(full_result: dict, local_result: dict) -> dict:
    """Compare every shard present in either result and locate first divergence."""
    full_ids = {item["shard_id"] for item in full_result.get("shard_metrics", [])}
    local_ids = {item["shard_id"] for item in local_result.get("shard_metrics", [])}
    shard_ids = sorted(full_ids | local_ids)

    comparisons: list[dict] = []
    first_divergent: dict | None = None
    matched_count = 0

    for shard_id in shard_ids:
        full_snapshot = shard_snapshot(full_result, shard_id)
        local_snapshot = shard_snapshot(local_result, shard_id)
        difference = first_difference(full_snapshot, local_snapshot)
        if difference is None:
            matched_count += 1
            comparisons.append({"shard_id": shard_id, "status": "MATCH"})
            continue

        comparison = {
            "shard_id": shard_id,
            "status": "DIVERGENT",
            "first_difference": difference,
        }
        comparisons.append(comparison)
        if first_divergent is None:
            first_divergent = {"shard_id": shard_id, **difference}

    return {
        "comparison_scope": "per_shard_hot_ranking_chain_node_accounts_failures",
        "compared_shard_count": len(shard_ids),
        "matched_shard_count": matched_count,
        "divergent_shard_count": len(shard_ids) - matched_count,
        "no_divergence": first_divergent is None,
        "first_divergent_shard_id": first_divergent["shard_id"] if first_divergent else None,
        "first_difference": first_divergent,
        "shard_comparisons": comparisons,
    }
