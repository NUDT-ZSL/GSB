"""Independent reverse-topological verifier and reference placer."""

from __future__ import annotations

from typing import Any, Iterable

from .graph import ShardGraph
from .loaders import validate_placement
from .models import Device, DeviceLedger, Shard
from .util import rounded


def _shape_bytes(shape: Iterable[int], dtype_bytes: int) -> int:
    total = dtype_bytes
    for dimension in shape:
        total *= dimension
    return total


def _bandwidth(source: Device, target: Device, ledger: DeviceLedger) -> tuple[bool, int]:
    if source.device_id == target.device_id:
        return False, 0
    if source.rack_id == target.rack_id:
        return False, min(
            source.bandwidth_bytes_per_second,
            target.bandwidth_bytes_per_second,
        )
    return True, min(
        source.bandwidth_bytes_per_second,
        target.bandwidth_bytes_per_second,
        ledger.racks_by_id[source.rack_id].inter_rack_bandwidth_bytes_per_second,
        ledger.racks_by_id[target.rack_id].inter_rack_bandwidth_bytes_per_second,
    )


def _edge_value(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
    edge_id_value: str,
) -> dict[str, Any]:
    edge = graph.edges_by_id[edge_id_value]
    source = ledger.devices_by_id[placement[edge.source_shard]]
    target = ledger.devices_by_id[placement[edge.target_shard]]
    cross_rack, bandwidth = _bandwidth(source, target, ledger)
    cross_device = source.device_id != target.device_id
    tensor_bytes = _shape_bytes(edge.tensor_shape, edge.dtype_bytes)
    transferred_bytes = tensor_bytes if cross_device else 0
    return {
        "edge_id": edge.edge_id,
        "source_shard": edge.source_shard,
        "target_shard": edge.target_shard,
        "source_device": source.device_id,
        "target_device": target.device_id,
        "source_rack": source.rack_id,
        "target_rack": target.rack_id,
        "tensor_shape": list(edge.tensor_shape),
        "dtype_bytes": edge.dtype_bytes,
        "tensor_bytes": tensor_bytes,
        "transferred_bytes": transferred_bytes,
        "cross_device": cross_device,
        "cross_rack": cross_rack,
        "bandwidth_bytes_per_second": bandwidth,
        "transfer_time_ms": rounded(
            (transferred_bytes / bandwidth) * 1000.0 if bandwidth else 0.0
        ),
    }


def _device_loads(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
) -> dict[str, dict[str, Any]]:
    loads: dict[str, dict[str, Any]] = {
        device.device_id: {
            "memory_bytes": 0,
            "weighted_compute": 0.0,
            "shard_ids": [],
        }
        for device in ledger.devices
    }
    for shard_id, device_id in placement.items():
        shard = graph.project.shards_by_id[shard_id]
        device = ledger.devices_by_id[device_id]
        loads[device_id]["memory_bytes"] += shard.param_bytes
        loads[device_id]["weighted_compute"] += shard.compute / device.compute_weight
        loads[device_id]["shard_ids"].append(shard_id)
    return loads


def _main_placement_checks(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
    traversal_order: list[str],
    reported_transfer: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
    loads = _device_loads(graph, ledger, placement)
    reports_by_id = {
        edge["edge_id"]: edge
        for edge in (reported_transfer or {}).get("edges", [])
    }
    shard_reports: list[dict[str, Any]] = []
    for position, shard_id in enumerate(traversal_order, start=1):
        shard = graph.project.shards_by_id[shard_id]
        device_id = placement[shard_id]
        device = ledger.devices_by_id[device_id]
        checks: list[dict[str, Any]] = [
            {
                "check": "device_active",
                "passed": device.active,
                "basis": (
                    f"device {device_id} active={str(device.active).lower()}"
                ),
            },
            {
                "check": "device_type_compatible",
                "passed": device.device_type in shard.compatible_device_types,
                "basis": (
                    f"device type {device.device_type}; shard accepts "
                    f"{list(shard.compatible_device_types)}"
                ),
            },
            {
                "check": "device_memory_capacity",
                "passed": loads[device_id]["memory_bytes"] <= device.memory_bytes,
                "basis": (
                    f"aggregate {loads[device_id]['memory_bytes']} <= "
                    f"{device.memory_bytes} bytes"
                ),
            },
        ]
        compute_ok = (
            device.compute_capacity is None
            or loads[device_id]["weighted_compute"]
            <= device.compute_capacity + 1e-9
        )
        checks.append(
            {
                "check": "device_compute_capacity",
                "passed": compute_ok,
                "basis": (
                    f"aggregate weighted compute "
                    f"{rounded(loads[device_id]['weighted_compute'])}"
                    + (
                        f" <= {device.compute_capacity}"
                        if device.compute_capacity is not None
                        else " (no explicit capacity ceiling)"
                    )
                ),
            }
        )
        edge_checks: list[dict[str, Any]] = []
        incident = list(graph.edges_by_target.get(shard_id, ()))
        incident.extend(graph.edges_by_source.get(shard_id, ()))
        for edge in sorted(incident, key=lambda item: item.edge_id):
            independent_value = _edge_value(graph, ledger, placement, edge.edge_id)
            reported = reports_by_id.get(edge.edge_id)
            matches = (
                reported is None
                or reported.get("transferred_bytes")
                == independent_value["transferred_bytes"]
            )
            edge_checks.append(
                {
                    **independent_value,
                    "relation": (
                        "predecessor" if edge.target_shard == shard_id else "successor"
                    ),
                    "reported_transferred_bytes": (
                        reported.get("transferred_bytes") if reported else None
                    ),
                    "matches_reported_transfer": matches,
                }
            )
        feasible = all(check["passed"] for check in checks) and all(
            edge["matches_reported_transfer"] for edge in edge_checks
        )
        shard_reports.append(
            {
                "shard_id": shard_id,
                "traversal_position": position,
                "traversal_direction": "reverse_topological",
                "main_device": device_id,
                "main_feasible": feasible,
                "checks": checks,
                "edge_checks": edge_checks,
                "basis": (
                    "all device constraints and independently computed dependency "
                    "edge bytes agree"
                    if feasible
                    else "one or more device constraints or reported edge bytes disagree"
                ),
            }
        )
    return shard_reports, loads, {
        "all_shards_feasible": all(report["main_feasible"] for report in shard_reports),
        "device_loads": {
            device_id: {
                "memory_bytes": load["memory_bytes"],
                "memory_limit_bytes": ledger.devices_by_id[device_id].memory_bytes,
                "weighted_compute": rounded(load["weighted_compute"]),
                "compute_capacity": ledger.devices_by_id[device_id].compute_capacity,
                "shard_ids": sorted(load["shard_ids"]),
            }
            for device_id, load in sorted(loads.items())
        },
    }


def _reference_placement(
    graph: ShardGraph, ledger: DeviceLedger
) -> tuple[dict[str, str] | None, list[dict[str, Any]], str | None]:
    order = list(reversed(graph.topological_order))
    usage = {
        device.device_id: {"memory": 0, "compute": 0.0, "shards": []}
        for device in ledger.devices
    }
    placement: dict[str, str] = {}
    decisions: list[dict[str, Any]] = []
    for position, shard_id in enumerate(order, start=1):
        shard = graph.project.shards_by_id[shard_id]
        service = graph.project.services_by_id[shard.service_id]
        choices: list[dict[str, Any]] = []
        for device in ledger.devices:
            current = usage[device.device_id]
            reason: str | None = None
            if not device.active:
                reason = "device_inactive"
            elif device.device_type not in shard.compatible_device_types:
                reason = "device_type_incompatible"
            elif current["memory"] + shard.param_bytes > device.memory_bytes:
                reason = "memory_capacity_exceeded"
            elif (
                device.compute_capacity is not None
                and current["compute"] + shard.compute / device.compute_weight
                > device.compute_capacity + 1e-9
            ):
                reason = "compute_capacity_exceeded"
            network_bytes = 0
            network_time_ms = 0.0
            if reason is None:
                assigned_neighbours: list[str] = []
                for edge in graph.edges_by_source.get(shard_id, ()):
                    if edge.target_shard in placement:
                        assigned_neighbours.append(edge.edge_id)
                for edge in graph.edges_by_target.get(shard_id, ()):
                    if edge.source_shard in placement:
                        assigned_neighbours.append(edge.edge_id)
                for edge_id_value in assigned_neighbours:
                    value = _edge_value(graph, ledger, {**placement, shard_id: device.device_id}, edge_id_value)
                    network_bytes += value["transferred_bytes"]
                    network_time_ms += value["transfer_time_ms"]
                free_after = device.memory_bytes - current["memory"] - shard.param_bytes
                affinity_miss = (
                    0
                    if service.rack_affinity is None
                    or service.rack_affinity == device.rack_id
                    else 1
                )
                score = (
                    network_bytes,
                    affinity_miss,
                    -free_after,
                    current["compute"] + shard.compute / device.compute_weight,
                    device.device_id,
                )
            else:
                score = (10**30, 1, 10**30, 10**30, device.device_id)
            choices.append(
                {
                    "device_id": device.device_id,
                    "fits": reason is None,
                    "rejection_reason": reason,
                    "network_bytes_to_assigned_neighbours": network_bytes,
                    "network_time_ms_to_assigned_neighbours": rounded(network_time_ms),
                    "ranking_key": list(score),
                }
            )
        fitting = sorted(
            [choice for choice in choices if choice["fits"]],
            key=lambda choice: tuple(choice["ranking_key"]),
        )
        if not fitting:
            decisions.append(
                {
                    "shard_id": shard_id,
                    "traversal_position": position,
                    "feasible": False,
                    "chosen_device": None,
                    "candidates": sorted(choices, key=lambda item: item["device_id"]),
                    "basis": "no device satisfies type, memory, and compute constraints",
                }
            )
            return None, decisions, shard_id
        chosen = fitting[0]
        device = ledger.devices_by_id[chosen["device_id"]]
        placement[shard_id] = device.device_id
        usage[device.device_id]["memory"] += shard.param_bytes
        usage[device.device_id]["compute"] += shard.compute / device.compute_weight
        usage[device.device_id]["shards"].append(shard_id)
        decisions.append(
            {
                "shard_id": shard_id,
                "traversal_position": position,
                "feasible": True,
                "chosen_device": device.device_id,
                "basis": (
                    "reverse-topological order; choose minimal transfer to already-placed "
                    "successors, then rack affinity, then largest remaining memory"
                ),
                "chosen_ranking_key": chosen["ranking_key"],
                "candidates": sorted(choices, key=lambda item: item["device_id"]),
            }
        )
    return placement, decisions, None


def _total_transfer(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
) -> dict[str, Any]:
    edges = [
        _edge_value(graph, ledger, placement, edge.edge_id) for edge in graph.edges
    ]
    return {
        "total_transferred_bytes": sum(edge["transferred_bytes"] for edge in edges),
        "total_transfer_time_ms": rounded(
            sum(edge["transfer_time_ms"] for edge in edges)
        ),
        "cross_device_edge_count": sum(1 for edge in edges if edge["cross_device"]),
        "cross_rack_edge_count": sum(1 for edge in edges if edge["cross_rack"]),
        "edges": edges,
    }


def reference_verify(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
    *,
    reported_transfer: dict[str, Any] | None = None,
) -> dict[str, Any]:
    validate_placement(graph.project, ledger, placement)
    traversal_order = list(reversed(graph.topological_order))
    shard_reports, main_loads, load_summary = _main_placement_checks(
        graph,
        ledger,
        placement,
        traversal_order,
        reported_transfer,
    )
    reference_placement, decisions, failed_shard = _reference_placement(graph, ledger)
    before = _total_transfer(graph, ledger, placement)
    if reference_placement is not None:
        after = _total_transfer(graph, ledger, reference_placement)
        saved_bytes = before["total_transferred_bytes"] - after["total_transferred_bytes"]
        saved_percent = (
            (saved_bytes / before["total_transferred_bytes"]) * 100.0
            if before["total_transferred_bytes"]
            else 0.0
        )
        reference_loads = _device_loads(graph, ledger, reference_placement)
        summary = {
            "before_placement": "main_or_supplied",
            "after_placement": "independent_reverse_topological",
            "before_total_transferred_bytes": before["total_transferred_bytes"],
            "after_total_transferred_bytes": after["total_transferred_bytes"],
            "saved_bytes": saved_bytes,
            "saved_percent": rounded(saved_percent),
            "improved": saved_bytes > 0,
            "unchanged": saved_bytes == 0,
            "worse_by_bytes": max(-saved_bytes, 0),
            "basis": (
                "both totals are independently recomputed from tensor shapes and link "
                "bandwidths; the reference placer is not invoked by the main placer"
            ),
        }
    else:
        after = None
        reference_loads = None
        summary = {
            "before_placement": "main_or_supplied",
            "after_placement": "independent_reverse_topological",
            "before_total_transferred_bytes": before["total_transferred_bytes"],
            "after_total_transferred_bytes": None,
            "saved_bytes": None,
            "saved_percent": None,
            "improved": False,
            "unchanged": False,
            "worse_by_bytes": None,
            "basis": f"reference placement infeasible at shard {failed_shard}",
        }
    for report in shard_reports:
        shard_id = report["shard_id"]
        if reference_placement is None:
            report["reference_device"] = None
            report["reference_feasible"] = False
            report["reference_basis"] = "reference placement stopped before this shard"
        else:
            report["reference_device"] = reference_placement[shard_id]
            reference_device = ledger.devices_by_id[reference_placement[shard_id]]
            report["reference_feasible"] = (
                reference_device.active
                and reference_device.device_type
                in graph.project.shards_by_id[shard_id].compatible_device_types
            )
            report["reference_basis"] = (
                "reference reverse-topological assignment independently satisfies "
                "hard constraints"
            )
    return {
        "project_id": graph.project.project_id,
        "traversal_order": traversal_order,
        "traversal_direction": "reverse_topological",
        "main_placement": {
            shard_id: placement[shard_id] for shard_id in graph.topological_order
        },
        "main_placement_valid": load_summary["all_shards_feasible"],
        "main_device_loads": load_summary["device_loads"],
        "shard_checks": shard_reports,
        "reference_placement": reference_placement,
        "reference_decisions": decisions,
        "reference_failed_shard": failed_shard,
        "reference_device_loads": (
            {
                device_id: {
                    "memory_bytes": load["memory_bytes"],
                    "memory_limit_bytes": ledger.devices_by_id[device_id].memory_bytes,
                    "weighted_compute": rounded(load["weighted_compute"]),
                    "shard_ids": sorted(load["shard_ids"]),
                }
                for device_id, load in sorted(reference_loads.items())
            }
            if reference_loads is not None
            else None
        ),
        "before_transfer": before,
        "after_transfer": after,
        "optimization_summary": summary,
        "rationale_summary": [
            {
                "shard_id": report["shard_id"],
                "main_device": report["main_device"],
                "main_feasible": report["main_feasible"],
                "reference_device": report["reference_device"],
                "basis": report["basis"],
            }
            for report in shard_reports
        ],
    }
