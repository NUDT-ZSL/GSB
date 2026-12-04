"""Independent, replay-based reference visibility calculator.

This module intentionally does not call the main adjudicator's state machine,
selection helper, directory builder, or snapshot writer. It re-derives each
instance's lease by replaying renewals from registration at every checkpoint.
"""

from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from .models import Instance, ParsedInput, RenewalEvent, format_timestamp


REFERENCE_RULE = "version_desc,coverage_width_desc,coverage_start_asc,instance_id_asc"


def _events_per_instance(parsed: ParsedInput) -> dict[str, list[RenewalEvent]]:
    grouped: dict[str, list[RenewalEvent]] = defaultdict(list)
    for event in parsed.events:
        grouped[event.instance_id].append(event)
    for values in grouped.values():
        values.sort(key=lambda item: (item.at, item.event_seq, item.source_index))
    return dict(grouped)


def _replay(instance: Instance, events: list[RenewalEvent], up_to: datetime) -> tuple[datetime, str, int]:
    expiry = instance.registered_at + timedelta(seconds=instance.lease_seconds)
    for event in events:
        if event.at > up_to:
            break
        if event.result == "success" and event.at < expiry:
            expiry += timedelta(seconds=instance.lease_seconds)
    remaining = int((expiry - up_to).total_seconds())
    if remaining <= 0:
        state = "expired"
    elif remaining <= instance.grace_seconds:
        state = "expiring"
    else:
        state = "valid"
    return expiry, state, remaining


def _reference_timepoints(
    instances: dict[str, Instance],
    events_by_instance: dict[str, list[RenewalEvent]],
) -> list[datetime]:
    points: set[datetime] = set()
    for instance_id, instance in instances.items():
        points.add(instance.registered_at)
        expiry = instance.registered_at + timedelta(seconds=instance.lease_seconds)
        points.add(expiry)
        threshold = expiry - timedelta(seconds=instance.grace_seconds)
        if threshold >= instance.registered_at:
            points.add(threshold)
        for event in events_by_instance.get(instance_id, []):
            points.add(event.at)
            if event.result == "success" and event.at < expiry:
                expiry += timedelta(seconds=instance.lease_seconds)
                points.add(expiry)
                next_threshold = expiry - timedelta(seconds=instance.grace_seconds)
                if next_threshold >= instance.registered_at:
                    points.add(next_threshold)
    return sorted(points)


def _select_key(instance: Instance) -> tuple[int, int, Any, str]:
    return (
        -instance.version,
        -(instance.coverage_end - instance.coverage_start).days,
        instance.coverage_start,
        instance.instance_id,
    )


def _signature(directory: dict[str, dict[str, Any]]) -> str:
    return json.dumps(directory, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def compute_reference(parsed: ParsedInput) -> dict[str, Any]:
    instances = dict(parsed.instances)
    events_by_instance = _events_per_instance(parsed)
    known_orgs = set(parsed.org_ids)
    known_orgs.update(instance.org_id for instance in instances.values())
    known_orgs_sorted = sorted(known_orgs)
    checkpoints = _reference_timepoints(instances, events_by_instance)

    reasons: dict[str, str] = {}
    excluded_at: dict[str, str | None] = {}
    last_visible: dict[str, dict[str, Any]] = {}
    fallback_for: dict[str, dict[str, Any]] = {}
    active_judged_at: dict[str, str] = {}

    checkpoints_out: list[dict[str, Any]] = []
    snapshots: list[dict[str, Any]] = []
    prior_signature: str | None = None
    version = 0

    if not checkpoints and known_orgs_sorted:
        anchor = datetime.fromisoformat("1970-01-01T00:00:00+00:00")
        states: dict[str, dict[str, Any]] = {}
        directory = {
            org_id: {
                "org_id": org_id,
                "available": False,
                "route_kind": "unavailable",
                "source_instance_id": None,
                "source_version": None,
                "source_coverage": None,
                "source_lease_state": None,
                "judged_at": None,
                "fallback": None,
                "routing_basis": {
                    "rule": "no_visible_version_ever",
                    "reason": "no_active_instance_and_no_prior_visible_version",
                },
                "isolation": [],
            }
            for org_id in known_orgs_sorted
        }
        version = 1
        snapshots.append(
            {
                "directory_version": version,
                "logical_time": format_timestamp(anchor),
                "directory": copy.deepcopy(directory),
            }
        )
        prior_signature = _signature(directory)
    else:
        for now in checkpoints:
            current_states: dict[str, dict[str, Any]] = {}
            for instance_id, instance in sorted(instances.items()):
                if instance.registered_at > now:
                    continue
                expiry, state, remaining = _replay(
                    instance, events_by_instance.get(instance_id, []), now
                )
                current_states[instance_id] = {
                    "org_id": instance.org_id,
                    "version": instance.version,
                    "lease_state": state,
                    "lease_expires_at": format_timestamp(expiry),
                    "remaining_seconds": remaining,
                    "version_lagging": False,
                    "exclusion_reason": None,
                    "excluded_at": None,
                    "winner_instance_id": None,
                }

            directory: dict[str, dict[str, Any]] = {}
            for org_id in known_orgs_sorted:
                org_instances = [
                    (instance_id, item)
                    for instance_id, item in current_states.items()
                    if item["org_id"] == org_id
                ]
                active = [
                    (instance_id, item)
                    for instance_id, item in org_instances
                    if item["lease_state"] in ("valid", "expiring")
                ]
                active.sort(key=lambda pair: _select_key(instances[pair[0]]))
                winner_id = active[0][0] if active else None

                chosen_reason: dict[str, str | None] = {}
                for instance_id, item in org_instances:
                    if item["lease_state"] == "expired":
                        chosen_reason[instance_id] = "lease_expired"
                    elif winner_id is not None and instance_id != winner_id:
                        chosen_reason[instance_id] = "version_lagging"
                    else:
                        chosen_reason[instance_id] = None

                for instance_id, item in org_instances:
                    new_reason = chosen_reason[instance_id]
                    if new_reason is None:
                        excluded_at.pop(instance_id, None)
                    elif reasons.get(instance_id) != new_reason or instance_id not in excluded_at:
                        excluded_at[instance_id] = format_timestamp(now)
                    reasons[instance_id] = new_reason
                    item["exclusion_reason"] = new_reason
                    item["excluded_at"] = excluded_at.get(instance_id)
                    item["version_lagging"] = new_reason == "version_lagging"
                    item["winner_instance_id"] = winner_id if new_reason is not None else None

                isolation = [
                    {
                        "instance_id": instance_id,
                        "version": item["version"],
                        "lease_state": item["lease_state"],
                        "reason": item["exclusion_reason"],
                        "winner_instance_id": item["winner_instance_id"],
                        "excluded_at": item["excluded_at"],
                    }
                    for instance_id, item in sorted(org_instances, key=lambda pair: pair[0])
                    if item["exclusion_reason"] is not None
                ]

                if winner_id is not None:
                    previous_judged_at = active_judged_at.get(org_id)
                    if (
                        previous_judged_at
                        and last_visible.get(org_id, {}).get("instance_id") == winner_id
                    ):
                        judged_at = previous_judged_at
                    else:
                        judged_at = format_timestamp(now)
                    active_judged_at[org_id] = judged_at
                    winner_instance = instances[winner_id]
                    last_visible[org_id] = {
                        "instance_id": winner_id,
                        "version": winner_instance.version,
                        "coverage": winner_instance.coverage_dict(),
                        "lease_state": current_states[winner_id]["lease_state"],
                        "selected_at": judged_at,
                    }
                    fallback_for.pop(org_id, None)
                    directory[org_id] = {
                        "org_id": org_id,
                        "available": True,
                        "route_kind": "active",
                        "source_instance_id": winner_id,
                        "source_version": winner_instance.version,
                        "source_coverage": winner_instance.coverage_dict(),
                        "source_lease_state": current_states[winner_id]["lease_state"],
                        "judged_at": judged_at,
                        "fallback": None,
                        "routing_basis": {
                            "rule": REFERENCE_RULE,
                            "active_candidates": [
                                {
                                    "instance_id": instance_id,
                                    "version": instances[instance_id].version,
                                    "coverage": instances[instance_id].coverage_dict(),
                                    "coverage_width_days": (
                                        instances[instance_id].coverage_end
                                        - instances[instance_id].coverage_start
                                    ).days,
                                    "lease_state": item["lease_state"],
                                }
                                for instance_id, item in active
                            ],
                            "winner_instance_id": winner_id,
                        },
                        "isolation": isolation,
                    }
                else:
                    active_judged_at.pop(org_id, None)
                    visible = last_visible.get(org_id)
                    if visible is not None:
                        current_fallback = fallback_for.get(org_id)
                        if current_fallback is None:
                            current_fallback = {
                                "reason": "all_registered_instances_excluded",
                                "source_instance_id": visible["instance_id"],
                                "source_version": visible["version"],
                                "source_coverage": copy.deepcopy(visible["coverage"]),
                                "judged_at": format_timestamp(now),
                                "last_visible_at": visible["selected_at"],
                            }
                            fallback_for[org_id] = current_fallback
                        directory[org_id] = {
                            "org_id": org_id,
                            "available": True,
                            "route_kind": "fallback",
                            "source_instance_id": current_fallback["source_instance_id"],
                            "source_version": current_fallback["source_version"],
                            "source_coverage": copy.deepcopy(current_fallback["source_coverage"]),
                            "source_lease_state": "expired",
                            "judged_at": current_fallback["judged_at"],
                            "fallback": copy.deepcopy(current_fallback),
                            "routing_basis": {
                                "rule": "fallback_to_last_visible_when_all_excluded",
                                "reason": "no_active_instances",
                                "source_instance_id": current_fallback["source_instance_id"],
                                "source_version": current_fallback["source_version"],
                                "judged_at": current_fallback["judged_at"],
                            },
                            "isolation": isolation,
                        }
                    else:
                        fallback_for.pop(org_id, None)
                        directory[org_id] = {
                            "org_id": org_id,
                            "available": False,
                            "route_kind": "unavailable",
                            "source_instance_id": None,
                            "source_version": None,
                            "source_coverage": None,
                            "source_lease_state": None,
                            "judged_at": None,
                            "fallback": None,
                            "routing_basis": {
                                "rule": "no_visible_version_ever",
                                "reason": "no_active_instance_and_no_prior_visible_version",
                            },
                            "isolation": isolation,
                        }

            signature = _signature(directory)
            if signature != prior_signature:
                version += 1
                prior_signature = signature
                snapshots.append(
                    {
                        "directory_version": version,
                        "logical_time": format_timestamp(now),
                        "directory": copy.deepcopy(directory),
                    }
                )

            local_events = [
                event
                for events in events_by_instance.values()
                for event in events
                if event.at == now
            ]
            local_events.sort(key=lambda item: (item.event_seq, item.source_index))
            checkpoints_out.append(
                {
                    "logical_time": format_timestamp(now),
                    "event_seqs": [event.event_seq for event in local_events],
                    "directory_version": version,
                    "instances": current_states,
                    "directory": copy.deepcopy(directory),
                }
            )

    trajectories: dict[str, list[dict[str, Any]]] = {instance_id: [] for instance_id in instances}
    for checkpoint in checkpoints_out:
        for instance_id, item in checkpoint["instances"].items():
            trace = trajectories[instance_id]
            if trace and trace[-1]["lease_state"] == item["lease_state"] and trace[-1][
                "lease_expires_at"
            ] == item["lease_expires_at"] and trace[-1]["version_lagging"] == item["version_lagging"]:
                continue
            trace.append(
                {
                    "at": checkpoint["logical_time"],
                    "lease_state": item["lease_state"],
                    "lease_expires_at": item["lease_expires_at"],
                    "remaining_seconds": item["remaining_seconds"],
                    "version_lagging": item["version_lagging"],
                    "exclusion_reason": item["exclusion_reason"],
                    "winner_instance_id": item["winner_instance_id"],
                }
            )

    return {
        "schema_version": 1,
        "calculator": "replay-reference",
        "routing_rule": REFERENCE_RULE,
        "checkpoints": checkpoints_out,
        "snapshots": snapshots,
        "latest_directory_version": version,
        "state_trajectories": trajectories,
    }
