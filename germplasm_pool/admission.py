"""Retention timeline and deterministic thin-pool admission engine.

Accounting model
----------------
``retention_total`` is the physical pool space declared by snapshot/clone
events and is unavailable to new copies.  The *capacity waterline* is
``physical_capacity - retention_total``.  New writes consume the part of that
waterline which has not already been admitted, so the reserve margin is
``waterline - admitted_total``.  Consequently these invariants hold after every
event and request::

    retention_total + waterline == physical_capacity
    retention_total + admitted_total + margin == physical_capacity

Requests are processed by ``(batch_seq asc, priority desc, request_seq asc)``.
Inside one batch the higher-priority volume therefore wins contention; equal
priorities are resolved by the stable request sequence number.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, localcontext
from typing import Any

from .models import RetentionEvent, Scenario, WriteRequest

STATUS_ADMIT = "ADMIT"
STATUS_REJECT = "REJECT"
STATUS_NEEDS_EXPANSION = "NEEDS_EXPANSION"


def format_ratio(numerator: int, denominator: int) -> str:
    """Return a fixed six-decimal ratio without binary-float rounding noise."""

    if denominator <= 0:
        raise ValueError("ratio denominator must be positive")
    with localcontext() as context:
        context.prec = max(
            28,
            len(str(abs(numerator))) + len(str(denominator)) + 12,
        )
        return f"{Decimal(numerator) / Decimal(denominator):.6f}"


def priority_map(scenario: Scenario) -> dict[str, int]:
    return {volume.volume_id: volume.priority for volume in scenario.volumes}


def ordered_requests(scenario: Scenario) -> list[WriteRequest]:
    priorities = priority_map(scenario)
    return sorted(
        scenario.write_requests,
        key=lambda request: (
            request.batch_seq,
            -priorities[request.volume_id],
            request.request_seq,
        ),
    )


def batch_keys(scenario: Scenario) -> list[int]:
    keys = {event.batch_seq for event in scenario.retention_events}
    keys.update(request.batch_seq for request in scenario.write_requests)
    return sorted(keys)


def build_decision(
    *,
    ordinal: int,
    request: WriteRequest,
    priority: int,
    declared_capacity_bytes: int,
    status: str,
    reason: str,
    margin_before: int,
    margin_after: int,
    shortfall: int,
    retention_total: int,
    waterline: int,
    admitted_bytes_before: int,
    admitted_bytes_after: int,
    volume_retained_bytes: int,
    volume_admitted_before: int,
    volume_admitted_after: int,
    retention_by_volume: dict[str, int],
    pool_declared_usage_bytes: int,
    overcommit_ratio: str,
    threshold: int,
    exhausted_after: bool,
) -> dict[str, Any]:
    return {
        "ordinal": ordinal,
        "request_seq": request.request_seq,
        "batch_seq": request.batch_seq,
        "batch_label": request.batch_label,
        "volume_id": request.volume_id,
        "bytes": request.bytes,
        "write_type": request.write_type,
        "priority": priority,
        "volume_declared_capacity_bytes": declared_capacity_bytes,
        "status": status,
        "requires_expansion": status != STATUS_ADMIT,
        "needs_expansion": status == STATUS_NEEDS_EXPANSION,
        "reason": reason,
        "margin_before": margin_before,
        "margin_after": margin_after,
        "shortfall": shortfall,
        "retention_total": retention_total,
        "waterline": waterline,
        "admitted_bytes_before": admitted_bytes_before,
        "admitted_bytes_after": admitted_bytes_after,
        "volume_retained_bytes": volume_retained_bytes,
        "volume_admitted_before": volume_admitted_before,
        "volume_admitted_after": volume_admitted_after,
        "retention_by_volume": dict(retention_by_volume),
        "pool_declared_usage_bytes": pool_declared_usage_bytes,
        "overcommit_ratio": overcommit_ratio,
        "exhaustion_threshold_bytes": threshold,
        "exhausted_after": exhausted_after,
        "order_key": [request.batch_seq, -priority, request.request_seq],
    }


def core_simulation(
    scenario: Scenario,
    *,
    physical_capacity: int | None = None,
    threshold: int | None = None,
) -> dict[str, Any]:
    """Run accounting and admission without computing an expansion plan."""

    capacity = (
        scenario.pool.physical_capacity_bytes
        if physical_capacity is None
        else int(physical_capacity)
    )
    if capacity <= 0:
        raise ValueError("physical capacity must be positive")
    limit = (
        scenario.pool.exhaustion_threshold_bytes
        if threshold is None
        else int(threshold)
    )
    if limit < 0:
        raise ValueError("exhaustion threshold must be >= 0")

    volumes = {volume.volume_id: volume for volume in scenario.volumes}
    priorities = priority_map(scenario)
    declared_total = sum(
        volume.declared_capacity_bytes for volume in scenario.volumes
    )
    ratio = format_ratio(declared_total, capacity)

    events_by_batch: dict[int, list[RetentionEvent]] = defaultdict(list)
    requests_by_batch: dict[int, list[WriteRequest]] = defaultdict(list)
    for event in scenario.retention_events:
        events_by_batch[event.batch_seq].append(event)
    for request in scenario.write_requests:
        requests_by_batch[request.batch_seq].append(request)

    retention_by_volume = {volume.volume_id: 0 for volume in scenario.volumes}
    admitted_by_volume = {volume.volume_id: 0 for volume in scenario.volumes}
    retention_total = 0
    admitted_total = 0
    ordinal = 0
    timeline: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    exhaustion: dict[str, Any] | None = None

    all_batches = sorted(set(events_by_batch) | set(requests_by_batch))
    for batch_seq in all_batches:
        for event in sorted(
            events_by_batch.get(batch_seq, []), key=lambda item: item.event_seq
        ):
            volume_before = retention_by_volume[event.volume_id]
            retention_before = retention_total
            waterline_before = capacity - retention_before
            margin_before = waterline_before - admitted_total

            retention_by_volume[event.volume_id] = (
                volume_before + event.retained_bytes
            )
            retention_total += event.retained_bytes
            waterline_after = capacity - retention_total
            margin_after = waterline_after - admitted_total

            identity_ok = retention_total + waterline_after == capacity
            timeline.append(
                {
                    "event_seq": event.event_seq,
                    "batch_seq": event.batch_seq,
                    "volume_id": event.volume_id,
                    "kind": event.kind,
                    "retained_bytes": event.retained_bytes,
                    "volume_retained_before": volume_before,
                    "volume_retained_after": retention_by_volume[event.volume_id],
                    "retention_by_volume_after": dict(retention_by_volume),
                    "retention_total_before": retention_before,
                    "retention_total_after": retention_total,
                    "retention_delta": event.retained_bytes,
                    "waterline_before": waterline_before,
                    "waterline_after": waterline_after,
                    "waterline_delta": -event.retained_bytes,
                    "margin_before": margin_before,
                    "margin_after": margin_after,
                    "admitted_bytes": admitted_total,
                    "identity_retention_plus_waterline": retention_total
                    + waterline_after,
                    "identity_ok": identity_ok,
                }
            )

            if exhaustion is None and margin_after <= limit:
                exhaustion = {
                    "trigger_kind": "retention_event",
                    "trigger_ref": event.event_seq,
                    "batch_seq": event.batch_seq,
                    "volume_id": event.volume_id,
                    "threshold_bytes": limit,
                    "margin_bytes": margin_after,
                    "retention_total_bytes": retention_total,
                    "waterline_bytes": waterline_after,
                    "first_affected_ordinal": ordinal + 1,
                    "trigger_description": (
                        f"retention event {event.event_seq} on "
                        f"{event.volume_id} retained {event.retained_bytes} bytes"
                    ),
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
                    "margin_before >= request bytes; write is physically admitted"
                )
                margin_after = margin_before - request.bytes
                admitted_total += request.bytes
                admitted_by_volume[request.volume_id] += request.bytes
                shortfall = 0
            else:
                shortfall = request.bytes - margin_before
                if margin_before <= limit:
                    status = STATUS_NEEDS_EXPANSION
                    reason = (
                        "margin_before < request bytes and pool reserve margin is "
                        "at/below the exhaustion threshold"
                    )
                else:
                    status = STATUS_REJECT
                    reason = (
                        "margin_before < request bytes while pool margin remains "
                        "above the exhaustion threshold; fallback recorded"
                    )
                margin_after = margin_before

            decision = build_decision(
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
                threshold=limit,
                exhausted_after=margin_after <= limit,
            )
            decisions.append(decision)

            if exhaustion is None and margin_after <= limit:
                exhaustion = {
                    "trigger_kind": "write_request",
                    "trigger_ref": request.request_seq,
                    "batch_seq": request.batch_seq,
                    "volume_id": request.volume_id,
                    "threshold_bytes": limit,
                    "margin_bytes": margin_after,
                    "retention_total_bytes": retention_total,
                    "waterline_bytes": capacity - retention_total,
                    "first_affected_ordinal": ordinal,
                    "trigger_description": (
                        f"write request {request.request_seq} on "
                        f"{request.volume_id} left margin {margin_after} bytes"
                    ),
                }

    rejections = [
        {
            "ordinal": decision["ordinal"],
            "request_seq": decision["request_seq"],
            "batch_seq": decision["batch_seq"],
            "batch_label": decision["batch_label"],
            "volume_id": decision["volume_id"],
            "bytes": decision["bytes"],
            "status": decision["status"],
            "requires_expansion": decision["requires_expansion"],
            "margin_before": decision["margin_before"],
            "shortfall": decision["shortfall"],
            "fallback": (
                "not admitted; bytes remain pending and are included in the "
                "expansion recommendation"
            ),
        }
        for decision in decisions
        if decision["status"] != STATUS_ADMIT
    ]

    if exhaustion is not None:
        first_affected = exhaustion["first_affected_ordinal"]
        affected_after = [
            decision
            for decision in decisions
            if decision["ordinal"] >= first_affected
            and decision["status"] != STATUS_ADMIT
        ]
        affected_volumes = {
            decision["volume_id"] for decision in affected_after
        }
        affected_volumes.add(exhaustion["volume_id"])
        exhaustion["affected_volumes"] = sorted(affected_volumes)
        exhaustion["all_rejected_volumes"] = sorted(
            {decision["volume_id"] for decision in rejections}
        )
        exhaustion["rejected_request_seqs_after"] = [
            decision["request_seq"] for decision in affected_after
        ]
        exhaustion["fallback_records"] = rejections

    volume_report = []
    for volume in scenario.volumes:
        retained = retention_by_volume[volume.volume_id]
        admitted = admitted_by_volume[volume.volume_id]
        used = retained + admitted
        volume_report.append(
            {
                "volume_id": volume.volume_id,
                "priority": volume.priority,
                "declared_capacity_bytes": volume.declared_capacity_bytes,
                "declared_occupancy_bytes": volume.declared_capacity_bytes,
                "declared_share_of_pool": format_ratio(
                    volume.declared_capacity_bytes, capacity
                ),
                "retained_bytes": retained,
                "admitted_bytes": admitted,
                "actual_used_bytes": used,
                "declared_headroom_bytes": volume.declared_capacity_bytes - used,
            }
        )

    return {
        "pool_physical_capacity_bytes": capacity,
        "exhaustion_threshold_bytes": limit,
        "overcommit": {
            "pool_declared_usage_bytes": declared_total,
            "pool_physical_capacity_bytes": capacity,
            "overcommit_ratio": ratio,
            "overcommit_ratio_6dp": ratio,
            "declared_minus_physical_bytes": declared_total - capacity,
            "volumes": volume_report,
        },
        "retention_timeline": timeline,
        "decisions": decisions,
        "rejections": rejections,
        "exhaustion": exhaustion,
        "final_retention_bytes": retention_total,
        "final_waterline_bytes": capacity - retention_total,
        "final_admitted_bytes": admitted_total,
        "final_margin_bytes": capacity - retention_total - admitted_total,
        "final_retention_by_volume": dict(retention_by_volume),
        "identity_checks": {
            "retention_plus_waterline_equals_capacity": (
                retention_total + (capacity - retention_total) == capacity
            ),
            "retention_plus_admitted_plus_margin_equals_capacity": (
                retention_total
                + admitted_total
                + (capacity - retention_total - admitted_total)
                == capacity
            ),
        },
    }


def full_demand_peak(scenario: Scenario) -> int:
    """Peak pool requirement if every request were admitted.

    The peak is the maximum of ``retention + cumulative request bytes`` while
    walking the exact same batch/priority order.  It gives the minimum physical
    pool size needed to admit every request in the sequence.
    """

    priorities = priority_map(scenario)
    events_by_batch: dict[int, list[RetentionEvent]] = defaultdict(list)
    requests_by_batch: dict[int, list[WriteRequest]] = defaultdict(list)
    for event in scenario.retention_events:
        events_by_batch[event.batch_seq].append(event)
    for request in scenario.write_requests:
        requests_by_batch[request.batch_seq].append(request)

    retention_total = 0
    cumulative = 0
    peak = 0
    for batch_seq in sorted(set(events_by_batch) | set(requests_by_batch)):
        for event in sorted(
            events_by_batch.get(batch_seq, []), key=lambda item: item.event_seq
        ):
            retention_total += event.retained_bytes
            peak = max(peak, retention_total + cumulative)
        for request in sorted(
            requests_by_batch.get(batch_seq, []),
            key=lambda item: (-priorities[item.volume_id], item.request_seq),
        ):
            cumulative += request.bytes
            peak = max(peak, retention_total + cumulative)
    return peak


def _allocate_weighted(
    amount: int,
    weights: dict[str, int],
    order: list[str],
) -> dict[str, int]:
    """Allocate an integer amount using largest-remainder rounding."""

    if amount <= 0:
        return {key: 0 for key in weights}
    positive_weights = {key: max(0, value) for key, value in weights.items()}
    total_weight = sum(positive_weights.values())
    if total_weight <= 0:
        base = amount // len(order)
        result = {key: base for key in weights}
        for key in order[: amount - base * len(order)]:
            result[key] += 1
        return result

    shares = {
        key: (amount * positive_weights[key]) // total_weight
        for key in weights
    }
    remainder = amount - sum(shares.values())
    ranked = sorted(
        weights,
        key=lambda key: (
            -((amount * positive_weights[key]) % total_weight),
            order.index(key),
        ),
    )
    for key in ranked[:remainder]:
        shares[key] += 1
    return shares


def recommend_expansion(
    scenario: Scenario,
    simulation: dict[str, Any],
) -> dict[str, Any]:
    """Recommend pool expansion that admits every rejected request."""

    rejected = simulation["rejections"]
    capacity = simulation["pool_physical_capacity_bytes"]
    threshold = simulation["exhaustion_threshold_bytes"]
    peak = full_demand_peak(scenario)
    baseline_extra = max(0, peak - capacity)
    if not rejected and baseline_extra == 0:
        priorities = priority_map(scenario)
        volumes = {volume.volume_id: volume for volume in scenario.volumes}
        zero_plan = [
            {
                "volume_id": volume_id,
                "declared_capacity_bytes": volumes[
                    volume_id
                ].declared_capacity_bytes,
                "priority": priorities[volume_id],
                "rejected_bytes": 0,
                "base_extra_bytes": 0,
                "weighted_extra_bytes": 0,
                "suggested_extra_bytes": 0,
                "reason": "no expansion required for this volume",
            }
            for volume_id in sorted(
                volumes,
                key=lambda volume_id: (
                    -priorities[volume_id],
                    -volumes[volume_id].declared_capacity_bytes,
                    volume_id,
                ),
            )
        ]
        return {
            "required": False,
            "extra_bytes": 0,
            "suggested_pool_capacity_bytes": capacity,
            "peak_required_bytes": peak,
            "suggested_extra_bytes_by_volume": 0,
            "volumes": zero_plan,
            "affected_request_seqs": [],
            "affected_batches": [],
            "trigger": None,
            "verification": {
                "all_rejected_admitted": True,
                "checks": [],
            },
            "basis": (
                "no rejected request; full-demand peak fits in the current "
                "physical pool"
            ),
        }

    extra = baseline_extra
    rejected_bytes = sum(item["bytes"] for item in rejected)
    if extra < rejected_bytes:
        extra = rejected_bytes
    expanded_capacity = capacity + extra

    replay = core_simulation(
        scenario, physical_capacity=expanded_capacity, threshold=threshold
    )
    replay_by_seq = {
        decision["request_seq"]: decision for decision in replay["decisions"]
    }
    rejected_seqs = {item["request_seq"] for item in rejected}
    checks = []
    for request_seq in sorted(rejected_seqs):
        decision = replay_by_seq[request_seq]
        checks.append(
            {
                "request_seq": request_seq,
                "status_after_expansion": decision["status"],
                "admitted": decision["status"] == STATUS_ADMIT,
                "margin_after": decision["margin_after"],
            }
        )
    all_rejected_admitted = all(check["admitted"] for check in checks)

    priorities = priority_map(scenario)
    volumes = {volume.volume_id: volume for volume in scenario.volumes}
    if rejected:
        affected_ids = {item["volume_id"] for item in rejected}
    else:
        affected_ids = {
            event.volume_id for event in scenario.retention_events
        }
    if not affected_ids:
        affected_ids = {volume.volume_id for volume in scenario.volumes}
    affected = sorted(
        affected_ids,
        key=lambda volume_id: (
            -priorities[volume_id],
            -volumes[volume_id].declared_capacity_bytes,
            volume_id,
        ),
    )
    base = {
        volume_id: sum(
            item["bytes"] for item in rejected if item["volume_id"] == volume_id
        )
        for volume_id in affected
    }
    remaining = extra - sum(base.values())
    rank_weight = {
        volume_id: len(affected) - index for index, volume_id in enumerate(affected)
    }
    weights = {
        volume_id: (
            volumes[volume_id].declared_capacity_bytes * rank_weight[volume_id]
        )
        for volume_id in affected
    }
    weighted_extra = _allocate_weighted(remaining, weights, affected)

    all_volume_ids = sorted(
        volumes,
        key=lambda volume_id: (
            -priorities[volume_id],
            -volumes[volume_id].declared_capacity_bytes,
            volume_id,
        ),
    )
    suggestions = []
    for volume_id in all_volume_ids:
        base_extra = base.get(volume_id, 0)
        weighted = weighted_extra.get(volume_id, 0)
        if volume_id in affected:
            if base_extra:
                reason = (
                    "base covers this volume's rejected bytes; the remainder is "
                    "weighted by declared capacity and priority rank"
                )
            else:
                reason = (
                    "retention-only exhaustion; expansion is allocated by "
                    "declared capacity and priority rank"
                )
        else:
            reason = "no rejected request or retention impact on this volume"
        suggestions.append(
            {
                "volume_id": volume_id,
                "declared_capacity_bytes": volumes[volume_id].declared_capacity_bytes,
                "priority": priorities[volume_id],
                "rejected_bytes": base_extra,
                "base_extra_bytes": base_extra,
                "weighted_extra_bytes": weighted,
                "suggested_extra_bytes": base_extra + weighted,
                "reason": reason,
            }
        )

    if rejected:
        first_rejection = rejected[0]
        trigger = {
            "first_unadmitted_request_seq": first_rejection["request_seq"],
            "first_unadmitted_batch_seq": first_rejection["batch_seq"],
            "first_unadmitted_batch_label": first_rejection["batch_label"],
            "first_unadmitted_volume_id": first_rejection["volume_id"],
            "exhaustion_trigger_kind": (
                simulation["exhaustion"]["trigger_kind"]
                if simulation["exhaustion"] is not None
                else None
            ),
            "exhaustion_trigger_ref": (
                simulation["exhaustion"]["trigger_ref"]
                if simulation["exhaustion"] is not None
                else None
            ),
        }
        affected_batches = sorted(
            {item["batch_label"] for item in rejected}
        )
    else:
        trigger = {
            "retention_only": True,
            "exhaustion_trigger_kind": (
                simulation["exhaustion"]["trigger_kind"]
                if simulation["exhaustion"] is not None
                else "retention_peak"
            ),
            "exhaustion_trigger_ref": (
                simulation["exhaustion"]["trigger_ref"]
                if simulation["exhaustion"] is not None
                else None
            ),
        }
        affected_batches = []

    if rejected:
        basis_text = (
            "total expansion is max(full-demand timeline peak - physical "
            "capacity, sum of rejected bytes) so every fallback can be admitted; "
            "per-volume allocation first covers each volume's rejected bytes, "
            "then distributes the remainder by declared capacity x priority rank"
        )
    else:
        basis_text = (
            "minimum expanded pool is max over the timeline of "
            "(retention_total + cumulative request bytes); no request was "
            "rejected, so the retention-only expansion is distributed by "
            "declared capacity x priority rank"
        )

    return {
        "required": True,
        "extra_bytes": extra,
        "suggested_pool_capacity_bytes": expanded_capacity,
        "peak_required_bytes": peak,
        "affected_request_seqs": [
            item["request_seq"] for item in rejected
        ],
        "affected_batches": affected_batches,
        "trigger": trigger,
        "suggested_extra_bytes_by_volume": sum(
            item["suggested_extra_bytes"] for item in suggestions
        ),
        "volumes": suggestions,
        "verification": {
            "all_rejected_admitted": all_rejected_admitted,
            "checks": checks,
        },
        "basis": basis_text,
    }


def simulate(
    scenario: Scenario,
    *,
    physical_capacity: int | None = None,
    threshold: int | None = None,
) -> dict[str, Any]:
    """Full main-flow simulation including the expansion recommendation."""

    result = core_simulation(
        scenario, physical_capacity=physical_capacity, threshold=threshold
    )
    result["expansion"] = recommend_expansion(scenario, result)
    return result
