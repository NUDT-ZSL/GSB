from __future__ import annotations

from typing import Any

from .config import LabConfig
from .models import DeviceSpec, EventRecord, KernelResult, ReplicaSpec


def recompute_utilization_from_events(
    events: list[dict[str, Any] | EventRecord],
    device: DeviceSpec,
    end_tick: int,
) -> list[dict[str, Any]]:
    """Rebuild the per-tick occupancy timeline only from ledger events."""

    def field(record: Any, name: str, default: Any = None) -> Any:
        if isinstance(record, EventRecord):
            if name == "type":
                return record.event_type
            if name in {"seq", "event_id", "tick", "device_id", "replica_id", "reason"}:
                return getattr(record, name)
            return record.payload.get(name, default)
        return record.get(name, default)

    live: dict[str, dict[str, Any]] = {}
    for record in sorted(events, key=lambda event: int(field(event, "seq", 0))):
        kind = field(record, "type")
        lease_id = field(record, "lease_id")
        if kind == "LEASE_GRANTED":
            live[lease_id] = {
                "lease_id": lease_id,
                "replica_id": field(record, "replica_id"),
                "start": int(field(record, "start_tick")),
                "end": int(field(record, "end_tick")),
                "slices": int(field(record, "time_slices")),
                "memory": int(field(record, "memory_mb")),
            }
        elif kind == "LEASE_RENEWED" and lease_id in live:
            live[lease_id]["end"] = int(field(record, "new_expected_end_tick"))
        elif kind in {"LEASE_COMPLETED", "LEASE_EVICTED"} and lease_id in live:
            live[lease_id]["end"] = min(
                int(field(record, "tick")), live[lease_id]["end"]
            )
            live[lease_id]["closed"] = True

    rows: list[dict[str, Any]] = []
    for tick in range(0, end_tick + 1):
        active = [
            item
            for item in live.values()
            if item["start"] <= tick < item["end"]
        ]
        slice_sum = sum(item["slices"] for item in active)
        memory_sum = sum(item["memory"] for item in active)
        rows.append(
            {
                "version": None,
                "device_id": device.device_id,
                "tick": tick,
                "time_slice_capacity": device.time_slice_capacity,
                "occupied_time_slices": slice_sum,
                "remaining_time_slices": device.time_slice_capacity - slice_sum,
                "time_slice_utilization": slice_sum
                / device.time_slice_capacity,
                "memory_capacity_mb": device.memory_capacity_mb,
                "occupied_memory_mb": memory_sum,
                "remaining_memory_mb": device.memory_capacity_mb - memory_sum,
                "memory_utilization": memory_sum
                / device.memory_capacity_mb,
                "active_leases": [item["lease_id"] for item in active],
                "active_replicas": [item["replica_id"] for item in active],
            }
        )
    return rows


def recompute_wait_ticks_from_events(
    events: list[dict[str, Any] | EventRecord],
    replicas: list[ReplicaSpec],
    end_tick: int,
) -> dict[str, dict[str, int]]:
    def field(record: Any, name: str, default: Any = None) -> Any:
        if isinstance(record, EventRecord):
            if name == "type":
                return record.event_type
            if name in {"seq", "event_id", "tick", "device_id", "replica_id", "reason"}:
                return getattr(record, name)
            return record.payload.get(name, default)
        return record.get(name, default)

    wait_starts: dict[str, int] = {}
    totals: dict[str, int] = {replica.replica_id: 0 for replica in replicas}
    maxima: dict[str, int] = {replica.replica_id: 0 for replica in replicas}
    for record in sorted(events, key=lambda event: int(field(event, "seq", 0))):
        kind = field(record, "type")
        replica_id = field(record, "replica_id")
        if replica_id not in totals:
            continue
        if kind == "REQUEST_ENQUEUED":
            wait_starts[replica_id] = int(field(record, "tick"))
        elif kind in {"LEASE_GRANTED", "REQUEUE_INSERTED"}:
            start = wait_starts.pop(replica_id, None)
            if start is not None:
                delta = max(0, int(field(record, "tick")) - start)
                totals[replica_id] += delta
                maxima[replica_id] = max(maxima[replica_id], delta)
            if kind == "REQUEUE_INSERTED":
                wait_starts[replica_id] = int(field(record, "tick"))
        elif kind == "LEASE_COMPLETED":
            wait_starts.pop(replica_id, None)
    for replica_id, start in wait_starts.items():
        delta = max(0, end_tick + 1 - start)
        totals[replica_id] += delta
        maxima[replica_id] = max(maxima[replica_id], delta)
    return {
        replica_id: {
            "total_wait_ticks": totals[replica_id],
            "max_wait_ticks": maxima[replica_id],
        }
        for replica_id in totals
    }


def find_idle_ranges(
    utilization: list[dict[str, Any]],
    ratio_threshold: float,
    minimum_ticks: int,
) -> list[dict[str, Any]]:
    ranges: list[dict[str, Any]] = []
    run_start: int | None = None
    for row in utilization:
        is_idle = row["time_slice_utilization"] < ratio_threshold
        if is_idle and run_start is None:
            run_start = int(row["tick"])
        if not is_idle and run_start is not None:
            run_end = int(row["tick"]) - 1
            if run_end - run_start + 1 >= minimum_ticks:
                ranges.append(
                    {
                        "device_id": row["device_id"],
                        "from_tick": run_start,
                        "to_tick": run_end,
                        "length_ticks": run_end - run_start + 1,
                        "average_time_slice_utilization": _average_util(
                            utilization, run_start, run_end
                        ),
                    }
                )
            run_start = None
    if run_start is not None:
        run_end = int(utilization[-1]["tick"]) if utilization else run_start
        if run_end - run_start + 1 >= minimum_ticks:
            ranges.append(
                {
                    "device_id": utilization[-1]["device_id"],
                    "from_tick": run_start,
                    "to_tick": run_end,
                    "length_ticks": run_end - run_start + 1,
                    "average_time_slice_utilization": _average_util(
                        utilization, run_start, run_end
                    ),
                }
            )
    return ranges


def _average_util(
    utilization: list[dict[str, Any]], start_tick: int, end_tick: int
) -> float:
    rows = [
        row
        for row in utilization
        if start_tick <= row["tick"] <= end_tick
    ]
    return (
        sum(row["time_slice_utilization"] for row in rows) / len(rows)
        if rows
        else 0.0
    )


def build_metrics_report(
    kernel_result: KernelResult,
    config: LabConfig,
    device: DeviceSpec,
    replicas: list[ReplicaSpec],
) -> dict[str, Any]:
    recomputed = recompute_utilization_from_events(
        kernel_result.events,
        device,
        kernel_result.simulation_end_tick,
    )
    wait = recompute_wait_ticks_from_events(
        kernel_result.events,
        replicas,
        kernel_result.simulation_end_tick,
    )
    recompute_matches = True
    mismatches: list[str] = []
    if len(recomputed) != len(kernel_result.utilization):
        recompute_matches = False
        mismatches.append("utilization row count differs")
    else:
        for expected, actual in zip(kernel_result.utilization, recomputed):
            for key in (
                "tick",
                "occupied_time_slices",
                "remaining_time_slices",
                "occupied_memory_mb",
                "active_leases",
            ):
                if expected.get(key) != actual.get(key):
                    recompute_matches = False
                    mismatches.append(
                        f"tick {actual['tick']} field {key} differs"
                    )
                    break
            if not recompute_matches:
                break

    kernel_wait = {
        row["replica_id"]: row["total_wait_ticks"]
        for row in kernel_result.summary.get("replicas", [])
    }
    wait_recompute_matches = True
    for replica_id, stats in wait.items():
        if kernel_wait.get(replica_id) != stats["total_wait_ticks"]:
            wait_recompute_matches = False
            mismatches.append(
                f"replica {replica_id} total wait differs: kernel="
                f"{kernel_wait.get(replica_id)}, recomputed="
                f"{stats['total_wait_ticks']}"
            )
            break

    idle_ranges = find_idle_ranges(
        recomputed,
        config.idle_utilization_ratio,
        config.idle_min_consecutive_ticks,
    )
    backlog = []
    for replica in replicas:
        stats = wait[replica.replica_id]
        if stats["total_wait_ticks"] > config.backlog_wait_ticks:
            backlog.append(
                {
                    "replica_id": replica.replica_id,
                    "scanner_group": replica.scanner_group,
                    "total_wait_ticks": stats["total_wait_ticks"],
                    "max_continuous_wait_ticks": stats["max_wait_ticks"],
                    "threshold_ticks": config.backlog_wait_ticks,
                }
            )
    backlog.sort(key=lambda row: (-row["total_wait_ticks"], row["replica_id"]))

    return {
        "version": kernel_result.version,
        "device_id": device.device_id,
        "thresholds": {
            "idle_utilization_ratio": config.idle_utilization_ratio,
            "idle_min_consecutive_ticks": config.idle_min_consecutive_ticks,
            "backlog_wait_ticks": config.backlog_wait_ticks,
        },
        "long_idle_device_time_slices": idle_ranges,
        "long_backlog_replicas": backlog,
        "replica_wait_summary": wait,
        "recomputable_from_event_ledger": (
            recompute_matches and wait_recompute_matches
        ),
        "utilization_recompute_matches": recompute_matches,
        "wait_recompute_matches": wait_recompute_matches,
        "recompute_mismatches": mismatches,
        "utilization": kernel_result.utilization,
    }

