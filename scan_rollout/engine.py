"""End-to-end orchestration for rollout runs, resume, and event replan comparison."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from . import ledger
from .kernel import (
    apply_events,
    compare_plans,
    simulate_remaining,
    verify_state,
)
from .model import (
    InputError,
    canonical_json,
    clone_state,
    normalize_input,
)


def _input_fingerprint(raw: dict[str, Any], apply_events_flag: bool) -> str:
    payload = {
        "kernel_format_version": 1,
        "apply_events": bool(apply_events_flag),
        "input": raw,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def _run_id_for(raw: dict[str, Any], apply_events_flag: bool) -> tuple[str, str]:
    digest = _input_fingerprint(raw, apply_events_flag)
    return f"run-{digest[:20]}", digest


def run_id_for_input(
    input_document: dict[str, Any], *, apply_events_flag: bool = False
) -> tuple[str, str]:
    """Public deterministic run-id helper used by CLI audit/recompute commands."""

    return _run_id_for(input_document, apply_events_flag)


def _statuses_from_state(state: dict[str, Any]) -> dict[str, str]:
    statuses = {}
    for service_id, service in state["services"].items():
        has_old = any(
            replica["version"] == service["old_version"]
            for replica in service["replicas"]
        )
        statuses[service_id] = "running" if has_old else "completed"
    return statuses


def document_events(input_document: dict[str, Any]) -> list[dict[str, Any]]:
    """Accept a plain event list or grouped node/readiness event collections."""

    payload = input_document.get("events")
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        nested = payload.get("events", payload.get("event_sequence"))
        if isinstance(nested, list):
            return nested
    grouped: list[dict[str, Any]] = []
    for key in ("node_events", "nodeEvents", "readiness_events", "readinessEvents"):
        value = input_document.get(key)
        if isinstance(value, list):
            grouped.extend(value)
    return grouped


def _pause_summary(pauses: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not pauses:
        return None
    ordered = sorted(
        pauses,
        key=lambda item: (int(item.get("batch_no", 0)), item.get("service_id", "")),
    )
    first_batch = int(ordered[0]["batch_no"])
    first_batch_pauses = [
        pause for pause in ordered if int(pause["batch_no"]) == first_batch
    ]
    return {
        "batch_no": first_batch,
        "services": [
            {
                "service_id": pause["service_id"],
                "batch_no": int(pause["batch_no"]),
                "status": pause["status"],
                "reason": pause["reason"],
                "conflict_domains": [
                    conflict["domain"] for conflict in pause.get("conflicts", [])
                ],
            }
            for pause in ordered
        ],
        "conflicts": [
            conflict
            for pause in first_batch_pauses
            for conflict in pause.get("conflicts", [])
        ],
    }


def _finalize(
    state: dict[str, Any],
    statuses: dict[str, str],
    pauses: list[dict[str, Any]],
    *,
    top_status: str | None = None,
) -> dict[str, Any]:
    final = verify_state(state, statuses=statuses, top_status=top_status)
    final["pause_summary"] = _pause_summary(pauses)
    return final


def run_from_input(
    input_document: dict[str, Any],
    *,
    db_path: str | Path,
    apply_events_flag: bool = False,
    stop_after: int | None = None,
    fresh: bool = False,
) -> dict[str, Any]:
    """Run or resume a rollout, committing each batch atomically to SQLite."""

    if not isinstance(input_document, dict):
        raise InputError("input document must be a JSON object")
    if stop_after is not None:
        stop_after = int(stop_after)
        if stop_after < 0:
            raise InputError("stop_after must be >= 0")

    run_id, input_sha = _run_id_for(input_document, apply_events_flag)
    ledger.init_db(db_path)
    if fresh:
        ledger.delete_run(db_path, run_id)

    existing = ledger.get_run(db_path, run_id)
    seed = input_document.get("seed")
    seed = int(seed) if seed is not None else None

    if existing is not None and existing["status"] in {
        "completed",
        "paused",
        "partial",
    }:
        return ledger.result_from_ledger(db_path, run_id)

    if existing is None:
        state = normalize_input(input_document)
        if apply_events_flag:
            events = document_events(input_document)
            state = apply_events(state, events)["state"]
        ledger.create_run(
            db_path,
            run_id=run_id,
            seed=seed,
            input_sha256=input_sha,
            input_document=input_document,
            initial_state=state,
        )
        last_batch = 0
        start_batch = 1
    else:
        state = ledger.state_after_batch(
            db_path, run_id, int(existing["last_committed_batch"])
        )
        last_batch = int(existing["last_committed_batch"])
        start_batch = last_batch + 1

    if stop_after is not None and last_batch >= stop_after:
        statuses = _statuses_from_state(state)
        final = _finalize(state, statuses, [], top_status="interrupted")
        ledger.update_run_status(
            db_path, run_id, status="interrupted", pauses=[], final=final
        )
        result = ledger.result_from_ledger(db_path, run_id)
        result["final"]["stop_after"] = stop_after
        return result

    remaining_commits = (
        None if stop_after is None else stop_after - last_batch
    )

    def commit(
        summary: dict[str, Any],
        before_state: dict[str, Any],
        after_state: dict[str, Any],
    ) -> None:
        ledger.commit_batch(
            db_path,
            run_id,
            summary,
            before_state,
            after_state,
        )

    if remaining_commits is not None and remaining_commits <= 0:
        simulation = {
            "status": "interrupted",
            "interrupted": True,
            "statuses": _statuses_from_state(state),
            "state": state,
            "pauses": [],
        }
    else:
        simulation = simulate_remaining(
            state,
            first_batch_no=start_batch,
            commit=commit,
            stop_after_commits=remaining_commits,
        )

    top_status = simulation["status"]
    final = _finalize(
        simulation["state"],
        simulation["statuses"],
        simulation["pauses"],
        top_status=top_status if top_status == "interrupted" else None,
    )
    if top_status == "interrupted" and stop_after is not None:
        final["stop_after"] = stop_after
    ledger.update_run_status(
        db_path,
        run_id,
        status=top_status,
        pauses=simulation["pauses"],
        final=final,
    )
    return ledger.result_from_ledger(db_path, run_id)


def _compact_plan(result: dict[str, Any]) -> dict[str, Any]:
    batches = []
    for batch in result.get("batches", []):
        actions = []
        for service_id in sorted(batch.get("actions", {})):
            action = batch["actions"][service_id]
            actions.append(
                {
                    "service_id": service_id,
                    "evictions": [
                        {
                            "service_id": eviction["service_id"],
                            "replica_id": eviction["replica_id"],
                        }
                        for eviction in action.get("evictions", [])
                    ],
                    "creations": [
                        {
                            "service_id": creation["service_id"],
                            "replica_id": creation["replica_id"],
                            "domain": creation.get("domain"),
                        }
                        for creation in action.get("creations", [])
                    ],
                }
            )
        batches.append(
            {
                "batch_no": batch["batch_no"],
                "actions": actions,
                "stalls": [
                    {
                        "service_id": stall["service_id"],
                        "batch_no": stall["batch_no"],
                        "status": stall["status"],
                        "reason": stall["reason"],
                        "conflicts": stall.get("conflicts", []),
                    }
                    for stall in batch.get("stalls", [])
                ],
            }
        )
    return {
        "batches": batches,
        "pauses": result.get("pauses", []),
        "status": result.get("status"),
    }


def _merge_local_plan(
    baseline: dict[str, Any],
    affected: dict[str, Any],
    affected_services: set[str],
) -> dict[str, Any]:
    batch_numbers = sorted(
        {
            int(batch["batch_no"])
            for batch in baseline.get("batches", [])
        }
        | {
            int(batch["batch_no"])
            for batch in affected.get("batches", [])
        }
    )
    batches: list[dict[str, Any]] = []
    for batch_no in batch_numbers:
        actions: dict[str, Any] = {}
        stalls: list[dict[str, Any]] = []
        completed: set[str] = set()
        for source, take_affected, take_unaffected in (
            (baseline, False, True),
            (affected, True, False),
        ):
            batch = next(
                (
                    item
                    for item in source.get("batches", [])
                    if int(item["batch_no"]) == batch_no
                ),
                None,
            )
            if batch is not None:
                for service_id, action in batch.get("actions", {}).items():
                    if take_affected and service_id in affected_services:
                        actions[service_id] = action
                    elif take_unaffected and service_id not in affected_services:
                        actions[service_id] = action
                for stall in batch.get("stalls", []):
                    service_id = stall["service_id"]
                    if (take_affected and service_id in affected_services) or (
                        take_unaffected and service_id not in affected_services
                    ):
                        stalls.append(stall)
                for service_id in batch.get("completed", []):
                    if (take_affected and service_id in affected_services) or (
                        take_unaffected and service_id not in affected_services
                    ):
                        completed.add(service_id)
        if actions or stalls or completed:
            batches.append(
                {
                    "batch_no": batch_no,
                    "actions": actions,
                    "stalls": sorted(stalls, key=lambda item: item["service_id"]),
                    "completed": sorted(completed),
                    "progress": bool(actions),
                }
            )

    pauses = []
    for pause in baseline.get("pauses", []):
        if pause["service_id"] not in affected_services:
            pauses.append(pause)
    for pause in affected.get("pauses", []):
        if pause["service_id"] in affected_services:
            pauses.append(pause)
    pauses.sort(key=lambda item: (int(item["batch_no"]), item["service_id"]))
    return {
        "batches": batches,
        "pauses": pauses,
        "status": (
            "paused"
            if any(item["status"] == "paused" for item in pauses)
            else "partial"
            if pauses
            else "completed"
        ),
    }


def compare_events(
    input_document: dict[str, Any],
    *,
    db_path: str | Path,
    events: list[dict[str, Any]] | None = None,
    after_batch: int = 0,
) -> dict[str, Any]:
    """Recompute affected services only and compare against a full event replan."""

    after_batch = int(after_batch)
    if after_batch < 0:
        raise InputError("after_batch must be >= 0")
    normalized_without_events = normalize_input(input_document)
    run_id, _ = _run_id_for(input_document, False)
    existing = ledger.get_run(db_path, run_id)
    if after_batch > 0:
        if existing is None:
            raise InputError(
                f"cannot read batch {after_batch}: run {run_id!r} is not in the ledger"
            )
        state = ledger.state_after_batch(db_path, run_id, after_batch)
    elif existing is not None:
        state = ledger.state_after_batch(db_path, run_id, 0)
    else:
        state = normalized_without_events

    if events is None:
        events = document_events(input_document)
    event_result = apply_events(state, events)
    event_state = event_result["state"]
    affected_services = set(event_result["affected_services"])
    unaffected_services = sorted(
        set(event_state["services"]) - affected_services
    )

    baseline = simulate_remaining(
        clone_state(state),
        first_batch_no=after_batch + 1,
    )
    full = simulate_remaining(
        clone_state(event_state),
        first_batch_no=after_batch + 1,
    )
    if affected_services:
        affected_plan = simulate_remaining(
            event_state,
            first_batch_no=after_batch + 1,
            only_services=sorted(affected_services),
        )
    else:
        affected_plan = {
            "batches": [],
            "pauses": [],
            "status": "completed",
            "state": event_state,
        }
    local = _merge_local_plan(baseline, affected_plan, affected_services)
    comparison = compare_plans(local, full)

    return {
        "format_version": 1,
        "run_id": run_id,
        "after_batch": after_batch,
        "event_count": len(events),
        "applied_events": event_result["applied_events"],
        "affected_services": sorted(affected_services),
        "unaffected_services": unaffected_services,
        "local_recompute": {
            "services_recomputed": sorted(affected_services),
            "services_reused_from_baseline": unaffected_services,
        },
        "comparison": comparison,
        "baseline_plan": _compact_plan(baseline),
        "event_full_plan": _compact_plan(full),
        "event_local_plan": _compact_plan(local),
    }

