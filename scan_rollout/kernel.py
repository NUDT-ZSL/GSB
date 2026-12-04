"""Batch selection, execution, pause attribution, verification, and event comparison."""

from __future__ import annotations

from typing import Any, Callable

from .model import (
    InputError,
    MISSING_RACK_REASON,
    canonical_json,
    clone_state,
    domain_capacity,
    node_online,
    replica_available,
    service_snapshot,
    snapshot_state,
)


def _old_replicas(service: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        (
            replica
            for replica in service["replicas"]
            if replica["version"] == service["old_version"]
        ),
        key=lambda replica: replica["replica_id"],
    )


def _snapshot_domain_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["domain"]: row for row in snapshot["domains"]}


def _online_nodes_for_domain(
    state: dict[str, Any], service_id: str, domain: str
) -> list[str]:
    return sorted(
        node_id
        for node_id, node in state["nodes"].items()
        if node.get("rack") == domain and bool(node.get("online", True))
    )


def _make_replica_id(
    service: dict[str, Any],
    batch_no: int,
    ordinal: int,
    existing: set[str],
) -> str:
    base = (
        f"{service['service_id']}-{service['new_version']}"
        f"-b{batch_no:02d}-{ordinal + 1:02d}"
    )
    candidate = base
    suffix = 0
    while candidate in existing:
        suffix += 1
        candidate = f"{base}-{suffix}"
    existing.add(candidate)
    return candidate


def _choose_creation_placement(
    state: dict[str, Any],
    service: dict[str, Any],
    counts: dict[str, int],
) -> tuple[str, str] | None:
    """Choose the least-loaded rack with room and an online node, then least-loaded node."""

    candidates: list[tuple[int, str]] = []
    for domain in service["domains"]:
        nodes = _online_nodes_for_domain(state, service["service_id"], domain)
        if not nodes:
            continue
        cap = domain_capacity(service, domain)
        if cap is not None and counts.get(domain, 0) >= cap:
            continue
        candidates.append((counts.get(domain, 0), domain))
    if not candidates:
        return None
    _, domain = min(candidates, key=lambda item: (item[0], item[1]))
    nodes = _online_nodes_for_domain(state, service["service_id"], domain)
    node_counts = {
        node_id: sum(
            1
            for replica in service["replicas"]
            if replica.get("node_id") == node_id
        )
        for node_id in nodes
    }
    node_id = min(nodes, key=lambda item: (node_counts[item], item))
    return domain, node_id


def _domain_conflicts(
    state: dict[str, Any],
    service: dict[str, Any],
    snapshot: dict[str, Any],
    pending_replicas: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    domain_snapshot = _snapshot_domain_map(snapshot)
    lower_bound = int(service["config"]["min_replicas_per_domain"])
    enforce_available = bool(
        service["config"].get("enforce_available_lower_bound", True)
    )
    grouped: dict[str, list[dict[str, Any]]] = {}
    for replica in pending_replicas:
        domain = replica.get("domain")
        if domain is None:
            continue
        grouped.setdefault(domain, []).append(replica)

    conflicts: list[dict[str, Any]] = []
    for domain in sorted(grouped):
        row = domain_snapshot.get(
            domain,
            {
                "domain": domain,
                "total": 0,
                "available": 0,
            },
        )
        total = int(row["total"])
        available = int(row["available"])
        total_blocked = total - 1 < lower_bound
        ready_blocked = enforce_available and available - 1 < lower_bound
        if not total_blocked and not (ready_blocked and any(r["ready"] for r in grouped[domain])):
            continue
        constraint = (
            "total_lower_bound" if total_blocked else "available_lower_bound"
        )
        conflicts.append(
            {
                "service_id": service["service_id"],
                "domain": domain,
                "rack": domain,
                "current_replicas": total,
                "current_available": available,
                "lower_bound": lower_bound,
                "constraint": constraint,
                "pending_evictions": [
                    {
                        "replica_id": replica["replica_id"],
                        "node_id": replica.get("node_id"),
                        "version": replica["version"],
                        "ready": bool(replica["ready"]),
                    }
                    for replica in sorted(
                        grouped[domain], key=lambda item: item["replica_id"]
                    )
                ],
            }
        )
    return conflicts


def _select_evictions(
    state: dict[str, Any],
    service: dict[str, Any],
    snapshot: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select a safe batch using domain round-robin and replica-id stable order."""

    lower_bound = int(service["config"]["min_replicas_per_domain"])
    enforce_available = bool(
        service["config"].get("enforce_available_lower_bound", True)
    )
    max_unavailable = int(service["config"]["max_unavailable"])
    per_domain_limit = service["config"].get("max_evictions_per_domain")
    domain_rows = _snapshot_domain_map(snapshot)

    decisions: dict[str, dict[str, Any]] = {}
    eligible: list[dict[str, Any]] = []
    for replica in _old_replicas(service):
        base = {
            "replica_id": replica["replica_id"],
            "service_id": service["service_id"],
            "node_id": replica.get("node_id"),
            "domain": replica.get("domain"),
            "version": replica["version"],
            "ready": bool(replica["ready"]),
        }
        if replica.get("domain") is None:
            decisions[replica["replica_id"]] = {
                **base,
                "decision": "excluded",
                "reason": MISSING_RACK_REASON,
                "detail": "missing rack label; not eligible for topology-domain eviction",
            }
        elif not node_online(state, replica.get("node_id")):
            decisions[replica["replica_id"]] = {
                **base,
                "decision": "excluded",
                "reason": "node_offline",
                "detail": "replica is not running on an online node",
            }
        else:
            eligible.append(replica)
            decisions[replica["replica_id"]] = {
                **base,
                "decision": "excluded",
                "reason": "not_selected",
                "detail": "",
            }

    rooms: dict[str, dict[str, int]] = {}
    groups: dict[str, list[dict[str, Any]]] = {}
    for replica in eligible:
        domain = replica["domain"]
        row = domain_rows[domain]
        rooms[domain] = {
            "total": int(row["total"]) - lower_bound,
            "available": int(row["available"]) - lower_bound,
        }
        groups.setdefault(domain, []).append(replica)
    for domain in groups:
        groups[domain].sort(key=lambda replica: replica["replica_id"])

    domain_order = sorted(
        groups,
        key=lambda domain: (
            -int(domain_rows[domain]["total"]),
            -int(domain_rows[domain]["available"]),
            domain,
        ),
    )
    selected: list[dict[str, Any]] = []
    selected_by_domain: dict[str, int] = {domain: 0 for domain in domain_order}

    while len(selected) < max_unavailable:
        progressed = False
        for domain in domain_order:
            if len(selected) >= max_unavailable:
                break
            room = rooms[domain]
            if room["total"] < 1:
                continue
            if (
                per_domain_limit is not None
                and selected_by_domain[domain] >= per_domain_limit
            ):
                continue
            chosen: dict[str, Any] | None = None
            for replica in groups[domain]:
                if decisions[replica["replica_id"]]["reason"] == "selected":
                    continue
                if replica["ready"] and enforce_available and room["available"] < 1:
                    continue
                chosen = replica
                break
            if chosen is None:
                continue

            rank = len(selected) + 1
            decision = decisions[chosen["replica_id"]]
            decision["decision"] = "selected"
            decision["reason"] = "selected"
            decision["detail"] = (
                "selected by domain total/available surplus, round-robin domain order, "
                "then replica_id stable order"
            )
            decision["selection_rank"] = rank
            selected.append(chosen)
            room["total"] -= 1
            if chosen["ready"]:
                room["available"] -= 1
            selected_by_domain[domain] += 1
            progressed = True
        if not progressed:
            break

    for replica in eligible:
        decision = decisions[replica["replica_id"]]
        if decision["decision"] == "selected":
            continue
        domain = replica["domain"]
        room = rooms[domain]
        if room["total"] < 1:
            decision["reason"] = "would_break_total_lower_bound"
            decision["detail"] = (
                f"evicting would leave domain {domain!r} below "
                f"min_replicas_per_domain={lower_bound}"
            )
        elif replica["ready"] and enforce_available and room["available"] < 1:
            decision["reason"] = "would_break_available_lower_bound"
            decision["detail"] = (
                f"evicting would leave available replicas in domain {domain!r} "
                f"below min_replicas_per_domain={lower_bound}"
            )
        elif (
            per_domain_limit is not None
            and selected_by_domain[domain] >= per_domain_limit
        ):
            decision["reason"] = "per_domain_eviction_cap_reached"
            decision["detail"] = (
                f"domain {domain!r} reached max_evictions_per_domain="
                f"{per_domain_limit} for this batch"
            )
        elif len(selected) >= max_unavailable:
            decision["reason"] = "max_unavailable_reached"
            decision["detail"] = (
                f"batch already contains max_unavailable={max_unavailable} evictions"
            )
        else:
            decision["reason"] = "stable_order_lower_priority"
            decision["detail"] = (
                "safe candidate, but earlier domain round-robin/replica_id candidates "
                "filled the safe batch"
            )

    return selected, sorted(
        decisions.values(), key=lambda item: item["replica_id"]
    )


def _remove_replicas(
    state: dict[str, Any],
    service_id: str,
    replica_ids: set[str],
) -> None:
    service = state["services"][service_id]
    service["replicas"] = [
        replica
        for replica in service["replicas"]
        if replica["replica_id"] not in replica_ids
    ]


def _create_replacements(
    state: dict[str, Any],
    service: dict[str, Any],
    batch_no: int,
    count: int,
    after_eviction_snapshot: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    counts = {
        row["domain"]: int(row["total"])
        for row in after_eviction_snapshot["domains"]
    }
    existing_ids = {
        replica["replica_id"] for replica in state["services"][service["service_id"]]["replicas"]
    }
    created: list[dict[str, Any]] = []
    shortfalls: list[dict[str, Any]] = []
    for ordinal in range(count):
        placement = _choose_creation_placement(state, service, counts)
        if placement is None:
            shortfalls.append(
                {
                    "ordinal": ordinal + 1,
                    "reason": "no_online_node_with_capacity",
                    "remaining": count - ordinal,
                }
            )
            break
        domain, node_id = placement
        replica_id = _make_replica_id(service, batch_no, ordinal, existing_ids)
        replica = {
            "replica_id": replica_id,
            "service_id": service["service_id"],
            "node_id": node_id,
            "rack": domain,
            "domain": domain,
            "version": service["new_version"],
            "ready": True,
            "created_batch": batch_no,
        }
        state["services"][service["service_id"]]["replicas"].append(replica)
        state["services"][service["service_id"]]["replicas"].sort(
            key=lambda item: item["replica_id"]
        )
        counts[domain] = counts.get(domain, 0) + 1
        created.append(
            {
                "replica_id": replica_id,
                "service_id": service["service_id"],
                "node_id": node_id,
                "domain": domain,
                "version": service["new_version"],
                "ready": True,
                "ordinal": ordinal + 1,
            }
        )
    return created, shortfalls


def _eviction_safety(
    service: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    lower_bound = int(service["config"]["min_replicas_per_domain"])
    enforce_available = bool(
        service["config"].get("enforce_available_lower_bound", True)
    )
    violations: list[dict[str, Any]] = []
    for row in snapshot["domains"]:
        if int(row["total"]) == 0:
            # An already-empty domain is a pre-existing topology deficit, not
            # something this eviction batch can have caused.
            continue
        if int(row["total"]) < lower_bound:
            violations.append(
                {
                    "domain": row["domain"],
                    "field": "total",
                    "value": int(row["total"]),
                    "lower_bound": lower_bound,
                }
            )
        if enforce_available and int(row["available"]) < lower_bound:
            violations.append(
                {
                    "domain": row["domain"],
                    "field": "available",
                    "value": int(row["available"]),
                    "lower_bound": lower_bound,
                }
            )
    return {
        "lower_bound": lower_bound,
        "enforce_available_lower_bound": enforce_available,
        "ok": not violations,
        "violations": violations,
    }


def plan_batch(
    state: dict[str, Any],
    batch_no: int,
    service_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Create the next deterministic batch without consuming prior batch history."""

    before_state = clone_state(state)
    working = clone_state(state)
    if service_ids is None:
        service_ids = sorted(state["services"])
    service_ids = sorted(set(service_ids))

    actions: dict[str, dict[str, Any]] = {}
    stalls: list[dict[str, Any]] = []
    completed: list[str] = []

    for service_id in service_ids:
        service = working["services"][service_id]
        old_replicas = _old_replicas(service)
        if not old_replicas:
            completed.append(service_id)
            continue

        snapshot_before = service_snapshot(working, service)
        selected, decisions = _select_evictions(working, service, snapshot_before)

        if not selected:
            conflicts = _domain_conflicts(
                working, service, snapshot_before, old_replicas
            )
            blocked = [
                item
                for item in decisions
                if item["decision"] == "excluded"
                and item["reason"]
                not in {
                    "would_break_total_lower_bound",
                    "would_break_available_lower_bound",
                }
            ]
            status = "paused" if conflicts else "partial"
            reason = "topology_lower_bound" if conflicts else "no_eligible_evictions"
            stalls.append(
                {
                    "service_id": service_id,
                    "batch_no": batch_no,
                    "status": status,
                    "reason": reason,
                    "conflicts": conflicts,
                    "candidate_decisions": decisions,
                    "remaining_old_replicas": [
                        {
                            "replica_id": replica["replica_id"],
                            "node_id": replica.get("node_id"),
                            "domain": replica.get("domain"),
                            "version": replica["version"],
                            "ready": bool(replica["ready"]),
                        }
                        for replica in old_replicas
                    ],
                    "blocked_decisions": blocked,
                }
            )
            continue

        selected_ids = {replica["replica_id"] for replica in selected}
        evictions = []
        for ordinal, replica in enumerate(
            sorted(selected, key=lambda item: item["replica_id"]), start=1
        ):
            decision = next(
                item
                for item in decisions
                if item["replica_id"] == replica["replica_id"]
            )
            evictions.append(
                {
                    "replica_id": replica["replica_id"],
                    "service_id": service_id,
                    "node_id": replica.get("node_id"),
                    "domain": replica.get("domain"),
                    "version": replica["version"],
                    "ready": bool(replica["ready"]),
                    "ordinal": ordinal,
                    "selection_rank": decision.get("selection_rank"),
                }
            )

        _remove_replicas(working, service_id, selected_ids)
        snapshot_after_evictions = service_snapshot(working, working["services"][service_id])
        safety = _eviction_safety(working["services"][service_id], snapshot_after_evictions)
        if not safety["ok"]:
            raise RuntimeError(
                "internal batch selector violated topology domain lower bound: "
                + canonical_json(safety["violations"])
            )

        created, shortfalls = _create_replacements(
            working,
            working["services"][service_id],
            batch_no,
            len(evictions),
            snapshot_after_evictions,
        )
        snapshot_after = service_snapshot(working, working["services"][service_id])
        distribution_change = []
        before_rows = _snapshot_domain_map(snapshot_before)
        after_rows = _snapshot_domain_map(snapshot_after)
        for domain in sorted(set(before_rows) | set(after_rows)):
            before_row = before_rows.get(domain, {})
            after_row = after_rows.get(domain, {})
            distribution_change.append(
                {
                    "domain": domain,
                    "total_before": int(before_row.get("total", 0)),
                    "total_after": int(after_row.get("total", 0)),
                    "available_before": int(before_row.get("available", 0)),
                    "available_after": int(after_row.get("available", 0)),
                }
            )

        actions[service_id] = {
            "service_id": service_id,
            "old_version": service["old_version"],
            "new_version": service["new_version"],
            "evictions": evictions,
            "creations": created,
            "creation_shortfalls": shortfalls,
            "candidate_decisions": decisions,
            "distribution_before": snapshot_before,
            "distribution_after_evictions": snapshot_after_evictions,
            "distribution_after": snapshot_after,
            "deviation_before": snapshot_before["balance"],
            "deviation_after": snapshot_after["balance"],
            "distribution_change": distribution_change,
            "eviction_safety": safety,
        }

        if not _old_replicas(working["services"][service_id]):
            completed.append(service_id)

    plan = {
        "batch_no": batch_no,
        "actions": actions,
        "stalls": stalls,
        "completed": sorted(set(completed)),
        "progress": bool(actions),
    }
    plan["_before_state"] = before_state
    plan["new_state"] = working
    return plan


def batch_summary(plan: dict[str, Any]) -> dict[str, Any]:
    """Strip mutable state from a plan so it can be persisted as an audit record."""

    return {
        "batch_no": plan["batch_no"],
        "actions": plan["actions"],
        "stalls": plan["stalls"],
        "completed": plan["completed"],
        "progress": plan["progress"],
    }


CommitCallback = Callable[
    [dict[str, Any], dict[str, Any], dict[str, Any]], None
]


def simulate_remaining(
    state: dict[str, Any],
    *,
    first_batch_no: int = 1,
    only_services: list[str] | None = None,
    commit: CommitCallback | None = None,
    stop_after_commits: int | None = None,
) -> dict[str, Any]:
    """Advance batches from a checkpoint. Committed batches are emitted atomically."""

    working = clone_state(state)
    service_ids = (
        sorted(only_services)
        if only_services is not None
        else sorted(working["services"])
    )
    unknown = [service_id for service_id in service_ids if service_id not in working["services"]]
    if unknown:
        raise InputError(f"unknown service ids: {unknown}")

    statuses = {
        service_id: (
            "completed"
            if not _old_replicas(working["services"][service_id])
            else "running"
        )
        for service_id in service_ids
    }
    active = [service_id for service_id in service_ids if statuses[service_id] == "running"]
    batches: list[dict[str, Any]] = []
    pauses: list[dict[str, Any]] = []
    batch_no = first_batch_no
    commits = 0
    interrupted = False

    if stop_after_commits is not None and stop_after_commits <= 0:
        interrupted = True

    while active and not interrupted:
        plan = plan_batch(working, batch_no, active)
        for service_id in plan["completed"]:
            if service_id in active:
                statuses[service_id] = "completed"
                active.remove(service_id)
        for stall in plan["stalls"]:
            service_id = stall["service_id"]
            statuses[service_id] = stall["status"]
            pauses.append(stall)
            if service_id in active:
                active.remove(service_id)

        if plan["progress"]:
            summary = batch_summary(plan)
            before_state = plan["_before_state"]
            after_state = plan["new_state"]
            if commit is not None:
                commit(summary, before_state, after_state)
            batches.append(summary)
            working = after_state
            commits += 1
            batch_no += 1
            if (
                stop_after_commits is not None
                and commits >= stop_after_commits
                and active
            ):
                interrupted = True
                break
        else:
            if active:
                for service_id in active:
                    statuses[service_id] = "partial"
                    pauses.append(
                        {
                            "service_id": service_id,
                            "batch_no": batch_no,
                            "status": "partial",
                            "reason": "no_batch_progress",
                            "conflicts": [],
                            "candidate_decisions": [],
                            "remaining_old_replicas": [],
                            "blocked_decisions": [],
                        }
                    )
                active = []
            break

    if interrupted:
        overall_status = "interrupted"
    elif any(status == "paused" for status in statuses.values()):
        overall_status = "paused"
    elif any(status == "partial" for status in statuses.values()):
        overall_status = "partial"
    elif all(status == "completed" for status in statuses.values()):
        overall_status = "completed"
    else:
        overall_status = "partial"

    return {
        "status": overall_status,
        "statuses": statuses,
        "batches": batches,
        "pauses": pauses,
        "state": working,
        "next_batch_no": batch_no,
        "committed_this_run": commits,
        "interrupted": interrupted,
    }


def verify_state(
    state: dict[str, Any],
    *,
    statuses: dict[str, str] | None = None,
    top_status: str | None = None,
) -> dict[str, Any]:
    """Verify version consistency, remaining old replicas, and availability gaps."""

    statuses = dict(statuses or {})
    service_results: list[dict[str, Any]] = []
    old_remaining: list[dict[str, Any]] = []
    service_availability_deficits: list[dict[str, Any]] = []
    domain_availability_deficits: list[dict[str, Any]] = []

    for service_id in sorted(state["services"]):
        service = state["services"][service_id]
        snapshot = service_snapshot(state, service)
        old = _old_replicas(service)
        other_versions = [
            replica
            for replica in service["replicas"]
            if replica["version"]
            not in {service["old_version"], service["new_version"]}
        ]
        version_counts: dict[str, int] = {}
        for replica in service["replicas"]:
            version_counts[replica["version"]] = version_counts.get(replica["version"], 0) + 1

        available = sum(
            1 for replica in service["replicas"] if replica_available(state, replica)
        )
        required_available = int(service["config"]["min_available_replicas"])
        service_gap = max(0, required_available - available)
        if service_gap:
            service_availability_deficits.append(
                {
                    "service_id": service_id,
                    "available": available,
                    "required": required_available,
                    "gap": service_gap,
                }
            )

        lower_bound = int(service["config"]["min_replicas_per_domain"])
        for row in snapshot["domains"]:
            if int(row["available"]) < lower_bound:
                domain_availability_deficits.append(
                    {
                        "service_id": service_id,
                        "domain": row["domain"],
                        "available": int(row["available"]),
                        "required": lower_bound,
                        "gap": lower_bound - int(row["available"]),
                    }
                )

        status = statuses.get(service_id)
        if status in (None, "running"):
            status = "completed" if not old else "partial"
        if old and status == "completed":
            status = "partial"
        if not old and status == "running":
            status = "completed"

        if old:
            old_remaining.append(
                {
                    "service_id": service_id,
                    "old_version": service["old_version"],
                    "new_version": service["new_version"],
                    "count": len(old),
                    "replicas": [
                        {
                            "replica_id": replica["replica_id"],
                            "node_id": replica.get("node_id"),
                            "domain": replica.get("domain"),
                            "ready": bool(replica["ready"]),
                        }
                        for replica in old
                    ],
                }
            )

        service_results.append(
            {
                "service_id": service_id,
                "status": status,
                "old_version": service["old_version"],
                "new_version": service["new_version"],
                "version_counts": dict(sorted(version_counts.items())),
                "new_version_replica_count": version_counts.get(service["new_version"], 0),
                "old_version_replica_count": len(old),
                "other_version_replica_count": len(other_versions),
                "version_consistent": not old and not other_versions,
                "replica_total": len(service["replicas"]),
                "assignable": snapshot["assignable"],
                "unassignable_count": snapshot["unassignable_count"],
                "available": available,
                "required_available": required_available,
                "availability_gap": service_gap,
                "final_distribution": snapshot,
            }
        )

    if top_status == "interrupted":
        overall = "interrupted"
    elif any(item["status"] == "paused" for item in service_results):
        overall = "paused"
    elif any(item["status"] == "partial" for item in service_results):
        overall = "partial"
    elif service_availability_deficits or domain_availability_deficits:
        overall = "partial"
    else:
        overall = "completed"

    return {
        "status": overall,
        "services": service_results,
        "old_version_remaining": old_remaining,
        "service_availability_deficits": service_availability_deficits,
        "domain_availability_deficits": domain_availability_deficits,
        "version_consistent": not old_remaining
        and not any(item["other_version_replica_count"] for item in service_results),
        "final_distribution": snapshot_state(state),
    }


def _event_type(event: dict[str, Any]) -> str:
    raw_type = str(
        event.get("type", event.get("event_type", event.get("eventType", "")))
    ).strip().lower()
    aliases = {
        "node-online": "node_online",
        "node_online": "node_online",
        "online": "node_online",
        "node-offline": "node_offline",
        "node_offline": "node_offline",
        "offline": "node_offline",
        "replica-ready": "replica_ready",
        "replica_ready": "replica_ready",
        "readiness": "replica_ready",
        "pod-ready": "replica_ready",
        "pod_ready": "replica_ready",
    }
    return aliases.get(raw_type, raw_type)


def apply_events(
    state: dict[str, Any],
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Apply node online/offline and replica-readiness changes, reporting affected services."""

    if not isinstance(events, list):
        raise InputError("events must be a list")
    working = clone_state(state)
    affected: set[str] = set()
    applied: list[dict[str, Any]] = []

    ordered_events = sorted(
        enumerate(events),
        key=lambda item: (
            int(item[1].get("seq", item[0])) if isinstance(item[1], dict) else item[0],
            item[0],
        ),
    )
    for index, event in ordered_events:
        if not isinstance(event, dict):
            raise InputError(f"events[{index}] must be an object")
        event_type = _event_type(event)
        event_affected: set[str] = set()

        if event_type in {"node_online", "node_offline"}:
            node_id = str(
                _event_field(event, "node_id", "nodeId", "node", "name")
            )
            online = event_type == "node_online"
            rack = event.get("rack", event.get("domain", event.get("rack_label")))
            node = working["nodes"].get(node_id)
            if node is None:
                node = {"node_id": node_id, "rack": None, "online": True}
                working["nodes"][node_id] = node
            if rack not in (None, ""):
                rack = str(rack)
                if node.get("rack") not in (None, rack):
                    raise InputError(
                        f"event {index}: node {node_id!r} rack conflict "
                        f"{node.get('rack')!r} vs {rack!r}"
                    )
                if node.get("rack") is None:
                    node["rack"] = rack
                if rack not in working["domains"]:
                    working["domains"] = sorted(set(working["domains"]) | {rack})
                    for service in working["services"].values():
                        service["domains"] = sorted(set(service["domains"]) | {rack})
            node["online"] = online
            known_rack = node.get("rack")
            for service_id, service in working["services"].items():
                if any(
                    replica.get("node_id") == node_id for replica in service["replicas"]
                ):
                    event_affected.add(service_id)
                elif known_rack is not None and known_rack in service["domains"]:
                    event_affected.add(service_id)
            if not online:
                # Node state changes can still alter placement for services sharing a rack.
                if known_rack is not None:
                    for service_id, service in working["services"].items():
                        if known_rack in service["domains"]:
                            event_affected.add(service_id)
        elif event_type == "replica_ready":
            replica_ids = event.get(
                "replica_ids", event.get("replicaIds", event.get("replicas"))
            )
            if replica_ids is None:
                replica_ids = [
                    _event_field(event, "replica_id", "replicaId", "pod_id", "podId")
                ]
            if not isinstance(replica_ids, list):
                replica_ids = [replica_ids]
            if "ready" not in event and "is_ready" not in event:
                raise InputError(f"event {index}: replica_ready requires ready")
            ready_value = event.get("ready", event.get("is_ready"))
            if isinstance(ready_value, str):
                ready = ready_value.strip().lower() in {
                    "true",
                    "yes",
                    "1",
                    "ready",
                }
            else:
                ready = bool(ready_value)
            found = False
            for service_id, service in working["services"].items():
                for replica in service["replicas"]:
                    if replica["replica_id"] in {str(item) for item in replica_ids}:
                        replica["ready"] = ready
                        found = True
                        event_affected.add(service_id)
            if not found and event.get("service_id"):
                event_affected.add(str(event["service_id"]))
        else:
            raise InputError(f"unsupported event type {event_type!r} at events[{index}]")

        affected.update(event_affected)
        applied.append(
            {
                "index": index,
                "type": event_type,
                "affected_services": sorted(event_affected),
            }
        )

    return {
        "state": working,
        "affected_services": sorted(affected),
        "applied_events": applied,
    }


def _event_field(event: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in event and event[key] is not None:
            return event[key]
    raise InputError(f"event missing required field: {keys[0]}")


def _eviction_keys(plan_result: dict[str, Any], batch_no: int) -> list[tuple[str, str]]:
    batch = next(
        (item for item in plan_result.get("batches", []) if item["batch_no"] == batch_no),
        None,
    )
    if batch is None:
        return []
    keys: list[tuple[str, str]] = []
    for service_id in sorted(batch.get("actions", {})):
        action = batch["actions"][service_id]
        keys.extend(
            (service_id, eviction["replica_id"])
            for eviction in action.get("evictions", [])
        )
    return sorted(keys)


def _pause_signature(plan_result: dict[str, Any]) -> list[dict[str, Any]]:
    normalized = []
    for pause in sorted(
        plan_result.get("pauses", []),
        key=lambda item: (int(item.get("batch_no", 0)), item.get("service_id", "")),
    ):
        normalized.append(
            {
                "batch_no": int(pause.get("batch_no", 0)),
                "service_id": pause.get("service_id"),
                "status": pause.get("status"),
                "conflicts": [
                    {
                        "service_id": conflict.get("service_id"),
                        "domain": conflict.get("domain"),
                        "current_replicas": conflict.get("current_replicas"),
                        "current_available": conflict.get("current_available"),
                        "lower_bound": conflict.get("lower_bound"),
                        "pending": sorted(
                            item.get("replica_id")
                            for item in conflict.get("pending_evictions", [])
                        ),
                    }
                    for conflict in pause.get("conflicts", [])
                ],
            }
        )
    return normalized


def compare_plans(
    local_plan: dict[str, Any],
    full_plan: dict[str, Any],
) -> dict[str, Any]:
    """Compare per-batch eviction lists, then pause attribution, field by field."""

    local_batches = {
        int(batch["batch_no"]): batch for batch in local_plan.get("batches", [])
    }
    full_batches = {
        int(batch["batch_no"]): batch for batch in full_plan.get("batches", [])
    }
    all_batches = sorted(set(local_batches) | set(full_batches))
    for batch_no in all_batches:
        local_evictions = _eviction_keys(local_plan, batch_no)
        full_evictions = _eviction_keys(full_plan, batch_no)
        if local_evictions != full_evictions:
            return {
                "consistent": False,
                "compared_fields": ["evictions", "pause"],
                "first_divergence": {
                    "batch_no": batch_no,
                    "field": "evictions",
                    "local": [list(item) for item in local_evictions],
                    "full": [list(item) for item in full_evictions],
                },
            }

    local_pauses = _pause_signature(local_plan)
    full_pauses = _pause_signature(full_plan)
    if local_pauses != full_pauses:
        local_map = {
            f"{item['batch_no']}/{item['service_id']}": item for item in local_pauses
        }
        full_map = {
            f"{item['batch_no']}/{item['service_id']}": item for item in full_pauses
        }
        keys = sorted(set(local_map) | set(full_map))
        batch_no = (
            min(int(key.split("/", 1)[0]) for key in keys) if keys else 0
        )
        return {
            "consistent": False,
            "compared_fields": ["evictions", "pause"],
            "first_divergence": {
                "batch_no": batch_no,
                "field": "pause",
                "local": local_map,
                "full": full_map,
            },
        }

    return {
        "consistent": True,
        "compared_fields": ["evictions", "pause"],
        "first_divergence": None,
        "batches_compared": all_batches,
        "evictions_compared": sum(
            len(_eviction_keys(local_plan, batch_no)) for batch_no in all_batches
        ),
    }

