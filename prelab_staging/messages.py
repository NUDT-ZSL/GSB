"""Message stream parsing and normalization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class MessageError(ValueError):
    """Raised when the message stream is malformed."""


APPLICATION_TYPES = {"application", "request", "检验申请", "申请"}
COMPLETION_TYPES = {
    "completion",
    "reservation_completed",
    "reservation_filled",
    "fill",
    "预约补齐",
    "补齐",
}


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise MessageError(f"{field} must be a non-empty string")
    return value.strip()


def _optional_text(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MessageError(f"expected a string or null, got {value!r}")
    value = value.strip()
    return value or None


def _integer(value: Any, field: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool):
        raise MessageError(f"{field} must be an integer")
    try:
        converted = int(value)
    except (TypeError, ValueError) as exc:
        raise MessageError(f"{field} must be an integer, got {value!r}") from exc
    if converted != value and str(converted) != str(value).strip():
        raise MessageError(f"{field} must be an integer, got {value!r}")
    if converted < minimum:
        raise MessageError(f"{field} must be >= {minimum}, got {converted}")
    return converted


def normalize_message(raw: dict[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MessageError(f"message line {index} must be an object")
    event_id = _required_text(raw.get("event_id"), f"line {index}.event_id")
    raw_type = str(raw.get("type", "")).strip().lower()
    if raw_type in APPLICATION_TYPES:
        event_type = "APPLICATION"
    elif raw_type in COMPLETION_TYPES:
        event_type = "COMPLETION"
    else:
        raise MessageError(
            f"line {index} ({event_id}) has unknown type {raw.get('type')!r}"
        )
    logical_time = _integer(
        raw.get("logical_time"), f"line {index}.logical_time"
    )
    sequence = _integer(raw.get("sequence"), f"line {index}.sequence")

    if event_type == "APPLICATION":
        application_no = _required_text(
            raw.get("application_no"),
            f"line {index}.application_no",
        )
        message_key = _optional_text(raw.get("message_key")) or application_no
        department = _required_text(
            raw.get("department"), f"line {index}.department"
        )
        patient_card = _required_text(
            raw.get("patient_card"), f"line {index}.patient_card"
        )
        test_item = _required_text(
            raw.get("test_item"), f"line {index}.test_item"
        )
        reservation_no = _optional_text(raw.get("reservation_no"))
        return {
            "event_id": event_id,
            "type": event_type,
            "logical_time": logical_time,
            "sequence": sequence,
            "message_key": message_key,
            "application_no": application_no,
            "patient_card": patient_card,
            "test_item": test_item,
            "department": department,
            "reservation_no": reservation_no,
            "reservation_present": reservation_no is not None,
            "reservation_missing": reservation_no is None,
            "raw": raw,
        }

    message_key = _required_text(
        raw.get("message_key"), f"line {index}.message_key"
    )
    reservation_no = _required_text(
        raw.get("reservation_no"),
        f"line {index}.reservation_no",
    )
    return {
        "event_id": event_id,
        "type": event_type,
        "logical_time": logical_time,
        "sequence": sequence,
        "message_key": message_key,
        "application_no": _optional_text(raw.get("application_no")),
        "patient_card": _optional_text(raw.get("patient_card")),
        "test_item": _optional_text(raw.get("test_item")),
        "department": _optional_text(raw.get("department")),
        "reservation_no": reservation_no,
        "reservation_present": True,
        "reservation_missing": False,
        "raw": raw,
    }


def normalize_messages(raw_messages: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(raw_messages, list) or not raw_messages:
        raise MessageError("message stream must contain at least one event")
    events = [
        normalize_message(raw_message, index)
        for index, raw_message in enumerate(raw_messages)
    ]
    event_ids: set[str] = set()
    application_keys: set[str] = set()
    application_numbers: set[str] = set()
    for event in events:
        event_id = event["event_id"]
        if event_id in event_ids:
            raise MessageError(f"duplicate event_id {event_id!r}")
        event_ids.add(event_id)
        if event["type"] == "APPLICATION":
            key = event["message_key"]
            if key in application_keys:
                raise MessageError(f"duplicate application message_key {key!r}")
            application_keys.add(key)
            application_no = event["application_no"]
            if application_no in application_numbers:
                raise MessageError(
                    f"duplicate application_no {application_no!r}"
                )
            application_numbers.add(application_no)

    events.sort(
        key=lambda event: (
            event["logical_time"],
            event["sequence"],
            event["event_id"],
        )
    )
    for arrival_index, event in enumerate(events, start=1):
        event["arrival_index"] = arrival_index
    return {
        "schema_version": 1,
        "logical_time_unit": "SECOND",
        "events": events,
        "application_count": sum(
            event["type"] == "APPLICATION" for event in events
        ),
        "completion_count": sum(
            event["type"] == "COMPLETION" for event in events
        ),
    }


def load_message_file(path: str) -> dict[str, Any]:
    messages: list[dict[str, Any]] = []
    try:
        with Path(path).open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise MessageError(
                        f"invalid JSON at {path}:{line_number}: {exc}"
                    ) from exc
                if not isinstance(value, dict):
                    raise MessageError(
                        f"{path}:{line_number} must contain a JSON object"
                    )
                messages.append(value)
    except OSError as exc:
        raise MessageError(f"cannot read message file {path!r}: {exc}") from exc
    return normalize_messages(messages)
