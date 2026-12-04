"""Independent reference reassembler (oracle).

This module is deliberately implemented as a self-contained, straightforward
timeline simulation. It does **not** import :mod:`rescue.kernel` or
:mod:`rescue.storage`; it reads the same fixed-seed send records and network
event trace and re-derives, from the documented protocol semantics:

* the expected delivery sequence,
* the duplicate arrival set / count and per-event records,
* the out-of-order count and records,
* the unrecoverable sequence set and timeout reports,
* the total retransmit-request (timeout-firing) count and the exact timeout
  event timeline.

The comparator in :mod:`rescue.compare` checks the main kernel report against
this report field by field and reports the differing sequence numbers and
difference types.
"""
from __future__ import annotations

from typing import Any

from . import REPORT_VERSION


def run_reference(
    cfg: dict[str, Any],
    send_records: list[dict[str, Any]],
    events: list[dict[str, Any]],
    input_diagnostics: list[dict[str, Any]] | None = None,
    trace_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Recompute the expected session outcome. Pure function, no database."""
    if not send_records:
        raise ValueError("reference requires send records")

    window_w = int(cfg["window_w"])
    rto_ms = int(cfg["timeout_ms"])
    max_timeouts = int(cfg["max_timeouts"])
    start_seq = int(send_records[0]["seq"])
    end_seq = int(send_records[-1]["seq"])
    total_sent = len(send_records)
    session_id = str(cfg.get("session_id", "unknown-session"))
    send_ts_by_seq = {
        int(row["seq"]): int(row.get("send_ts_ms", 0)) for row in send_records
    }

    # Deterministic arrival order: timestamp then generator event id.
    ordered_events = sorted(
        events,
        key=lambda event: (int(event["arrival_ts_ms"]), int(event.get("event_id", 0))),
    )

    expected = start_seq
    clock_ms = 0

    delivered: list[int] = []
    delivered_set: set[int] = set()
    buffered: dict[int, dict[str, Any]] = {}
    # hole state: seq -> {created_at_ms, deadline_ms, timeout_count, last_timeout_ms}
    holes: dict[int, dict[str, Any]] = {}
    requests: dict[int, dict[str, Any]] = {}
    unrecoverable: dict[int, dict[str, Any]] = {}

    duplicate_arrivals: list[dict[str, Any]] = []
    ooo_events: list[dict[str, Any]] = []
    timeout_events: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    counters = {
        "dup_count": 0,
        "ooo_count": 0,
        "retrans_request_total": 0,
        "beyond_window": 0,
        "late_unrecoverable": 0,
        "out_of_range": 0,
    }

    def add_diag(kind: str, seq: int | None, at_ms: int | None, detail: str) -> None:
        diagnostics.append({"kind": kind, "seq": seq, "at_ms": at_ms, "detail": detail})

    def append_delivery(seq: int, payload_hex: str, at_ms: int) -> None:
        delivered.append(seq)
        delivered_set.add(seq)
        # payload is intentionally not needed by the oracle comparison but is
        # kept in the closure for symmetry / debugging.
        _ = payload_hex

    def reconcile(at_ms: int) -> None:
        if expected > end_seq:
            return
        top = min(expected + window_w - 1, end_seq)
        for seq in range(expected, top + 1):
            if seq in delivered_set or seq in buffered or seq in unrecoverable or seq in holes:
                continue
            holes[seq] = {
                "created_at_ms": at_ms,
                "deadline_ms": max(at_ms, send_ts_by_seq.get(seq, at_ms)) + rto_ms,
                "timeout_count": 0,
                "last_timeout_ms": None,
            }

    def pump(at_ms: int) -> None:
        nonlocal expected
        while True:
            current = expected
            if current > end_seq:
                break
            if current in delivered_set:
                expected = current + 1
            elif current in unrecoverable:
                expected = current + 1
            elif current in buffered:
                item = buffered.pop(current)
                append_delivery(current, item["payload_hex"], at_ms)
                expected = current + 1
            else:
                break
        reconcile(at_ms)

    # Initial window: every slot is a hole with the preset RTO timer.
    reconcile(0)

    def fire_timeout(seq: int) -> None:
        hole = holes[seq]
        fire_at = int(hole["deadline_ms"])
        hole["timeout_count"] = int(hole["timeout_count"]) + 1
        hole["last_timeout_ms"] = fire_at
        count = int(hole["timeout_count"])

        counters["retrans_request_total"] += 1
        timeout_events.append(
            {"seq": seq, "fired_at_ms": fire_at, "timeout_count": count}
        )

        if count >= max_timeouts:
            del holes[seq]
            requests.pop(seq, None)
            unrecoverable[seq] = {
                "seq": seq,
                "last_timeout_ms": fire_at,
                "timeout_count": count,
                "reported_at_ms": fire_at,
            }
            add_diag(
                "unrecoverable",
                seq,
                fire_at,
                f"seq {seq} reached max_timeouts={max_timeouts} "
                f"(count={count}); marked unrecoverable and skipped",
            )
            pump(fire_at)
            return

        hole["deadline_ms"] = fire_at + rto_ms
        requests[seq] = {
            "seq": seq,
            "generated_at_ms": fire_at,
            "timeout_count": count,
            "last_timeout_ms": fire_at,
        }

    def advance_to(now_ms: int) -> None:
        nonlocal clock_ms
        while True:
            due = [seq for seq, hole in holes.items() if int(hole["deadline_ms"]) <= now_ms]
            if not due:
                break
            # Deterministic tie-break: earliest deadline, then smallest seq.
            seq = min(due, key=lambda candidate: (int(holes[candidate]["deadline_ms"]), candidate))
            fire_timeout(seq)
        clock_ms = now_ms

    def handle_event(event: dict[str, Any]) -> None:
        seq = int(event["seq"])
        arrival_ms = int(event["arrival_ts_ms"])
        payload_hex = str(event["payload_hex"])

        advance_to(arrival_ms)

        if seq < start_seq or seq > end_seq:
            counters["out_of_range"] += 1
            add_diag(
                "seq_out_of_range", seq, arrival_ms,
                f"arrived seq {seq} outside session range "
                f"[{start_seq}, {end_seq}]; datagram rejected",
            )
            return

        if seq in delivered_set:
            counters["dup_count"] += 1
            duplicate_arrivals.append(
                {"seq": seq, "arrived_at_ms": arrival_ms, "reason": "already_delivered"}
            )
            return

        if seq in unrecoverable:
            counters["late_unrecoverable"] += 1
            add_diag(
                "late_after_unrecoverable", seq, arrival_ms,
                f"seq {seq} arrived at {arrival_ms}ms after being declared "
                f"unrecoverable; window is not rolled back",
            )
            return

        if seq in buffered:
            counters["dup_count"] += 1
            duplicate_arrivals.append(
                {"seq": seq, "arrived_at_ms": arrival_ms, "reason": "already_buffered"}
            )
            return

        window_top = expected + window_w - 1
        if seq == expected:
            holes.pop(seq, None)
            requests.pop(seq, None)
            append_delivery(seq, payload_hex, arrival_ms)
            pump(arrival_ms)
        elif expected < seq <= window_top:
            buffered[seq] = {
                "payload_hex": payload_hex,
                "arrived_at_ms": arrival_ms,
                "event_id": event.get("event_id"),
            }
            holes.pop(seq, None)
            requests.pop(seq, None)
            counters["ooo_count"] += 1
            ooo_events.append(
                {
                    "seq": seq,
                    "arrived_at_ms": arrival_ms,
                    "expected_seq": expected,
                    "gap": seq - expected,
                }
            )
        elif seq < expected:
            counters["dup_count"] += 1
            duplicate_arrivals.append(
                {"seq": seq, "arrived_at_ms": arrival_ms, "reason": "past_window"}
            )
        else:
            counters["beyond_window"] += 1
            add_diag(
                "beyond_window", seq, arrival_ms,
                f"seq {seq} is beyond window top {window_top} "
                f"(expected={expected}, W={window_w}); datagram not cached",
            )

    for event in ordered_events:
        handle_event(event)

    # Drain all timers so every hole reaches delivery or unrecoverable.
    while holes:
        next_deadline = min(int(hole["deadline_ms"]) for hole in holes.values())
        advance_to(next_deadline)

    delivered_sorted = sorted(delivered)
    unrecoverable_sorted = sorted(unrecoverable)
    return {
        "report_version": REPORT_VERSION,
        "kernel": "reference",
        "status": "complete",
        "session_id": session_id,
        "seed": cfg.get("seed"),
        "parameters": {
            "window_w": window_w,
            "timeout_ms": rto_ms,
            "max_timeouts": max_timeouts,
            "loss_rate": cfg.get("loss_rate"),
            "reorder_depth": cfg.get("reorder_depth"),
            "dup_rate": cfg.get("dup_rate"),
        },
        "session_range": {
            "start_seq": start_seq,
            "end_seq": end_seq,
            "total_sent": total_sent,
        },
        "clock_ms": clock_ms,
        "final_expected_seq": expected,
        "trace_fingerprint": trace_fingerprint,
        "delivered_order": delivered,
        "delivered_sorted": delivered_sorted,
        "delivered_count": len(delivered),
        "completeness": round(len(delivered) / total_sent, 6) if total_sent else 0.0,
        "duplicate_count": counters["dup_count"],
        "duplicate_set": sorted({record["seq"] for record in duplicate_arrivals}),
        "duplicate_arrivals": duplicate_arrivals,
        "ooo_count": counters["ooo_count"],
        "ooo_events": ooo_events,
        "unrecoverable_count": len(unrecoverable),
        "unrecoverable_set": unrecoverable_sorted,
        "unrecoverable_records": [unrecoverable[seq] for seq in unrecoverable_sorted],
        "retrans_request_total": counters["retrans_request_total"],
        "pending_requests": sorted(requests.values(), key=lambda item: item["seq"]),
        "counters": dict(counters),
        "timeout_events": timeout_events,
        "diagnostics": diagnostics,
        "input_diagnostics": input_diagnostics or [],
    }
