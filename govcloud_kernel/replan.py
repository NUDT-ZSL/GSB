"""Device-event incremental replanning, transfer-cache updates, and full comparison."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Iterable

from .errors import BusinessError, validation_error
from .graph import ShardGraph
from .loaders import (
    DEFAULT_RACK_BANDWIDTH,
    parse_device,
    validate_placement,
)
from .models import Device, DeviceLedger, PlacementResult, Rack
from .placement import (
    device_usage_snapshot,
    place_shards,
    placement_totals,
    rationale_summary,
)
from .transfer import (
    edge_records,
    records_by_id,
    summarize_edge_records,
)
from .util import is_number

EVENT_PRIORITY = {
    "failure": 0,
    "expansion": 1,
}

EVENT_ALIASES = {
    "failure": "failure",
    "device_failure": "failure",
    "fail": "failure",
    "expansion": "expansion",
    "device_expansion": "expansion",
    "expand": "expansion",
}


def normalize_events(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        raw_events = payload.get("events")
        scenario_id = payload.get("scenario_id")
    elif isinstance(payload, list):
        raw_events = payload
        scenario_id = None
    else:
        raise validation_error(
            "EVENTS_INVALID",
            "events input must be an object with events or an array",
            path="events",
        )
    if not isinstance(raw_events, list) or not raw_events:
        raise validation_error(
            "EVENTS_EMPTY",
            "event stream must contain at least one event",
            path="events",
        )
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            raise validation_error(
                "EVENT_INVALID",
                f"events[{index}] must be an object",
                path=f"events[{index}]",
            )
        event_type_raw = raw.get("type")
        if not isinstance(event_type_raw, str) or event_type_raw not in EVENT_ALIASES:
            raise validation_error(
                "EVENT_TYPE_INVALID",
                f"events[{index}].type must be failure or expansion",
                path=f"events[{index}].type",
                details={"value": event_type_raw},
            )
        event_type = EVENT_ALIASES[event_type_raw]
        at_ms = raw.get("at_ms")
        if not is_number(at_ms) or float(at_ms) < 0:
            raise validation_error(
                "EVENT_TIME_INVALID",
                f"events[{index}].at_ms must be a non-negative number",
                path=f"events[{index}].at_ms",
                details={"value": at_ms},
            )
        event_id_raw = raw.get("event_id", f"event-{index:03d}")
        if not isinstance(event_id_raw, str) or not event_id_raw.strip():
            raise validation_error(
                "EVENT_ID_INVALID",
                f"events[{index}].event_id must be a non-empty string",
                path=f"events[{index}].event_id",
            )
        event_id = event_id_raw.strip()
        if event_id in seen_ids:
            raise validation_error(
                "EVENT_DUPLICATE",
                f"duplicate event id: {event_id}",
                path=f"events.{event_id}",
            )
        seen_ids.add(event_id)
        normalized: dict[str, Any] = {
            "event_id": event_id,
            "type": event_type,
            "at_ms": float(at_ms),
            "input_index": index,
            "reason": raw.get("reason"),
        }
        if event_type == "failure":
            device_id = raw.get("device_id")
            if not isinstance(device_id, str) or not device_id.strip():
                raise validation_error(
                    "EVENT_DEVICE_INVALID",
                    f"failure event {event_id} requires device_id",
                    path=f"events.{event_id}.device_id",
                )
            normalized["device_id"] = device_id.strip()
        else:
            device_payload = raw.get("device")
            if device_payload is None:
                ignored = {
                    "event_id",
                    "type",
                    "at_ms",
                    "reason",
                    "shard_ids",
                    "service_id",
                    "input_index",
                }
                device_payload = {key: value for key, value in raw.items() if key not in ignored}
            normalized["device"] = parse_device(device_payload)
            normalized["device_id"] = normalized["device"].device_id
            shard_ids_raw = raw.get("shard_ids")
            if shard_ids_raw is not None:
                if not isinstance(shard_ids_raw, list):
                    raise validation_error(
                        "EVENT_SHARD_IDS_INVALID",
                        f"expansion event {event_id}.shard_ids must be an array",
                        path=f"events.{event_id}.shard_ids",
                    )
                shard_ids: list[str] = []
                for value in shard_ids_raw:
                    if not isinstance(value, str) or not value.strip():
                        raise validation_error(
                            "EVENT_SHARD_IDS_INVALID",
                            f"expansion event {event_id}.shard_ids contains an invalid id",
                            path=f"events.{event_id}.shard_ids",
                        )
                    shard_ids.append(value.strip())
                normalized["shard_ids"] = sorted(set(shard_ids))
            service_id = raw.get("service_id")
            if service_id is not None:
                if not isinstance(service_id, str) or not service_id.strip():
                    raise validation_error(
                        "EVENT_SERVICE_INVALID",
                        f"expansion event {event_id}.service_id must be a non-empty string",
                        path=f"events.{event_id}.service_id",
                    )
                normalized["service_id"] = service_id.strip()
        events.append(normalized)
    return events


def load_events(payload: Any) -> list[dict[str, Any]]:
    return normalize_events(payload)


def sorted_events(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        events,
        key=lambda event: (
            event["at_ms"],
            EVENT_PRIORITY[event["type"]],
            event["input_index"],
            event["event_id"],
        ),
    )


def _ledger_replace_device(
    ledger: DeviceLedger, device: Device
) -> tuple[DeviceLedger, list[str]]:
    racks = list(ledger.racks)
    added_racks: list[str] = []
    if device.rack_id not in ledger.racks_by_id:
        racks.append(
            Rack(
                rack_id=device.rack_id,
                inter_rack_bandwidth_bytes_per_second=DEFAULT_RACK_BANDWIDTH,
            )
        )
        racks.sort(key=lambda rack: rack.rack_id)
        added_racks.append(device.rack_id)
    devices = [item for item in ledger.devices if item.device_id != device.device_id]
    devices.append(device)
    devices.sort(key=lambda item: item.device_id)
    return DeviceLedger(racks=tuple(racks), devices=tuple(devices)), added_racks


def _failure_device(device: Device) -> Device:
    return replace(device, active=False)


def _expansion_seeds(
    graph: ShardGraph,
    placement: dict[str, str],
    event: dict[str, Any],
) -> list[str]:
    if event.get("shard_ids"):
        unknown = [sid for sid in event["shard_ids"] if sid not in graph.project.shards_by_id]
        if unknown:
            raise validation_error(
                "EVENT_SHARD_UNKNOWN",
                f"expansion event {event['event_id']} references unknown shards",
                path=f"events.{event['event_id']}.shard_ids",
                details={"unknown_shard_ids": unknown},
            )
        return sorted(set(event["shard_ids"]))
    if event.get("service_id"):
        service_id = event["service_id"]
        if service_id not in graph.project.services_by_id:
            raise validation_error(
                "EVENT_SERVICE_UNKNOWN",
                f"expansion event {event['event_id']} references unknown service {service_id}",
                path=f"events.{event['event_id']}.service_id",
            )
        return [shard.shard_id for shard in graph.project.shards if shard.service_id == service_id]
    device = event["device"]
    seed_set = {
        shard_id
        for shard_id, device_id in placement.items()
        if device_id == device.device_id
    }
    seed_set.update(
        shard.shard_id
        for shard in graph.project.shards
        if device.device_type in shard.compatible_device_types
        and (
            graph.project.services_by_id[shard.service_id].rack_affinity is None
            or graph.project.services_by_id[shard.service_id].rack_affinity
            == device.rack_id
        )
    )
    return sorted(seed_set, key=lambda sid: graph.topological_order.index(sid))


def _event_seeds(
    graph: ShardGraph,
    placement: dict[str, str],
    event: dict[str, Any],
) -> list[str]:
    if event["type"] == "failure":
        return sorted(
            shard_id
            for shard_id, device_id in placement.items()
            if device_id == event["device_id"]
        )
    return _expansion_seeds(graph, placement, event)


def _merge_rationales(
    graph: ShardGraph,
    *,
    previous: dict[str, dict[str, Any]],
    affected: set[str],
    new_result: PlacementResult,
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for shard_id in graph.topological_order:
        if shard_id in affected:
            merged[shard_id] = new_result.shard_rationales[shard_id]
        elif shard_id in previous:
            merged[shard_id] = previous[shard_id]
        elif shard_id in new_result.shard_rationales:
            merged[shard_id] = new_result.shard_rationales[shard_id]
    return merged


def _placement_result_from_placement(
    graph: ShardGraph,
    ledger: DeviceLedger,
    placement: dict[str, str],
) -> PlacementResult:
    usage = device_usage_snapshot(graph, ledger, placement)
    rationales: dict[str, dict[str, Any]] = {}
    active_by_type: dict[str, int] = {}
    for device in ledger.devices:
        active_by_type[device.device_type] = active_by_type.get(device.device_type, 0) + 1
    for shard_id in graph.topological_order:
        shard = graph.project.shards_by_id[shard_id]
        device = ledger.devices_by_id[placement[shard_id]]
        rationales[shard_id] = {
            "shard_id": shard_id,
            "device_id": device.device_id,
            "decision_method": "provided_initial_placement",
            "fallback_index": None,
            "reason": "initial placement supplied by caller; feasibility independently checked",
            "constraints": {
                "device_type": device.device_type,
                "compatible_device_types": list(shard.compatible_device_types),
                "memory_bytes": shard.param_bytes,
                "memory_limit_bytes": device.memory_bytes,
            },
            "chosen_metrics": None,
            "candidates_considered": [],
            "fitting_candidate_count": active_by_type.get(device.device_type, 0),
        }
    return PlacementResult(
        project_id=graph.project.project_id,
        placement={sid: placement[sid] for sid in graph.topological_order},
        shard_rationales=rationales,
        device_usage=usage["devices"],
        method="provided_initial_placement",
        fallback_used=False,
        fallback_order=[],
        candidate_counts={sid: 0 for sid in graph.topological_order},
    )


def _event_order_metadata(ordered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[float, list[dict[str, Any]]] = {}
    for event in ordered:
        groups.setdefault(event["at_ms"], []).append(event)
    result: list[dict[str, Any]] = []
    for sequence, event in enumerate(ordered, start=1):
        same_time = groups[event["at_ms"]]
        same_time_types = {item["type"] for item in same_time}
        reason = "sorted by at_ms then failure-before-expansion priority"
        if len(same_time) > 1 and same_time_types == {"failure", "expansion"}:
            if event["type"] == "failure":
                reason = (
                    "same timestamp contains failure and expansion; "
                    "failure is processed before expansion"
                )
            else:
                reason = (
                    "same timestamp contains failure and expansion; "
                    "expansion follows all failures"
                )
        result.append(
            {
                "processing_sequence": sequence,
                "event_id": event["event_id"],
                "type": event["type"],
                "at_ms": event["at_ms"],
                "device_id": event["device_id"],
                "input_index": event["input_index"],
                "priority": EVENT_PRIORITY[event["type"]],
                "order_reason": reason,
            }
        )
    return result


def _edge_view(
    edge_id_value: str,
    incremental_record: dict[str, Any] | None,
    full_record: dict[str, Any] | None,
) -> dict[str, Any]:
    def value(record: dict[str, Any] | None) -> dict[str, Any] | None:
        if record is None:
            return None
        return {
            "source_device": record["source_device"],
            "target_device": record["target_device"],
            "source_rack": record["source_rack"],
            "target_rack": record["target_rack"],
            "transferred_bytes": record["transferred_bytes"],
            "cross_device": record["cross_device"],
            "cross_rack": record["cross_rack"],
            "transfer_time_ms": record["transfer_time_ms"],
        }

    incremental_value = value(incremental_record)
    full_value = value(full_record)
    incremental_bytes = incremental_value["transferred_bytes"] if incremental_value else None
    full_bytes = full_value["transferred_bytes"] if full_value else None
    return {
        "edge_id": edge_id_value,
        "incremental": incremental_value,
        "full": full_value,
        "transferred_bytes_delta": (
            incremental_bytes - full_bytes
            if incremental_bytes is not None and full_bytes is not None
            else None
        ),
    }


def compare_incremental_full(
    graph: ShardGraph,
    final_ledger: DeviceLedger,
    incremental_placement: dict[str, str],
    incremental_records: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    full_result = place_shards(
        graph,
        final_ledger,
        method_label="full_replan_all_shards",
    )
    full_records_list = edge_records(graph, final_ledger, full_result.placement)
    full_records = records_by_id(full_records_list)
    differences: list[dict[str, Any]] = []
    for position, shard_id in enumerate(graph.topological_order, start=1):
        incremental_device = incremental_placement[shard_id]
        full_device = full_result.placement[shard_id]
        if incremental_device != full_device:
            differences.append(
                {
                    "shard_id": shard_id,
                    "topological_position": position,
                    "incremental_device": incremental_device,
                    "full_device": full_device,
                }
            )
    first_mismatch: dict[str, Any] | None = None
    if differences:
        first = differences[0]
        shard_id = first["shard_id"]
        incident_edges = [
            edge
            for edge in graph.edges
            if edge.source_shard == shard_id or edge.target_shard == shard_id
        ]
        dependency_edges: list[dict[str, Any]] = []
        for edge in incident_edges:
            view = _edge_view(
                edge.edge_id,
                incremental_records.get(edge.edge_id),
                full_records.get(edge.edge_id),
            )
            view.update(
                {
                    "source_shard": edge.source_shard,
                    "target_shard": edge.target_shard,
                    "relation": (
                        "predecessor"
                        if edge.target_shard == shard_id
                        else "successor"
                    ),
                }
            )
            dependency_edges.append(view)
        first_mismatch = {
            **first,
            "incremental_dependency_edges": dependency_edges,
            "incremental_result": {
                "device_id": first["incremental_device"],
                "incident_edges": dependency_edges,
            },
            "full_result": {
                "device_id": first["full_device"],
                "incident_edges": [
                    {
                        "edge_id": item["edge_id"],
                        "source_shard": item["source_shard"],
                        "target_shard": item["target_shard"],
                        "values": item["full"],
                    }
                    for item in dependency_edges
                ],
            },
        }
    incremental_summary = summarize_edge_records(
        graph,
        final_ledger,
        [incremental_records[edge.edge_id] for edge in graph.edges],
    )
    full_summary = summarize_edge_records(graph, final_ledger, full_records_list)
    request_costs_equal = (
        incremental_summary["request_costs"] == full_summary["request_costs"]
    )
    return {
        "identical": not differences and request_costs_equal,
        "placement_identical": not differences,
        "request_costs_identical": request_costs_equal,
        "first_mismatch": first_mismatch,
        "differences": differences,
        "compared_shard_count": len(graph.project.shards),
        "incremental": {
            "placement": {
                sid: incremental_placement[sid] for sid in graph.topological_order
            },
            "totals": incremental_summary["totals"],
            "request_costs": incremental_summary["request_costs"],
        },
        "full": {
            "method": full_result.method,
            "fallback_used": full_result.fallback_used,
            "placement": full_result.placement,
            "device_usage": full_result.device_usage,
            "placement_totals": placement_totals(full_result),
            "totals": full_summary["totals"],
            "request_costs": full_summary["request_costs"],
            "rationale_summary": rationale_summary(full_result),
        },
        "comparison_basis": (
            "all shards compared in stable topological order; transfer values on incident "
            "dependency edges are recomputed separately for both placements"
        ),
    }


def incremental_replan(
    graph: ShardGraph,
    ledger: DeviceLedger,
    events_payload: Any,
    *,
    initial_placement: dict[str, str] | None = None,
    initial_result: PlacementResult | None = None,
    include_full_comparison: bool = True,
) -> dict[str, Any]:
    events = normalize_events(events_payload)
    ordered = sorted_events(events)
    if initial_placement is None:
        if initial_result is None:
            initial_result = place_shards(graph, ledger)
        current_placement = dict(initial_result.placement)
    else:
        validate_placement(graph.project, ledger, initial_placement)
        current_placement = {
            shard_id: initial_placement[shard_id] for shard_id in graph.topological_order
        }
        if initial_result is None:
            initial_result = _placement_result_from_placement(
                graph, ledger, current_placement
            )
    current_ledger = ledger
    current_rationales = dict(initial_result.shard_rationales)
    all_initial_records = edge_records(graph, ledger, current_placement)
    transfer_cache = records_by_id(all_initial_records)
    initial_transfer_summary = summarize_edge_records(
        graph, ledger, all_initial_records
    )
    initial_snapshot = device_usage_snapshot(graph, ledger, current_placement)
    steps: list[dict[str, Any]] = []

    for sequence, event in enumerate(ordered, start=1):
        previous_placement = dict(current_placement)
        changed_device_id = event["device_id"]
        if event["type"] == "failure":
            if changed_device_id not in current_ledger.devices_by_id:
                raise validation_error(
                    "EVENT_DEVICE_UNKNOWN",
                    f"failure event {event['event_id']} references unknown device "
                    f"{changed_device_id}",
                    device_id=changed_device_id,
                    path=f"events.{event['event_id']}.device_id",
                )
            changed_device = _failure_device(
                current_ledger.devices_by_id[changed_device_id]
            )
            current_ledger, added_racks = _ledger_replace_device(
                current_ledger, changed_device
            )
            seeds = _event_seeds(graph, current_placement, event)
            closure_mode = "downstream shards on the failed device plus undirected dependency closure"
        else:
            expanded_device = event["device"]
            current_ledger, added_racks = _ledger_replace_device(
                current_ledger, expanded_device
            )
            seeds = _event_seeds(graph, current_placement, event)
            closure_mode = (
                "type-compatible shards plus undirected dependency closure"
                if not event.get("shard_ids") and not event.get("service_id")
                else "explicit shard/service scope plus undirected dependency closure"
            )
        affected = graph.closure(seeds, bidirectional=True)
        affected_set = set(affected)
        unaffected = [
            shard_id
            for shard_id in graph.topological_order
            if shard_id not in affected_set
        ]
        frozen = {shard_id: current_placement[shard_id] for shard_id in unaffected}
        if affected_set:
            try:
                affected_result = place_shards(
                    graph,
                    current_ledger,
                    frozen=frozen,
                    order=[
                        shard_id
                        for shard_id in graph.topological_order
                        if shard_id in affected_set
                    ],
                    method_label="incremental_event_replan",
                )
            except BusinessError as exc:
                raise BusinessError(
                    code=exc.code if exc.code != "PLACEMENT_INFEASIBLE" else "REPLAN_INFEASIBLE",
                    message=(
                        f"event {event['event_id']} ({event['type']} "
                        f"{changed_device_id}) cannot be replanned incrementally: {exc.message}"
                    ),
                    shard_id=exc.shard_id,
                    device_id=exc.device_id,
                    path=exc.path,
                    details={
                        "event_id": event["event_id"],
                        "affected_shards": affected,
                        "inner_details": exc.details,
                    },
                    exit_code=exc.exit_code,
                ) from exc
            new_placement = {
                shard_id: affected_result.placement[shard_id]
                for shard_id in graph.topological_order
            }
            current_rationales = _merge_rationales(
                graph,
                previous=current_rationales,
                affected=affected_set,
                new_result=affected_result,
            )
        else:
            affected_result = None
            new_placement = dict(current_placement)
        current_placement = new_placement
        moved = [
            shard_id
            for shard_id in graph.topological_order
            if previous_placement[shard_id] != current_placement[shard_id]
        ]
        unchanged = [
            shard_id
            for shard_id in graph.topological_order
            if previous_placement[shard_id] == current_placement[shard_id]
        ]
        affected_but_unchanged = [
            shard_id for shard_id in affected if shard_id not in set(moved)
        ]
        related_edge_ids = set(graph.incident_edge_ids(affected))
        if related_edge_ids:
            fresh_records = edge_records(
                graph,
                current_ledger,
                current_placement,
                only_edge_ids=related_edge_ids,
            )
            for record in fresh_records:
                transfer_cache[record["edge_id"]] = record
        reused_edge_ids = [
            edge.edge_id
            for edge in graph.edges
            if edge.edge_id not in related_edge_ids
        ]
        merged_records = [transfer_cache[edge.edge_id] for edge in graph.edges]
        step_summary = summarize_edge_records(
            graph, current_ledger, merged_records
        )
        snapshot = device_usage_snapshot(graph, current_ledger, current_placement)
        steps.append(
            {
                "processing_sequence": sequence,
                "event_id": event["event_id"],
                "type": event["type"],
                "at_ms": event["at_ms"],
                "device_id": changed_device_id,
                "reason_text": event.get("reason"),
                "added_racks": added_racks,
                "seed_shards": seeds,
                "affected_shards": affected,
                "closure_mode": closure_mode,
                "affected_edges": sorted(related_edge_ids),
                "moved_shards": moved,
                "unchanged_shards": unchanged,
                "affected_but_unchanged_shards": affected_but_unchanged,
                "unaffected_shards": unaffected,
                "placement_changes": [
                    {
                        "shard_id": shard_id,
                        "from_device": previous_placement[shard_id],
                        "to_device": current_placement[shard_id],
                    }
                    for shard_id in moved
                ],
                "placement_after": {
                    shard_id: current_placement[shard_id]
                    for shard_id in graph.topological_order
                },
                "incremental_transfer": {
                    "recomputed_edge_ids": sorted(related_edge_ids),
                    "reused_edge_ids": reused_edge_ids,
                    "recomputed_edge_count": len(related_edge_ids),
                    "reused_edge_count": len(reused_edge_ids),
                    "totals": step_summary["totals"],
                    "request_costs": step_summary["request_costs"],
                },
                "device_usage_snapshot": snapshot,
                "rationale_summary": [
                    {
                        "shard_id": shard_id,
                        "device_id": current_placement[shard_id],
                        "reason": current_rationales[shard_id]["reason"],
                        "method": current_rationales[shard_id]["decision_method"],
                    }
                    for shard_id in moved
                ],
            }
        )

    final_records_list = [transfer_cache[edge.edge_id] for edge in graph.edges]
    final_summary = summarize_edge_records(graph, current_ledger, final_records_list)
    final_snapshot = device_usage_snapshot(graph, current_ledger, current_placement)
    moved_shards = [
        shard_id
        for shard_id in graph.topological_order
        if initial_result.placement[shard_id] != current_placement[shard_id]
    ]
    unchanged_shards = [
        shard_id
        for shard_id in graph.topological_order
        if initial_result.placement[shard_id] == current_placement[shard_id]
    ]
    comparison = (
        compare_incremental_full(
            graph,
            current_ledger,
            current_placement,
            transfer_cache,
        )
        if include_full_comparison
        else None
    )
    return {
        "project_id": graph.project.project_id,
        "scenario_id": events_payload.get("scenario_id")
        if isinstance(events_payload, dict)
        else None,
        "order_sensitive": events_payload.get("order_sensitive")
        if isinstance(events_payload, dict)
        else None,
        "ordering_policy": {
            "primary": "at_ms ascending",
            "same_timestamp_priority": ["failure", "expansion"],
            "within_same_type": "input order, then event_id",
            "deterministic": True,
        },
        "event_order": _event_order_metadata(ordered),
        "initial_placement": {
            shard_id: initial_result.placement[shard_id]
            for shard_id in graph.topological_order
        },
        "initial_snapshot": initial_snapshot,
        "initial_transfer": {
            "totals": initial_transfer_summary["totals"],
            "request_costs": initial_transfer_summary["request_costs"],
        },
        "steps": steps,
        "final_placement": {
            shard_id: current_placement[shard_id]
            for shard_id in graph.topological_order
        },
        "moved_shards": moved_shards,
        "unchanged_shards": unchanged_shards,
        "final_device_usage": final_snapshot,
        "incremental_transfer": {
            "cache_policy": (
                "only edges incident to affected shards are recomputed; all other edge "
                "records are reused from the previous step"
            ),
            "totals": final_summary["totals"],
            "request_costs": final_summary["request_costs"],
            "bottlenecks": final_summary["bottlenecks"],
            "edge_records": final_records_list,
            "final_recomputed_edge_ids": steps[-1]["incremental_transfer"][
                "recomputed_edge_ids"
            ]
            if steps
            else [],
        },
        "full_comparison": comparison,
        "rationale_summary": [
            {
                "shard_id": shard_id,
                "device_id": current_placement[shard_id],
                "reason": current_rationales[shard_id]["reason"],
                "method": current_rationales[shard_id]["decision_method"],
            }
            for shard_id in graph.topological_order
        ],
    }

