"""Shared data structures for the inspection kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Device:
    device_key: str
    name: str
    retention_seconds: int
    resend_delay_seconds: int
    terminal_ids: tuple[str, ...]


@dataclass
class Bundle:
    seed: int
    max_state_version: int
    devices: dict[str, Device]
    images: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    acks: list[dict[str, Any]]
    fingerprint: str
    data_dir: str

    def image_for(self, device_key: str, version: int) -> dict[str, Any] | None:
        for image in self.images:
            if image.get("device_key") == device_key and image.get("version") == version:
                return image
        return None


@dataclass(frozen=True)
class TimelineEvent:
    event_seq: int
    message_seq: int | None
    kind: str
    record_id: str
    logical_time: int
    device_key: str
    version: int
    produced_at: int | None
    confirmed_at: int | None
    target_terminal: str | None
    terminal_id: str | None
    payload: dict[str, Any]
    source_index: int

    @property
    def terminal(self) -> str:
        return self.target_terminal or self.terminal_id or ""


@dataclass
class Timeline:
    events: list[TimelineEvent]
    rejections: list[dict[str, Any]]
    message_count: int
    digest: str
    event_by_seq: dict[int, TimelineEvent] = field(init=False)

    def __post_init__(self) -> None:
        self.event_by_seq = {event.event_seq: event for event in self.events}

    def next_event(self, event_seq: int) -> TimelineEvent | None:
        return self.event_by_seq.get(event_seq + 1)


@dataclass
class RawRecord:
    source_index: int
    data: Any
    raw_text: str
    parse_error: str | None = None

