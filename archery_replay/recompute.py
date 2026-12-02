from __future__ import annotations

import copy
import re
from typing import Any, Iterable

from .model import (
    ActionDeclaration,
    Member,
    Scenario,
    TrainingEvent,
    canonical_event_order,
)


def _action_declared_map(result: dict[str, Any]) -> dict[str, int]:
    actions = result["parameter_version"]["payload"]["actions"]
    return {
        item["action_id"]: item["declared_at"]
        for item in actions
        if isinstance(item, dict) and "action_id" in item
    }


def _changed_scope(
    baseline: dict[str, Any], revised: dict[str, Any]
) -> tuple[list[str], int, bool, dict[str, int]]:
    base_payload = baseline["parameter_version"]["payload"]
    rev_payload = revised["parameter_version"]["payload"]
    global_changed = (
        base_payload.get("default_overflow_threshold")
        != rev_payload.get("default_overflow_threshold")
    )
    base_members = {
        item["member_id"]: item
        for item in base_payload["members"]
    }
    rev_members = {
        item["member_id"]: item
        for item in rev_payload["members"]
    }
    changed_ids = sorted(
        member_id
        for member_id in set(base_members) | set(rev_members)
        if base_members.get(member_id) != rev_members.get(member_id)
    )
    base_actions = {
        item["action_id"]: item for item in base_payload["actions"]
    }
    rev_actions = {
        item["action_id"]: item for item in rev_payload["actions"]
    }
    if base_actions != rev_actions or base_payload["events"] != rev_payload["events"]:
        global_changed = True

    member_cutoffs = {
        member_id: min(
            [
                item["declared_at"]
                for item in rev_payload["actions"]
                if item["member_id"] == member_id
            ]
            or [0]
        )
        for member_id in changed_ids
    }
    if global_changed:
        cutoff = 0
        member_cutoffs = {member_id: 0 for member_id in changed_ids}
    else:
        cutoff = min(member_cutoffs.values()) if member_cutoffs else 0
    return changed_ids, cutoff, global_changed, member_cutoffs


def _merge_time_records(
    baseline_items: Iterable[dict[str, Any]],
    revised_items: Iterable[dict[str, Any]],
    cutoff: int,
) -> list[dict[str, Any]]:
    merged = [
        copy.deepcopy(item)
        for item in baseline_items
        if isinstance(item, dict) and item.get("time", -1) < cutoff
    ]
    merged.extend(
        copy.deepcopy(item)
        for item in revised_items
        if isinstance(item, dict) and item.get("time", -1) >= cutoff
    )
    return merged


def _scenario_for_suffix(
    revised: dict[str, Any], cutoff: int
) -> Scenario:
    payload = revised["parameter_version"]["payload"]
    default_threshold = payload["default_overflow_threshold"]
    members = {
        item["member_id"]: Member(
            member_id=item["member_id"],
            prep_duration=item["prep_duration"],
            aim_duration=item["aim_duration"],
            recovery_amount=item["recovery_amount"],
            initial_action_value=item["initial_action_value"],
            priority=item.get("priority", 1000),
            overflow_threshold=item.get("overflow_threshold", default_threshold),
        )
        for item in payload["members"]
    }
    actions = [
        ActionDeclaration(
            action_id=item["action_id"],
            member_id=item["member_id"],
            declared_at=item["declared_at"],
            required_action_value=item["required_action_value"],
            prerequisite=item.get("prerequisite"),
            interruptible=bool(item["interruptible"]),
            rush_priority=item.get("rush_priority"),
        )
        for item in payload["actions"]
        if item["declared_at"] >= cutoff
        and item["member_id"] in members
    ]
    events = [
        TrainingEvent(
            event_id=item["event_id"],
            event_type=item["type"],
            time=item["time"],
            member_id=item.get("member_id"),
            note=item.get("note", ""),
        )
        for item in payload["events"]
        if item["time"] >= cutoff
    ]
    return Scenario(
        seed=payload["seed"],
        default_overflow_threshold=default_threshold,
        members=members,
        actions=sorted(actions, key=lambda item: item.action_id),
        events=sorted(events, key=canonical_event_order),
        issues=[],
        version=revised["version"],
    )


def _normalize_firing_order(items: list[dict[str, Any]]) -> None:
    items.sort(
        key=lambda item: (
            item["time"],
            item.get("tie_basis_id") or "",
            item["seq"],
        )
    )
    for index, item in enumerate(items, start=1):
        item["seq"] = index
        item["round"] = index


def _normalized_note(note: str) -> str:
    return re.sub(r"(?:O|D|F|S|T|P)-\S+", "", note).strip()


def _rebuild_stats(
    result: dict[str, Any], member_ids: Iterable[str]
) -> dict[str, dict[str, Any]]:
    normalized_member_ids = [
        item["member_id"] if isinstance(item, dict) else item
        for item in member_ids
    ]
    stats = {
        member_id: {
            "member_id": member_id,
            "fire_count": 0,
            "cancel_count": 0,
            "tie_loss_count": 0,
            "overflow_count": 0,
            "interrupted_action_values": [],
            "average_interrupted_action_value": 0.0,
        }
        for member_id in sorted(normalized_member_ids)
    }
    for event in result["firing_events"]:
        stats[event["member_id"]]["fire_count"] += 1
    for decision in result["cancellations"]:
        entry = stats[decision["member_id"]]
        entry["cancel_count"] += 1
        entry["interrupted_action_values"].append(
            decision["remaining_action_value"]
        )
    for tie in result["tie_decisions"]:
        for loser in tie["losers"]:
            stats[loser["member_id"]]["tie_loss_count"] += 1
    for item in result["overflow_records"]:
        stats[item["member_id"]]["overflow_count"] += item["extra_shot_rights"]
    for entry in stats.values():
        values = entry["interrupted_action_values"]
        entry["average_interrupted_action_value"] = (
            round(sum(values) / len(values), 2) if values else 0.0
        )
    return stats


def local_recompute(
    baseline: dict[str, Any],
    revised: dict[str, Any],
) -> dict[str, Any]:
    changed_members, cutoff, global_changed, member_cutoffs = _changed_scope(
        baseline, revised
    )
    rev_payload = revised["parameter_version"]["payload"]
    affected_action_ids = sorted(
        item["action_id"]
        for item in rev_payload["actions"]
        if item["member_id"] in changed_members
        and item["declared_at"] >= cutoff
    )
    recomputed_action_ids = sorted(
        item["action_id"]
        for item in rev_payload["actions"]
        if item["declared_at"] >= cutoff
    )

    from .engine import run_simulation

    suffix_scenario = _scenario_for_suffix(revised, cutoff)
    suffix_run = run_simulation(suffix_scenario, version=revised["version"])

    local = copy.deepcopy(baseline)
    local["version"] = revised["version"]
    local["fingerprint"] = revised["fingerprint"]
    local["parameter_version"] = copy.deepcopy(revised["parameter_version"])
    local["issues"] = copy.deepcopy(revised["issues"])

    declared = _action_declared_map(revised)
    local["overflow_records"] = [
        copy.deepcopy(item)
        for item in baseline["overflow_records"]
        if declared.get(item["action_id"], -1) < cutoff
    ] + [
        copy.deepcopy(item) for item in suffix_run["overflow_records"]
    ]
    local["overflow_records"].sort(key=lambda item: item["action_id"])
    local["firing_events"] = _merge_time_records(
        baseline["firing_events"], suffix_run["firing_events"], cutoff
    )
    _normalize_firing_order(local["firing_events"])
    local["tie_decisions"] = _merge_time_records(
        baseline["tie_decisions"], suffix_run["tie_decisions"], cutoff
    )
    local["interrupt_decisions"] = _merge_time_records(
        baseline["interrupt_decisions"], suffix_run["interrupt_decisions"], cutoff
    )
    local["cancellations"] = _merge_time_records(
        baseline["cancellations"], suffix_run["cancellations"], cutoff
    )
    local["queue_diffs"] = _merge_time_records(
        baseline["queue_diffs"], suffix_run["queue_diffs"], cutoff
    )
    local["rush_declarations"] = _merge_time_records(
        baseline["rush_declarations"], suffix_run["rush_declarations"], cutoff
    )
    local["diagnostics"] = _merge_time_records(
        baseline["diagnostics"], suffix_run["diagnostics"], cutoff
    )
    local["initial_queue"] = (
        [
            copy.deepcopy(item)
            for item in baseline["initial_queue"]
            if declared.get(item["action_id"], -1) < cutoff
        ]
        + [copy.deepcopy(item) for item in suffix_run["initial_queue"]]
    )
    local["initial_queue"].sort(key=lambda item: item["queue_key"])
    local["pending_at_end"] = copy.deepcopy(suffix_run["pending_at_end"])
    local["member_stats"] = _rebuild_stats(local, rev_payload["members"])
    local["end_time"] = max(
        [item["time"] for item in local["firing_events"]]
        + [item["time"] for item in local["interrupt_decisions"]]
        + [0]
    )
    local["summary"] = {
        "fire_count": len(local["firing_events"]),
        "cancel_count": len(local["cancellations"]),
        "tie_count": len(local["tie_decisions"]),
        "overflow_record_count": len(local["overflow_records"]),
        "queue_diff_count": len(local["queue_diffs"]),
        "diagnostic_row_count": len(local["diagnostics"]),
    }
    local["local_recompute"] = {
        "changed_member_ids": changed_members,
        "base_version": baseline["version"],
        "target_version": revised["version"],
        "global_parameter_changed": global_changed,
        "affected_member_ids": changed_members,
        "affected_member_cutoffs": member_cutoffs,
        "affected_action_ids": affected_action_ids,
        "cutoff_time": cutoff,
        "recomputed_action_ids": recomputed_action_ids,
        "reused_prefix": {
            "firing_events": sum(
                1 for item in baseline["firing_events"] if item["time"] < cutoff
            ),
            "diagnostics": sum(
                1 for item in baseline["diagnostics"] if item["time"] < cutoff
            ),
            "interrupt_decisions": sum(
                1
                for item in baseline["interrupt_decisions"]
                if item["time"] < cutoff
            ),
        },
        "strategy": (
            "复用 cutoff 前的基线前缀；从首个改动声明时刻起，仅重放"
            "该时段内需要重新裁决的行动单元及其交互"
        ),
        "independent_suffix_run": {
            "action_count": len(suffix_scenario.actions),
            "event_count": len(suffix_scenario.events),
            "fire_count": suffix_run["summary"]["fire_count"],
            "cancel_count": suffix_run["summary"]["cancel_count"],
        },
    }
    return local


def _observation_map(
    result: dict[str, Any],
) -> dict[tuple[str, int], list[tuple[Any, ...]]]:
    observations: dict[tuple[str, int], list[tuple[Any, ...]]] = {}
    for item in result["diagnostics"]:
        key = (item["action_id"], item["shot_ordinal"])
        observations.setdefault(key, []).append(
            (
                item["time"],
                "diag",
                item["state"],
                item["current_action_value"],
                item["remaining_action_value"],
                _normalized_note(item["note"]),
            )
        )
    for item in result["firing_events"]:
        key = (item["action_id"], item["shot_ordinal"])
        observations.setdefault(key, []).append(
            (
                item["time"],
                "fire",
                item["shot_kind"],
                item["action_value"],
                item["locked_at"],
                bool(item["tie_basis_id"]),
            )
        )
    for item in result["cancellations"]:
        key = (item["action_id"], 1)
        observations.setdefault(key, []).append(
            (
                item["time"],
                "cancel",
                item["outcome"],
                item["action_value"],
                item["remaining_action_value"],
                item["reason"],
            )
        )
    for key in observations:
        observations[key].sort(key=lambda item: (item[0], item[1], str(item[2])))
    return observations


def _tie_map(result: dict[str, Any]) -> dict[tuple[Any, ...], tuple[Any, ...]]:
    mapped: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for item in result["tie_decisions"]:
        winner = item["winner"]
        key = (
            item["time"],
            winner["action_id"],
            winner["shot_ordinal"],
        )
        mapped[key] = (
            item["basis"],
            tuple(
                (
                    loser["action_id"],
                    loser["shot_ordinal"],
                    loser["action_value"],
                )
                for loser in item["losers"]
            ),
            tuple(item["rush_event_ids"]),
        )
    return mapped


def _overflow_map(
    result: dict[str, Any],
) -> dict[str, tuple[Any, ...]]:
    return {
        item["action_id"]: (
            item["declared_at"],
            item["before_action_value"],
            item["after_action_value"],
            item["overflow_threshold"],
            item["extra_shot_rights"],
            item["fold_count"],
            tuple(
                (step["before"], step["after"], step["threshold"])
                for step in item["steps"]
            ),
        )
        for item in result["overflow_records"]
    }


def compare_local_with_full(
    local: dict[str, Any],
    full: dict[str, Any],
) -> dict[str, Any]:
    local_map = _observation_map(local)
    full_map = _observation_map(full)
    inconsistent_units: set[str] = set()
    first_time: int | None = None
    mismatches: list[dict[str, Any]] = []

    for key in sorted(set(local_map) | set(full_map)):
        local_obs = local_map.get(key, [])
        full_obs = full_map.get(key, [])
        if local_obs == full_obs:
            continue
        inconsistent_units.add(key[0])
        local_times = {item[0] for item in local_obs}
        full_times = {item[0] for item in full_obs}
        for candidate in sorted(local_times ^ full_times):
            first_time = candidate if first_time is None else min(first_time, candidate)
        if local_times == full_times:
            for local_item, full_item in zip(local_obs, full_obs):
                if local_item == full_item:
                    continue
                candidate = min(local_item[0], full_item[0])
                first_time = (
                    candidate if first_time is None else min(first_time, candidate)
                )
                break
        mismatches.append(
            {
                "kind": "observation",
                "action_id": key[0],
                "shot_ordinal": key[1],
                "local_observation_count": len(local_obs),
                "full_observation_count": len(full_obs),
            }
        )

    local_ties = _tie_map(local)
    full_ties = _tie_map(full)
    for key in sorted(set(local_ties) | set(full_ties)):
        if local_ties.get(key) == full_ties.get(key):
            continue
        inconsistent_units.add(key[1])
        candidate = key[0]
        first_time = candidate if first_time is None else min(first_time, candidate)
        mismatches.append(
            {
                "kind": "tie_decision",
                "action_id": key[1],
                "shot_ordinal": key[2],
                "local_observation_count": 1 if key in local_ties else 0,
                "full_observation_count": 1 if key in full_ties else 0,
            }
        )

    local_overflow = _overflow_map(local)
    full_overflow = _overflow_map(full)
    for action_id in sorted(set(local_overflow) | set(full_overflow)):
        if local_overflow.get(action_id) == full_overflow.get(action_id):
            continue
        inconsistent_units.add(action_id)
        time_candidates = []
        if action_id in local_overflow:
            time_candidates.append(local_overflow[action_id][0])
        if action_id in full_overflow:
            time_candidates.append(full_overflow[action_id][0])
        candidate = min(time_candidates)
        first_time = candidate if first_time is None else min(first_time, candidate)
        mismatches.append(
            {
                "kind": "overflow_decision",
                "action_id": action_id,
                "shot_ordinal": 1,
                "local_observation_count": 1 if action_id in local_overflow else 0,
                "full_observation_count": 1 if action_id in full_overflow else 0,
            }
        )

    return {
        "status": "MATCH" if not mismatches else "MISMATCH",
        "checked_unit_count": len(set(local_map) | set(full_map)),
        "checked_observation_count": sum(
            len(items) for items in local_map.values()
        ),
        "affected_member_ids": local.get("local_recompute", {}).get(
            "affected_member_ids", []
        ),
        "inconsistent_unit_ids": sorted(inconsistent_units),
        "first_inconsistent_time": first_time,
        "mismatches": mismatches,
    }
