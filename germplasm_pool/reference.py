"""Independent reference admission controller.

This module deliberately does not call the main admission engine's stateful
helpers.  It recomputes retention totals, waterlines, admitted bytes and volume
totals from scratch at each request.  It is therefore useful as an oracle for
the incremental engine's accounting.
"""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import Any

from .models import Scenario, WriteRequest

REF_ADMIT = "ADMIT"
REF_REJECT = "REJECT"
REF_NEEDS_EXPANSION = "NEEDS_EXPANSION"


def _ordered(scenario: Scenario) -> list[WriteRequest]:
    priorities = {volume.volume_id: volume.priority for volume in scenario.volumes}
    return sorted(
        scenario.write_requests,
        key=lambda request: (
            request.batch_seq,
            -priorities[request.volume_id],
            request.request_seq,
        ),
    )


def run_reference(scenario: Scenario) -> list[dict[str, Any]]:
    capacity = scenario.pool.physical_capacity_bytes
    threshold = scenario.pool.exhaustion_threshold_bytes
    volumes = {volume.volume_id: volume for volume in scenario.volumes}
    priorities = {volume.volume_id: volume.priority for volume in scenario.volumes}
    declared_total = sum(
        volume.declared_capacity_bytes for volume in scenario.volumes
    )
    with localcontext() as context:
        context.prec = max(
            28,
            len(str(abs(declared_total))) + len(str(capacity)) + 12,
        )
        ratio = f"{Decimal(declared_total) / Decimal(capacity):.6f}"
    ordered = _ordered(scenario)
    result: list[dict[str, Any]] = []

    for request in ordered:
        retention_events_so_far = [
            event
            for event in scenario.retention_events
            if event.batch_seq <= request.batch_seq
        ]
        retention_total = sum(
            event.retained_bytes for event in retention_events_so_far
        )
        retention_by_volume: dict[str, int] = {
            volume.volume_id: 0 for volume in scenario.volumes
        }
        for event in retention_events_so_far:
            retention_by_volume[event.volume_id] += event.retained_bytes

        admitted_before = sum(
            decision["bytes"]
            for decision in result
            if decision["status"] == REF_ADMIT
        )
        volume_admitted_before = sum(
            decision["bytes"]
            for decision in result
            if decision["status"] == REF_ADMIT
            and decision["volume_id"] == request.volume_id
        )
        waterline = capacity - retention_total
        margin_before = waterline - admitted_before
        shortfall = max(0, request.bytes - margin_before)
        admitted_after = admitted_before
        if margin_before >= request.bytes:
            status = REF_ADMIT
            margin_after = margin_before - request.bytes
            admitted_after = admitted_before + request.bytes
        else:
            margin_after = margin_before
            status = (
                REF_NEEDS_EXPANSION
                if margin_before <= threshold
                else REF_REJECT
            )

        volume_admitted_after = (
            volume_admitted_before
            + request.bytes
            if status == REF_ADMIT
            else volume_admitted_before
        )
        result.append(
            {
                "ordinal": len(result) + 1,
                "request_seq": request.request_seq,
                "batch_seq": request.batch_seq,
                "batch_label": request.batch_label,
                "volume_id": request.volume_id,
                "bytes": request.bytes,
                "write_type": request.write_type,
                "priority": priorities[request.volume_id],
                "volume_declared_capacity_bytes": volumes[
                    request.volume_id
                ].declared_capacity_bytes,
                "status": status,
                "margin_before": margin_before,
                "margin_after": margin_after,
                "shortfall": shortfall,
                "retention_total": retention_total,
                "waterline": waterline,
                "admitted_bytes_before": admitted_before,
                "admitted_bytes_after": admitted_after,
                "volume_retained_bytes": retention_by_volume[request.volume_id],
                "volume_admitted_before": volume_admitted_before,
                "volume_admitted_after": volume_admitted_after,
                "retention_by_volume": retention_by_volume,
                "pool_declared_usage_bytes": declared_total,
                "overcommit_ratio": ratio,
                "exhaustion_threshold_bytes": threshold,
                "exhausted_after": margin_after <= threshold,
                "order_key": [
                    request.batch_seq,
                    -priorities[request.volume_id],
                    request.request_seq,
                ],
            }
        )

    return result
