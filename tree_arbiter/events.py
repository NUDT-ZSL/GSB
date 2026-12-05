from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import Event, EventType


class EventError(ValueError):
    pass


def parse_event(raw: dict[str, Any], index: int) -> Event:
    if "seq" not in raw:
        raise EventError(f"event[{index}] missing seq")
    seq = int(raw["seq"])
    if seq < 1:
        raise EventError(f"event seq must be one-based, got {seq}")
    time_value = raw.get("time_ms", raw.get("time"))
    if time_value is None:
        raise EventError(f"event seq={seq} missing time_ms")
    time_ms = int(time_value)
    raw_type = str(raw.get("type", raw.get("event_type", ""))).lower()
    try:
        event_type = EventType(raw_type)
    except ValueError as exc:
        raise EventError(f"event seq={seq} has unknown type {raw_type!r}") from exc
    session_id = str(raw.get("session_id", raw.get("session", "")))
    if not session_id:
        raise EventError(f"event seq={seq} missing session_id")
    terminal_id = raw.get("terminal_id", raw.get("terminal"))
    payload = raw.get("payload", {})
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise EventError(f"event seq={seq} payload must be an object")
    return Event(
        seq=seq,
        time_ms=time_ms,
        type=event_type,
        session_id=session_id,
        terminal_id=str(terminal_id) if terminal_id is not None else None,
        payload=dict(payload),
    )


def load_events(path: str | Path) -> list[Event]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    raw_events = payload["events"] if isinstance(payload, dict) and "events" in payload else payload
    if not isinstance(raw_events, list):
        raise EventError("event file must contain an events list")
    events = [parse_event(raw, index) for index, raw in enumerate(raw_events)]
    seqs = [event.seq for event in events]
    if len(set(seqs)) != len(seqs):
        raise EventError("event seq values must be unique")
    return sort_events(events)


def sort_events(events: list[Event]) -> list[Event]:
    return sorted(events, key=lambda event: event.sort_key)


def event_to_dict(event: Event) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "event_id": f"EVT-{event.seq:04d}",
        "time_ms": event.time_ms,
        "type": event.type.value,
        "session_id": event.session_id,
        "terminal_id": event.terminal_id,
        "payload": event.payload,
    }


def write_json_deterministic(path: str | Path, payload: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
