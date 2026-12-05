"""HTTP/2-inspired connection/stream event loading and validation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import (
    E_CONFLICTING_VALUE,
    E_DUPLICATE_SEQUENCE,
    E_DUPLICATE_STREAM,
    E_INVALID_LENGTH,
    E_INVALID_PRIORITY,
    E_INVALID_SETTINGS,
    E_INVALID_STREAM_ID,
    E_INVALID_TIME,
    E_INVALID_TYPE,
    E_MISSING_FIELD,
    E_NON_POSITIVE_INCREMENT,
    E_PROTOCOL_LIMIT,
    E_STREAM_CLOSED,
    E_STREAM_UNKNOWN,
    E_TIME_REGRESSION,
    E_UNKNOWN_EVENT,
    fail,
)
from .io_utils import read_text


MAX_WINDOW_SIZE = 2**31 - 1
MAX_FRAME_SIZE_LIMIT = 2**24 - 1
MIN_MAX_FRAME_SIZE = 16384
DEFAULT_MAX_FRAME_SIZE = 16384
DEFAULT_INITIAL_STREAM_WINDOW = 65535
DEFAULT_CONNECTION_WINDOW = 65535
DEFAULT_PRIORITY_WEIGHT = 16
MAX_STREAM_ID = 2**31 - 1

SUPPORTED_EVENT_KINDS = {
    "HEADERS",
    "DATA",
    "WINDOW_UPDATE",
    "SETTINGS",
    "RST_STREAM",
    "PRIORITY",
}

_KIND_ALIASES = {
    "HEADERS": "HEADERS",
    "HEADER": "HEADERS",
    "REQUEST_HEADERS": "HEADERS",
    "RESPONSE_HEADERS": "HEADERS",
    "DATA": "DATA",
    "WINDOW_UPDATE": "WINDOW_UPDATE",
    "WINDOWUPDATE": "WINDOW_UPDATE",
    "WU": "WINDOW_UPDATE",
    "SETTINGS": "SETTINGS",
    "RST_STREAM": "RST_STREAM",
    "RST": "RST_STREAM",
    "PRIORITY": "PRIORITY",
}

_INITIAL_WINDOW_KEYS = {
    "initial_window_size",
    "INITIAL_WINDOW_SIZE",
    "SETTINGS_INITIAL_WINDOW_SIZE",
    "settings_initial_window_size",
}
_MAX_FRAME_KEYS = {
    "max_frame_size",
    "MAX_FRAME_SIZE",
    "SETTINGS_MAX_FRAME_SIZE",
    "settings_max_frame_size",
}


@dataclass(frozen=True)
class Priority:
    weight: int = DEFAULT_PRIORITY_WEIGHT
    depends_on: int = 0
    exclusive: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "weight": self.weight,
            "depends_on": self.depends_on,
            "exclusive": self.exclusive,
        }


@dataclass(frozen=True)
class Event:
    seq: int
    time: int
    kind: str
    stream_id: int | None = None
    length: int | None = None
    increment: int | None = None
    settings: Mapping[str, int] = field(default_factory=dict)
    priority: Priority | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "seq": self.seq,
            "time": self.time,
            "type": self.kind,
        }
        if self.stream_id is not None:
            result["stream_id"] = self.stream_id
        if self.length is not None:
            result["length"] = self.length
        if self.increment is not None:
            result["increment"] = self.increment
        if self.settings:
            result["settings"] = dict(self.settings)
        if self.priority is not None:
            result["priority"] = self.priority.to_dict()
        return result


def load_events(path: str | Path) -> list[Event]:
    """Read and fully validate an event file before any replay is attempted.

    Validation stops at the first invalid event.  No window mutation is performed
    by this function.
    """

    text = read_text(path)
    rows: list[tuple[int, dict[str, Any]]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise fail(
                "E_JSON_PARSE",
                f"invalid JSON: {exc.msg}",
                line=line_number,
            ) from exc
        if not isinstance(value, dict):
            raise fail(
                "E_JSON_PARSE",
                "each JSONL line must contain an object",
                line=line_number,
            )
        rows.append((line_number, value))
    return validate_event_rows(rows)


def load_events_from_text(text: str) -> list[Event]:
    rows: list[tuple[int, dict[str, Any]]] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise fail(
                "E_JSON_PARSE",
                f"invalid JSON: {exc.msg}",
                line=line_number,
            ) from exc
        if not isinstance(value, dict):
            raise fail(
                "E_JSON_PARSE",
                "each JSONL line must contain an object",
                line=line_number,
            )
        rows.append((line_number, value))
    return validate_event_rows(rows)


def validate_event_rows(rows: Iterable[tuple[int, dict[str, Any]]]) -> list[Event]:
    events: list[Event] = []
    open_streams: set[int] = set()
    closed_streams: set[int] = set()
    last_time: int | None = None
    seen_seqs: set[int] = set()

    for event_index, (line_number, raw) in enumerate(rows):
        seq = _read_seq(raw, event_index, line_number)
        if seq in seen_seqs:
            raise fail(
                E_DUPLICATE_SEQUENCE,
                "seq values must be unique",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        seen_seqs.add(seq)

        time = _read_time(raw, event_index, seq, line_number)
        if last_time is not None and time < last_time:
            raise fail(
                E_TIME_REGRESSION,
                f"logical time must be non-decreasing: {time} < {last_time}",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        last_time = time

        kind = _read_kind(raw, event_index, seq, line_number)

        event = _normalise_event(
            raw=raw,
            seq=seq,
            time=time,
            kind=kind,
            event_index=event_index,
            line_number=line_number,
        )

        if kind == "HEADERS":
            assert event.stream_id is not None
            if event.stream_id == 0:
                raise fail(
                    E_INVALID_STREAM_ID,
                    "HEADERS requires a stream id greater than zero",
                    event_index=event_index,
                    seq=seq,
                    line=line_number,
                )
            if event.stream_id in open_streams or event.stream_id in closed_streams:
                raise fail(
                    E_DUPLICATE_STREAM,
                    f"stream {event.stream_id} has already been opened",
                    event_index=event_index,
                    seq=seq,
                    line=line_number,
                )
            open_streams.add(event.stream_id)
        elif kind in {"DATA", "WINDOW_UPDATE", "RST_STREAM", "PRIORITY"}:
            if event.stream_id == 0:
                if kind != "WINDOW_UPDATE":
                    raise fail(
                        E_INVALID_STREAM_ID,
                        f"{kind} requires a stream id greater than zero",
                        event_index=event_index,
                        seq=seq,
                        line=line_number,
                    )
            else:
                assert event.stream_id is not None
                if event.stream_id in closed_streams:
                    raise fail(
                        E_STREAM_CLOSED,
                        f"stream {event.stream_id} is already closed",
                        event_index=event_index,
                        seq=seq,
                        line=line_number,
                    )
                if event.stream_id not in open_streams:
                    raise fail(
                        E_STREAM_UNKNOWN,
                        f"stream {event.stream_id} has not been established by HEADERS",
                        event_index=event_index,
                        seq=seq,
                        line=line_number,
                    )
            if kind == "RST_STREAM":
                assert event.stream_id is not None
                open_streams.remove(event.stream_id)
                closed_streams.add(event.stream_id)

        events.append(event)
    return events


def _normalise_event(
    *,
    raw: Mapping[str, Any],
    seq: int,
    time: int,
    kind: str,
    event_index: int,
    line_number: int,
) -> Event:
    stream_id: int | None = None
    length: int | None = None
    increment: int | None = None
    settings: dict[str, int] = {}
    priority: Priority | None = None

    if kind == "SETTINGS":
        settings = _read_settings(raw, event_index, seq, line_number)
    else:
        stream_id = _read_stream_id(raw, event_index, seq, line_number)

    if kind == "DATA":
        assert stream_id is not None
        length = _read_positive_int(
            raw,
            ("length", "payload_length", "data_length"),
            required=True,
            field_name="length",
            event_index=event_index,
            seq=seq,
            line_number=line_number,
            error_code=E_INVALID_LENGTH,
            maximum=MAX_WINDOW_SIZE,
            allow_zero=True,
        )

    if kind == "WINDOW_UPDATE":
        increment = _read_positive_int(
            raw,
            ("increment", "window_size_increment", "delta"),
            required=True,
            field_name="increment",
            event_index=event_index,
            seq=seq,
            line_number=line_number,
            error_code=E_NON_POSITIVE_INCREMENT,
            maximum=MAX_WINDOW_SIZE,
        )

    if kind in {"HEADERS", "PRIORITY"}:
        priority_value = _find_value(raw, ("priority", "weight", "priority_weight"))
        if kind == "PRIORITY" and priority_value is None:
            raise fail(
                E_MISSING_FIELD,
                "PRIORITY requires a priority or weight field",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        if priority_value is not None:
            priority = _read_priority(
                priority_value,
                event_index=event_index,
                seq=seq,
                line_number=line_number,
            )

    return Event(
        seq=seq,
        time=time,
        kind=kind,
        stream_id=stream_id,
        length=length,
        increment=increment,
        settings=settings,
        priority=priority,
        raw=dict(raw),
    )


def _read_seq(raw: Mapping[str, Any], event_index: int, line_number: int) -> int:
    value = raw.get("seq", event_index + 1)
    if isinstance(value, bool) or not isinstance(value, int):
        raise fail(
            E_INVALID_TYPE,
            "seq must be an integer",
            event_index=event_index,
            line=line_number,
        )
    if value < 0:
        raise fail(
            E_INVALID_TYPE,
            "seq must be non-negative",
            event_index=event_index,
            seq=value,
            line=line_number,
        )
    return value


def _read_time(
    raw: Mapping[str, Any], event_index: int, seq: int, line_number: int
) -> int:
    value = _find_value(raw, ("time", "timestamp", "logical_time"))
    if value is None:
        raise fail(
            E_MISSING_FIELD,
            "missing logical time field (time/timestamp/logical_time)",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if isinstance(value, bool) or not isinstance(value, int):
        raise fail(
            E_INVALID_TIME,
            "logical time must be an integer",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if value < 0:
        raise fail(
            E_INVALID_TIME,
            "logical time must be non-negative",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return value


def _read_kind(
    raw: Mapping[str, Any], event_index: int, seq: int, line_number: int
) -> str:
    value = _find_value(raw, ("type", "kind", "event"))
    if value is None:
        raise fail(
            E_MISSING_FIELD,
            "missing event type",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if not isinstance(value, str):
        raise fail(
            E_INVALID_TYPE,
            "event type must be a string",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    key = value.strip().upper().replace("-", "_")
    if key not in _KIND_ALIASES:
        raise fail(
            E_UNKNOWN_EVENT,
            f"unsupported event type: {value}",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return _KIND_ALIASES[key]


def _read_stream_id(
    raw: Mapping[str, Any], event_index: int, seq: int, line_number: int
) -> int:
    value = _find_value(raw, ("stream_id", "stream", "streamId"))
    if value is None:
        raise fail(
            E_MISSING_FIELD,
            "missing stream_id",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if isinstance(value, bool) or not isinstance(value, int):
        raise fail(
            E_INVALID_STREAM_ID,
            "stream_id must be an integer",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if value < 0 or value > MAX_STREAM_ID:
        raise fail(
            E_INVALID_STREAM_ID,
            f"stream_id must be in [0, {MAX_STREAM_ID}]",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return value


def _read_positive_int(
    raw: Mapping[str, Any],
    keys: tuple[str, ...],
    *,
    required: bool,
    field_name: str,
    event_index: int,
    seq: int,
    line_number: int,
    error_code: str,
    maximum: int,
    allow_zero: bool = False,
) -> int | None:
    value = _find_value(raw, keys)
    if value is None:
        if required:
            raise fail(
                E_MISSING_FIELD,
                f"missing {field_name}",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise fail(
            E_INVALID_TYPE,
            f"{field_name} must be an integer",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if value < 0 or (value == 0 and not allow_zero):
        raise fail(
            error_code,
            (
                f"{field_name} must be non-negative"
                if allow_zero
                else f"{field_name} must be positive"
            ),
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if value > maximum:
        raise fail(
            E_PROTOCOL_LIMIT,
            f"{field_name} exceeds protocol maximum {maximum}",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return value


def _read_settings(
    raw: Mapping[str, Any], event_index: int, seq: int, line_number: int
) -> dict[str, int]:
    roots: list[Mapping[str, Any]] = [raw]
    nested = raw.get("settings")
    if nested is not None:
        if not isinstance(nested, Mapping):
            raise fail(
                E_INVALID_SETTINGS,
                "settings must be an object",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        roots.append(nested)

    collected: dict[str, int] = {}
    for root in roots:
        for key, value in root.items():
            normalised: str | None = None
            if key in _INITIAL_WINDOW_KEYS:
                normalised = "initial_window_size"
            elif key in _MAX_FRAME_KEYS:
                normalised = "max_frame_size"
            if normalised is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int):
                raise fail(
                    E_INVALID_SETTINGS,
                    f"{key} must be an integer",
                    event_index=event_index,
                    seq=seq,
                    line=line_number,
                )
            if normalised in collected and collected[normalised] != value:
                raise fail(
                    E_CONFLICTING_VALUE,
                    f"conflicting values supplied for {normalised}",
                    event_index=event_index,
                    seq=seq,
                    line=line_number,
                )
            collected[normalised] = value

    initial = collected.get("initial_window_size")
    if initial is not None and (initial < 0 or initial > MAX_WINDOW_SIZE):
        raise fail(
            E_PROTOCOL_LIMIT,
            f"initial_window_size must be in [0, {MAX_WINDOW_SIZE}]",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )

    max_frame = collected.get("max_frame_size")
    if max_frame is not None and (
        max_frame < MIN_MAX_FRAME_SIZE or max_frame > MAX_FRAME_SIZE_LIMIT
    ):
        raise fail(
            E_PROTOCOL_LIMIT,
            "max_frame_size must be in "
            f"[{MIN_MAX_FRAME_SIZE}, {MAX_FRAME_SIZE_LIMIT}]",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )

    if not collected:
        raise fail(
            E_INVALID_SETTINGS,
            "SETTINGS requires initial_window_size and/or max_frame_size",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return collected


def _read_priority(
    value: Any, *, event_index: int, seq: int, line_number: int
) -> Priority:
    if isinstance(value, int) and not isinstance(value, bool):
        weight = value
        depends_on = 0
        exclusive = False
    elif isinstance(value, Mapping):
        weight_value = value.get("weight", DEFAULT_PRIORITY_WEIGHT)
        depends_on_value = value.get("depends_on", value.get("dependency", 0))
        exclusive_value = value.get("exclusive", False)
        if isinstance(weight_value, bool) or not isinstance(weight_value, int):
            raise fail(
                E_INVALID_PRIORITY,
                "priority weight must be an integer",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        if isinstance(depends_on_value, bool) or not isinstance(depends_on_value, int):
            raise fail(
                E_INVALID_PRIORITY,
                "priority depends_on must be an integer",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        if not isinstance(exclusive_value, bool):
            raise fail(
                E_INVALID_PRIORITY,
                "priority exclusive must be a boolean",
                event_index=event_index,
                seq=seq,
                line=line_number,
            )
        weight = weight_value
        depends_on = depends_on_value
        exclusive = exclusive_value
    else:
        raise fail(
            E_INVALID_PRIORITY,
            "priority must be an integer weight or an object",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )

    if weight < 1 or weight > 256:
        raise fail(
            E_INVALID_PRIORITY,
            "priority weight must be in [1, 256]",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    if depends_on < 0 or depends_on > MAX_STREAM_ID:
        raise fail(
            E_INVALID_PRIORITY,
            f"priority depends_on must be in [0, {MAX_STREAM_ID}]",
            event_index=event_index,
            seq=seq,
            line=line_number,
        )
    return Priority(weight=weight, depends_on=depends_on, exclusive=exclusive)


def _find_value(raw: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in raw:
            return raw[key]
    return None
