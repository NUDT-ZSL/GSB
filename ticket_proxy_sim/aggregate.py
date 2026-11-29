"""Accounting derived exclusively from per-request details."""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def aggregate_from_details(per_request: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recompute every accounting value from the request detail rows."""

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in per_request:
        if result.get("status") == "rejected":
            continue
        entrance_id = result.get("entrance_id")
        request_type = result.get("request_type")
        if entrance_id is None or request_type is None:
            continue
        groups[(str(entrance_id), str(request_type))].append(result)

    rows: list[dict[str, Any]] = []
    for entrance_id, request_type in sorted(groups):
        results = groups[(entrance_id, request_type)]
        request_count = len(results)
        completed = [item for item in results if item["status"] == "completed"]
        unreachable = [item for item in results if item["status"] == "unreachable"]
        wait_samples = [
            float(item["total_wait_seconds"])
            for item in results
            if item.get("total_wait_seconds") is not None
        ]
        processing_samples = [
            float(item["processing_delay_seconds"])
            for item in completed
            if item.get("processing_delay_seconds") is not None
        ]
        reuse_hits = sum(1 for item in results if item.get("connection_reused") is True)
        new_connections = sum(1 for item in results if item.get("new_connection") is True)
        timeouts = sum(1 for item in results if item.get("timed_out") is True)
        wait_sum = round(sum(wait_samples), 6)
        processing_sum = round(sum(processing_samples), 6)
        rows.append(
            {
                "entrance_id": entrance_id,
                "request_type": request_type,
                "request_count": request_count,
                "completed_count": len(completed),
                "unreachable_count": len(unreachable),
                "reuse_hits": reuse_hits,
                "reuse_hit_rate": round(reuse_hits / request_count, 6)
                if request_count
                else 0.0,
                "new_connections": new_connections,
                "wait_seconds_sum": wait_sum,
                "average_wait_seconds": round(wait_sum / request_count, 6)
                if request_count
                else 0.0,
                "processing_seconds_sum": processing_sum,
                "average_processing_seconds": round(
                    processing_sum / len(completed), 6
                )
                if completed
                else 0.0,
                "timeout_count": timeouts,
                "aggregation_formula": {
                    "reuse_hit_rate": "reuse_hits / request_count",
                    "average_wait_seconds": "sum(total_wait_seconds) / request_count",
                    "average_processing_seconds": (
                        "sum(processing_delay_seconds) / completed_count"
                    ),
                    "new_connections": "count(new_connection == true)",
                    "timeout_count": "count(timed_out == true)",
                },
            }
        )
    return rows


def build_payload(
    results: list[dict[str, Any]],
    *,
    connections: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    timeouts = [item for item in results if item.get("timed_out") is True]
    unreachable = [
        item for item in results if item.get("status") == "unreachable"
    ]
    payload: dict[str, Any] = {
        "per_request": results,
        "timeout_requests": timeouts,
        "unreachable_requests": unreachable,
        "totals": {
            "request_count": len(results),
            "completed_count": sum(
                1 for item in results if item.get("status") == "completed"
            ),
            "unreachable_count": len(unreachable),
            "timeout_count": len(timeouts),
            "reuse_hits": sum(
                1 for item in results if item.get("connection_reused") is True
            ),
            "new_connections_created": (
                len(connections)
                if connections is not None
                else sum(1 for item in results if item.get("new_connection") is True)
            ),
        },
        "accounting": aggregate_from_details(results),
    }
    if connections is not None:
        payload["connections"] = connections
    return payload

