"""Dependency-edge tensor transfer accounting and bottleneck attribution."""

from __future__ import annotations

from typing import Any, Iterable

from .errors import BusinessError
from .graph import ShardGraph
from .loaders import validate_placement
from .models import DeviceLedger
from .network import link_metrics
from .placement import PlacementResult, placement_totals, rationale_summary
from .util import rounded


def _check_placement_capacity(
    graph: ShardGraph, ledger: DeviceLedger, placement: dict[str, str]
) -> None:
    device_usage: dict[str, dict[str, float]] = {
        device.device_id: {"memory": 0.0, "compute": 0.0, "raw_compute": 0.0}
        for device in ledger.devices
    }
    for shard_id, device_id in placement.items():
        shard = graph.project.shards_by_id[shard_id]
        device = ledger.devices_by_id[device_id]
        if not device.active:
            raise BusinessError(
                code="PLACEMENT_DEVICE_INACTIVE",
                message=f"shard {shard_id} is placed on inactive device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                exit_code=3,
            )
        if device.device_type not in shard.compatible_device_types:
            raise BusinessError(
                code="PLACEMENT_DEVICE_INCOMPATIBLE",
                message=f"shard {shard_id} is incompatible with device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                exit_code=3,
            )
        usage = device_usage[device_id]
        usage["memory"] += shard.param_bytes
        usage["compute"] += shard.compute / device.compute_weight
        usage["raw_compute"] += shard.compute
    for device in ledger.devices:
        usage = device_usage[device.device_id]
        if usage["memory"] > device.memory_bytes:
            raise BusinessError(
                code="PLACEMENT_MEMORY_OVERFLOW",
                message=f"placement exceeds memory limit on device {device.device_id}",
                device_id=device.device_id,
                details={
                    "memory_used_bytes": int(usage["memory"]),
                    "memory_limit_bytes": device.memory_bytes,
                },
                exit_code=3,
            )
        if (
            device.compute_capacity is not None
            and usage["compute"] > device.compute_capacity + 1e-9
        ):
            raise BusinessError(
                code="PLACEMENT_COMPUTE_OVERFLOW",
                message=f"placement exceeds compute capacity on device {device.device_id}",
                device_id=device.device_id,
                details={
                    "weighted_compute_load": rounded(usage["compute"]),
                    "compute_capacity": device.compute_capacity,
                },
                exit_code=3,
            )


def edge_records(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
    *,
    only_edge_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    validate_placement(graph.project, ledger, placement)
    _check_placement_capacity(graph, ledger, placement)
    records: list[dict[str, Any]] = []
    for edge in graph.edges:
        if only_edge_ids is not None and edge.edge_id not in only_edge_ids:
            continue
        source_device = ledger.devices_by_id[placement[edge.source_shard]]
        target_device = ledger.devices_by_id[placement[edge.target_shard]]
        metrics = link_metrics(
            source_device,
            target_device,
            ledger,
            edge.tensor_bytes,
        )
        records.append(
            {
                "edge_id": edge.edge_id,
                "source_shard": edge.source_shard,
                "target_shard": edge.target_shard,
                "service_id": edge.service_id,
                "request_id": edge.request_id,
                "source_device": source_device.device_id,
                "target_device": target_device.device_id,
                "source_rack": source_device.rack_id,
                "target_rack": target_device.rack_id,
                "cross_device": metrics.cross_device,
                "cross_rack": metrics.cross_rack,
                "tensor_shape": list(edge.tensor_shape),
                "dtype_bytes": edge.dtype_bytes,
                "tensor_bytes": edge.tensor_bytes,
                "transferred_bytes": metrics.transmitted_bytes,
                "bandwidth_bytes_per_second": metrics.bandwidth_bytes_per_second,
                "transfer_time_ms": rounded(metrics.transfer_time_ms),
            }
        )
    return records


def records_by_id(records: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {record["edge_id"]: dict(record) for record in records}


def request_costs_from_records(
    graph: ShardGraph,
    records: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    by_request: dict[str, list[dict[str, Any]]] = {
        request.request_id: [] for request in graph.project.requests
    }
    for record in records:
        by_request.setdefault(record["request_id"], []).append(record)
    results: list[dict[str, Any]] = []
    for request in graph.project.requests:
        request_records = by_request.get(request.request_id, [])
        transfer_bytes = sum(record["transferred_bytes"] for record in request_records)
        transfer_time_ms = sum(record["transfer_time_ms"] for record in request_records)
        cross_device = sum(1 for record in request_records if record["cross_device"])
        cross_rack = sum(1 for record in request_records if record["cross_rack"])
        satisfied = transfer_time_ms <= request.deadline_ms + 1e-9
        results.append(
            {
                "request_id": request.request_id,
                "service_ids": list(request.service_ids),
                "deadline_ms": request.deadline_ms,
                "arrival_ms": request.arrival_ms,
                "transfer_bytes": transfer_bytes,
                "transfer_time_ms": rounded(transfer_time_ms),
                "transfer_deadline_slack_ms": rounded(request.deadline_ms - transfer_time_ms),
                "deadline_satisfied": satisfied,
                "deadline_basis": "network tensor transfer time only",
                "edge_count": len(request_records),
                "cross_device_edge_count": cross_device,
                "cross_rack_edge_count": cross_rack,
            }
        )
    return results


def summarize_edge_records(
    graph: ShardGraph,
    ledger: DeviceLedger,
    records: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    materialized = list(records)
    request_costs = request_costs_from_records(graph, materialized)
    bottleneck_device, bottleneck_rack, device_traffic, rack_traffic = _bottlenecks(
        graph, ledger, materialized
    )
    total_bytes = sum(record["transferred_bytes"] for record in materialized)
    total_time_ms = sum(record["transfer_time_ms"] for record in materialized)
    return {
        "request_costs": request_costs,
        "totals": {
            "edge_count": len(materialized),
            "cross_device_edge_count": sum(
                1 for record in materialized if record["cross_device"]
            ),
            "cross_rack_edge_count": sum(1 for record in materialized if record["cross_rack"]),
            "total_transferred_bytes": total_bytes,
            "total_transfer_time_ms": rounded(total_time_ms),
            "requests_with_satisfied_deadline": sum(
                1 for request in request_costs if request["deadline_satisfied"]
            ),
            "all_deadlines_satisfied": all(
                request["deadline_satisfied"] for request in request_costs
            ),
        },
        "bottlenecks": {
            "definition": (
                "device incident bytes count every cross-device edge at both endpoints; "
                "rack incident bytes count a same-rack edge once and a cross-rack edge at "
                "both racks"
            ),
            "bottleneck_device": bottleneck_device,
            "bottleneck_rack": bottleneck_rack,
            "busiest_dependency_edge": _busiest_edge(materialized),
            "device_traffic": device_traffic,
            "rack_traffic": rack_traffic,
        },
    }


def _bottlenecks(
    graph: ShardGraph,
    ledger: DeviceLedger,
    records: Iterable[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    device_traffic: dict[str, dict[str, Any]] = {
        device.device_id: {
            "device_id": device.device_id,
            "rack_id": device.rack_id,
            "sent_bytes": 0,
            "received_bytes": 0,
            "incident_bytes": 0,
            "edge_ids": set(),
        }
        for device in ledger.devices
    }
    rack_traffic: dict[str, dict[str, Any]] = {
        rack.rack_id: {
            "rack_id": rack.rack_id,
            "sent_bytes": 0,
            "received_bytes": 0,
            "incident_bytes": 0,
            "edge_ids": set(),
        }
        for rack in ledger.racks
    }
    max_edge: dict[str, Any] | None = None
    for record in records:
        transmitted = record["transferred_bytes"]
        if not record["cross_device"]:
            continue
        source_device = record["source_device"]
        target_device = record["target_device"]
        source_rack = record["source_rack"]
        target_rack = record["target_rack"]
        device_traffic[source_device]["sent_bytes"] += transmitted
        device_traffic[target_device]["received_bytes"] += transmitted
        device_traffic[source_device]["incident_bytes"] += transmitted
        device_traffic[target_device]["incident_bytes"] += transmitted
        device_traffic[source_device]["edge_ids"].add(record["edge_id"])
        device_traffic[target_device]["edge_ids"].add(record["edge_id"])
        rack_traffic[source_rack]["sent_bytes"] += transmitted
        rack_traffic[target_rack]["received_bytes"] += transmitted
        if source_rack == target_rack:
            rack_traffic[source_rack]["incident_bytes"] += transmitted
        else:
            rack_traffic[source_rack]["incident_bytes"] += transmitted
            rack_traffic[target_rack]["incident_bytes"] += transmitted
        rack_traffic[source_rack]["edge_ids"].add(record["edge_id"])
        if target_rack != source_rack:
            rack_traffic[target_rack]["edge_ids"].add(record["edge_id"])
        if max_edge is None or (
            transmitted,
            record["edge_id"],
        ) > (
            max_edge["transferred_bytes"],
            max_edge["edge_id"],
        ):
            max_edge = record
    for item in device_traffic.values():
        item["edge_count"] = len(item["edge_ids"])
        item["edge_ids"] = sorted(item["edge_ids"])
    for item in rack_traffic.values():
        item["edge_count"] = len(item["edge_ids"])
        item["edge_ids"] = sorted(item["edge_ids"])
    if device_traffic:
        bottleneck_device_id = min(
            device_traffic,
            key=lambda key: (-device_traffic[key]["incident_bytes"], key),
        )
        bottleneck_device = device_traffic[bottleneck_device_id]
    else:
        bottleneck_device = {
            "device_id": None,
            "rack_id": None,
            "sent_bytes": 0,
            "received_bytes": 0,
            "incident_bytes": 0,
            "edge_count": 0,
            "edge_ids": [],
        }
    if rack_traffic:
        bottleneck_rack_id = min(
            rack_traffic,
            key=lambda key: (-rack_traffic[key]["incident_bytes"], key),
        )
        bottleneck_rack = rack_traffic[bottleneck_rack_id]
    else:
        bottleneck_rack = {
            "rack_id": None,
            "sent_bytes": 0,
            "received_bytes": 0,
            "incident_bytes": 0,
            "edge_count": 0,
            "edge_ids": [],
        }
    busiest_edge = (
        {
            "edge_id": max_edge["edge_id"],
            "source_shard": max_edge["source_shard"],
            "target_shard": max_edge["target_shard"],
            "transferred_bytes": max_edge["transferred_bytes"],
            "cross_rack": max_edge["cross_rack"],
            "transfer_time_ms": max_edge["transfer_time_ms"],
        }
        if max_edge
        else None
    )
    return (
        dict(bottleneck_device),
        dict(bottleneck_rack),
        device_traffic,
        rack_traffic,
    )


def compute_transfers(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
    *,
    placement_result: PlacementResult | None = None,
) -> dict[str, Any]:
    records = edge_records(graph, ledger, placement)
    summary = summarize_edge_records(graph, ledger, records)
    result: dict[str, Any] = {
        "project_id": graph.project.project_id,
        "placement": {
            shard_id: placement[shard_id] for shard_id in graph.topological_order
        },
        "placement_method": placement_result.method if placement_result else "provided",
        "edges": records,
        "request_costs": summary["request_costs"],
        "totals": summary["totals"],
        "bottlenecks": summary["bottlenecks"],
    }
    if placement_result is not None:
        result["placement_totals"] = placement_totals(placement_result)
        result["rationale_summary"] = rationale_summary(placement_result)
    else:
        result["rationale_summary"] = [
            {
                "shard_id": shard_id,
                "device_id": placement[shard_id],
                "reason": "placement supplied by caller; transfer accounting only",
                "method": "provided_placement",
            }
            for shard_id in graph.topological_order
        ]
    return result


def _busiest_edge(records: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    selected: dict[str, Any] | None = None
    for record in records:
        if not record["cross_device"]:
            continue
        if selected is None or (
            record["transferred_bytes"],
            record["edge_id"],
        ) > (
            selected["transferred_bytes"],
            selected["edge_id"],
        ):
            selected = record
    if selected is None:
        return None
    return {
        "edge_id": selected["edge_id"],
        "source_shard": selected["source_shard"],
        "target_shard": selected["target_shard"],
        "transferred_bytes": selected["transferred_bytes"],
        "cross_rack": selected["cross_rack"],
        "transfer_time_ms": selected["transfer_time_ms"],
    }
