"""Deterministic path sample aggregation and health-state classification."""

from __future__ import annotations

import bisect
from typing import Any, Iterable

from .model import EventModel, NormalizedProject, PathModel
from .util import clean_number, round6, safe_mean


STATE_AVAILABLE = "available"
STATE_DEGRADED = "degraded"
STATE_DOWN = "down"
STATE_UNKNOWN = "unknown"

STATE_PRIORITY = {
    STATE_UNKNOWN: 0,
    STATE_AVAILABLE: 1,
    STATE_DEGRADED: 2,
    STATE_DOWN: 3,
}


def _sample_public(sample: dict[str, Any]) -> dict[str, Any]:
    return {
        "sample_id": sample.get("id"),
        "time": round6(float(sample["time"])),
        "latency_ms": round6(float(sample["latency_ms"])),
        "loss_pct": round6(float(sample["loss_pct"])),
        "available_bandwidth_mbps": round6(float(sample["available_bandwidth_mbps"])),
    }


def _sample_sort_key(sample: dict[str, Any]) -> tuple[Any, ...]:
    sample_id = sample.get("id")
    return (
        "" if sample_id is None else str(sample_id),
        round6(float(sample["latency_ms"])),
        round6(float(sample["loss_pct"])),
        round6(float(sample["available_bandwidth_mbps"])),
        int(sample.get("_order", 0)),
    )


def aggregate_samples(samples: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group probes by logical time.

    Latency and loss use arithmetic means; available bandwidth uses the
    conservative minimum.  Probes within a time bucket are ordered by sample id,
    measured values, then original input index.
    """
    groups: dict[float, list[dict[str, Any]]] = {}
    for sample in samples:
        group = groups.setdefault(float(sample["time"]), [])
        group.append(sample)
    result = []
    for time_value in sorted(groups):
        ordered = sorted(groups[time_value], key=_sample_sort_key)
        public_samples = [_sample_public(sample) for sample in ordered]
        result.append(
            {
                "time": round6(time_value),
                "latency_ms": round6(
                    safe_mean(float(sample["latency_ms"]) for sample in ordered)
                ),
                "loss_pct": round6(
                    safe_mean(float(sample["loss_pct"]) for sample in ordered)
                ),
                "available_bandwidth_mbps": round6(
                    min(float(sample["available_bandwidth_mbps"]) for sample in ordered)
                ),
                "sample_count": len(ordered),
                "trigger_samples": public_samples,
            }
        )
    return result


def classify_metrics(metrics: dict[str, Any], thresholds: dict[str, float]) -> str:
    latency = float(metrics["latency_ms"])
    loss = float(metrics["loss_pct"])
    bandwidth = float(metrics["available_bandwidth_mbps"])
    if (
        latency > float(thresholds["degraded_latency_ms"])
        or loss > float(thresholds["degraded_loss_pct"])
        or bandwidth < float(thresholds["degraded_min_bandwidth_mbps"])
    ):
        return STATE_DOWN
    if (
        latency <= float(thresholds["max_latency_ms"])
        and loss <= float(thresholds["max_loss_pct"])
        and bandwidth >= float(thresholds["min_bandwidth_mbps"])
    ):
        return STATE_AVAILABLE
    return STATE_DEGRADED


def classification_reasons(
    metrics: dict[str, Any], thresholds: dict[str, float], state: str
) -> list[dict[str, Any]]:
    reasons = []
    latency = float(metrics["latency_ms"])
    loss = float(metrics["loss_pct"])
    bandwidth = float(metrics["available_bandwidth_mbps"])
    if state == STATE_AVAILABLE:
        return reasons
    if latency > float(thresholds["max_latency_ms"]):
        reasons.append(
            {
                "metric": "latency_ms",
                "observed": round6(latency),
                "available_limit": round6(thresholds["max_latency_ms"]),
                "degraded_limit": round6(thresholds["degraded_latency_ms"]),
            }
        )
    if loss > float(thresholds["max_loss_pct"]):
        reasons.append(
            {
                "metric": "loss_pct",
                "observed": round6(loss),
                "available_limit": round6(thresholds["max_loss_pct"]),
                "degraded_limit": round6(thresholds["degraded_loss_pct"]),
            }
        )
    if bandwidth < float(thresholds["min_bandwidth_mbps"]):
        reasons.append(
            {
                "metric": "available_bandwidth_mbps",
                "observed": round6(bandwidth),
                "available_limit": round6(thresholds["min_bandwidth_mbps"]),
                "degraded_limit": round6(thresholds["degraded_min_bandwidth_mbps"]),
            }
        )
    return reasons


def _sample_state_at(
    times: list[float], aggregates: list[dict[str, Any]], time_value: float
) -> tuple[dict[str, Any] | None, str]:
    index = bisect.bisect_right(times, time_value) - 1
    if index < 0:
        return None, STATE_UNKNOWN
    return aggregates[index], classify_metrics(
        aggregates[index], aggregates[index]["_thresholds"]
    )


def build_path_health(path: PathModel, times: list[float | int], events: list[EventModel]) -> dict[str, Any]:
    aggregates = aggregate_samples(path.samples)
    for aggregate in aggregates:
        aggregate["_thresholds"] = path.thresholds
    sample_times = [float(item["time"]) for item in aggregates]
    trajectory = []
    sample_trajectory = []
    previous_state = None
    transitions = []
    sample_transitions = []

    for aggregate in aggregates:
        state = classify_metrics(aggregate, path.thresholds)
        entry = {
            "time": aggregate["time"],
            "state": state,
            "metrics": {
                "latency_ms": aggregate["latency_ms"],
                "loss_pct": aggregate["loss_pct"],
                "available_bandwidth_mbps": aggregate["available_bandwidth_mbps"],
            },
            "sample_count": aggregate["sample_count"],
            "trigger_samples": aggregate["trigger_samples"],
            "reasons": classification_reasons(aggregate, path.thresholds, state),
        }
        sample_trajectory.append(entry)
        if previous_state != state:
            sample_transitions.append(
                {
                    "time": aggregate["time"],
                    "from_state": previous_state,
                    "to_state": state,
                    "trigger_sample": {
                        "time": aggregate["time"],
                        "latency_ms": aggregate["latency_ms"],
                        "loss_pct": aggregate["loss_pct"],
                        "available_bandwidth_mbps": aggregate[
                            "available_bandwidth_mbps"
                        ],
                        "sample_count": aggregate["sample_count"],
                    },
                    "trigger_samples": aggregate["trigger_samples"],
                    "reason": classification_reasons(aggregate, path.thresholds, state),
                }
            )
        previous_state = state

    events_by_time: dict[float, list[EventModel]] = {}
    path_events = [event for event in events if event.path_id == path.id]
    for event in path_events:
        events_by_time.setdefault(float(event.time), []).append(event)

    active_faults: dict[str, EventModel] = {}
    previous_state = None
    previous_source = None
    for time_value in times:
        time_float = float(time_value)
        at_time = sorted(
            events_by_time.get(time_float, []),
            key=lambda event: (event.id, event.index),
        )
        for event in at_time:
            if event.kind == "fault":
                active_faults[event.id] = event
            else:
                for fault_id in list(active_faults):
                    if active_faults[fault_id].path_id == event.path_id:
                        del active_faults[fault_id]

        aggregate, sample_state = _sample_state_at(sample_times, aggregates, time_float)
        metrics = (
            None
            if aggregate is None
            else {
                "latency_ms": aggregate["latency_ms"],
                "loss_pct": aggregate["loss_pct"],
                "available_bandwidth_mbps": aggregate[
                    "available_bandwidth_mbps"
                ],
            }
        )
        if active_faults:
            fault_events = [
                event for event in active_faults.values() if event.path_id == path.id
            ]
            state = STATE_DOWN
            source = "fault_event"
            event_ids = [event.id for event in sorted(fault_events, key=lambda e: (e.time, e.id))]
            reason = [
                {
                    "kind": "active_fault_event",
                    "event_ids": event_ids,
                    "message": "链路存在尚未恢复的故障事件",
                }
            ]
        else:
            state = sample_state
            source = "sample" if aggregate is not None else "none"
            event_ids = [event.id for event in at_time]
            if at_time and state != STATE_UNKNOWN:
                source = "sample_after_event"
            reason = (
                []
                if aggregate is None
                else classification_reasons(aggregate, path.thresholds, state)
            )

        entry = {
            "time": round6(time_float),
            "state": state,
            "sample_state": sample_state,
            "source": source,
            "metrics": metrics,
            "event_ids": event_ids,
            "reasons": reason,
        }
        trajectory.append(entry)
        if previous_state != state:
            trigger = None if aggregate is None else {
                "time": aggregate["time"],
                "latency_ms": aggregate["latency_ms"],
                "loss_pct": aggregate["loss_pct"],
                "available_bandwidth_mbps": aggregate[
                    "available_bandwidth_mbps"
                ],
                "sample_count": aggregate["sample_count"],
            }
            transitions.append(
                {
                    "time": round6(time_float),
                    "from_state": previous_state,
                    "to_state": state,
                    "source": source,
                    "trigger_sample": trigger,
                    "trigger_samples": (
                        [] if aggregate is None else aggregate["trigger_samples"]
                    ),
                    "trigger_event_ids": event_ids,
                    "reason": reason,
                }
            )
        previous_state = state
        previous_source = source

    path_event_records = [
        {
            "event_id": event.id,
            "time": round6(event.time),
            "type": event.kind,
            "reason": event.reason,
        }
        for event in sorted(path_events, key=lambda event: (event.time, event.id, event.index))
    ]
    return {
        "path_id": path.id,
        "source_station_id": path.source_station_id,
        "destination_station_id": path.destination_station_id,
        "operator_id": path.operator_id,
        "first_hop": path.first_hop,
        "access_type": path.access_type,
        "capacity_mbps": (
            None if path.capacity_mbps is None else round6(path.capacity_mbps)
        ),
        "thresholds": {key: round6(value) for key, value in path.thresholds.items()},
        "sample_trajectory": sample_trajectory,
        "sample_transitions": sample_transitions,
        "trajectory": trajectory,
        "transitions": transitions,
        "events": path_event_records,
    }


def build_health(project: NormalizedProject) -> dict[str, dict[str, Any]]:
    float_times = [float(value) for value in project.times]
    return {
        path_id: build_path_health(path, float_times, project.events)
        for path_id, path in sorted(project.paths.items())
    }


def snapshot_at(health: dict[str, Any], time_value: float) -> dict[str, Any]:
    """Return the effective health snapshot at a simulation time."""
    trajectory = health["trajectory"]
    if not trajectory:
        return {
            "time": clean_number(time_value),
            "state": STATE_UNKNOWN,
            "metrics": None,
            "source": "none",
            "event_ids": [],
        }
    # The trajectory is indexed by the same ordered simulation times.  A linear
    # lookup is avoided by callers passing a cursor; this bisect keeps the public
    # helper deterministic for ad-hoc access.
    times = [float(entry["time"]) for entry in trajectory]
    index = bisect.bisect_right(times, float(time_value)) - 1
    if index < 0:
        return trajectory[0] | {"state": STATE_UNKNOWN, "metrics": None}
    return trajectory[index]


def state_counts(health: dict[str, Any]) -> dict[str, int]:
    counts = {
        STATE_AVAILABLE: 0,
        STATE_DEGRADED: 0,
        STATE_DOWN: 0,
        STATE_UNKNOWN: 0,
    }
    for entry in health["trajectory"]:
        counts[entry["state"]] = counts.get(entry["state"], 0) + 1
    return counts
