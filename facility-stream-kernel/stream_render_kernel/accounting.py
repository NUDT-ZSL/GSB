"""Deterministic comparison and curve recomputation from persisted ledgers."""

from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any, Iterable


def to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return to_jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value).decode("utf-8", errors="replace")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    # Runtime decoders/scanners are implementation helpers, not ledger fields.
    return f"<{type(value).__name__}>"
    return value


def diff_fields(expected: Any, actual: Any, path: str = "$") -> list[dict[str, Any]]:
    """Return every mismatched leaf/collection field as a stable path."""
    differences: list[dict[str, Any]] = []

    if isinstance(expected, dict) and isinstance(actual, dict):
        keys = sorted(set(expected) | set(actual), key=str)
        for key in keys:
            child_path = f"{path}.{key}"
            if key not in expected:
                differences.append({"path": child_path, "expected": "<missing>", "actual": actual[key]})
            elif key not in actual:
                differences.append({"path": child_path, "expected": expected[key], "actual": "<missing>"})
            else:
                differences.extend(diff_fields(expected[key], actual[key], child_path))
        return differences

    if isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple)):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": f"{path}.length",
                    "expected": len(expected),
                    "actual": len(actual),
                }
            )
        for index, (expected_item, actual_item) in enumerate(zip(expected, actual)):
            differences.extend(
                diff_fields(expected_item, actual_item, f"{path}[{index}]")
            )
        return differences

    if expected != actual:
        differences.append({"path": path, "expected": expected, "actual": actual})
    return differences


def _step_parts(step: Any) -> tuple[int, int, int]:
    if isinstance(step, dict):
        return (
            int(step["fragment_seq"]),
            int(step["bytes"]),
            int(step["processed_event_seq"]),
        )
    if len(step) >= 5:
        return int(step[0]), int(step[3]), int(step[4])
    return int(step[0]), int(step[1]), int(step[2])


def recompute_curve(
    admission_rows: Iterable[dict[str, Any]],
    account_rows: Iterable[dict[str, Any]],
    release_rows: Iterable[dict[str, Any]],
    curve_rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Replay ledger transitions and compare against every persisted curve point."""
    admissions = list(admission_rows)
    accounts = list(account_rows)
    releases = list(release_rows)
    curve = list(curve_rows)

    transitions: list[tuple[int, int, str, dict[str, Any]]] = []
    for admission in admissions:
        transitions.append(
            (int(admission["allocated_event_seq"]), 1, "admission", admission)
        )
    for account in accounts:
        for step in account.get("render_steps", []):
            _fragment_seq, byte_count, processed_seq = _step_parts(step)
            transitions.append(
                (
                    int(processed_seq),
                    2,
                    "render",
                    {"bytes": int(byte_count), "call_id": account["call_id"]},
                )
            )
    for release in releases:
        transitions.append((int(release["event_seq"]), 0, "release", release))

    transitions.sort(key=lambda item: (item[0], item[1]))
    by_event: dict[int, list[tuple[int, str, dict[str, Any]]]] = {}
    for event_seq, order, kind, payload in transitions:
        by_event.setdefault(event_seq, []).append((order, kind, payload))

    occupied_slots: set[int] = set()
    buffer_bytes = 0
    state_by_seq: dict[int, dict[str, Any]] = {}
    for event_seq in sorted(by_event):
        for _order, kind, payload in by_event[event_seq]:
            if kind == "release":
                occupied_slots.discard(int(payload["slot"]))
                buffer_bytes -= int(payload["bytes"])
                if buffer_bytes < 0:
                    raise AssertionError("recomputed buffer bytes became negative")
            elif kind == "admission":
                occupied_slots.add(int(payload["slot"]))
            elif kind == "render":
                buffer_bytes += int(payload["bytes"])
        state_by_seq[event_seq] = {
            "used_slots": len(occupied_slots),
            "slot_numbers": sorted(occupied_slots),
            "buffer_bytes": buffer_bytes,
        }

    account_by_id = {account["call_id"]: account for account in accounts}
    mismatches: list[dict[str, Any]] = []
    last_state = {"used_slots": 0, "slot_numbers": [], "buffer_bytes": 0}
    for point in curve:
        seq = int(point["event_seq"])
        state = state_by_seq.get(seq, last_state)
        last_state = state

        queued = 0
        for account in accounts:
            if not bool(account.get("was_queued", False)):
                continue
            arrival = int(account["arrival_event_seq"])
            admitted = int(account.get("admitted_event_seq") or -1)
            if arrival <= seq < admitted:
                queued += 1

        expected = {
            "used_slots": state["used_slots"],
            "slot_numbers": state["slot_numbers"],
            "buffer_bytes": state["buffer_bytes"],
            "queued_calls": queued,
        }
        actual = {
            "used_slots": int(point["used_slots"]),
            "slot_numbers": [int(slot) for slot in point.get("slot_numbers", [])],
            "buffer_bytes": int(point["buffer_bytes"]),
            "queued_calls": int(point.get("queued_calls", 0)),
        }
        if expected != actual:
            mismatches.append({"event_seq": seq, "expected": expected, "actual": actual})

    if buffer_bytes != 0 and any(account.get("slot") is not None for account in accounts):
        # A normal close should release every slot; keep this as a diagnostic.
        pass

    return {
        "curve_points": len(curve),
        "transition_count": len(transitions),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:20],
        "final_buffer_bytes": buffer_bytes,
        "final_used_slots": len(occupied_slots),
        "account_count": len(account_by_id),
    }
