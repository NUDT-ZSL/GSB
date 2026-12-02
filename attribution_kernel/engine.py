"""Event-driven connection state machine and per-segment accounting."""

from __future__ import annotations

from typing import Any

from . import __version__
from .attribution import attribute_request
from .common import deterministic_id
from .health import compute_segment_drops, index_health_samples
from .topology import (
    Topology,
    map_request_path,
)

STATE_PENDING = "pending_connect"
STATE_CONNECTED = "connected"
STATE_FORWARDING = "forwarding"
STATE_COMPLETED = "completed"
STATE_INTERRUPTED = "interrupted"
STATE_SETUP_FAILED = "setup_failed"

EVENT_CONNECT_BEGIN = "connect_begin"
EVENT_ESTABLISHED = "connection_established"
EVENT_FORWARD_START = "forward_start"
EVENT_FORWARD_COMPLETE = "forward_complete"
EVENT_CLOSED = "connection_closed"
EVENT_INTERRUPTED = "link_interrupted"

LIFECYCLE_TYPES = {
    EVENT_CONNECT_BEGIN,
    EVENT_ESTABLISHED,
    EVENT_FORWARD_START,
    EVENT_FORWARD_COMPLETE,
    EVENT_CLOSED,
}


def event_sort_key(event: dict[str, Any]) -> tuple[int, int]:
    sequence = event.get("seq")
    if isinstance(sequence, bool) or not isinstance(sequence, int):
        sequence = 10**12
    return (int(event.get("time_ms", 0)), sequence)


def sort_request_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(events, key=event_sort_key)


def _event_ref(event: dict[str, Any] | None) -> dict[str, Any] | None:
    if event is None:
        return None
    return {
        "event_id": event.get("event_id"),
        "seq": event.get("seq"),
        "time_ms": int(event["time_ms"]),
        "event_type": event.get("event_type"),
        "node_id": event.get("node_id"),
        "edge_id": event.get("edge_id"),
        "phase": event.get("phase"),
    }


def _first_by_type(events: list[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
    for event in events:
        if event.get("event_type") == event_type:
            return event
    return None


def _last_by_type(events: list[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
    result = None
    for event in events:
        if event.get("event_type") == event_type:
            result = event
    return result


def _build_connection_trace(
    edge_id: str,
    edge_events: list[dict[str, Any]],
    interruption: dict[str, Any] | None,
    setup_failure: bool,
) -> dict[str, Any]:
    trace: list[dict[str, Any]] = []
    state = STATE_PENDING
    for event in edge_events:
        before = state
        event_type = event.get("event_type")
        if event_type == EVENT_ESTABLISHED and state == STATE_PENDING:
            state = STATE_CONNECTED
        elif event_type == EVENT_FORWARD_START and state in {STATE_PENDING, STATE_CONNECTED}:
            state = STATE_FORWARDING
        elif event_type == EVENT_FORWARD_COMPLETE and state == STATE_FORWARDING:
            state = STATE_COMPLETED
        trace.append(
            {
                "seq": event.get("seq"),
                "time_ms": int(event["time_ms"]),
                "event_id": event.get("event_id"),
                "event_type": event_type,
                "trigger": event_type,
                "from_state": before,
                "to_state": state,
                "node_id": event.get("node_id"),
                "reason": event.get("reason"),
            }
        )

    if interruption is not None and interruption.get("edge_id") == edge_id:
        before = state
        state = STATE_SETUP_FAILED if setup_failure else STATE_INTERRUPTED
        trace.append(
            {
                "seq": interruption.get("seq"),
                "time_ms": int(interruption["time_ms"]),
                "event_id": interruption.get("event_id"),
                "event_type": EVENT_INTERRUPTED,
                "trigger": EVENT_INTERRUPTED,
                "from_state": before,
                "to_state": state,
                "node_id": interruption.get("node_id"),
                "reason": interruption.get("reason", "link interruption"),
            }
        )

    return {
        "edge_id": edge_id,
        "final_state": state,
        "trace": trace,
    }


def _build_request_trajectory(
    request: dict[str, Any],
    processed_events: list[dict[str, Any]],
    interruption: dict[str, Any] | None,
    setup_failure: bool,
    completed: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    arrival_ms = int(request["arrival_ms"])
    trajectory: list[dict[str, Any]] = [
        {
            "seq": -1,
            "time_ms": arrival_ms,
            "event_id": request.get("request_id"),
            "event_type": "request_arrived",
            "trigger": "request_arrived",
            "from_state": None,
            "to_state": STATE_PENDING,
            "reason": "upload request entered the logical timeline",
        }
    ]

    established = _first_by_type(processed_events, EVENT_ESTABLISHED)
    if established is not None:
        trajectory.append(
            {
                "seq": established.get("seq"),
                "time_ms": int(established["time_ms"]),
                "event_id": established.get("event_id"),
                "event_type": EVENT_ESTABLISHED,
                "trigger": EVENT_ESTABLISHED,
                "from_state": STATE_PENDING,
                "to_state": STATE_CONNECTED,
                "reason": "first proxy/segment connection established",
            }
        )

    forward_start = _first_by_type(processed_events, EVENT_FORWARD_START)
    if forward_start is not None:
        trajectory.append(
            {
                "seq": forward_start.get("seq"),
                "time_ms": int(forward_start["time_ms"]),
                "event_id": forward_start.get("event_id"),
                "event_type": EVENT_FORWARD_START,
                "trigger": EVENT_FORWARD_START,
                "from_state": STATE_CONNECTED,
                "to_state": STATE_FORWARDING,
                "reason": "first forwarding/transmission phase started",
            }
        )

    if completed:
        complete = _last_by_type(processed_events, EVENT_FORWARD_COMPLETE)
        if complete is not None:
            trajectory.append(
                {
                    "seq": complete.get("seq"),
                    "time_ms": int(complete["time_ms"]),
                    "event_id": complete.get("event_id"),
                    "event_type": EVENT_FORWARD_COMPLETE,
                    "trigger": EVENT_FORWARD_COMPLETE,
                    "from_state": STATE_FORWARDING,
                    "to_state": STATE_COMPLETED,
                    "reason": "all path segments reached forward completion",
                }
            )
    elif interruption is not None:
        trajectory.append(
            {
                "seq": interruption.get("seq"),
                "time_ms": int(interruption["time_ms"]),
                "event_id": interruption.get("event_id"),
                "event_type": EVENT_INTERRUPTED,
                "trigger": EVENT_INTERRUPTED,
                "from_state": STATE_FORWARDING if not setup_failure else STATE_PENDING,
                "to_state": STATE_SETUP_FAILED if setup_failure else STATE_INTERRUPTED,
                "reason": interruption.get("reason", "link interruption"),
                "edge_id": interruption.get("edge_id"),
            }
        )

    trajectory.sort(key=lambda item: (int(item["time_ms"]), int(item.get("seq", 0))))

    event_trace: list[dict[str, Any]] = []
    state = STATE_PENDING
    last_complete_key: tuple[int, int] | None = None
    if completed:
        last_complete = _last_by_type(processed_events, EVENT_FORWARD_COMPLETE)
        if last_complete is not None:
            last_complete_key = event_sort_key(last_complete)

    for event in processed_events:
        before = state
        event_type = event.get("event_type")
        key = event_sort_key(event)
        if event_type == EVENT_ESTABLISHED and state == STATE_PENDING:
            state = STATE_CONNECTED
        elif event_type == EVENT_FORWARD_START and state in {STATE_PENDING, STATE_CONNECTED}:
            state = STATE_FORWARDING
        elif (
            event_type == EVENT_FORWARD_COMPLETE
            and completed
            and key == last_complete_key
            and state == STATE_FORWARDING
        ):
            state = STATE_COMPLETED
        event_trace.append(
            {
                "seq": event.get("seq"),
                "time_ms": int(event["time_ms"]),
                "event_id": event.get("event_id"),
                "event_type": event_type,
                "edge_id": event.get("edge_id"),
                "node_id": event.get("node_id"),
                "direction": event.get("direction"),
                "phase": event.get("phase"),
                "from_state": before,
                "to_state": state,
            }
        )

    if interruption is not None:
        before = state
        state = STATE_SETUP_FAILED if setup_failure else STATE_INTERRUPTED
        event_trace.append(
            {
                "seq": interruption.get("seq"),
                "time_ms": int(interruption["time_ms"]),
                "event_id": interruption.get("event_id"),
                "event_type": EVENT_INTERRUPTED,
                "edge_id": interruption.get("edge_id"),
                "node_id": interruption.get("node_id"),
                "direction": interruption.get("direction"),
                "phase": interruption.get("phase"),
                "from_state": before,
                "to_state": state,
            }
        )

    return trajectory, event_trace


def _path_from_override(
    topology: Topology,
    request: dict[str, Any],
    path_edge_ids: list[str],
) -> dict[str, Any]:
    segments = []
    for order, edge_id in enumerate(path_edge_ids, start=1):
        edge = topology.edge(str(edge_id))
        segments.append(
            {
                "order": order,
                "edge_id": edge_id,
                "direction": edge["direction"],
                "source": edge["source"],
                "target": edge["target"],
                "base_latency_ms": edge["base_latency_ms"],
            }
        )
    uplink = [item["edge_id"] for item in segments if item["direction"] == "uplink"]
    downlink = [item["edge_id"] for item in segments if item["direction"] == "downlink"]
    return {
        "request_id": request.get("request_id"),
        "teacher_id": request.get("teacher_id"),
        "teacher_node_id": request.get("teacher_node_id"),
        "queue_node_id": request.get("queue_node_id"),
        "uplink_edge_ids": uplink,
        "downlink_edge_ids": downlink,
        "edge_ids": list(path_edge_ids),
        "segments": segments,
        "rebuilt_from_snapshot": True,
    }


def analyze_request(
    request: dict[str, Any],
    topology: Topology,
    events: list[dict[str, Any]],
    health_by_edge: dict[str, list[dict[str, Any]]],
    path_mapping: dict[str, Any] | None = None,
    path_edge_ids: list[str] | None = None,
) -> dict[str, Any]:
    request_id = str(request["request_id"])
    request_events = sort_request_events(
        [event for event in events if str(event.get("request_id")) == request_id]
    )

    interruption: dict[str, Any] | None = None
    interruption_index: int | None = None
    for index, event in enumerate(request_events):
        if event.get("event_type") == EVENT_INTERRUPTED:
            interruption = event
            interruption_index = index
            break

    if path_edge_ids is not None:
        path = _path_from_override(topology, request, [str(x) for x in path_edge_ids])
    elif path_mapping is not None:
        path = path_mapping
    else:
        path = map_request_path(topology, request)

    if interruption is not None and interruption_index is not None:
        processed_events = request_events[:interruption_index]
        interrupt_edge_id = str(interruption.get("edge_id") or "")
        interrupt_edge_events = [
            event
            for event in processed_events
            if str(event.get("edge_id")) == interrupt_edge_id
        ]
        has_forward_start = any(
            event.get("event_type") == EVENT_FORWARD_START for event in interrupt_edge_events
        )
        setup_failure = (
            interruption.get("phase") == "connection_setup" or not has_forward_start
        )
    else:
        processed_events = request_events
        setup_failure = False

    if interruption is not None and setup_failure:
        trajectory, event_trace = _build_request_trajectory(
            request,
            processed_events,
            interruption,
            setup_failure=True,
            completed=False,
        )
        connection_trajectories = {}
        for segment in path["segments"]:
            edge_id = segment["edge_id"]
            edge_events = [
                event
                for event in processed_events
                if str(event.get("edge_id")) == edge_id
            ]
            connection_trajectories[edge_id] = _build_connection_trace(
                edge_id, edge_events, interruption, True
            )

        return {
            "request_id": request_id,
            "teacher_id": request.get("teacher_id"),
            "status": STATE_SETUP_FAILED,
            "arrival_ms": int(request["arrival_ms"]),
            "end_ms": int(interruption["time_ms"]),
            "end_to_end_ms": int(interruption["time_ms"]) - int(request["arrival_ms"]),
            "path_edge_ids": path["edge_ids"],
            "path_mapping": path,
            "uplink_total_ms": 0,
            "downlink_total_ms": 0,
            "bidirectional_total_ms": 0,
            "segment_details": [],
            "state_trajectory": trajectory,
            "event_trace": event_trace,
            "connection_trajectories": connection_trajectories,
            "interruption": {
                **_event_ref(interruption),
                "stage": "connection_setup",
                "affected_edge_id": interruption.get("edge_id"),
                "reason": interruption.get("reason", "link interruption"),
            },
            "accounting_note": "interruption before forwarding; segment accounting skipped",
            "invariant_errors": [],
        }

    completed = interruption is None
    trajectory, event_trace = _build_request_trajectory(
        request,
        processed_events,
        interruption,
        setup_failure=False,
        completed=completed,
    )

    segment_details: list[dict[str, Any]] = []
    invariant_errors: list[str] = []
    for segment in path["segments"]:
        edge_id = segment["edge_id"]
        edge = topology.edge(edge_id)
        edge_events = sort_request_events(
            [event for event in processed_events if str(event.get("edge_id")) == edge_id]
        )
        begin_event = _first_by_type(edge_events, EVENT_CONNECT_BEGIN)
        established_event = _first_by_type(edge_events, EVENT_ESTABLISHED)
        start_event = _first_by_type(edge_events, EVENT_FORWARD_START)
        complete_event = _last_by_type(edge_events, EVENT_FORWARD_COMPLETE)
        closed_event = _last_by_type(edge_events, EVENT_CLOSED)

        is_interrupted_edge = interruption is not None and edge_id == str(
            interruption.get("edge_id") or ""
        )
        frozen_partial = is_interrupted_edge and complete_event is None and start_event is not None

        begin_ms = int(begin_event["time_ms"]) if begin_event else None
        established_ms = int(established_event["time_ms"]) if established_event else None
        start_ms = int(start_event["time_ms"]) if start_event else None
        complete_ms = int(complete_event["time_ms"]) if complete_event else None
        interrupt_ms = int(interruption["time_ms"]) if interruption is not None else None

        if frozen_partial:
            transmission_end_ms = interrupt_ms
            accounting_status = "frozen_partial"
        elif complete_ms is not None:
            transmission_end_ms = complete_ms
            accounting_status = "complete"
        elif start_ms is not None:
            transmission_end_ms = start_ms
            accounting_status = "forward_start_only"
        else:
            transmission_end_ms = None
            accounting_status = "not_started"

        setup_ms = 0
        if begin_ms is not None and established_ms is not None:
            setup_ms = max(0, established_ms - begin_ms)

        transfer_ms = 0
        if start_ms is not None and transmission_end_ms is not None:
            transfer_ms = max(0, transmission_end_ms - start_ms)

        if segment["direction"] == "uplink":
            latency_ms = setup_ms + transfer_ms
        else:
            latency_ms = transfer_ms

        payload_bytes = 0
        for candidate in (start_event, complete_event):
            if candidate is not None and isinstance(candidate.get("payload_bytes"), int):
                payload_bytes = int(candidate["payload_bytes"])
                break
        if payload_bytes == 0:
            if segment["direction"] == "uplink":
                payload_bytes = int(request.get("file_size_bytes", 0))
            else:
                payload_bytes = int(
                    request.get("response_bytes", request.get("file_size_bytes", 0))
                )

        drop_info = {"dropped_bytes": 0, "weighted_loss_rate": 0.0}
        if start_ms is not None and transmission_end_ms is not None and transmission_end_ms > start_ms:
            drop_info = compute_segment_drops(
                edge_id,
                start_ms,
                transmission_end_ms,
                payload_bytes,
                health_by_edge,
            )
        dropped_bytes = int(drop_info.get("dropped_bytes", 0))
        drop_ratio = round(dropped_bytes / payload_bytes, 9) if payload_bytes else 0.0

        segment_start_ms = begin_ms if begin_ms is not None else (start_ms or 0)
        segment_end_ms = (
            transmission_end_ms
            if transmission_end_ms is not None
            else (complete_ms or established_ms or begin_ms or start_ms or 0)
        )

        detail = {
            "edge_id": edge_id,
            "edge_order": int(segment["order"]),
            "direction": segment["direction"],
            "source": segment["source"],
            "target": segment["target"],
            "base_latency_ms": float(edge.get("base_latency_ms", segment["base_latency_ms"])),
            "connect_begin_ms": begin_ms,
            "connection_established_ms": established_ms,
            "forward_start_ms": start_ms,
            "forward_complete_ms": complete_ms,
            "connection_closed_ms": int(closed_event["time_ms"]) if closed_event else None,
            "setup_ms": setup_ms,
            "transfer_ms": transfer_ms,
            "latency_ms": latency_ms,
            "payload_bytes": payload_bytes,
            "dropped_bytes": dropped_bytes,
            "drop_ratio": drop_ratio,
            "drop_calculation": drop_info,
            "segment_start_ms": segment_start_ms,
            "segment_end_ms": segment_end_ms,
            "accounting_status": accounting_status,
            "frozen_at_ms": interrupt_ms if frozen_partial else None,
            "event_refs": {
                "connect_begin": _event_ref(begin_event),
                "connection_established": _event_ref(established_event),
                "forward_start": _event_ref(start_event),
                "forward_complete": _event_ref(complete_event),
                "connection_closed": _event_ref(closed_event),
            },
        }
        segment_details.append(detail)

    uplink_total = sum(
        int(item["latency_ms"]) for item in segment_details if item["direction"] == "uplink"
    )
    downlink_total = sum(
        int(item["latency_ms"]) for item in segment_details if item["direction"] == "downlink"
    )
    total = uplink_total + downlink_total
    if total != sum(int(item["latency_ms"]) for item in segment_details):
        invariant_errors.append("direction totals do not equal segment sum")

    if interruption is not None:
        end_ms = int(interruption["time_ms"])
        status = STATE_INTERRUPTED
        interruption_info = {
            **_event_ref(interruption),
            "stage": "forwarding",
            "affected_edge_id": interruption.get("edge_id"),
            "reason": interruption.get("reason", "link interruption"),
        }
    else:
        end_ms = max(int(item["segment_end_ms"]) for item in segment_details)
        status = STATE_COMPLETED
        interruption_info = None

    connection_trajectories = {}
    for segment in path["segments"]:
        edge_id = segment["edge_id"]
        edge_events = sort_request_events(
            [event for event in processed_events if str(event.get("edge_id")) == edge_id]
        )
        connection_trajectories[edge_id] = _build_connection_trace(
            edge_id, edge_events, interruption, False
        )

    return {
        "request_id": request_id,
        "teacher_id": request.get("teacher_id"),
        "status": status,
        "arrival_ms": int(request["arrival_ms"]),
        "end_ms": end_ms,
        "end_to_end_ms": end_ms - int(request["arrival_ms"]),
        "path_edge_ids": path["edge_ids"],
        "path_mapping": path,
        "uplink_total_ms": uplink_total,
        "downlink_total_ms": downlink_total,
        "bidirectional_total_ms": total,
        "segment_details": segment_details,
        "state_trajectory": trajectory,
        "event_trace": event_trace,
        "connection_trajectories": connection_trajectories,
        "interruption": interruption_info,
        "accounting_note": (
            "interrupted during forwarding; pre-interruption segment values are frozen"
            if interruption is not None
            else "normal completed request"
        ),
        "invariant_errors": invariant_errors,
    }


def analyze_dataset(
    topology: Topology,
    requests: list[dict[str, Any]],
    events: list[dict[str, Any]],
    health_samples: list[dict[str, Any]],
    policy: dict[str, Any],
) -> dict[str, Any]:
    from .health import aggregate_degraded_intervals

    health_by_edge = index_health_samples(health_samples)
    degraded_intervals, window_records = aggregate_degraded_intervals(
        health_by_edge, policy
    )
    path_mappings = {
        str(mapping["request_id"]): mapping
        for mapping in (map_request_path(topology, request) for request in requests)
    }

    results: list[dict[str, Any]] = []
    invariant_mismatches: list[dict[str, Any]] = []
    for request in requests:
        result = analyze_request(
            request,
            topology,
            events,
            health_by_edge,
            path_mapping=path_mappings[str(request["request_id"])],
        )
        result["attribution"] = attribute_request(result, degraded_intervals, policy)
        results.append(result)
        if result.get("invariant_errors"):
            invariant_mismatches.append(
                {"request_id": result["request_id"], "errors": result["invariant_errors"]}
            )

    status_counts: dict[str, int] = {}
    attribution_counts: dict[str, int] = {}
    total_dropped = 0
    for result in results:
        status_counts[result["status"]] = status_counts.get(result["status"], 0) + 1
        attribution_status = result.get("attribution", {}).get("attribution_status", "unknown")
        attribution_counts[attribution_status] = attribution_counts.get(attribution_status, 0) + 1
        total_dropped += sum(int(segment.get("dropped_bytes", 0)) for segment in result.get("segment_details", []))

    interval_count = sum(len(items) for items in degraded_intervals.values())
    bundle = {
        "schema": "reading-upload-attribution-result/v1",
        "kernel_version": __version__,
        "run_kind": "full_analysis",
        "seed": policy.get("seed"),
        "policy": policy,
        "topology_version": topology.topology_version,
        "topology_file_sha256": topology.file_sha256,
        "topology_validation": {
            "valid_node_count": len(topology.nodes),
            "valid_edge_count": len(topology.edges),
            "rejection_count": len(topology.rejections),
            "rejections": [item.to_dict() for item in topology.rejections],
            "required_roles_present": topology.required_roles_present,
        },
        "window_parameters": {
            "window_ms": policy.get("window_ms"),
            "health_threshold": policy.get("health_threshold"),
            "min_degraded_duration_ms": policy.get("min_degraded_duration_ms", 0),
            "window_record_count": len(window_records),
        },
        "degraded_intervals_by_edge": degraded_intervals,
        "window_records": [record for record in window_records if record["degraded"]],
        "path_mappings": list(path_mappings.values()),
        "requests": results,
        "summary": {
            "request_count": len(results),
            "status_counts": status_counts,
            "attribution_counts": attribution_counts,
            "degraded_edge_count": sum(1 for items in degraded_intervals.values() if items),
            "degraded_interval_count": interval_count,
            "total_dropped_bytes": total_dropped,
            "invariant_mismatches": invariant_mismatches,
            "all_segment_sums_match": not invariant_mismatches,
        },
    }
    bundle["result_id"] = deterministic_id(
        "RESULT",
        topology.topology_version,
        topology.file_sha256 or "",
        policy.get("seed"),
        len(requests),
        len(events),
        len(health_samples),
    )
    return bundle
