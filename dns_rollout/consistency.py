"""Batch-level consistency checks across repeated publications."""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def _align_key(decision: dict[str, Any]) -> Any:
    seq = decision.get("batch_seq")
    return seq if seq is not None else decision.get("batch_id")


def _association_match_key(pair: dict[str, Any]) -> str:
    scenario = pair.get("scenario_key")
    role = pair.get("instance_role")
    if scenario:
        return "scenario:" + "|".join(
            str(part) for part in (pair.get("batch_seq"), scenario, role or pair.get("instance_id"))
        )
    return "id:" + "|".join(
        str(part) for part in (pair.get("batch_seq"), pair.get("alert_id"), pair.get("instance_id"))
    )


def _causal_index(causal_chains: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {chain["pair_id"]: chain for chain in causal_chains if chain.get("pair_id")}


def _batch_snapshot(
    release_id: str,
    decisions: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    causal_by_pair: dict[str, dict[str, Any]],
) -> dict[Any, dict[str, Any]]:
    decision_by_key: dict[Any, dict[str, Any]] = {}
    for decision in decisions:
        if decision.get("release_id") == release_id:
            decision_by_key[_align_key(decision)] = decision

    pairs_by_key: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for pair in associations:
        if pair.get("release_id") == release_id:
            pairs_by_key[_align_key(pair)].append(pair)

    snapshot: dict[Any, dict[str, Any]] = {}
    for align_key, decision in decision_by_key.items():
        pairs = pairs_by_key.get(align_key, [])
        causal_statuses = []
        for pair in pairs:
            chain = causal_by_pair.get(pair["pair_id"])
            if chain:
                causal_statuses.append(
                    {
                        "match_key": _association_match_key(pair),
                        "pair_id": pair["pair_id"],
                        "chain_id": chain.get("chain_id"),
                        "causal_status": chain.get("causal_status"),
                        "causal_code": chain.get("causal_code"),
                    }
                )
        evidence = decision.get("evidence", {})
        snapshot[align_key] = {
            "release_id": release_id,
            "batch_id": decision.get("batch_id"),
            "batch_seq": decision.get("batch_seq"),
            "decision": decision.get("decision"),
            "decision_code": decision.get("decision_code"),
            "gate_status": decision.get("gate_status"),
            "probe_failure_sequences": list(evidence.get("probe_failure_sequences", [])),
            "association_pairs": pairs,
            "association_match_keys": [_association_match_key(pair) for pair in pairs],
            "alert_ids": sorted({pair.get("alert_id") for pair in pairs if pair.get("alert_id")}),
            "causal_statuses": causal_statuses,
        }
    return snapshot


def _compare_batch(
    old: dict[str, Any] | None,
    new: dict[str, Any] | None,
    *,
    old_release: str,
    new_release: str,
    align_key: Any,
) -> dict[str, Any] | None:
    if old is None and new is None:
        return None

    old_keys = set(old["association_match_keys"]) if old else set()
    new_keys = set(new["association_match_keys"]) if new else set()
    added_keys = sorted(new_keys - old_keys)
    removed_keys = sorted(old_keys - new_keys)

    old_causal = {item["match_key"]: item for item in (old or {}).get("causal_statuses", [])}
    new_causal = {item["match_key"]: item for item in (new or {}).get("causal_statuses", [])}
    causal_flips: list[dict[str, Any]] = []
    for match_key in sorted(old_keys & new_keys):
        old_status = old_causal.get(match_key)
        new_status = new_causal.get(match_key)
        if old_status and new_status and old_status["causal_status"] != new_status["causal_status"]:
            causal_flips.append(
                {
                    "match_key": match_key,
                    "old": old_status,
                    "new": new_status,
                }
            )

    decision_changed = bool(
        old and new and old.get("decision") != new.get("decision")
    )
    gate_changed = bool(
        old and new
        and (
            old.get("gate_status") != new.get("gate_status")
            or old.get("probe_failure_sequences") != new.get("probe_failure_sequences")
        )
    )

    sources: list[str] = []
    if added_keys:
        sources.append("association_added")
    if removed_keys:
        sources.append("association_removed")
    if causal_flips:
        sources.append("causal_flip")
    if decision_changed:
        sources.append("decision_change")
    if gate_changed:
        sources.append("gate_result_change")

    if not sources and old is not None and new is None:
        sources.append("batch_missing_in_new_release")
    if not sources and old is None and new is not None:
        sources.append("batch_added_in_new_release")

    involves_gate_failure_alert = False
    if causal_flips:
        involves_gate_failure_alert = any(
            item["old"]["causal_status"] == "established"
            or item["new"]["causal_status"] == "established"
            or item["old"]["causal_code"] in {"PROBE_FAILURE_AFTER_ALERT", "NO_PRIOR_PROBE_FAILURE"}
            or item["new"]["causal_code"] in {"PROBE_FAILURE_AFTER_ALERT", "NO_PRIOR_PROBE_FAILURE"}
            for item in causal_flips
        )
    if added_keys or removed_keys:
        for snapshot in (old, new):
            if not snapshot:
                continue
            if snapshot.get("probe_failure_sequences") or snapshot.get("gate_status") in {"failed", "degraded"}:
                involved_keys = set(snapshot["association_match_keys"])
                if involved_keys & (added_keys_set := set(added_keys) | set(removed_keys)):
                    involves_gate_failure_alert = True

    batch_id = (new or old or {}).get("batch_id")
    batch_seq = (new or old or {}).get("batch_seq")
    difference = {
        "align_key": align_key,
        "batch_seq": batch_seq,
        "batch_id": batch_id,
        "release_pair": [old_release, new_release],
        "old_release": old_release,
        "new_release": new_release,
        "has_difference": bool(sources),
        "difference_sources": sources,
        "involves_gate_failure_alert": involves_gate_failure_alert,
        "association_count_old": len(old["association_pairs"]) if old else 0,
        "association_count_new": len(new["association_pairs"]) if new else 0,
        "association_keys_added": added_keys,
        "association_keys_removed": removed_keys,
        "causal_flips": causal_flips,
        "decision_change": {
            "old_decision": old.get("decision") if old else None,
            "new_decision": new.get("decision") if new else None,
            "old_decision_code": old.get("decision_code") if old else None,
            "new_decision_code": new.get("decision_code") if new else None,
        }
        if decision_changed else None,
        "gate_change": {
            "old_gate_status": old.get("gate_status") if old else None,
            "new_gate_status": new.get("gate_status") if new else None,
            "old_probe_failure_sequences": old.get("probe_failure_sequences") if old else [],
            "new_probe_failure_sequences": new.get("probe_failure_sequences") if new else [],
        }
        if gate_changed else None,
        "old_alert_ids": old.get("alert_ids", []) if old else [],
        "new_alert_ids": new.get("alert_ids", []) if new else [],
    }
    return difference


def build_consistency(
    decisions: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    causal_chains: list[dict[str, Any]],
) -> dict[str, Any]:
    causal_by_pair = _causal_index(causal_chains)
    releases = sorted({decision.get("release_id", "default") for decision in decisions})
    snapshots = {
        release: _batch_snapshot(release, decisions, associations, causal_by_pair)
        for release in releases
    }

    comparisons: list[dict[str, Any]] = []
    all_differences: list[dict[str, Any]] = []

    for old_release, new_release in zip(releases, releases[1:]):
        old_snapshot = snapshots[old_release]
        new_snapshot = snapshots[new_release]
        align_keys = sorted(
            set(old_snapshot) | set(new_snapshot),
            key=lambda key: (key is None, key if isinstance(key, int) else str(key)),
        )
        batch_differences: list[dict[str, Any]] = []
        for align_key in align_keys:
            difference = _compare_batch(
                old_snapshot.get(align_key),
                new_snapshot.get(align_key),
                old_release=old_release,
                new_release=new_release,
                align_key=align_key,
            )
            if difference is not None and difference["has_difference"]:
                batch_differences.append(difference)
                all_differences.append(difference)

        comparisons.append(
            {
                "old_release": old_release,
                "new_release": new_release,
                "batch_differences": batch_differences,
            }
        )

    ordered_differences = sorted(
        all_differences,
        key=lambda item: (
            item["old_release"],
            item["new_release"],
            item["batch_seq"] is None,
            item["batch_seq"] if isinstance(item["batch_seq"], int) else 10**18,
            str(item["batch_id"]),
        ),
    )
    first_difference = ordered_differences[0] if ordered_differences else None
    gate_differences = [item for item in ordered_differences if item.get("involves_gate_failure_alert")]
    first_gate_failure_difference = gate_differences[0] if gate_differences else None

    if first_gate_failure_difference:
        first_summary = (
            f"首个门控失败告警关联差异出现在批次 "
            f"{first_gate_failure_difference['batch_id']}（序号 "
            f"{first_gate_failure_difference['batch_seq']}），"
            f"发布 {first_gate_failure_difference['old_release']} -> "
            f"{first_gate_failure_difference['new_release']}；"
            f"差异来源：{', '.join(first_gate_failure_difference['difference_sources'])}。"
        )
    elif first_difference:
        first_summary = (
            f"首个批次差异出现在 {first_difference['batch_id']}，"
            f"来源：{', '.join(first_difference['difference_sources'])}。"
        )
    else:
        first_summary = "各次发布按批次序号对齐后未发现差异。"

    return {
        "schema": "dns-rollout-consistency/1",
        "release_order": releases,
        "comparisons": comparisons,
        "all_differences": ordered_differences,
        "first_difference": first_difference,
        "first_gate_failure_alert_difference": first_gate_failure_difference,
        "summary": first_summary,
    }


def build_consistency_from_store_records(
    decisions: list[dict[str, Any]],
    associations: list[dict[str, Any]],
    causal_chains: list[dict[str, Any]],
) -> dict[str, Any]:
    """Alias used by the replay/consistency CLI after loading version bundles."""
    return build_consistency(decisions, associations, causal_chains)
