"""Stable business errors used by the replay tools."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


E_MISSING_FIELD = "E_MISSING_FIELD"
E_DUPLICATE_SEQUENCE = "E_DUPLICATE_SEQUENCE"
E_INVALID_TYPE = "E_INVALID_TYPE"
E_INVALID_TIME = "E_INVALID_TIME"
E_TIME_REGRESSION = "E_TIME_REGRESSION"
E_UNKNOWN_EVENT = "E_UNKNOWN_EVENT"
E_JSON_PARSE = "E_JSON_PARSE"
E_IO = "E_IO"
E_INVALID_STREAM_ID = "E_INVALID_STREAM_ID"
E_DUPLICATE_STREAM = "E_DUPLICATE_STREAM"
E_STREAM_UNKNOWN = "E_STREAM_UNKNOWN"
E_STREAM_CLOSED = "E_STREAM_CLOSED"
E_NON_POSITIVE_INCREMENT = "E_NON_POSITIVE_INCREMENT"
E_WINDOW_OVERFLOW = "E_WINDOW_OVERFLOW"
E_PROTOCOL_LIMIT = "E_PROTOCOL_LIMIT"
E_INVALID_SETTINGS = "E_INVALID_SETTINGS"
E_CONFLICTING_VALUE = "E_CONFLICTING_VALUE"
E_INVALID_LENGTH = "E_INVALID_LENGTH"
E_INVALID_PRIORITY = "E_INVALID_PRIORITY"
E_AUTHORIZATION_VIOLATION = "E_AUTHORIZATION_VIOLATION"
E_INVALID_ARGUMENT = "E_INVALID_ARGUMENT"


@dataclass(frozen=True)
class BusinessError(Exception):
    """A deterministic error record suitable for CLI/JSON output."""

    code: str
    message: str
    event_index: int | None = None
    seq: int | None = None
    line: int | None = None

    def __str__(self) -> str:
        location: list[str] = []
        if self.line is not None:
            location.append(f"line={self.line}")
        if self.event_index is not None:
            location.append(f"event_index={self.event_index}")
        if self.seq is not None:
            location.append(f"seq={self.seq}")
        suffix = f" ({', '.join(location)})" if location else ""
        return f"{self.code}: {self.message}{suffix}"

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result.pop("args", None)
        return result


def fail(
    code: str,
    message: str,
    *,
    event_index: int | None = None,
    seq: int | None = None,
    line: int | None = None,
) -> BusinessError:
    return BusinessError(
        code=code,
        message=message,
        event_index=event_index,
        seq=seq,
        line=line,
    )
