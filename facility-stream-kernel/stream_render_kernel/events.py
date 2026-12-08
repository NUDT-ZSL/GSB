"""Immutable streaming tool-call event protocol.

The kernel accepts three event kinds:

* ``fragment``: one edge-to-edge tool-name / argument / finish fragment;
* ``cancel``: an orchestration-side revocation for one call.

Payloads are raw UTF-8 bytes so that a generator may deliberately cut a
multi-byte Chinese character across two fragment boundaries.  Text producers
can also pass ``str``; the kernel normalizes it to UTF-8 bytes.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, fields
from enum import Enum
from typing import Any


class EventType(str, Enum):
    FRAGMENT = "fragment"
    CANCEL = "cancel"


class Stage(str, Enum):
    TOOL_NAME = "tool_name"
    ARGUMENTS = "arguments"
    FINISH = "finish"


class CancelCategory(str, Enum):
    TOOL_NAME_MIDDLE = "tool_name_middle"
    ARGUMENTS_MIDDLE = "arguments_middle"
    NESTED_ARGUMENTS_MIDDLE = "nested_arguments_middle"
    AFTER_FINISH = "after_finish"
    QUEUED_CANCELLED = "queued_cancelled"
    UNKNOWN = "unknown"


def normalize_payload(payload: bytes | str | bytearray | memoryview) -> bytes:
    if isinstance(payload, str):
        return payload.encode("utf-8")
    if isinstance(payload, (bytearray, memoryview)):
        return bytes(payload)
    if isinstance(payload, bytes):
        return payload
    raise TypeError(f"unsupported fragment payload type: {type(payload)!r}")


@dataclass(frozen=True, slots=True)
class FragmentEvent:
    event_seq: int
    fragment_seq: int
    call_id: str
    call_fragment_index: int
    stage: str
    payload: bytes
    strategy: str = "char"
    cut_offset: int | None = None

    def __post_init__(self) -> None:
        if isinstance(self.payload, str):
            object.__setattr__(self, "payload", self.payload.encode("utf-8"))
        elif isinstance(self.payload, (bytearray, memoryview)):
            object.__setattr__(self, "payload", bytes(self.payload))
        elif not isinstance(self.payload, bytes):
            raise TypeError(f"unsupported fragment payload type: {type(self.payload)!r}")

    @property
    def is_finish(self) -> bool:
        return self.stage == Stage.FINISH.value


@dataclass(frozen=True, slots=True)
class CancelEvent:
    event_seq: int
    cancel_seq: int
    call_id: str
    reason: str = "resident_revoke"


Event = FragmentEvent | CancelEvent


def event_to_dict(event: Event) -> dict[str, Any]:
    if isinstance(event, FragmentEvent):
        return {
            "type": EventType.FRAGMENT.value,
            "event_seq": event.event_seq,
            "fragment_seq": event.fragment_seq,
            "call_id": event.call_id,
            "call_fragment_index": event.call_fragment_index,
            "stage": event.stage,
            "payload_b64": base64.b64encode(event.payload).decode("ascii"),
            "payload_utf8": event.payload.decode("utf-8", errors="replace"),
            "strategy": event.strategy,
            "cut_offset": event.cut_offset,
        }
    return {
        "type": EventType.CANCEL.value,
        "event_seq": event.event_seq,
        "cancel_seq": event.cancel_seq,
        "call_id": event.call_id,
        "reason": event.reason,
    }


def event_from_dict(row: dict[str, Any]) -> Event:
    kind = row.get("type")
    if kind == EventType.FRAGMENT.value:
        if "payload_b64" in row and row["payload_b64"] is not None:
            payload = base64.b64decode(row["payload_b64"].encode("ascii"))
        else:
            payload = str(row.get("payload_utf8", "")).encode("utf-8")
        return FragmentEvent(
            event_seq=int(row["event_seq"]),
            fragment_seq=int(row["fragment_seq"]),
            call_id=str(row["call_id"]),
            call_fragment_index=int(row["call_fragment_index"]),
            stage=str(row["stage"]),
            payload=payload,
            strategy=str(row.get("strategy", "char")),
            cut_offset=None if row.get("cut_offset") is None else int(row["cut_offset"]),
        )
    if kind == EventType.CANCEL.value:
        return CancelEvent(
            event_seq=int(row["event_seq"]),
            cancel_seq=int(row["cancel_seq"]),
            call_id=str(row["call_id"]),
            reason=str(row.get("reason", "resident_revoke")),
        )
    raise ValueError(f"unknown event type: {kind!r}")


def dataclass_field_names(cls: type) -> tuple[str, ...]:
    return tuple(field.name for field in fields(cls))
