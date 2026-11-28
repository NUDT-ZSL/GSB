"""Constraint-aware deterministic shard placement."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .errors import BusinessError, validation_error
from .graph import ShardGraph
from .models import Device, DeviceLedger, PlacementResult, Shard
from .network import link_metrics
from .util import rounded

SEARCH_NODE_LIMIT = 300_000


@dataclass
class _Usage:
    memory: int = 0
    weighted_compute: float = 0.0
    raw_compute: float = 0.0
    shards: list[str] | None = None

    def __post_init__(self) -> None:
        if self.shards is None:
            self.shards = []


def _initial_usage(ledger: DeviceLedger) -> dict[str, _Usage]:
    return {device.device_id: _Usage() for device in ledger.devices}


def _add_shard(
    usage: dict[str, _Usage], device: Device, shard: Shard
) -> None:
    current = usage[device.device_id]
    current.memory += shard.param_bytes
    current.weighted_compute += shard.compute / device.compute_weight
    current.raw_compute += shard.compute
    assert current.shards is not None
    current.shards.append(shard.shard_id)


def _remove_shard(
    usage: dict[str, _Usage], device: Device, shard: Shard
) -> None:
    current = usage[device.device_id]
    current.memory -= shard.param_bytes
    current.weighted_compute -= shard.compute / device.compute_weight
    current.raw_compute -= shard.compute
    assert current.shards is not None
    current.shards.remove(shard.shard_id)


def _fits(
    device: Device, shard: Shard, usage: dict[str, _Usage]
) -> tuple[bool, str | None]:
    if not device.active:
        return False, "device_inactive"
    if device.device_type not in shard.compatible_device_types:
        return False, "device_type_incompatible"
    current = usage[device.device_id]
    if current.memory + shard.param_bytes > device.memory_bytes:
        return False, "memory_capacity_exceeded"
    if device.compute_capacity is not None:
        contribution = shard.compute / device.compute_weight
        if current.weighted_compute + contribution > device.compute_capacity + 1e-9:
            return False, "compute_capacity_exceeded"
    return True, None


def _candidate_metrics(
    *,
    shard: Shard,
    device: Device,
    usage: dict[str, _Usage],
    assignment: dict[str, str],
    graph: ShardGraph,
    ledger: DeviceLedger,
) -> dict[str, Any]:
    incremental_bytes = 0
    incremental_time_ms = 0.0
    cross_rack_bytes = 0
    assigned_neighbour_edges: list[str] = []
    device_by_id = ledger.devices_by_id
    incident_edges = list(graph.edges_by_target.get(shard.shard_id, ()))
    incident_edges.extend(graph.edges_by_source.get(shard.shard_id, ()))
    for edge in incident_edges:
        other_shard = (
            edge.source_shard
            if edge.target_shard == shard.shard_id
            else edge.target_shard
        )
        other_device_id = assignment.get(other_shard)
        if other_device_id is None:
            continue
        other_device = device_by_id[other_device_id]
        metrics = link_metrics(other_device, device, ledger, edge.tensor_bytes)
        if metrics.cross_device:
            assigned_neighbour_edges.append(edge.edge_id)
            incremental_bytes += metrics.transmitted_bytes
            incremental_time_ms += metrics.transfer_time_ms
            if metrics.cross_rack:
                cross_rack_bytes += metrics.transmitted_bytes
    current = usage[device.device_id]
    memory_after = current.memory + shard.param_bytes
    compute_after = current.weighted_compute + shard.compute / device.compute_weight
    memory_ratio = memory_after / device.memory_bytes
    compute_ratio = (
        compute_after / device.compute_capacity
        if device.compute_capacity is not None
        else None
    )
    service = graph.project.services_by_id[shard.service_id]
    affinity_miss = (
        0
        if service.rack_affinity is None or service.rack_affinity == device.rack_id
        else 1
    )
    ranking_key: tuple[Any, ...] = (
        rounded(incremental_time_ms, 9),
        cross_rack_bytes,
        affinity_miss,
        rounded(memory_ratio, 9),
        rounded(compute_ratio, 9) if compute_ratio is not None else rounded(compute_after, 9),
        device.device_id,
    )
    return {
        "device_id": device.device_id,
        "rack_id": device.rack_id,
        "device_type": device.device_type,
        "incremental_transfer_bytes": incremental_bytes,
        "incremental_transfer_time_ms": rounded(incremental_time_ms),
        "cross_rack_bytes": cross_rack_bytes,
        "assigned_neighbour_edges": sorted(assigned_neighbour_edges),
        "memory_before_bytes": current.memory,
        "memory_after_bytes": memory_after,
        "memory_limit_bytes": device.memory_bytes,
        "memory_ratio": rounded(memory_ratio),
        "weighted_compute_before": rounded(current.weighted_compute),
        "weighted_compute_after": rounded(compute_after),
        "compute_capacity": device.compute_capacity,
        "compute_ratio": rounded(compute_ratio) if compute_ratio is not None else None,
        "rack_affinity_match": affinity_miss == 0,
        "ranking_key": list(ranking_key),
    }


def _rank_candidates(
    *,
    shard: Shard,
    usage: dict[str, _Usage],
    assignment: dict[str, str],
    graph: ShardGraph,
    ledger: DeviceLedger,
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for device in ledger.devices:
        fits, reason = _fits(device, shard, usage)
        metrics = _candidate_metrics(
            shard=shard,
            device=device,
            usage=usage,
            assignment=assignment,
            graph=graph,
            ledger=ledger,
        )
        metrics["fits"] = fits
        metrics["rejection_reason"] = reason
        candidates.append(metrics)
    fitting = [candidate for candidate in candidates if candidate["fits"]]
    rejected = [candidate for candidate in candidates if not candidate["fits"]]
    fitting.sort(key=lambda candidate: tuple(candidate["ranking_key"]))
    rejected.sort(key=lambda candidate: candidate["device_id"])
    return fitting + rejected


def _rationale(
    shard: Shard,
    candidates: list[dict[str, Any]],
    *,
    method: str,
    fallback_index: int | None,
) -> dict[str, Any]:
    fitting = [candidate for candidate in candidates if candidate["fits"]]
    chosen = fitting[0]
    if chosen["assigned_neighbour_edges"]:
        reason = (
            "fits all hard constraints and minimizes incremental dependency transfer "
            "before memory/compute balancing"
        )
    else:
        reason = (
            "fits all hard constraints; no already-placed dependency edge is diverted, "
            "then rack affinity and resource balance break ties"
        )
    if fallback_index is not None:
        reason += "; selected during compute-ascending fallback"
    return {
        "shard_id": shard.shard_id,
        "device_id": chosen["device_id"],
        "decision_method": method,
        "fallback_index": fallback_index,
        "reason": reason,
        "constraints": {
            "device_type": chosen["device_type"],
            "compatible_device_types": list(shard.compatible_device_types),
            "memory_bytes": shard.param_bytes,
            "memory_limit_bytes": chosen["memory_limit_bytes"],
            "memory_after_bytes": chosen["memory_after_bytes"],
            "weighted_compute_after": chosen["weighted_compute_after"],
            "compute_capacity": chosen["compute_capacity"],
        },
        "chosen_metrics": chosen,
        "candidates_considered": candidates,
        "fitting_candidate_count": len(fitting),
    }


def _usage_snapshot(
    ledger: DeviceLedger,
    shards_by_id: dict[str, Shard],
    assignment: dict[str, str],
) -> dict[str, dict[str, Any]]:
    usage = _initial_usage(ledger)
    for shard_id, device_id in assignment.items():
        shard = shards_by_id[shard_id]
        _add_shard(usage, ledger.devices_by_id[device_id], shard)
    result: dict[str, dict[str, Any]] = {}
    for device in ledger.devices:
        current = usage[device.device_id]
        memory_ratio = current.memory / device.memory_bytes
        compute_ratio = (
            current.weighted_compute / device.compute_capacity
            if device.compute_capacity is not None
            else None
        )
        result[device.device_id] = {
            "device_id": device.device_id,
            "rack_id": device.rack_id,
            "device_type": device.device_type,
            "active": device.active,
            "memory_limit_bytes": device.memory_bytes,
            "memory_used_bytes": current.memory,
            "memory_free_bytes": device.memory_bytes - current.memory,
            "memory_utilization": rounded(memory_ratio),
            "compute_weight": device.compute_weight,
            "compute_capacity": device.compute_capacity,
            "weighted_compute_load": rounded(current.weighted_compute),
            "raw_compute_load": rounded(current.raw_compute),
            "compute_utilization": rounded(compute_ratio) if compute_ratio is not None else None,
            "shard_ids": sorted(current.shards or []),
        }
        if current.memory > device.memory_bytes:
            raise BusinessError(
                code="PLACEMENT_MEMORY_OVERFLOW",
                message=f"device {device.device_id} exceeds memory limit",
                device_id=device.device_id,
                details={
                    "memory_used_bytes": current.memory,
                    "memory_limit_bytes": device.memory_bytes,
                },
                exit_code=3,
            )
        if (
            device.compute_capacity is not None
            and current.weighted_compute > device.compute_capacity + 1e-9
        ):
            raise BusinessError(
                code="PLACEMENT_COMPUTE_OVERFLOW",
                message=f"device {device.device_id} exceeds compute capacity",
                device_id=device.device_id,
                details={
                    "weighted_compute_load": rounded(current.weighted_compute),
                    "compute_capacity": device.compute_capacity,
                },
                exit_code=3,
            )
    return result


def _validate_frozen(
    *,
    graph: ShardGraph,
    ledger: DeviceLedger,
    frozen: dict[str, str],
) -> None:
    for shard_id, device_id in frozen.items():
        if shard_id not in graph.project.shards_by_id:
            raise validation_error(
                "PLACEMENT_FROZEN_UNKNOWN_SHARD",
                f"frozen placement references unknown shard {shard_id}",
                shard_id=shard_id,
                path="frozen_placement",
            )
        if device_id not in ledger.devices_by_id:
            raise validation_error(
                "PLACEMENT_FROZEN_UNKNOWN_DEVICE",
                f"frozen placement for shard {shard_id} references unknown device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                path="frozen_placement",
            )
        device = ledger.devices_by_id[device_id]
        shard = graph.project.shards_by_id[shard_id]
        if not device.active:
            raise BusinessError(
                code="PLACEMENT_FROZEN_INACTIVE",
                message=f"frozen shard {shard_id} is on inactive device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                exit_code=3,
            )
        if device.device_type not in shard.compatible_device_types:
            raise BusinessError(
                code="PLACEMENT_FROZEN_INCOMPATIBLE",
                message=f"frozen shard {shard_id} is incompatible with device {device_id}",
                shard_id=shard_id,
                device_id=device_id,
                exit_code=3,
            )


def _greedy_assign(
    *,
    graph: ShardGraph,
    ledger: DeviceLedger,
    frozen: dict[str, str],
    order: Iterable[str],
    method: str,
    fallback_order: list[str],
) -> tuple[dict[str, str] | None, dict[str, dict[str, Any]], str | None, dict[str, Any] | None]:
    assignment = dict(frozen)
    usage = _initial_usage(ledger)
    shards_by_id = dict(graph.project.shards_by_id)
    for shard_id, device_id in frozen.items():
        _add_shard(usage, ledger.devices_by_id[device_id], shards_by_id[shard_id])
    rationales: dict[str, dict[str, Any]] = {}
    fallback_index = {shard_id: index for index, shard_id in enumerate(fallback_order)}
    for shard_id in order:
        if shard_id in frozen:
            continue
        shard = shards_by_id[shard_id]
        candidates = _rank_candidates(
            shard=shard,
            usage=usage,
            assignment=assignment,
            graph=graph,
            ledger=ledger,
        )
        fitting = [candidate for candidate in candidates if candidate["fits"]]
        if not fitting:
            failure = {
                "shard_id": shard_id,
                "candidates": candidates,
                "reason": "no_device_satisfies_all_constraints",
            }
            return None, rationales, shard_id, failure
        chosen = fitting[0]
        device = ledger.devices_by_id[chosen["device_id"]]
        assignment[shard_id] = device.device_id
        _add_shard(usage, device, shard)
        rationales[shard_id] = _rationale(
            shard,
            candidates,
            method=method,
            fallback_index=fallback_index.get(shard_id),
        )
    return assignment, rationales, None, None


def _backtracking_assign(
    *,
    graph: ShardGraph,
    ledger: DeviceLedger,
    frozen: dict[str, str],
    order: list[str],
) -> tuple[dict[str, str] | None, dict[str, dict[str, Any]], str | None, dict[str, Any] | None]:
    assignment = dict(frozen)
    usage = _initial_usage(ledger)
    shards_by_id = dict(graph.project.shards_by_id)
    for shard_id, device_id in frozen.items():
        _add_shard(usage, ledger.devices_by_id[device_id], shards_by_id[shard_id])
    rationales: dict[str, dict[str, Any]] = {}
    fallback_index = {shard_id: index for index, shard_id in enumerate(order)}
    nodes = 0
    last_failure: dict[str, Any] | None = None

    def search(position: int) -> bool:
        nonlocal nodes, last_failure
        nodes += 1
        if nodes > SEARCH_NODE_LIMIT:
            return False
        if position == len(order):
            return True
        shard_id = order[position]
        shard = shards_by_id[shard_id]
        candidates = _rank_candidates(
            shard=shard,
            usage=usage,
            assignment=assignment,
            graph=graph,
            ledger=ledger,
        )
        fitting = [candidate for candidate in candidates if candidate["fits"]]
        if not fitting:
            last_failure = {
                "shard_id": shard_id,
                "candidates": candidates,
                "reason": "backtracking_exhausted_candidates",
                "search_nodes": nodes,
            }
            return False
        for candidate in fitting:
            device = ledger.devices_by_id[candidate["device_id"]]
            assignment[shard_id] = device.device_id
            _add_shard(usage, device, shard)
            rationales[shard_id] = _rationale(
                shard,
                candidates,
                method="compute_ascending_backtracking",
                fallback_index=fallback_index.get(shard_id),
            )
            if search(position + 1):
                return True
            _remove_shard(usage, device, shard)
            assignment.pop(shard_id, None)
            rationales.pop(shard_id, None)
        return False

    if search(0):
        return assignment, rationales, None, None
    return None, rationales, (last_failure or {}).get("shard_id"), last_failure


def place_shards(
    graph: ShardGraph,
    ledger: DeviceLedger,
    *,
    frozen: dict[str, str] | None = None,
    order: Iterable[str] | None = None,
    method_label: str = "topological_greedy",
) -> PlacementResult:
    frozen_placement = dict(frozen or {})
    _validate_frozen(graph=graph, ledger=ledger, frozen=frozen_placement)
    if order is None:
        desired_order = [
            shard_id
            for shard_id in graph.topological_order
            if shard_id not in frozen_placement
        ]
    else:
        desired_order = [
            shard_id for shard_id in order if shard_id not in frozen_placement
        ]
    desired_set = set(desired_order)
    all_movable = set(graph.project.shards_by_id) - set(frozen_placement)
    if desired_set != all_movable:
        missing = sorted(all_movable - desired_set)
        extra = sorted(desired_set - all_movable)
        raise validation_error(
            "PLACEMENT_ORDER_INVALID",
            "placement order must contain every non-frozen shard exactly once",
            path="order",
            details={"missing_shards": missing, "unknown_or_frozen_shards": extra},
        )
    if len(desired_order) != len(set(desired_order)):
        raise validation_error(
            "PLACEMENT_ORDER_INVALID",
            "placement order contains duplicate shards",
            path="order",
        )
    fallback_order = sorted(
        [shard_id for shard_id in desired_order],
        key=lambda shard_id: (
            graph.project.shards_by_id[shard_id].compute,
            shard_id,
        ),
    )
    assignment, rationales, failed_shard, failure_details = _greedy_assign(
        graph=graph,
        ledger=ledger,
        frozen=frozen_placement,
        order=desired_order,
        method=method_label,
        fallback_order=fallback_order,
    )
    fallback_used = False
    method = method_label
    if assignment is None:
        fallback_used = True
        method = "compute_ascending_fallback_greedy"
        assignment, rationales, failed_shard, failure_details = _greedy_assign(
            graph=graph,
            ledger=ledger,
            frozen=frozen_placement,
            order=fallback_order,
            method=method,
            fallback_order=fallback_order,
        )
        if assignment is None:
            method = "compute_ascending_backtracking"
            assignment, rationales, failed_shard, failure_details = _backtracking_assign(
                graph=graph,
                ledger=ledger,
                frozen=frozen_placement,
                order=fallback_order,
            )
    if assignment is None:
        details = dict(failure_details or {})
        details["fallback_order"] = fallback_order
        details["frozen_shards"] = sorted(frozen_placement)
        raise BusinessError(
            code="PLACEMENT_INFEASIBLE",
            message=(
                f"no feasible placement exists after topological greedy and "
                f"compute-ascending fallback"
            ),
            shard_id=failed_shard,
            details=details,
            exit_code=3,
        )

    # Frozen shards should also have a rationale in the merged result. The
    # caller can replace these with the original rationale; this fallback keeps
    # placement output self-contained.
    for shard_id, device_id in frozen_placement.items():
        if shard_id in rationales:
            continue
        shard = graph.project.shards_by_id[shard_id]
        device = ledger.devices_by_id[device_id]
        candidates = _rank_candidates(
            shard=shard,
            usage=_initial_usage(ledger),
            assignment=assignment,
            graph=graph,
            ledger=ledger,
        )
        rationales[shard_id] = {
            "shard_id": shard_id,
            "device_id": device_id,
            "decision_method": "frozen_unaffected",
            "fallback_index": None,
            "reason": "unaffected by the device event; placement is frozen",
            "constraints": {
                "device_type": device.device_type,
                "compatible_device_types": list(shard.compatible_device_types),
                "memory_bytes": shard.param_bytes,
                "memory_limit_bytes": device.memory_bytes,
            },
            "chosen_metrics": None,
            "candidates_considered": candidates,
            "fitting_candidate_count": sum(1 for c in candidates if c["fits"]),
        }
    usage_snapshot = _usage_snapshot(
        ledger, dict(graph.project.shards_by_id), assignment
    )
    ordered_placement = {
        shard_id: assignment[shard_id]
        for shard_id in graph.topological_order
        if shard_id in assignment
    }
    candidate_counts = {
        shard_id: rationales[shard_id].get("fitting_candidate_count", 0)
        for shard_id in graph.topological_order
        if shard_id in rationales
    }
    return PlacementResult(
        project_id=graph.project.project_id,
        placement=ordered_placement,
        shard_rationales=rationales,
        device_usage=usage_snapshot,
        method=method,
        fallback_used=fallback_used,
        fallback_order=fallback_order,
        candidate_counts=candidate_counts,
    )


def placement_totals(result: PlacementResult) -> dict[str, Any]:
    memory_used = sum(item["memory_used_bytes"] for item in result.device_usage.values())
    memory_limit = sum(item["memory_limit_bytes"] for item in result.device_usage.values())
    weighted_load = sum(item["weighted_compute_load"] for item in result.device_usage.values())
    return {
        "memory_used_bytes": memory_used,
        "memory_limit_bytes": memory_limit,
        "memory_utilization": rounded(memory_used / memory_limit) if memory_limit else None,
        "weighted_compute_load": rounded(weighted_load),
        "active_device_count": sum(
            1 for item in result.device_usage.values() if item["active"]
        ),
    }


def device_usage_snapshot(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
) -> dict[str, Any]:
    usage = _usage_snapshot(ledger, dict(graph.project.shards_by_id), placement)
    memory_used = sum(item["memory_used_bytes"] for item in usage.values())
    memory_limit = sum(item["memory_limit_bytes"] for item in usage.values())
    return {
        "devices": usage,
        "totals": {
            "memory_used_bytes": memory_used,
            "memory_limit_bytes": memory_limit,
            "memory_utilization": rounded(memory_used / memory_limit) if memory_limit else None,
            "active_device_count": sum(1 for item in usage.values() if item["active"]),
            "assigned_shard_count": len(placement),
        },
    }


def rationale_summary(result: PlacementResult, *, limit: int = 20) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for shard_id, rationale in list(result.shard_rationales.items())[:limit]:
        summary.append(
            {
                "shard_id": shard_id,
                "device_id": rationale["device_id"],
                "reason": rationale["reason"],
                "method": rationale["decision_method"],
                "fitting_candidate_count": rationale.get("fitting_candidate_count"),
            }
        )
    return summary
