"""Runtime event model."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class EventModelError(ValueError):
    """Raised when an accepted event cannot be represented."""


@dataclass(frozen=True, slots=True)
class Event:
    event_id: str
    topic: str
    level: str
    severity: int
    arrival_tick: int
    payload_bytes: int
    source_line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "topic": self.topic,
            "level": self.level,
            "severity": self.severity,
            "arrival_tick": self.arrival_tick,
            "payload_bytes": self.payload_bytes,
            "source_line": self.source_line,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Event":
        return cls(
            event_id=str(raw["event_id"]),
            topic=str(raw["topic"]),
            level=str(raw["level"]),
            severity=int(raw["severity"]),
            arrival_tick=int(raw["arrival_tick"]),
            payload_bytes=int(raw["payload_bytes"]),
            source_line=int(raw.get("source_line", 0)),
        )

    @property
    def ordering_key(self) -> tuple[int, str, int]:
        return (self.arrival_tick, self.event_id, self.source_line)

