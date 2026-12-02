from __future__ import annotations

from typing import Any

from .canonical import byte_max, byte_sum
from .model import CaseInput
from .validation import topological_order


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> bool:
    checks.append({"name": name, "passed": bool(ok), "detail": detail})
    return bool(ok)


def _shard_duration(size_bytes: int, rate: int) -> int:
    return max(1, (size_bytes + rate - 1) // rate)


def replay_expected_used(case: CaseInput, result: dict[str, Any], time: int) -> tuple[int, list[str]]:
    """Reconstruct ledger occupancy at one logical time from recorded intervals."""
    lease = case.lease
    used = lease.old_version_bytes if lease.accounting_scope == "full_gpu" else 0

    release_released = byte_sum(event.bytes for event in lease.release_events if event.time <= time)
    used += max(0, lease.preexisting_transient_bytes - release_released)

    resident_shards: set[str] = set()
    for record in result["schedule"]["shard_events"]:
        sid = record["shard_id"]
        size = int(record["size_bytes"])
        for attempt in record.get("attempt_history", []):
            start = attempt.get("start_time")
            finish = attempt.get("finish_time")
            status = attempt.get("status")
            if start is None or finish is None:
                continue
            if status == "ready":
                if start <= time:
                    used += size
                    resident_shards.add(sid)
            elif status in ("load_failed", "verify_failed"):
                if start <= time < finish:
                    used += size
                    resident_shards.add(sid)
            elif status == "loading":
                if start <= time < finish:
                    used += size
                    resident_shards.add(sid)

    for batch in result["batches"]:
        start = batch.get("start_time")
        finish = batch.get("finish_time")
        workspace = int(batch.get("workspace_bytes", 0))
        if start is not None and finish is not None and start <= time < finish:
            used += workspace

    return used, sorted(resident_shards)


def verify_result(case: CaseInput, result: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    mismatches: list[str] = []

    def expect(name: str, ok: bool, detail: str = "") -> None:
        if not _check(checks, name, ok, detail):
            mismatches.append(f"{name}: {detail}")

    expected_order = topological_order(case.shards)
    actual_order = result["schedule"].get("topological_order", [])
    expect("topological-order-unique-rule", actual_order == expected_order, f"expected={expected_order} actual={actual_order}")

    started_first: list[str] = []
    for event in result["schedule"]["timeline"]:
        if event.get("event_type") == "SHARD_STARTED" and event.get("shard_id") not in started_first:
            started_first.append(event["shard_id"])
    prefix_ok = started_first == expected_order[: len(started_first)]
    expect("shard-start-order-is-topological-prefix", prefix_ok, f"started={started_first}")

    shard_by_id = {item["shard_id"]: item for item in result["schedule"]["shard_events"]}
    for shard in case.shards:
        record = shard_by_id.get(shard.shard_id)
        expect(
            f"shard-record-{shard.shard_id}",
            record is not None and record["size_bytes"] == shard.size_bytes and record["dependencies"] == list(shard.dependencies),
            "分片清单字段未原样进入运行记录",
        )
        if record is None:
            continue
        expected_duration = _shard_duration(shard.size_bytes, case.lease.load_bytes_per_tick)
        for attempt in record.get("attempt_history", []):
            start = attempt.get("start_time")
            finish = attempt.get("finish_time")
            if start is not None and finish is not None:
                expect(
                    f"shard-duration-{shard.shard_id}-attempt-{attempt.get('attempt')}",
                    finish - start == expected_duration,
                    f"start={start} finish={finish} expected_duration={expected_duration}",
                )
        first_start = min(
            (a["start_time"] for a in record.get("attempt_history", []) if a.get("start_time") is not None),
            default=None,
        )
        if first_start is not None:
            for dep in shard.dependencies:
                dep_record = shard_by_id.get(dep)
                dep_finish = dep_record.get("finish_time") if dep_record else None
                expect(
                    f"dependency-before-start-{shard.shard_id}<-{dep}",
                    dep_finish is not None and dep_finish <= first_start,
                    f"dep_finish={dep_finish} shard_first_start={first_start}",
                )

    snapshots = result["memory_ledger"].get("snapshots", [])
    replay_peak = 0
    for snapshot in snapshots:
        time = int(snapshot["time"])
        expected_used, expected_shards = replay_expected_used(case, result, time)
        replay_peak = max(replay_peak, expected_used)
        expect(
            f"ledger-used-at-t{time}",
            expected_used == int(snapshot["used_bytes"]),
            f"replay={expected_used} ledger={snapshot['used_bytes']}",
        )
        expect(
            f"ledger-resident-shards-at-t{time}",
            expected_shards == list(snapshot["resident_shard_ids"]),
            f"replay={expected_shards} ledger={snapshot['resident_shard_ids']}",
        )
        expected_free = int(snapshot["capacity_bytes"]) - expected_used
        expect(
            f"ledger-free-at-t{time}",
            expected_free == int(snapshot["free_bytes"]),
            f"replay_free={expected_free} ledger_free={snapshot['free_bytes']}",
        )
        expect(
            f"ledger-peak-monotonic-at-t{time}",
            int(snapshot["peak_bytes"]) >= expected_used,
            f"peak={snapshot['peak_bytes']} used={expected_used}",
        )

    expect(
        "ledger-final-peak-recompute",
        replay_peak == int(result["memory_ledger"]["peak_bytes"]),
        f"replay_peak={replay_peak} reported_peak={result['memory_ledger']['peak_bytes']}",
    )
    numpy_peak = byte_max((int(s["used_bytes"]) for s in snapshots), default=0)
    expect("numpy-ledger-peak-audit", numpy_peak == int(result["memory_ledger"]["peak_bytes"]), f"numpy_peak={numpy_peak}")

    batches = result.get("batches", [])
    expect("batch-count-preserved", len(batches) == len(case.requests), f"batches={len(batches)} input={len(case.requests)}")
    batch_ids = [batch["batch_id"] for batch in batches]
    expect("batch-ids-unique", len(batch_ids) == len(set(batch_ids)), f"ids={batch_ids}")

    switches = result.get("version_events", [])
    switch_time = int(switches[0]["time"]) if switches else None
    if switches:
        expect("single-atomic-switch-record", len(switches) == 1 and switches[0].get("atomic") is True, f"events={len(switches)}")
        last_ready_finish = max(
            int(record["finish_time"])
            for record in result["schedule"]["shard_events"]
            if record["status"] == "ready" and record.get("finish_time") is not None
        )
        expect("switch-after-all-shards-ready", switch_time == last_ready_finish, f"switch={switch_time} last_ready={last_ready_finish}")

    old_version_id = case.lease.old_version_id
    new_version_id = case.new_version_id
    for batch in batches:
        arrival = int(batch["arrival_time"])
        if switch_time is None:
            expected_version = old_version_id
        else:
            expected_version = old_version_id if arrival <= switch_time else new_version_id
        actual_version = batch.get("used_version_id")
        expect(
            f"batch-version-{batch['batch_id']}",
            actual_version == expected_version and batch.get("version_attribution_count") == 1,
            f"arrival={arrival} switch={switch_time} expected={expected_version} actual={actual_version}",
        )
        if batch.get("start_time") is not None and batch.get("finish_time") is not None:
            latency = int(batch["finish_time"]) - int(batch["arrival_time"])
            expect(
                f"batch-latency-{batch['batch_id']}",
                latency == int(batch["latency_ticks"]),
                f"latency={latency} max={batch['max_latency_ticks']} met={batch['deadline_met']}",
            )
            expect(
                f"batch-deadline-flag-{batch['batch_id']}",
                bool(batch["deadline_met"]) == (latency <= int(batch["max_latency_ticks"])),
                f"latency={latency} max={batch['max_latency_ticks']} met={batch['deadline_met']}",
            )
            expected_warning = latency > int(batch["max_latency_ticks"])
            expect(f"batch-warning-flag-{batch['batch_id']}", bool(batch.get("starvation_warning")) == expected_warning, "")

    timeline_versions: dict[str, set[str]] = {}
    for event in result["schedule"]["timeline"]:
        if event.get("event_type") in ("BATCH_STARTED", "BATCH_COMPLETED") and event.get("version_id"):
            timeline_versions.setdefault(event["batch_id"], set()).add(event["version_id"])
    for batch_id, versions in timeline_versions.items():
        expect(f"no-two-versions-in-flight-{batch_id}", len(versions) == 1, f"versions={sorted(versions)}")

    for block in result.get("block_points", []):
        if block.get("kind") == "SHARD_MEMORY_INSUFFICIENT":
            required = int(block["required_bytes"])
            free = int(block["current_free_bytes"])
            expect(
                f"shard-block-math-{block.get('shard_id')}",
                int(block["deficit_bytes"]) == max(0, required - free),
                f"required={required} free={free} deficit={block['deficit_bytes']}",
            )
            if block.get("status") == "WAITING_RELEASE" and not block.get("resumed_time"):
                expect("unresolved-block-has-no-switch", not switches, "block remains but pointer switched")
                expect("unresolved-block-status", result["status"] == "BLOCKED_MEMORY", f"status={result['status']}")
        elif block.get("kind") == "ATOMIC_PUBLISH_COEXISTENCE_BLOCKED":
            expect("shadow-ready-publish-block-status", result["status"] == "PUBLISH_BLOCKED_SHADOW_READY", result["status"])
            expect("publish-block-no-pointer", not switches and result["version_events"] == [], "pointer event exists")
            expect(
                "publish-block-shortfall-math",
                int(block["shortfall_bytes"]) == int(block["required_coexistence_bytes"]) - int(block["lease_capacity_bytes"]),
                str(block),
            )

    for rollback in result.get("rollback_records", []):
        ready = rollback["fallback_point"]["ready_shard_ids"]
        invalid = rollback["invalidated_shard_ids"]
        expect(f"rollback-ready-sorted-{rollback['rollback_id']}", ready == sorted(ready), str(ready))
        expect(f"rollback-invalid-not-ready-{rollback['rollback_id']}", all(sid not in ready for sid in invalid), "")
        plan = result.get("recovery_plan") or {}
        expect(
            f"replan-preserves-ready-{rollback['rollback_id']}",
            all(sid not in plan.get("replan_order", []) for sid in ready),
            f"ready={ready} replan={plan.get('replan_order')}",
        )
        expect(
            f"replan-includes-invalid-{rollback['rollback_id']}",
            all(sid in plan.get("replan_order", []) for sid in invalid),
            f"invalid={invalid} replan={plan.get('replan_order')}",
        )

    warning_batches = {item["batch_id"] for item in result.get("starvation_warnings", [])}
    flagged = {batch["batch_id"] for batch in batches if batch.get("starvation_warning")}
    expect("starvation-warning-list-matches-batches", warning_batches == flagged, f"warnings={warning_batches} flagged={flagged}")

    return {
        "passed": not mismatches,
        "simulator": "independent-interval-replay-reference/v1",
        "check_count": len(checks),
        "passed_check_count": sum(1 for item in checks if item["passed"]),
        "recomputed_peak_bytes": replay_peak,
        "recomputed_snapshot_count": len(snapshots),
        "checks": checks,
        "mismatches": mismatches,
    }


def build_tick_ledger(case: CaseInput, result: dict[str, Any], max_ticks: int = 20000) -> dict[str, Any]:
    """Expand interval replay to one row per integer logical tick."""
    time_points = [int(snapshot["time"]) for snapshot in result["memory_ledger"].get("snapshots", [])]
    for batch in result.get("batches", []):
        if batch.get("finish_time") is not None:
            time_points.append(int(batch["finish_time"]))
    for record in result.get("schedule", {}).get("shard_events", []):
        if record.get("finish_time") is not None:
            time_points.append(int(record["finish_time"]))
        for attempt in record.get("attempt_history", []):
            if attempt.get("finish_time") is not None:
                time_points.append(int(attempt["finish_time"]))

    end_time = max(time_points, default=0)
    capacity = int(case.lease.capacity_bytes)
    if end_time > max_ticks:
        return {
            "included": False,
            "time_unit": "tick",
            "end_time": end_time,
            "reason": f"horizon {end_time} exceeds deterministic tick expansion guard {max_ticks}; event ledger remains authoritative",
            "snapshots": [],
        }

    rows: list[dict[str, Any]] = []
    peak = 0
    for current_time in range(end_time + 1):
        used, resident_shards = replay_expected_used(case, result, current_time)
        peak = max(peak, used)
        rows.append(
            {
                "time": current_time,
                "used_bytes": used,
                "free_bytes": capacity - used,
                "resident_shard_ids": resident_shards,
                "peak_bytes": peak,
            }
        )
    return {
        "included": True,
        "time_unit": "tick",
        "start_time": 0,
        "end_time": end_time,
        "peak_bytes": peak,
        "snapshot_count": len(rows),
        "snapshots": rows,
    }
