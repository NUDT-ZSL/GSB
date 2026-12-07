"""Incremental recomputation after one new snapshot/clone event.

Only requests in batches at or after the new event's batch are recomputed.
Requests in earlier batches are reused from the baseline run.  The incremental
result is then compared request-by-request with a full recomputation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import Any

from .admission import (
    STATUS_ADMIT,
    STATUS_NEEDS_EXPANSION,
    STATUS_REJECT,
    build_decision,
    core_simulation,
    format_ratio,
    ordered_requests,
    priority_map,
)
from .comparison import compare_decisions
from .config import event_to_dict
from .models import RetentionEvent, Scenario, WriteRequest


def scenario_with_new_event(
    scenario: Scenario,
    new_event: RetentionEvent,
) -> Scenario:
    return replace(
        scenario,
        retention_events=scenario.retention_events + (new_event,),
    )


def _process_remaining(
    scenario: Scenario,
    *,
    new_event: RetentionEvent,
    prefix_decisions: list[dict[str, Any]],
    prefix_retention_by_volume: dict[str, int],
    prefix_retention_total: int,
    prefix_admitted_total: int,
    prefix_admitted_by_volume: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
    capacity = scenario.pool.physical_capacity_bytes
    threshold = scenario.pool.exhaustion_threshold_bytes
    volumes = {volume.volume_id: volume for volume in scenario.volumes}
    priorities = priority_map(scenario)
    declared_total = sum(
        volume.declared_capacity_bytes for volume in scenario.volumes
    )
    ratio = format_ratio(declared_total, capacity)
    start_batch = new_event.batch_seq

    retention_by_volume = dict(prefix_retention_by_volume)
    retention_total = prefix_retention_total
    admitted_total = prefix_admitted_total
    admitted_by_volume = dict(prefix_admitted_by_volume)
    ordinal = len(prefix_decisions)

    events_by_batch: dict[int, list[RetentionEvent]] = defaultdict(list)
    for event in scenario.retention_events:
        if event.batch_seq >= start_batch:
            events_by_batch[event.batch_seq].append(event)
    events_by_batch[new_event.batch_seq].append(new_event)

    requests_by_batch: dict[int, list[WriteRequest]] = defaultdict(list)
    for request in scenario.write_requests:
        if request.batch_seq >= start_batch:
            requests_by_batch[request.batch_seq].append(request)

    recomputed: list[dict[str, Any]] = []
    affected_batch_state: dict[str, Any] | None = None
    all_batches = sorted(set(events_by_batch) | set(requests_by_batch))
    for batch_seq in all_batches:
        for event in sorted(
            events_by_batch.get(batch_seq, []), key=lambda item: item.event_seq
        ):
            retention_by_volume[event.volume_id] = (
                retention_by_volume[event.volume_id] + event.retained_bytes
            )
            retention_total += event.retained_bytes

        if batch_seq == start_batch:
            affected_batch_state = {
                "batch_seq": batch_seq,
                "retention_total": retention_total,
                "waterline": capacity - retention_total,
                "margin": capacity - retention_total - admitted_total,
                "admitted_bytes": admitted_total,
                "retention_by_volume": dict(retention_by_volume),
            }

        for request in sorted(
            requests_by_batch.get(batch_seq, []),
            key=lambda item: (-priorities[item.volume_id], item.request_seq),
        ):
            ordinal += 1
            volume = volumes[request.volume_id]
            margin_before = capacity - retention_total - admitted_total
            admitted_before = admitted_total
            volume_admitted_before = admitted_by_volume[request.volume_id]

            if margin_before >= request.bytes:
                status = STATUS_ADMIT
                reason = (
                    "incremental recomputation: margin_before >= request bytes"
                )
                margin_after = margin_before - request.bytes
                admitted_total += request.bytes
                admitted_by_volume[request.volume_id] += request.bytes
                shortfall = 0
            else:
                shortfall = request.bytes - margin_before
                margin_after = margin_before
                if margin_before <= threshold:
                    status = STATUS_NEEDS_EXPANSION
                    reason = (
                        "incremental recomputation: pool reserve margin is "
                        "at/below the exhaustion threshold"
                    )
                else:
                    status = STATUS_REJECT
                    reason = (
                        "incremental recomputation: insufficient margin while "
                        "above the exhaustion threshold"
                    )

            recomputed.append(
                build_decision(
                    ordinal=ordinal,
                    request=request,
                    priority=volume.priority,
                    declared_capacity_bytes=volume.declared_capacity_bytes,
                    status=status,
                    reason=reason,
                    margin_before=margin_before,
                    margin_after=margin_after,
                    shortfall=shortfall,
                    retention_total=retention_total,
                    waterline=capacity - retention_total,
                    admitted_bytes_before=admitted_before,
                    admitted_bytes_after=admitted_total,
                    volume_retained_bytes=retention_by_volume[request.volume_id],
                    volume_admitted_before=volume_admitted_before,
                    volume_admitted_after=admitted_by_volume[request.volume_id],
                    retention_by_volume=retention_by_volume,
                    pool_declared_usage_bytes=declared_total,
                    overcommit_ratio=ratio,
                    threshold=threshold,
                    exhausted_after=margin_after <= threshold,
                )
            )

    final_state = {
        "retention_total": retention_total,
        "waterline": capacity - retention_total,
        "admitted_total": admitted_total,
        "margin": capacity - retention_total - admitted_total,
        "retention_by_volume": dict(retention_by_volume),
        "admitted_by_volume": dict(admitted_by_volume),
    }
    return recomputed, final_state, affected_batch_state


def run_incremental(scenario: Scenario) -> dict[str, Any]:
    new_event = scenario.incremental_snapshot
    if new_event is None:
        raise ValueError("scenario has no incremental_snapshot")

    baseline = core_simulation(scenario)
    full_scenario = scenario_with_new_event(scenario, new_event)
    full = core_simulation(full_scenario)

    ordered = ordered_requests(scenario)
    prefix_requests = [
        request
        for request in ordered
        if request.batch_seq < new_event.batch_seq
    ]
    baseline_by_seq = {
        decision["request_seq"]: decision
        for decision in baseline["decisions"]
    }
    prefix_decisions = [
        baseline_by_seq[request.request_seq] for request in prefix_requests
    ]

    prefix_events = [
        event
        for event in scenario.retention_events
        if event.batch_seq < new_event.batch_seq
    ]
    retention_by_volume = {
        volume.volume_id: 0 for volume in scenario.volumes
    }
    for event in prefix_events:
        retention_by_volume[event.volume_id] += event.retained_bytes
    retention_total = sum(event.retained_bytes for event in prefix_events)

    admitted_by_volume = {
        volume.volume_id: 0 for volume in scenario.volumes
    }
    admitted_total = 0
    for decision in prefix_decisions:
        if decision["status"] == STATUS_ADMIT:
            admitted_total += decision["bytes"]
            admitted_by_volume[decision["volume_id"]] += decision["bytes"]

    recomputed, final_state, affected_batch_state = _process_remaining(
        scenario,
        new_event=new_event,
        prefix_decisions=prefix_decisions,
        prefix_retention_by_volume=retention_by_volume,
        prefix_retention_total=retention_total,
        prefix_admitted_total=admitted_total,
        prefix_admitted_by_volume=admitted_by_volume,
    )

    incremental_decisions = prefix_decisions + recomputed
    comparison = compare_decisions(
        incremental_decisions, full["decisions"]
    )

    return {
        "new_event": event_to_dict(new_event),
        "affected_batch_seq": new_event.batch_seq,
        "coverage_rule": (
            "reuse requests in batches < new event batch; recompute requests in "
            "batches >= new event batch"
        ),
        "reused_request_seqs": [
            decision["request_seq"] for decision in prefix_decisions
        ],
        "recomputed_request_seqs": [
            decision["request_seq"] for decision in recomputed
        ],
        "recomputed_decisions": recomputed,
        "reused_count": len(prefix_decisions),
        "recomputed_count": len(recomputed),
        "retention_delta_bytes": new_event.retained_bytes,
        "affected_batch_state_after_events": affected_batch_state,
        "baseline_final_margin_bytes": baseline["final_margin_bytes"],
        "incremental_final_margin_bytes": final_state["margin"],
        "full_final_margin_bytes": full["final_margin_bytes"],
        "incremental_final_waterline_bytes": final_state["waterline"],
        "full_final_waterline_bytes": full["final_waterline_bytes"],
        "consistent": comparison["consistent"],
        "mismatch_count": comparison["mismatch_count"],
        "mismatch_request_seqs": comparison["mismatch_request_seqs"],
        "first_mismatch": comparison["first_mismatch"],
    }
