"""Strict event ingestion with E_EVENT rejection evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import ScenarioConfig
from .model import Event


REJECT_CODE = "E_EVENT"


def _reject(
    *,
    source_path: str,
    line_number: int,
    raw_line: str,
    reason: str,
    field: str | None = None,
    event_id: Any = None,
    topic: Any = None,
) -> dict[str, Any]:
    return {
        "code": REJECT_CODE,
        "reason": reason,
        "field": field,
        "event_id": event_id,
        "topic": topic,
        "source": {
            "path": source_path,
            "line": line_number,
            "raw": raw_line,
        },
    }


def load_events(
    events_path: str | Path, config: ScenarioConfig
) -> tuple[list[Event], list[dict[str, Any]]]:
    """Read accepted events and retain exact source evidence for rejects.

    Missing payload or an undeclared level is never defaulted.  Both become
    E_EVENT records that point to the original file, line and raw text.
    """

    path = Path(events_path)
    source_path = str(path)
    accepted: list[Event] = []
    rejected: list[dict[str, Any]] = []
    topic_map = config.topic_map
    seen_ids: set[str] = set()

    with path.open("r", encoding="utf-8") as handle:
        for line_number, raw_text in enumerate(handle, start=1):
            raw_line = raw_text.rstrip("\n")
            if not raw_line.strip():
                continue
            try:
                raw = json.loads(raw_line)
            except json.JSONDecodeError:
                rejected.append(
                    _reject(
                        source_path=source_path,
                        line_number=line_number,
                        raw_line=raw_line,
                        reason="invalid_json",
                    )
                )
                continue
            if not isinstance(raw, dict):
                rejected.append(
                    _reject(
                        source_path=source_path,
                        line_number=line_number,
                        raw_line=raw_line,
                        reason="not_an_object",
                    )
                )
                continue

            event_id = raw.get("event_id")
            topic = raw.get("topic")
            missing_or_invalid: tuple[str, str] | None = None
            if not isinstance(event_id, str) or not event_id:
                missing_or_invalid = ("event_id", "missing_or_invalid_event_id")
            elif event_id in seen_ids:
                missing_or_invalid = ("event_id", "duplicate_event_id")
            elif not isinstance(topic, str) or topic not in topic_map:
                missing_or_invalid = ("topic", "unknown_or_missing_topic")
            elif "payload_bytes" not in raw:
                missing_or_invalid = ("payload_bytes", "missing_payload_bytes")
            elif (
                isinstance(raw["payload_bytes"], bool)
                or not isinstance(raw["payload_bytes"], int)
                or raw["payload_bytes"] < 0
            ):
                missing_or_invalid = ("payload_bytes", "invalid_payload_bytes")
            elif "level" not in raw:
                missing_or_invalid = ("level", "missing_level")
            elif (
                not isinstance(raw["level"], str)
                or raw["level"] not in config.event_levels
            ):
                missing_or_invalid = ("level", "undeclared_level")
            elif "arrival_tick" not in raw:
                missing_or_invalid = ("arrival_tick", "missing_arrival_tick")
            elif (
                isinstance(raw["arrival_tick"], bool)
                or not isinstance(raw["arrival_tick"], int)
                or raw["arrival_tick"] < 0
            ):
                missing_or_invalid = ("arrival_tick", "invalid_arrival_tick")
            elif raw["arrival_tick"] >= config.horizon_ticks:
                missing_or_invalid = ("arrival_tick", "arrival_tick_outside_horizon")

            if missing_or_invalid is not None:
                field, reason = missing_or_invalid
                rejected.append(
                    _reject(
                        source_path=source_path,
                        line_number=line_number,
                        raw_line=raw_line,
                        reason=reason,
                        field=field,
                        event_id=event_id,
                        topic=topic,
                    )
                )
                continue

            seen_ids.add(event_id)
            accepted.append(
                Event(
                    event_id=event_id,
                    topic=topic,
                    level=raw["level"],
                    severity=config.event_levels[raw["level"]],
                    arrival_tick=raw["arrival_tick"],
                    payload_bytes=raw["payload_bytes"],
                    source_line=line_number,
                )
            )

    accepted.sort(key=lambda event: event.ordering_key)
    return accepted, rejected


def group_events_by_topic(events: list[Event]) -> dict[str, list[Event]]:
    grouped: dict[str, list[Event]] = {}
    for event in events:
        grouped.setdefault(event.topic, []).append(event)
    for stream in grouped.values():
        stream.sort(key=lambda event: event.ordering_key)
    return grouped

