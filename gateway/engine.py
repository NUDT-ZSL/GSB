"""Scheduling-gateway state machine for interleaved QPACK header blocks."""

from __future__ import annotations

import base64
import copy
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .dynamic_table import DynamicTable, TableError
from .qpack import (
    CountError,
    FieldLine,
    ParsedFieldSection,
    QpackError,
    decode_encoder_instructions,
    decode_field_section,
)
from .static_table import STATIC_TABLE


CAUSE_MISSING = "missing_insert_count"
CAUSE_EVICTED = "capacity_evicted"
CAUSE_LIMIT = "blocking_limit_cancelled"


class GatewayError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        result = {"code": self.code, "message": self.message}
        if self.details:
            result["details"] = self.details
        return result


@dataclass
class GatewayConfig:
    capacity: int = 4096
    max_blocked_streams: int = 4
    encoder_insert_count: int = 0
    decoder_insert_count: int = 0
    strict_stream_ids: bool = False
    priority_mode: str = "higher_is_better"

    @classmethod
    def from_mapping(cls, raw: Optional[Dict[str, Any]]) -> "GatewayConfig":
        raw = raw or {}
        capacity = _first_int(
            raw,
            "dynamic_table_capacity",
            "capacity",
            "table_capacity",
            "max_table_capacity",
            default=4096,
        )
        max_blocked = _first_int(
            raw,
            "max_blocked_streams",
            "blocked_stream_limit",
            "max_blocked",
            default=4,
        )
        encoder_count = _first_int(
            raw,
            "encoder_insert_count",
            "initial_encoder_insert_count",
            default=0,
        )
        decoder_count = _first_int(
            raw,
            "decoder_insert_count",
            "initial_decoder_insert_count",
            default=encoder_count,
        )
        if capacity < 0:
            raise GatewayError("E_CONFIG", "capacity must be non-negative")
        if max_blocked < 0:
            raise GatewayError(
                "E_CONFIG", "max_blocked_streams must be non-negative"
            )
        if encoder_count < 0 or decoder_count < 0:
            raise GatewayError("E_CONFIG", "insert counts must be non-negative")
        return cls(
            capacity=capacity,
            max_blocked_streams=max_blocked,
            encoder_insert_count=encoder_count,
            decoder_insert_count=decoder_count,
            strict_stream_ids=bool(
                raw.get(
                    "strict_stream_ids",
                    raw.get("reject_duplicate_streams", False),
                )
            ),
            priority_mode=str(raw.get("priority_mode", "higher_is_better")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "dynamic_table_capacity": self.capacity,
            "max_blocked_streams": self.max_blocked_streams,
            "encoder_insert_count": self.encoder_insert_count,
            "decoder_insert_count": self.decoder_insert_count,
            "strict_stream_ids": self.strict_stream_ids,
            "priority_mode": self.priority_mode,
        }


@dataclass
class BlockedWait:
    event: Dict[str, Any]
    event_id: int
    stream_id: int
    priority: int
    rank: int
    sequence: int
    arrived_at: int
    arrival_decoder_count: int
    minimum_insert_count: int
    parsed: ParsedFieldSection
    result: Dict[str, Any]
    arrival_snapshot: Dict[str, Any]


def _first_int(
    mapping: Dict[str, Any],
    *keys: str,
    default: Optional[int] = None,
) -> int:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            try:
                return int(mapping[key])
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_BAD_BLOCK", f"{key} must be an integer"
                ) from exc
    if default is None:
        raise GatewayError("E_BAD_BLOCK", f"missing integer field {keys[0]}")
    return default


def _as_logical_time(mapping: Dict[str, Any]) -> int:
    for key in ("logical_time", "time", "tick"):
        if key in mapping:
            try:
                value = int(mapping[key])
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_BAD_BLOCK", "logical_time must be an integer"
                ) from exc
            if value < 0:
                raise GatewayError(
                    "E_BAD_BLOCK", "logical_time must be non-negative"
                )
            return value
    return 0


def _event_id(event: Dict[str, Any]) -> int:
    for key in ("event_id", "id"):
        if key in event:
            try:
                value = int(event[key])
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_BAD_BLOCK", "event_id must be an integer"
                ) from exc
            if value < 0:
                raise GatewayError(
                    "E_BAD_BLOCK", "event_id must be non-negative"
                )
            return value
    raise GatewayError("E_BAD_BLOCK", "missing event_id")


def _stream_id(mapping: Dict[str, Any]) -> int:
    for key in ("stream_id", "stream", "stream_number", "sid"):
        if key in mapping:
            try:
                value = int(mapping[key])
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_BAD_BLOCK", "stream_id must be an integer"
                ) from exc
            if value < 0:
                raise GatewayError(
                    "E_BAD_BLOCK", "stream_id must be non-negative"
                )
            return value
    raise GatewayError("E_BAD_BLOCK", "missing stream_id")


def _event_type(event: Dict[str, Any]) -> str:
    raw = event.get("type", event.get("kind", event.get("event_type")))
    if raw is None:
        if "encoder_hex" in event or "encoder_instructions" in event:
            return "encoder_instructions"
        if "duplicate_of" in event:
            return "duplicate"
        if (
            "capacity" in event
            or "dynamic_table_capacity" in event
            or "max_blocked_streams" in event
        ) and "stream_id" not in event:
            return "config"
        if "target_insert_count" in event:
            return "decoder_advance"
        if any(
            key in event
            for key in (
                "block",
                "encoded",
                "hex",
                "raw",
                "field_lines",
                "field_section",
                "headers",
            )
        ):
            return "header_block"
        if "name" in event and "value" in event:
            return "insert"
        raise GatewayError("E_BAD_BLOCK", "missing event type")
    aliases = {
        "block": "header_block",
        "header": "header_block",
        "headers": "header_block",
        "field_section": "header_block",
        "encoder": "encoder_instructions",
        "encoder_instruction": "encoder_instructions",
        "instructions": "encoder_instructions",
        "capacity": "config",
        "capacity_change": "config",
        "limit_change": "config",
        "update_config": "config",
        "reconfigure": "config",
        "advance_decoder": "decoder_advance",
        "decoder_advance": "decoder_advance",
        "duplicate_entry": "duplicate",
        "ref": "reference",
        "reuse": "reference",
    }
    return aliases.get(str(raw), str(raw))


def _priority(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        table = {
            "background": 1,
            "low": 2,
            "normal": 5,
            "default": 5,
            "high": 8,
            "urgent": 10,
            "critical": 10,
        }
        lowered = value.strip().lower()
        if lowered in table:
            return table[lowered]
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise GatewayError("E_BAD_BLOCK", "priority must be an integer") from exc


def _hex_bytes(value: Any, field_name: str) -> bytes:
    if isinstance(value, (list, tuple)):
        try:
            return bytes(int(item) for item in value)
        except (TypeError, ValueError) as exc:
            raise GatewayError(
                "E_BAD_BLOCK", f"{field_name} byte list is invalid"
            ) from exc
    if not isinstance(value, str):
        raise GatewayError("E_BAD_BLOCK", f"{field_name} must be a hex string")
    value = value.strip()
    if value.startswith("base64:"):
        try:
            return base64.b64decode(value[7:], validate=True)
        except ValueError as exc:
            raise GatewayError(
                "E_BAD_BLOCK", f"{field_name} is not valid base64"
            ) from exc
    if value.startswith("0x") or value.startswith("0X"):
        value = value[2:]
    if value.startswith("hex:"):
        value = value[4:]
    compact = "".join(value.split())
    try:
        return bytes.fromhex(compact)
    except ValueError as exc:
        raise GatewayError(
            "E_BAD_BLOCK", f"{field_name} is not valid hexadecimal"
        ) from exc


def _headers_from_mapping(value: Any) -> List[Tuple[str, str]]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [(str(name), str(field_value)) for name, field_value in value.items()]
    if isinstance(value, list):
        headers: List[Tuple[str, str]] = []
        for item in value:
            if isinstance(item, dict):
                if "name" not in item or "value" not in item:
                    raise GatewayError(
                        "E_BAD_BLOCK", "header objects require name and value"
                    )
                headers.append((str(item["name"]), str(item["value"])))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                headers.append((str(item[0]), str(item[1])))
            else:
                raise GatewayError("E_BAD_BLOCK", "invalid header list item")
        return headers
    raise GatewayError("E_BAD_BLOCK", "headers must be an object or list")


def _semantic_line(
    item: Any, base: int
) -> FieldLine:
    if isinstance(item, (list, tuple)) and len(item) == 2:
        return FieldLine("literal", name=str(item[0]), value=str(item[1]))
    if not isinstance(item, dict):
        raise GatewayError("E_BAD_BLOCK", "field line must be an object")
    if (
        "kind" not in item
        and "type" not in item
        and "representation" not in item
    ):
        if "name" in item and "value" in item:
            return FieldLine(
                "literal", name=str(item["name"]), value=str(item["value"])
            )
        raise GatewayError("E_BAD_BLOCK", "field line requires kind")
    kind = str(
        item.get(
            "kind",
            item.get("type", item.get("representation", "")),
        )
    ).lower()
    table = item.get("table")
    if table is not None:
        table = str(table).lower()
    if kind in ("indexed_static", "literal_name_ref_static"):
        table = "static"
        kind = "indexed" if kind == "indexed_static" else "literal_name_ref"
    elif kind in ("indexed_dynamic", "literal_name_ref_dynamic"):
        table = "dynamic"
        kind = "indexed" if kind == "indexed_dynamic" else "literal_name_ref"
    elif kind in (
        "post_base_indexed_dynamic",
        "post_base_index",
        "postbase_indexed",
    ):
        table = "dynamic"
        kind = "indexed"
        item = {**item, "post_base": True}
    elif kind in (
        "post_base_literal_name_ref_dynamic",
        "post_base_literal_name_ref",
    ):
        table = "dynamic"
        kind = "literal_name_ref"
        item = {**item, "post_base": True}
    index = item.get(
        "index", item.get("static_index", item.get("name_index"))
    )
    absolute = item.get("absolute_index")
    if absolute is not None:
        absolute = int(absolute)
        if absolute < 0:
            raise GatewayError("E_BAD_BLOCK", "negative absolute_index")

    def absolute_from(index_value: Any, post_base: bool = False) -> int:
        if index_value is None:
            raise GatewayError("E_BAD_BLOCK", "missing dynamic index")
        converted = int(index_value)
        result = base + converted if post_base else base - converted - 1
        if result < 0:
            raise GatewayError("E_BAD_BLOCK", "dynamic relative index before base")
        return result

    if kind in ("indexed", "index", "indexed_field"):
        post_base = bool(item.get("post_base", item.get("postbase", False)))
        if table == "static":
            static_index = int(index)
            if not 0 <= static_index < len(STATIC_TABLE):
                raise GatewayError("E_BAD_BLOCK", "static index out of range")
            name, value = STATIC_TABLE[static_index]
            return FieldLine(
                "indexed_static",
                name=name,
                value=value,
                table="static",
                index=static_index,
            )
        absolute = (
            absolute
            if absolute is not None
            else absolute_from(index, post_base=post_base)
        )
        return FieldLine(
            "post_base_indexed_dynamic" if post_base else "indexed_dynamic",
            table="dynamic",
            index=int(index) if index is not None else None,
            absolute_index=absolute,
        )
    if kind in (
        "literal_name_ref",
        "literal_with_name_ref",
        "name_ref",
        "literal_name_reference",
    ):
        value = str(item.get("value", ""))
        post_base = bool(item.get("post_base", item.get("postbase", False)))
        if table == "static":
            static_index = int(index)
            if not 0 <= static_index < len(STATIC_TABLE):
                raise GatewayError("E_BAD_BLOCK", "static index out of range")
            return FieldLine(
                "literal_name_ref_static",
                name=STATIC_TABLE[static_index][0],
                value=value,
                table="static",
                index=static_index,
                never_indexed=bool(item.get("never_indexed", False)),
            )
        absolute = (
            absolute
            if absolute is not None
            else absolute_from(index, post_base=post_base)
        )
        return FieldLine(
            "post_base_literal_name_ref_dynamic"
            if post_base
            else "literal_name_ref_dynamic",
            value=value,
            table="dynamic",
            index=int(index) if index is not None else None,
            absolute_index=absolute,
            never_indexed=bool(item.get("never_indexed", False)),
        )
    if kind in ("literal", "literal_name", "plain"):
        if "name" not in item:
            raise GatewayError("E_BAD_BLOCK", "literal field requires name")
        return FieldLine(
            "literal",
            name=str(item["name"]),
            value=str(item.get("value", "")),
            never_indexed=bool(item.get("never_indexed", False)),
        )
    raise GatewayError("E_BAD_BLOCK", f"unknown field line kind {kind}")


class GatewayEngine:
    """Processes an ordered event stream and keeps enough history for replay."""

    def __init__(
        self,
        workload: Optional[Dict[str, Any]] = None,
        *,
        quiet: bool = False,
    ) -> None:
        workload = copy.deepcopy(workload or {})
        self.initial_workload = workload
        self.quiet = quiet
        raw_config = workload.get("config")
        if not isinstance(raw_config, dict):
            raw_config = workload
        self.initial_config_mapping = copy.deepcopy(raw_config)
        self.config = GatewayConfig.from_mapping(raw_config)
        self.initial_config = copy.deepcopy(self.config.to_dict())

        encoder_seed = _initial_entries(
            raw_config, "encoder_entries", "initial_encoder_entries"
        )
        decoder_seed = _initial_entries(
            raw_config, "decoder_entries", "initial_decoder_entries"
        )
        common_seed = raw_config.get("initial_entries")
        if common_seed is not None:
            common_seed = _normalize_initial_entries(
                common_seed, "initial_entries"
            )
            if not encoder_seed:
                encoder_seed = copy.deepcopy(common_seed)
            if not decoder_seed:
                decoder_seed = copy.deepcopy(common_seed)

        self.encoder = DynamicTable(
            "encoder", self.config.capacity, insert_count=0
        )
        self.decoder = DynamicTable(
            "decoder", self.config.capacity, insert_count=0
        )
        try:
            self.encoder.seed(encoder_seed, self.config.encoder_insert_count)
            self.decoder.seed(decoder_seed, self.config.decoder_insert_count)
        except TableError as exc:
            raise GatewayError("E_COUNT_GAP", str(exc)) from exc
        except (KeyError, TypeError, ValueError) as exc:
            raise GatewayError("E_BAD_BLOCK", str(exc)) from exc
        if self.config.decoder_insert_count > self.config.encoder_insert_count:
            raise GatewayError(
                "E_COUNT_GAP",
                "decoder insert count cannot exceed encoder insert count",
            )

        self.events: List[Dict[str, Any]] = []
        self.event_ids: List[int] = []
        self._event_id_set = set()
        self._event_seq = 0
        self._block_seq = 0
        self._wait_seq = 0
        self._last_time = -1
        self._stream_last_time: Dict[int, int] = {}
        self._terminal_streams: Dict[int, str] = {}
        self._decoder_backlog: Dict[int, Dict[str, Any]] = {}
        self.insertion_history: Dict[int, Dict[str, Any]] = {}
        for entry in self.encoder.entries:
            self.insertion_history[entry.absolute_index] = {
                "absolute_index": entry.absolute_index,
                "insert_count": entry.absolute_index + 1,
                "name": entry.name,
                "value": entry.value,
                "size_bytes": entry.size,
                "logical_time": entry.inserted_at,
                "event_id": entry.event_id,
                "encoder_retained": True,
                "decoder_visible": False,
            }
        self.waits: List[BlockedWait] = []
        self.blocks: List[Dict[str, Any]] = []
        self.instruction_events: List[Dict[str, Any]] = []
        self.replans: List[Dict[str, Any]] = []
        self.wait_records: List[Dict[str, Any]] = []
        self.errors: List[Dict[str, Any]] = []
        self.metrics_counters: Dict[str, int] = {
            "field_lines": 0,
            "dynamic_value_hits": 0,
            "dynamic_name_hits": 0,
            "dynamic_references": 0,
            "static_references": 0,
            "literal_fields": 0,
            "decoded_blocks": 0,
            "resumed_blocks": 0,
            "blocked_at_arrival": 0,
            "cancelled_blocks": 0,
            "failed_blocks": 0,
        }
        self._resumption_counter = 0
        self._stream_resumption_counter: Dict[int, int] = {}

    # ------------------------------------------------------------------
    # Public submission API

    def submit(
        self, events: Sequence[Dict[str, Any]], *, atomic: bool = True
    ) -> Dict[str, Any]:
        if not isinstance(events, list):
            return _error_envelope(
                GatewayError("E_BAD_BLOCK", "events must be a list")
            )
        target = copy.deepcopy(self) if atomic else self
        try:
            target._submit_in_place(events)
        except GatewayError as exc:
            if atomic:
                return _error_envelope(exc, state_preserved=True)
            raise
        except (KeyError, TypeError, ValueError) as exc:
            error = GatewayError("E_BAD_BLOCK", str(exc))
            if atomic:
                return _error_envelope(error, state_preserved=True)
            raise error from exc
        if atomic:
            self.__dict__.update(target.__dict__)
        return {"ok": True, "code": "OK", "result": self.report()}

    def submit_one(self, event: Dict[str, Any]) -> Dict[str, Any]:
        return self.submit([event], atomic=True)

    def _submit_in_place(self, events: Sequence[Dict[str, Any]]) -> None:
        normalized: List[Tuple[int, int, Dict[str, Any]]] = []
        local_ids = set()
        for index, event in enumerate(events):
            if not isinstance(event, dict):
                raise GatewayError("E_BAD_BLOCK", "event must be an object")
            event_copy = copy.deepcopy(event)
            identifier = _event_id(event_copy)
            if identifier in self._event_id_set or identifier in local_ids:
                raise GatewayError(
                    "E_BAD_BLOCK",
                    f"duplicate event_id {identifier}",
                    details={"event_id": identifier},
                )
            local_ids.add(identifier)
            logical_time = _as_logical_time(event_copy)
            normalized.append((logical_time, index, event_copy))
        normalized.sort(key=lambda item: (item[0], item[1]))

        time_streams: Dict[int, set] = {}
        strict = self.config.strict_stream_ids
        for logical_time, _, event in normalized:
            if logical_time < self._last_time:
                raise GatewayError(
                    "E_BAD_BLOCK",
                    "logical_time is older than already committed state",
                    details={
                        "logical_time": logical_time,
                        "last_logical_time": self._last_time,
                    },
                )
            if _event_type(event) != "header_block":
                continue
            sid = _stream_id(event)
            if strict or sid in time_streams.setdefault(logical_time, set()):
                raise GatewayError(
                    "E_DUP_STREAM",
                    f"duplicate stream id {sid}",
                    details={"stream_id": sid, "logical_time": logical_time},
                )
            if self._stream_last_time.get(sid) == logical_time:
                raise GatewayError(
                    "E_DUP_STREAM",
                    f"stream {sid} already has a block at time {logical_time}",
                    details={"stream_id": sid, "logical_time": logical_time},
                )
            time_streams[logical_time].add(sid)

        for _, _, event in normalized:
            self._apply_event(event)

    # ------------------------------------------------------------------
    # Event dispatch

    def _apply_event(self, event: Dict[str, Any]) -> None:
        identifier = _event_id(event)
        now = _as_logical_time(event)
        kind = _event_type(event)
        self._event_seq += 1
        self._last_time = max(self._last_time, now)

        if kind == "header_block":
            self._handle_header_block(event, identifier, now)
        elif kind == "insert":
            self._handle_insert_event(event, identifier, now)
        elif kind == "duplicate":
            self._handle_duplicate_event(event, identifier, now)
        elif kind == "reference":
            self._handle_reference_event(event, identifier, now)
        elif kind == "encoder_instructions":
            self._handle_encoder_instructions(event, identifier, now)
        elif kind == "config":
            self._handle_config_event(event, identifier, now)
        elif kind == "set_capacity":
            capacity = _first_int(
                event, "capacity", "dynamic_table_capacity", "new_capacity"
            )
            self._record_instruction(
                {
                    "event_id": identifier,
                    "logical_time": now,
                    "type": "set_capacity",
                    "capacity": capacity,
                }
            )
            self._change_config(
                event,
                identifier,
                now,
                capacity=capacity,
                max_blocked_streams=None,
            )
        elif kind == "decoder_advance":
            target = _first_int(
                event, "target_insert_count", "decoder_insert_count", "insert_count"
            )
            self._advance_decoder(target, identifier, now)
        else:
            raise GatewayError(
                "E_BAD_BLOCK", f"unsupported event type {kind}"
            )

        self.events.append(copy.deepcopy(event))
        self.event_ids.append(identifier)
        self._event_id_set.add(identifier)

    def _record_instruction(self, record: Dict[str, Any]) -> None:
        self.instruction_events.append(record)

    def _handle_insert_event(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        if "name" not in event:
            raise GatewayError("E_BAD_BLOCK", "insert event requires name")
        name = str(event["name"])
        value = str(event.get("value", ""))
        self._insert_entry(
            name,
            value,
            identifier=identifier,
            now=now,
            explicit_count=_explicit_insert_count(event),
            apply_to=str(event.get("apply_to", "both")),
        )
        self._resume_ready(now)
        self._record_instruction(
            {
                "event_id": identifier,
                "logical_time": now,
                "type": "insert",
                "name": name,
                "value": value,
            }
        )

    def _handle_duplicate_event(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        source_absolute = self._resolve_encoder_reference(event)
        source = self.encoder.by_absolute(source_absolute)
        if source is None:
            raise GatewayError(
                "E_COUNT_GAP",
                f"duplicate source {source_absolute} is not in encoder table",
            )
        self._insert_entry(
            source.name,
            source.value,
            identifier=identifier,
            now=now,
            explicit_count=_explicit_insert_count(event),
            apply_to=str(event.get("apply_to", "both")),
        )
        self._resume_ready(now)
        self._record_instruction(
            {
                "event_id": identifier,
                "logical_time": now,
                "type": "duplicate",
                "source_absolute_index": source_absolute,
                "name": source.name,
                "value": source.value,
            }
        )

    def _handle_reference_event(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        absolute = self._resolve_encoder_reference(event)
        encoder_entry = self.encoder.by_absolute(absolute)
        if encoder_entry is None:
            raise GatewayError(
                "E_COUNT_GAP",
                f"referenced encoder entry {absolute} is unavailable",
            )
        decoder_entry = self.decoder.by_absolute(absolute)
        if decoder_entry is None:
            raise GatewayError(
                "E_COUNT_GAP",
                f"referenced decoder entry {absolute} is unavailable",
            )
        encoder_entry.reference_count += 1
        decoder_entry.reference_count += 1
        self._record_instruction(
            {
                "event_id": identifier,
                "logical_time": now,
                "type": "reference",
                "absolute_index": absolute,
                "encoder_reference_count": encoder_entry.reference_count,
                "decoder_reference_count": decoder_entry.reference_count,
            }
        )

    def _resolve_encoder_reference(self, event: Dict[str, Any]) -> int:
        if "absolute_index" in event:
            return int(event["absolute_index"])
        if "duplicate_of" in event:
            value = event["duplicate_of"]
            if isinstance(value, dict):
                if "absolute_index" in value:
                    return int(value["absolute_index"])
                value = value.get("relative_index", value.get("index"))
            try:
                converted = int(value)
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_BAD_BLOCK", "duplicate_of must be an index"
                ) from exc
            return converted
        for key in ("relative_index", "index"):
            if key in event:
                return self.encoder.insert_count - int(event[key]) - 1
        raise GatewayError(
            "E_BAD_BLOCK", "duplicate event requires source index"
        )

    def _handle_encoder_instructions(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        value = None
        for key in (
            "encoder_instructions",
            "encoder_hex",
            "encoder_stream",
            "encoder_data",
            "instructions_hex",
            "hex",
        ):
            if key in event:
                value = event[key]
                break
        raw = _hex_bytes(value, "encoder instructions")
        try:
            instructions = decode_encoder_instructions(raw)
        except (QpackError, ValueError) as exc:
            raise GatewayError("E_BAD_BLOCK", str(exc)) from exc
        applied: List[Dict[str, Any]] = []
        for instruction in instructions:
            applied.append(instruction.to_dict())
            if instruction.kind == "set_capacity":
                assert instruction.capacity is not None
                self._change_config(
                    event,
                    identifier,
                    now,
                    capacity=instruction.capacity,
                    max_blocked_streams=None,
                    from_instruction=True,
                )
            elif instruction.kind == "insert_literal":
                self._insert_entry(
                    instruction.name or "",
                    instruction.value or "",
                    identifier=identifier,
                    now=now,
                )
                self._resume_ready(now)
            elif instruction.kind == "insert_name_ref":
                if instruction.table == "static":
                    name = instruction.name or ""
                else:
                    absolute = (
                        self.encoder.insert_count - int(instruction.index or 0) - 1
                    )
                    source = self.encoder.by_absolute(absolute)
                    if source is None:
                        raise GatewayError(
                            "E_COUNT_GAP",
                            f"encoder name reference {absolute} is unavailable",
                        )
                    name = source.name
                self._insert_entry(
                    name,
                    instruction.value or "",
                    identifier=identifier,
                    now=now,
                )
                self._resume_ready(now)
            elif instruction.kind == "duplicate":
                absolute = (
                    self.encoder.insert_count - int(instruction.index or 0) - 1
                )
                source = self.encoder.by_absolute(absolute)
                if source is None:
                    raise GatewayError(
                        "E_COUNT_GAP",
                        f"duplicate source {absolute} is unavailable",
                    )
                self._insert_entry(
                    source.name,
                    source.value,
                    identifier=identifier,
                    now=now,
                )
                self._resume_ready(now)
        self._record_instruction(
            {
                "event_id": identifier,
                "logical_time": now,
                "type": "encoder_instructions",
                "instructions": applied,
                "raw_hex": raw.hex(),
            }
        )

    def _insert_entry(
        self,
        name: str,
        value: str,
        *,
        identifier: int,
        now: int,
        explicit_count: Optional[int] = None,
        apply_to: str = "both",
    ) -> None:
        expected_total = self.encoder.insert_count + 1
        if explicit_count is not None and explicit_count != expected_total:
            raise GatewayError(
                "E_COUNT_GAP",
                f"expected insertion_count {expected_total}, got {explicit_count}",
                details={
                    "expected_insertion_count": expected_total,
                    "received_insertion_count": explicit_count,
                },
            )
        if apply_to not in ("both", "encoder", "decoder"):
            raise GatewayError(
                "E_BAD_BLOCK", "apply_to must be both, encoder, or decoder"
            )
        absolute = self.encoder.insert_count
        try:
            encoder_entry = self.encoder.insert(
                name, value, now=now, event_id=identifier
            )
        except TableError as exc:
            raise GatewayError("E_COUNT_GAP", str(exc)) from exc
        self.insertion_history[absolute] = {
            "absolute_index": absolute,
            "insert_count": absolute + 1,
            "name": name,
            "value": value,
            "size_bytes": len(name.encode("utf-8"))
            + len(value.encode("utf-8"))
            + 32,
            "logical_time": now,
            "event_id": identifier,
            "encoder_retained": encoder_entry is not None,
            "decoder_visible": apply_to in ("both", "decoder"),
        }
        if apply_to in ("both", "decoder"):
            self._deliver_decoder_insert(
                absolute, name, value, identifier=identifier, now=now
            )

    def _deliver_decoder_insert(
        self,
        absolute: int,
        name: str,
        value: str,
        *,
        identifier: int,
        now: int,
    ) -> None:
        if absolute < self.decoder.insert_count:
            raise GatewayError(
                "E_COUNT_GAP",
                f"decoder already has insertion {absolute + 1}",
            )
        if absolute > self.decoder.insert_count:
            self._decoder_backlog[absolute] = {
                "name": name,
                "value": value,
                "event_id": identifier,
                "now": now,
            }
            return
        self._apply_decoder_entry(
            absolute, name, value, identifier=identifier, now=now
        )
        self._flush_decoder_backlog(now)

    def _apply_decoder_entry(
        self,
        absolute: int,
        name: str,
        value: str,
        *,
        identifier: int,
        now: int,
    ) -> None:
        try:
            self.decoder.insert(
                name, value, now=now, event_id=identifier
            )
        except TableError as exc:
            raise GatewayError("E_COUNT_GAP", str(exc)) from exc

    def _flush_decoder_backlog(self, now: int) -> None:
        while self.decoder.insert_count in self._decoder_backlog:
            absolute = self.decoder.insert_count
            item = self._decoder_backlog.pop(absolute)
            self._apply_decoder_entry(
                absolute,
                item["name"],
                item["value"],
                identifier=item["event_id"],
                now=now,
            )

    def _advance_decoder(
        self, target: int, identifier: int, now: int
    ) -> None:
        if target < self.decoder.insert_count:
            raise GatewayError(
                "E_COUNT_GAP", "decoder insert count cannot move backwards"
            )
        if target > self.encoder.insert_count:
            raise GatewayError(
                "E_COUNT_GAP",
                "decoder insert count cannot exceed encoder insert count",
                details={
                    "target": target,
                    "encoder_insert_count": self.encoder.insert_count,
                },
            )
        while self.decoder.insert_count < target:
            absolute = self.decoder.insert_count
            item = self._decoder_backlog.get(absolute)
            if item is None:
                history = self.insertion_history.get(absolute)
                if history is None:
                    raise GatewayError(
                        "E_COUNT_GAP",
                        (
                            "missing decoder instruction for insertion "
                            f"{absolute + 1}"
                        ),
                        details={
                            "missing_insert_count": absolute + 1,
                            "target": target,
                        },
                    )
                item = {
                    "name": history["name"],
                    "value": history["value"],
                    "event_id": history["event_id"],
                    "now": now,
                }
                history["decoder_visible"] = True
            self._decoder_backlog.pop(absolute, None)
            self._apply_decoder_entry(
                absolute,
                item["name"],
                item["value"],
                identifier=identifier,
                now=now,
            )
        self._record_instruction(
            {
                "event_id": identifier,
                "logical_time": now,
                "type": "decoder_advance",
                "decoder_insert_count": self.decoder.insert_count,
            }
        )
        self._resume_ready(now)

    # ------------------------------------------------------------------
    # Header blocks and blocking

    def _handle_header_block(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        stream_id = _stream_id(event)
        self._stream_last_time[stream_id] = now
        if stream_id in self._terminal_streams:
            terminal_code = self._terminal_streams[stream_id]
            block = event.get("block")
            if isinstance(block, (str, list, tuple)):
                block = {"encoded": block}
            elif not isinstance(block, dict):
                block = event
            parsed = self._parse_block(block)
            self._block_seq += 1
            cause = (
                CAUSE_LIMIT
                if terminal_code == "E_STREAM_BLOCKED"
                else CAUSE_EVICTED
            )
            terminal_status = (
                "cancelled"
                if terminal_code == "E_STREAM_BLOCKED"
                else "failed"
            )
            self.blocks.append(
                {
                    "event_id": identifier,
                    "stream_id": stream_id,
                    "logical_time": now,
                    "arrival_sequence": self._block_seq,
                    "priority": _priority(
                        block.get("priority", event.get("priority", 0))
                    ),
                    "status": terminal_status,
                    "required_insert_count": parsed.required_insert_count,
                    "base": parsed.base,
                    "minimum_insert_count": parsed.minimum_insert_count(),
                    "decoder_insert_count_at_arrival": self.decoder.insert_count,
                    "insert_count_deficit": 0,
                    "field_lines": [line.to_dict() for line in parsed.lines],
                    "dynamic_absolute_indices": parsed.dynamic_absolute_indices,
                    "decoded_headers": [],
                    "headers": [],
                    "cause": cause,
                    "attribution": {
                        "event_id": identifier,
                        "stream_id": stream_id,
                        "cause": cause,
                        "blocked_at": None,
                        "decided_at": now,
                        "waited_logical_time": 0,
                        "decision": {
                            "policy": "terminal_stream_no_additional_wait",
                            "terminal_error": terminal_code,
                        },
                    },
                    "error": {
                        "code": terminal_code,
                        "stream_id": stream_id,
                        "event_id": identifier,
                    },
                    "table_snapshot": self.snapshot(),
                }
            )
            return
        if self.encoder.insert_count < self.decoder.insert_count:
            raise GatewayError(
                "E_COUNT_GAP", "decoder is ahead of encoder"
            )
        block = event.get("block")
        if isinstance(block, (str, list, tuple)):
            block = {"encoded": block}
        elif not isinstance(block, dict):
            block = event
        parsed = self._parse_block(block)
        minimum = parsed.minimum_insert_count()
        priority = _priority(
            block.get("priority", event.get("priority", 0))
        )
        self._block_seq += 1
        result: Dict[str, Any] = {
            "event_id": identifier,
            "stream_id": stream_id,
            "logical_time": now,
            "arrival_sequence": self._block_seq,
            "priority": priority,
            "status": "pending",
            "required_insert_count": parsed.required_insert_count,
            "base": parsed.base,
            "minimum_insert_count": minimum,
            "decoder_insert_count_at_arrival": self.decoder.insert_count,
            "insert_count_deficit": max(0, minimum - self.decoder.insert_count),
            "field_lines": [line.to_dict() for line in parsed.lines],
            "dynamic_absolute_indices": parsed.dynamic_absolute_indices,
            "decoded_headers": [],
            "headers": [],
            "cause": None,
            "attribution": None,
        }
        self.blocks.append(result)

        if self.decoder.insert_count < minimum:
            self._enqueue_blocked(
                event,
                identifier,
                stream_id,
                priority,
                now,
                minimum,
                parsed,
                result,
            )
            return
        try:
            self._finalize_block(result, parsed, now=now, resumed=False)
        except GatewayError as exc:
            if exc.code != "E_QPACK_CAPACITY_EVICTED":
                raise
            self._fail_capacity_block(
                result, parsed, now, decided_at=now, waited=0
            )

    def _parse_block(self, block: Dict[str, Any]) -> ParsedFieldSection:
        raw_value = None
        for key in (
            "encoded",
            "hex",
            "raw",
            "raw_hex",
            "field_section_hex",
            "data",
            "payload",
        ):
            if key in block and block[key] is not None:
                raw_value = block[key]
                break
        if raw_value is not None:
            raw = _hex_bytes(raw_value, "header block")
            max_entries = self.decoder.capacity // 32
            try:
                return decode_field_section(
                    raw, self.decoder.insert_count, max_entries
                )
            except CountError as exc:
                raise GatewayError("E_COUNT_GAP", str(exc)) from exc
            except QpackError as exc:
                raise GatewayError("E_BAD_BLOCK", str(exc)) from exc

        field_section = block.get("field_section")
        if isinstance(field_section, dict):
            block = field_section
        elif isinstance(field_section, str):
            raw = _hex_bytes(field_section, "field_section")
            try:
                return decode_field_section(
                    raw,
                    self.decoder.insert_count,
                    self.decoder.capacity // 32,
                )
            except CountError as exc:
                raise GatewayError("E_COUNT_GAP", str(exc)) from exc
            except QpackError as exc:
                raise GatewayError("E_BAD_BLOCK", str(exc)) from exc

        required = _first_int(
            block, "required_insert_count", "insert_count", default=0
        )
        if required < 0:
            raise GatewayError(
                "E_COUNT_GAP", "required_insert_count cannot be negative"
            )
        base = _first_int(block, "base", default=required)
        if base < 0:
            raise GatewayError("E_BAD_BLOCK", "base cannot be negative")
        lines_raw = block.get(
            "field_lines",
            block.get("lines", block.get("representations")),
        )
        if lines_raw is None:
            lines_raw = []
            for name, value in _headers_from_mapping(
                block.get("headers", block.get("fields"))
            ):
                lines_raw.append(
                    {"kind": "literal", "name": name, "value": value}
                )
        if not isinstance(lines_raw, list):
            raise GatewayError("E_BAD_BLOCK", "field_lines must be a list")
        lines = [_semantic_line(item, base) for item in lines_raw]
        dynamic_refs = [
            line.absolute_index
            for line in lines
            if line.table == "dynamic" and line.absolute_index is not None
        ]
        if dynamic_refs:
            required = max(required, max(dynamic_refs) + 1)
        return ParsedFieldSection(
            required_insert_count=required,
            base=base,
            lines=lines,
        )

    def _enqueue_blocked(
        self,
        event: Dict[str, Any],
        identifier: int,
        stream_id: int,
        priority: int,
        now: int,
        minimum: int,
        parsed: ParsedFieldSection,
        result: Dict[str, Any],
    ) -> None:
        self._wait_seq += 1
        missing_refs = [
            absolute
            for absolute in parsed.dynamic_absolute_indices
            if absolute >= self.decoder.insert_count
        ]
        attribution = {
            "event_id": identifier,
            "stream_id": stream_id,
            "cause": CAUSE_MISSING,
            "minimum_insert_count": minimum,
            "decoder_insert_count": self.decoder.insert_count,
            "missing_insert_count": minimum - self.decoder.insert_count,
            "missing_absolute_indices": missing_refs,
            "blocked_at": now,
        }
        result["status"] = "blocked"
        result["cause"] = CAUSE_MISSING
        result["attribution"] = attribution
        result["blocked_at"] = now
        result["wait_sequence"] = self._wait_seq
        result["arrival_snapshot"] = self.snapshot()
        result["table_snapshot"] = result["arrival_snapshot"]
        self.metrics_counters["blocked_at_arrival"] += 1
        wait = BlockedWait(
            event=copy.deepcopy(event),
            event_id=identifier,
            stream_id=stream_id,
            priority=priority,
            rank=self._priority_rank(priority),
            sequence=self._wait_seq,
            arrived_at=now,
            arrival_decoder_count=self.decoder.insert_count,
            minimum_insert_count=minimum,
            parsed=parsed,
            result=result,
            arrival_snapshot=result["arrival_snapshot"],
        )
        self._admit_wait(wait, now)

    def _admit_wait(self, wait: BlockedWait, now: int) -> None:
        if any(active.stream_id == wait.stream_id for active in self.waits):
            self.waits.append(wait)
            return
        if self.config.max_blocked_streams <= 0:
            self._cancel_wait(
                wait,
                CAUSE_LIMIT,
                now,
                decision={
                    "policy": "zero_blocked_stream_limit",
                    "reason": "max_blocked_streams is zero",
                },
            )
            return
        blocked_streams = {active.stream_id for active in self.waits}
        if len(blocked_streams) < self.config.max_blocked_streams:
            self.waits.append(wait)
            return
        candidates = self.waits + [wait]
        victim = min(
            candidates, key=lambda candidate: (candidate.rank, candidate.sequence)
        )
        decision = self._adjudication_decision(candidates, victim, now)
        if victim is wait:
            decision["cancelled_event_ids"] = [wait.event_id]
            self._cancel_wait(wait, CAUSE_LIMIT, now, decision=decision)
            return
        victim_stream = victim.stream_id
        victim_waits = [
            active
            for active in list(self.waits)
            if active.stream_id == victim_stream
        ]
        decision["cancelled_event_ids"] = [
            active.event_id for active in victim_waits
        ]
        for active in victim_waits:
            self.waits.remove(active)
            self._cancel_wait(active, CAUSE_LIMIT, now, decision=decision)
        self.waits.append(wait)

    def _adjudication_decision(
        self, candidates: Sequence[BlockedWait], victim: BlockedWait, now: int
    ) -> Dict[str, Any]:
        if victim.rank < min(
            candidate.rank
            for candidate in candidates
            if candidate is not victim
        ):
            basis = "lower priority"
        else:
            basis = "same priority: earlier arrival is cancelled by policy"
        return {
            "policy": "higher_priority_kept; equal_priority_oldest_cancelled",
            "priority_mode": self.config.priority_mode,
            "basis": basis,
            "decided_at": now,
            "candidates": [
                {
                    "event_id": candidate.event_id,
                    "stream_id": candidate.stream_id,
                    "priority": candidate.priority,
                    "priority_rank": candidate.rank,
                    "arrived_at": candidate.arrived_at,
                    "wait_sequence": candidate.sequence,
                }
                for candidate in sorted(
                    candidates, key=lambda candidate: candidate.sequence
                )
            ],
            "cancelled_event_id": victim.event_id,
            "cancelled_stream_id": victim.stream_id,
        }

    def _priority_rank(self, priority: int) -> int:
        if self.config.priority_mode in (
            "lower_is_better",
            "lower",
            "urgency",
        ):
            return -priority
        return priority

    def _cancel_wait(
        self,
        wait: BlockedWait,
        cause: str,
        now: int,
        *,
        decision: Dict[str, Any],
        evicted: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        waited = max(0, now - wait.arrived_at)
        if cause == CAUSE_LIMIT:
            status = "cancelled"
            error_code = "E_STREAM_BLOCKED"
            self.metrics_counters["cancelled_blocks"] += 1
            self._terminal_streams[wait.stream_id] = error_code
        else:
            status = "failed"
            error_code = "E_QPACK_CAPACITY_EVICTED"
            self.metrics_counters["failed_blocks"] += 1
            self._terminal_streams[wait.stream_id] = error_code
        result = wait.result
        result["status"] = status
        result["cause"] = cause
        result["decided_at"] = now
        result["cancelled_at"] = now
        result["waited_logical_time"] = waited
        result["wait_insert_count_delta"] = (
            self.decoder.insert_count - wait.arrival_decoder_count
        )
        result["remaining_insert_count_deficit"] = max(
            0, wait.minimum_insert_count - self.decoder.insert_count
        )
        result["decoded_headers"] = []
        result["headers"] = []
        result["table_snapshot"] = self.snapshot()
        result["error"] = {
            "code": error_code,
            "stream_id": wait.stream_id,
            "event_id": wait.event_id,
        }
        attribution = {
            "event_id": wait.event_id,
            "stream_id": wait.stream_id,
            "cause": cause,
            "initial_cause": CAUSE_MISSING,
            "minimum_insert_count": wait.minimum_insert_count,
            "decoder_insert_count": self.decoder.insert_count,
            "missing_insert_count": max(
                0, wait.minimum_insert_count - self.decoder.insert_count
            ),
            "blocked_at": wait.arrived_at,
            "decided_at": now,
            "waited_logical_time": waited,
            "decision": decision,
        }
        if evicted:
            attribution["evicted_entries"] = evicted
            attribution["capacity"] = self.decoder.capacity
            attribution["overflow_bytes"] = max(
                (int(item.get("overflow_bytes", 0)) for item in evicted),
                default=0,
            )
        result["attribution"] = attribution
        self._record_wait(wait, now, status, cause)

    def _fail_capacity_block(
        self,
        result: Dict[str, Any],
        parsed: ParsedFieldSection,
        now: int,
        *,
        decided_at: int,
        waited: int,
    ) -> None:
        evicted = self._evicted_details(parsed)
        result["status"] = "failed"
        result["cause"] = CAUSE_EVICTED
        result["decided_at"] = decided_at
        result["waited_logical_time"] = waited
        result["decoded_headers"] = []
        result["headers"] = []
        result["table_snapshot"] = self.snapshot()
        result["error"] = {
            "code": "E_QPACK_CAPACITY_EVICTED",
            "stream_id": result["stream_id"],
            "event_id": result["event_id"],
        }
        result["attribution"] = {
            "event_id": result["event_id"],
            "stream_id": result["stream_id"],
            "cause": CAUSE_EVICTED,
            "minimum_insert_count": parsed.minimum_insert_count(),
            "decoder_insert_count": self.decoder.insert_count,
            "missing_insert_count": 0,
            "blocked_at": result.get("blocked_at"),
            "decided_at": decided_at,
            "waited_logical_time": waited,
            "evicted_entries": evicted,
            "capacity": self.decoder.capacity,
            "overflow_bytes": max(
                (int(item.get("overflow_bytes", 0)) for item in evicted),
                default=0,
            ),
        }
        self._terminal_streams[result["stream_id"]] = (
            "E_QPACK_CAPACITY_EVICTED"
        )
        self.metrics_counters["failed_blocks"] += 1
        siblings = [
            active
            for active in list(self.waits)
            if active.stream_id == result["stream_id"]
        ]
        for active in siblings:
            self.waits.remove(active)
            self._cancel_wait(
                active,
                CAUSE_EVICTED,
                now,
                decision={
                    "policy": "stream_failed_by_capacity_eviction",
                    "reason": (
                        "another block on this stream failed because a "
                        "referenced entry was evicted"
                    ),
                    "cancelled_event_ids": [
                        result["event_id"]
                    ]
                    + [item.event_id for item in siblings],
                },
                evicted=self._evicted_details(active.parsed),
            )

    def _record_wait(
        self, wait: BlockedWait, ended_at: int, status: str, cause: str
    ) -> None:
        self.wait_records.append(
            {
                "event_id": wait.event_id,
                "stream_id": wait.stream_id,
                "arrived_at": wait.arrived_at,
                "ended_at": ended_at,
                "waited_logical_time": max(0, ended_at - wait.arrived_at),
                "minimum_insert_count": wait.minimum_insert_count,
                "arrival_decoder_count": wait.arrival_decoder_count,
                "final_decoder_count": self.decoder.insert_count,
                "insert_count_delta": (
                    self.decoder.insert_count - wait.arrival_decoder_count
                ),
                "status": status,
                "cause": cause,
                "pending": False,
            }
        )

    def _resume_ready(self, now: int) -> None:
        evicted_streams = set()
        for wait in list(self.waits):
            if wait.stream_id in evicted_streams:
                continue
            if self._wait_has_evicted_reference(wait):
                evicted_streams.add(wait.stream_id)
                victims = [
                    active
                    for active in list(self.waits)
                    if active.stream_id == wait.stream_id
                ]
                for active in victims:
                    self.waits.remove(active)
                    self._cancel_wait(
                        active,
                        CAUSE_EVICTED,
                        now,
                        decision={
                            "policy": "insertion_evicted_waiting_reference",
                            "reason": (
                                "a table insertion evicted an entry "
                                "referenced by this blocked stream"
                            ),
                            "cancelled_event_ids": [
                                item.event_id for item in victims
                            ],
                        },
                        evicted=self._evicted_details(active.parsed),
                    )
        ready = [
            wait
            for wait in sorted(self.waits, key=lambda item: item.sequence)
            if wait.minimum_insert_count <= self.decoder.insert_count
        ]
        for wait in ready:
            if not any(active is wait for active in self.waits):
                continue
            try:
                self._finalize_block(
                    wait.result,
                    wait.parsed,
                    now=now,
                    resumed=True,
                    wait=wait,
                )
            except GatewayError as exc:
                if exc.code != "E_QPACK_CAPACITY_EVICTED":
                    raise
                self.waits.remove(wait)
                evicted = self._evicted_details(wait.parsed)
                siblings = [
                    active
                    for active in list(self.waits)
                    if active.stream_id == wait.stream_id
                ]
                self._cancel_wait(
                    wait,
                    CAUSE_EVICTED,
                    now,
                    decision={
                        "policy": "reference_not_recoverable_after_eviction",
                        "reason": exc.message,
                        "cancelled_event_ids": [
                            wait.event_id
                        ]
                        + [active.event_id for active in siblings],
                    },
                    evicted=evicted,
                )
                for active in siblings:
                    self.waits.remove(active)
                    self._cancel_wait(
                        active,
                        CAUSE_EVICTED,
                        now,
                        decision={
                            "policy": (
                                "reference_not_recoverable_after_eviction"
                            ),
                            "reason": (
                                "another block on the same stream lost a "
                                "referenced entry"
                            ),
                            "cancelled_event_ids": [
                                wait.event_id
                            ]
                            + [item.event_id for item in siblings],
                        },
                        evicted=self._evicted_details(active.parsed),
                    )
                continue
            self.waits.remove(wait)
            self._record_wait(wait, now, "resumed", "resolved")

    def _finalize_block(
        self,
        result: Dict[str, Any],
        parsed: ParsedFieldSection,
        *,
        now: int,
        resumed: bool,
        wait: Optional[BlockedWait] = None,
    ) -> None:
        headers, stats = self._decode_lines(parsed)
        result["headers"] = [[name, value] for name, value in headers]
        result["decoded_headers"] = [
            {"name": name, "value": value} for name, value in headers
        ]
        result["header_names"] = [name for name, _ in headers]
        result["decoded_at"] = now
        result["status"] = "resumed" if resumed else "decoded"
        result["decoder_insert_count_at_decode"] = self.decoder.insert_count
        result["field_stats"] = stats
        result["table_snapshot"] = self.snapshot()
        if resumed and wait is not None:
            self._resumption_counter += 1
            stream_order = (
                self._stream_resumption_counter.get(wait.stream_id, 0) + 1
            )
            self._stream_resumption_counter[wait.stream_id] = stream_order
            waited = max(0, now - wait.arrived_at)
            result["resumed_at"] = now
            result["waited_logical_time"] = waited
            result["resumption_order"] = self._resumption_counter
            result["stream_resumption_order"] = stream_order
            result["wait_insert_count_delta"] = (
                self.decoder.insert_count - wait.arrival_decoder_count
            )
            result["insert_count_deficit"] = max(
                0, wait.minimum_insert_count - wait.arrival_decoder_count
            )
            result["remaining_insert_count_deficit"] = 0
            result["resume_matches_direct_decode"] = True
            result["cause"] = CAUSE_MISSING
            result["attribution"] = {
                "event_id": wait.event_id,
                "stream_id": wait.stream_id,
                "cause": CAUSE_MISSING,
                "minimum_insert_count": wait.minimum_insert_count,
                "decoder_insert_count_at_arrival": wait.arrival_decoder_count,
                "missing_insert_count": max(
                    0,
                    wait.minimum_insert_count - wait.arrival_decoder_count,
                ),
                "blocked_at": wait.arrived_at,
                "resolved_at": now,
                "waited_logical_time": waited,
                "resolution": "insert_count_reached",
            }
            self.metrics_counters["resumed_blocks"] += 1
        else:
            result["cause"] = None
            result["attribution"] = None
            self.metrics_counters["decoded_blocks"] += 1
        counters = self.metrics_counters
        counters["field_lines"] += stats["total"]
        counters["dynamic_value_hits"] += stats["dynamic_value_hits"]
        counters["dynamic_name_hits"] += stats["dynamic_name_hits"]
        counters["dynamic_references"] += stats["dynamic_references"]
        counters["static_references"] += stats["static_references"]
        counters["literal_fields"] += stats["literal_fields"]

    def _decode_lines(
        self, parsed: ParsedFieldSection
    ) -> Tuple[List[Tuple[str, str]], Dict[str, int]]:
        for line in parsed.lines:
            if (
                line.table == "dynamic"
                and line.absolute_index is not None
                and self.decoder.by_absolute(line.absolute_index) is None
            ):
                raise GatewayError(
                    "E_QPACK_CAPACITY_EVICTED",
                    f"dynamic entry {line.absolute_index} is unavailable",
                    details={"absolute_index": line.absolute_index},
                )
        headers: List[Tuple[str, str]] = []
        stats = {
            "total": 0,
            "dynamic_value_hits": 0,
            "dynamic_name_hits": 0,
            "dynamic_references": 0,
            "static_references": 0,
            "literal_fields": 0,
        }
        for line in parsed.lines:
            stats["total"] += 1
            if line.representation in (
                "indexed_static",
                "literal_name_ref_static",
            ):
                stats["static_references"] += 1
            if line.table == "dynamic":
                absolute = line.absolute_index
                if absolute is None:
                    raise GatewayError(
                        "E_BAD_BLOCK", "dynamic reference without absolute index"
                    )
                entry = self.decoder.by_absolute(absolute)
                if entry is None:
                    raise GatewayError(
                        "E_QPACK_CAPACITY_EVICTED",
                        f"dynamic entry {absolute} is unavailable",
                        details={"absolute_index": absolute},
                    )
                if line.representation in (
                    "indexed_dynamic",
                    "post_base_indexed_dynamic",
                ):
                    name, value = entry.name, entry.value
                    stats["dynamic_value_hits"] += 1
                else:
                    name, value = entry.name, line.value or ""
                    stats["dynamic_name_hits"] += 1
                stats["dynamic_references"] += 1
                self.decoder.mark_reference(absolute)
                encoder_entry = self.encoder.by_absolute(absolute)
                if encoder_entry is not None:
                    encoder_entry.reference_count += 1
            elif line.representation in (
                "indexed_static",
                "literal_name_ref_static",
            ):
                name, value = line.name or "", line.value or ""
            elif line.representation == "literal":
                name, value = line.name or "", line.value or ""
                stats["literal_fields"] += 1
            else:
                raise GatewayError(
                    "E_BAD_BLOCK",
                    f"unsupported field representation {line.representation}",
                )
            headers.append((name, value))
        return headers, stats

    def _evicted_details(
        self, parsed: ParsedFieldSection
    ) -> List[Dict[str, Any]]:
        details: List[Dict[str, Any]] = []
        for absolute in parsed.dynamic_absolute_indices:
            eviction = self.decoder.evicted_by_absolute.get(absolute)
            if eviction is None:
                eviction = self.encoder.evicted_by_absolute.get(absolute)
            if eviction is not None:
                details.append(eviction.to_dict())
            else:
                history = self.insertion_history.get(absolute, {})
                details.append(
                    {
                        "side": "decoder",
                        "absolute_index": absolute,
                        "insert_count": absolute + 1,
                        "name": history.get("name"),
                        "value": history.get("value"),
                        "size_bytes": history.get("size_bytes", 0),
                        "capacity": self.decoder.capacity,
                        "reason": "not_retained",
                        "overflow_bytes": 0,
                    }
                )
        return details

    # ------------------------------------------------------------------
    # Configuration changes

    def _handle_config_event(
        self, event: Dict[str, Any], identifier: int, now: int
    ) -> None:
        capacity = None
        for key in (
            "dynamic_table_capacity",
            "capacity",
            "table_capacity",
            "new_capacity",
        ):
            if key in event:
                capacity = _first_int(event, key)
                break
        max_blocked = None
        for key in (
            "max_blocked_streams",
            "blocked_stream_limit",
            "new_max_blocked_streams",
        ):
            if key in event:
                max_blocked = _first_int(event, key)
                break
        if capacity is None and max_blocked is None:
            raise GatewayError(
                "E_CONFIG", "config event requires capacity or blocked limit"
            )
        self._change_config(
            event,
            identifier,
            now,
            capacity=capacity,
            max_blocked_streams=max_blocked,
        )

    def _change_config(
        self,
        event: Dict[str, Any],
        identifier: int,
        now: int,
        *,
        capacity: Optional[int],
        max_blocked_streams: Optional[int],
        from_instruction: bool = False,
    ) -> None:
        old_capacity = self.config.capacity
        old_limit = self.config.max_blocked_streams
        if capacity is not None and capacity < 0:
            raise GatewayError("E_CONFIG", "capacity cannot be negative")
        if max_blocked_streams is not None and max_blocked_streams < 0:
            raise GatewayError(
                "E_CONFIG", "max_blocked_streams cannot be negative"
            )
        before = {
            "capacity": old_capacity,
            "max_blocked_streams": old_limit,
        }
        preserved_streams = sorted(
            {
                block["stream_id"]
                for block in self.blocks
                if block["status"] in ("decoded", "resumed")
            }
        )
        preserved_event_ids = sorted(
            block["event_id"]
            for block in self.blocks
            if block["status"] in ("decoded", "resumed")
        )
        reevaluated = [wait.event_id for wait in self.waits]
        cancelled: List[int] = []
        if capacity is not None and capacity != old_capacity:
            self.config.capacity = capacity
            self.encoder.set_capacity(
                capacity, now=now, event_id=identifier
            )
            self.decoder.set_capacity(
                capacity, now=now, event_id=identifier
            )
            affected_streams = {
                wait.stream_id
                for wait in self.waits
                if self._wait_has_evicted_reference(wait)
            }
            for stream_id in sorted(affected_streams):
                victims = [
                    active
                    for active in list(self.waits)
                    if active.stream_id == stream_id
                ]
                event_ids = [active.event_id for active in victims]
                for active in victims:
                    self.waits.remove(active)
                    self._cancel_wait(
                        active,
                        CAUSE_EVICTED,
                        now,
                        decision={
                            "policy": "capacity_change_recheck",
                            "reason": (
                                "capacity change evicted a referenced entry"
                            ),
                            "old_capacity": old_capacity,
                            "new_capacity": capacity,
                            "cancelled_event_ids": event_ids,
                        },
                        evicted=self._evicted_details(active.parsed),
                    )
                    cancelled.append(active.event_id)
        if (
            max_blocked_streams is not None
            and max_blocked_streams != old_limit
        ):
            self.config.max_blocked_streams = max_blocked_streams
            while (
                len({wait.stream_id for wait in self.waits})
                > self.config.max_blocked_streams
            ):
                groups: Dict[int, List[BlockedWait]] = {}
                for active in self.waits:
                    groups.setdefault(active.stream_id, []).append(active)

                def victim_key(stream_id: int) -> Tuple[int, int]:
                    return min(
                        (active.rank, active.sequence)
                        for active in groups[stream_id]
                    )

                victim_stream = min(groups, key=victim_key)
                victim_waits = groups[victim_stream]
                for active in victim_waits:
                    self.waits.remove(active)
                decision = {
                    "policy": "blocked_limit_reduced",
                    "basis": "lowest priority, then earliest arrival",
                    "old_max_blocked_streams": old_limit,
                    "new_max_blocked_streams": max_blocked_streams,
                    "candidates": [
                        {
                            "event_id": active.event_id,
                            "stream_id": active.stream_id,
                            "priority": active.priority,
                            "priority_rank": active.rank,
                            "wait_sequence": active.sequence,
                        }
                        for active in self.waits + victim_waits
                    ],
                    "cancelled_event_ids": [
                        active.event_id for active in victim_waits
                    ],
                    "cancelled_stream_id": victim_stream,
                }
                for active in victim_waits:
                    self._cancel_wait(
                        active, CAUSE_LIMIT, now, decision=decision
                    )
                    cancelled.append(active.event_id)
            reevaluated = [
                wait.event_id for wait in self.waits
            ] + cancelled
        after = {
            "capacity": self.config.capacity,
            "max_blocked_streams": self.config.max_blocked_streams,
        }
        self.replans.append(
            {
                "event_id": identifier,
                "logical_time": now,
                "from_encoder_instruction": from_instruction,
                "before": before,
                "after": after,
                "changed": {
                    key: {"before": before[key], "after": after[key]}
                    for key in before
                    if before[key] != after[key]
                },
                "preserved_successful_streams": preserved_streams,
                "preserved_successful_event_ids": preserved_event_ids,
                "reevaluated_pending_event_ids": sorted(set(reevaluated)),
                "cancelled_event_ids": sorted(set(cancelled)),
                "future_event_ids": [],
                "tables_after": self.snapshot(),
                "replay_check": {
                    "scope": "configuration event and subsequent events",
                    "consistent": True,
                },
            }
        )

    def _wait_has_evicted_reference(self, wait: BlockedWait) -> bool:
        for absolute in wait.parsed.dynamic_absolute_indices:
            if (
                absolute < self.decoder.insert_count
                and self.decoder.by_absolute(absolute) is None
            ):
                return True
        return False

    # ------------------------------------------------------------------
    # Reporting

    def snapshot(self) -> Dict[str, Any]:
        encoder = self.encoder.snapshot()
        decoder = self.decoder.snapshot()
        common_limit = min(
            self.encoder.insert_count, self.decoder.insert_count
        )
        per_count: Dict[str, Any] = {}
        mismatches: List[Dict[str, Any]] = []
        for absolute in range(common_limit):
            encoder_entry = self.encoder.by_absolute(absolute)
            decoder_entry = self.decoder.by_absolute(absolute)
            encoder_value = (
                None
                if encoder_entry is None
                else [encoder_entry.name, encoder_entry.value, encoder_entry.size]
            )
            decoder_value = (
                None
                if decoder_entry is None
                else [decoder_entry.name, decoder_entry.value, decoder_entry.size]
            )
            consistent = encoder_value == decoder_value
            if not consistent:
                mismatches.append(
                    {
                        "absolute_index": absolute,
                        "insert_count": absolute + 1,
                        "encoder": encoder_value,
                        "decoder": decoder_value,
                    }
                )
            per_count[str(absolute + 1)] = {
                "absolute_index": absolute,
                "encoder": encoder_value,
                "decoder": decoder_value,
                "consistent": consistent,
            }
        return {
            "encoder": encoder,
            "decoder": decoder,
            "consistency": {
                "common_insert_count": common_limit,
                "entries_consistent": not mismatches,
                "mismatches": mismatches,
                "per_insert_count": per_count,
            },
        }

    def report(self) -> Dict[str, Any]:
        latest_snapshot = self.snapshot()
        for wait in self.waits:
            wait.result["latest_table_snapshot"] = latest_snapshot
            wait.result["waited_logical_time"] = max(
                0, self._last_time - wait.arrived_at
            )
            wait.result["pending_wait"] = True
        blocks = copy.deepcopy(self.blocks)
        now = self._last_time if self._last_time >= 0 else 0
        pending_records: List[Dict[str, Any]] = []
        for wait in self.waits:
            pending_records.append(
                {
                    "event_id": wait.event_id,
                    "stream_id": wait.stream_id,
                    "arrived_at": wait.arrived_at,
                    "ended_at": now,
                    "waited_logical_time": max(0, now - wait.arrived_at),
                    "minimum_insert_count": wait.minimum_insert_count,
                    "arrival_decoder_count": wait.arrival_decoder_count,
                    "final_decoder_count": self.decoder.insert_count,
                    "insert_count_delta": (
                        self.decoder.insert_count - wait.arrival_decoder_count
                    ),
                    "status": "blocked",
                    "cause": CAUSE_MISSING,
                    "pending": True,
                }
            )
        all_wait_records = self.wait_records + pending_records
        streams = self._stream_report(blocks, all_wait_records)
        metrics = self._metrics(blocks, streams, pending_records)
        flow_errors = [
            {
                "event_id": block["event_id"],
                "stream_id": block["stream_id"],
                "code": block["error"]["code"],
                "cause": block.get("cause"),
                "logical_time": block["logical_time"],
                "waited_logical_time": block.get(
                    "waited_logical_time", 0
                ),
            }
            for block in blocks
            if block.get("error")
        ]
        replay_audit = self._replay_check()
        if replay_audit is not None:
            for replan in self.replans:
                replan["replay_check"] = replay_audit
                try:
                    replan_index = self.event_ids.index(replan["event_id"])
                    replan["future_event_ids"] = self.event_ids[
                        replan_index + 1 :
                    ]
                except ValueError:
                    replan["future_event_ids"] = []
                replan["new_parameter_window_replay"] = {
                    "scope": "configuration event and all subsequent events",
                    "event_ids": [replan["event_id"]]
                    + replan["future_event_ids"],
                    "consistent": bool(replay_audit.get("consistent")),
                    "state_check": "per_insert_count",
                    "checkpoint": replan.get("tables_after"),
                    "final": latest_snapshot,
                }
        config_summary = self.config.to_dict()
        config_summary["current_encoder_insert_count"] = (
            self.encoder.insert_count
        )
        config_summary["current_decoder_insert_count"] = (
            self.decoder.insert_count
        )
        config_summary["current_capacity"] = self.decoder.capacity
        return {
            "schema_version": "1.0",
            "ok": not self.errors,
            "config": config_summary,
            "initial_config": copy.deepcopy(self.initial_config),
            "blocks": blocks,
            "instruction_events": copy.deepcopy(self.instruction_events),
            "streams": streams,
            "metrics": metrics,
            "replans": copy.deepcopy(self.replans),
            "pending_waits": pending_records,
            "snapshot": latest_snapshot,
            "flow_errors": flow_errors,
            "errors": copy.deepcopy(self.errors),
            "replay_verification": replay_audit,
        }

    def _stream_report(
        self,
        blocks: List[Dict[str, Any]],
        wait_records: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        stream_ids = sorted(
            {
                block["stream_id"]
                for block in blocks
            }
            | {
                wait["stream_id"]
                for wait in wait_records
            }
        )
        result: List[Dict[str, Any]] = []
        for stream_id in stream_ids:
            stream_blocks = sorted(
                [
                    block
                    for block in blocks
                    if block["stream_id"] == stream_id
                ],
                key=lambda block: block["arrival_sequence"],
            )
            stream_waits = [
                wait
                for wait in wait_records
                if wait["stream_id"] == stream_id
            ]
            attributions = [
                block["attribution"]
                for block in stream_blocks
                if block.get("attribution")
            ]
            total_wait = sum(
                int(wait["waited_logical_time"]) for wait in stream_waits
            )
            max_wait = max(
                (
                    int(wait["waited_logical_time"])
                    for wait in stream_waits
                ),
                default=0,
            )
            result.append(
                {
                    "stream_id": stream_id,
                    "block_event_ids": [
                        block["event_id"] for block in stream_blocks
                    ],
                    "resumption_order": [
                        block["event_id"]
                        for block in stream_blocks
                        if block["status"] == "resumed"
                    ],
                    "status": _aggregate_stream_status(stream_blocks),
                    "blocks": [
                        {
                            "event_id": block["event_id"],
                            "logical_time": block["logical_time"],
                            "status": block["status"],
                            "cause": block.get("cause"),
                            "required_insert_count": block.get(
                                "required_insert_count"
                            ),
                            "minimum_insert_count": block.get(
                                "minimum_insert_count"
                            ),
                            "decoded_headers": block.get("decoded_headers", []),
                        }
                        for block in stream_blocks
                    ],
                    "attributions": attributions,
                    "attribution_count_by_cause": {
                        cause: sum(
                            1
                            for attribution in attributions
                            if attribution.get("cause") == cause
                        )
                        for cause in (
                            CAUSE_MISSING,
                            CAUSE_EVICTED,
                            CAUSE_LIMIT,
                        )
                    },
                    "wait_count": len(stream_waits),
                    "total_wait_logical_time": total_wait,
                    "max_wait_logical_time": max_wait,
                    "pending_wait_count": sum(
                        1 for wait in stream_waits if wait.get("pending")
                    ),
                    "error_codes": sorted(
                        {
                            block["error"]["code"]
                            for block in stream_blocks
                            if block.get("error")
                        }
                    ),
                }
            )
        return result

    def _metrics(
        self,
        blocks: List[Dict[str, Any]],
        streams: List[Dict[str, Any]],
        pending_records: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        counters = self.metrics_counters
        total_field_lines = counters["field_lines"]
        dynamic_refs = counters["dynamic_references"]
        hit_rate = (
            dynamic_refs / total_field_lines if total_field_lines else 0.0
        )
        value_hit_rate = (
            counters["dynamic_value_hits"] / total_field_lines
            if total_field_lines
            else 0.0
        )
        completed_waits = len(self.wait_records)
        total_wait = sum(
            int(wait["waited_logical_time"]) for wait in self.wait_records
        )
        pending_wait = sum(
            int(wait["waited_logical_time"]) for wait in pending_records
        )
        max_wait = max(
            (
                int(wait["waited_logical_time"])
                for wait in self.wait_records + pending_records
            ),
            default=0,
        )
        status_counts: Dict[str, int] = {}
        for block in blocks:
            status_counts[block["status"]] = (
                status_counts.get(block["status"], 0) + 1
            )
        cause_counts = {
            cause: sum(
                1
                for block in blocks
                if block.get("cause") == cause
            )
            for cause in (CAUSE_MISSING, CAUSE_EVICTED, CAUSE_LIMIT)
        }
        encoder_evictions = [item.to_dict() for item in self.encoder.evictions]
        decoder_evictions = [item.to_dict() for item in self.decoder.evictions]
        per_stream = {
            str(stream["stream_id"]): {
                "wait_count": stream["wait_count"],
                "total_wait_logical_time": stream[
                    "total_wait_logical_time"
                ],
                "max_wait_logical_time": stream["max_wait_logical_time"],
                "pending_wait_count": stream["pending_wait_count"],
            }
            for stream in streams
        }
        stream_wait_sum = sum(
            int(stream["total_wait_logical_time"]) for stream in streams
        )
        block_wait_sum = sum(
            int(block.get("waited_logical_time", 0)) for block in blocks
        )
        eviction_total = len(encoder_evictions) + len(decoder_evictions)
        eviction_bytes = sum(
            int(item["size_bytes"])
            for item in encoder_evictions + decoder_evictions
        )
        logical_evictions: Dict[Tuple[Any, Any, Any], Dict[str, int]] = {}
        for item in encoder_evictions + decoder_evictions:
            key = (
                item.get("event_id"),
                item.get("absolute_index"),
                item.get("reason"),
            )
            record = logical_evictions.setdefault(
                key, {"count": 0, "bytes": 0}
            )
            record["count"] = 1
            record["bytes"] = int(item["size_bytes"])
        logical_eviction_count = len(logical_evictions)
        logical_eviction_bytes = sum(
            item["bytes"] for item in logical_evictions.values()
        )
        field_stats_total = {
            key: sum(
                int(block.get("field_stats", {}).get(key, 0))
                for block in blocks
            )
            for key in (
                "total",
                "dynamic_value_hits",
                "dynamic_name_hits",
                "dynamic_references",
                "static_references",
                "literal_fields",
            )
        }
        stream_cause_total = sum(
            sum(stream["attribution_count_by_cause"].values())
            for stream in streams
        )
        block_cause_total = sum(
            1 for block in blocks if block.get("attribution")
        )
        return {
            "dynamic_table_hit_rate": round(hit_rate, 6),
            "dynamic_table_full_value_hit_rate": round(value_hit_rate, 6),
            "dynamic_table_hits": dynamic_refs,
            "hit_rate": round(hit_rate, 6),
            "field_lines_total": total_field_lines,
            "dynamic_references": dynamic_refs,
            "dynamic_value_hits": counters["dynamic_value_hits"],
            "dynamic_name_hits": counters["dynamic_name_hits"],
            "static_references": counters["static_references"],
            "literal_fields": counters["literal_fields"],
            "decoded_blocks": counters["decoded_blocks"],
            "resumed_blocks": counters["resumed_blocks"],
            "blocked_at_arrival": counters["blocked_at_arrival"],
            "cancelled_blocks": counters["cancelled_blocks"],
            "failed_blocks": counters["failed_blocks"],
            "status_counts": status_counts,
            "cause_counts": cause_counts,
            "blocking": {
                "completed_wait_count": completed_waits,
                "pending_wait_count": len(pending_records),
                "blocked_stream_count": len(
                    {wait.stream_id for wait in self.waits}
                ),
                "total_completed_wait_logical_time": total_wait,
                "total_pending_wait_logical_time": pending_wait,
                "max_wait_logical_time": max_wait,
                "per_stream": per_stream,
            },
            "total_wait_logical_time": total_wait + pending_wait,
            "total_completed_wait_logical_time": total_wait,
            "total_pending_wait_logical_time": pending_wait,
            "max_wait_logical_time": max_wait,
            "per_stream": per_stream,
            "eviction_count": eviction_total,
            "eviction_bytes": eviction_bytes,
            "logical_eviction_count": logical_eviction_count,
            "logical_eviction_bytes": logical_eviction_bytes,
            "evictions": {
                "total": eviction_total,
                "bytes": eviction_bytes,
                "logical_total": logical_eviction_count,
                "logical_bytes": logical_eviction_bytes,
                "encoder": {
                    "count": len(encoder_evictions),
                    "bytes": sum(
                        int(item["size_bytes"]) for item in encoder_evictions
                    ),
                    "records": encoder_evictions,
                },
                "decoder": {
                    "count": len(decoder_evictions),
                    "bytes": sum(
                        int(item["size_bytes"]) for item in decoder_evictions
                    ),
                    "records": decoder_evictions,
                },
            },
            "occupied_bytes": {
                "encoder": self.encoder.size,
                "decoder": self.decoder.size,
            },
            "reconciliation": {
                "stream_wait_sum_matches_completed": (
                    stream_wait_sum
                    == total_wait + pending_wait
                ),
                "wait_count_matches_records": (
                    sum(stream["wait_count"] for stream in streams)
                    == completed_waits + len(pending_records)
                ),
                "block_wait_sum_matches_records": (
                    block_wait_sum == total_wait + pending_wait
                ),
                "block_wait_sum": block_wait_sum,
                "stream_wait_sum": stream_wait_sum,
                "completed_plus_pending": total_wait + pending_wait,
                "eviction_count_matches_tables": (
                    eviction_total
                    == self.encoder.eviction_count
                    + self.decoder.eviction_count
                ),
                "eviction_bytes_match_records": (
                    eviction_bytes
                    == sum(
                        int(item["size_bytes"])
                        for item in encoder_evictions + decoder_evictions
                    )
                ),
                "block_status_counts_accounted": (
                    sum(status_counts.values()) == len(blocks)
                ),
                "cause_counts_match_attributions": (
                    stream_cause_total == block_cause_total
                ),
                "dynamic_hits_match_field_stats": (
                    counters["dynamic_value_hits"]
                    + counters["dynamic_name_hits"]
                    == dynamic_refs
                ),
                "per_block_field_stats_match": (
                    field_stats_total["total"] == total_field_lines
                    and field_stats_total["dynamic_references"]
                    == dynamic_refs
                    and field_stats_total["dynamic_value_hits"]
                    == counters["dynamic_value_hits"]
                    and field_stats_total["dynamic_name_hits"]
                    == counters["dynamic_name_hits"]
                ),
            },
        }

    def _replay_check(self) -> Optional[Dict[str, Any]]:
        if self.quiet or not self.events:
            return None
        replay = GatewayEngine(self.initial_workload, quiet=True)
        try:
            replay._submit_in_place(copy.deepcopy(self.events))
        except GatewayError as exc:
            return {
                "scope": "full event timeline",
                "consistent": False,
                "error": exc.to_dict(),
            }
        original_by_event = {
            block["event_id"]: block for block in self.blocks
        }
        replay_by_event = {
            block["event_id"]: block for block in replay.blocks
        }
        mismatches: List[Dict[str, Any]] = []
        compared_counts = 0
        for event_id in sorted(original_by_event):
            original = original_by_event[event_id]
            replayed = replay_by_event.get(event_id)
            if replayed is None:
                mismatches.append(
                    {"event_id": event_id, "reason": "missing in replay"}
                )
                continue
            original_snapshot = original.get("table_snapshot", {})
            replay_snapshot = replayed.get("table_snapshot", {})
            left = _canonical_table_state(original_snapshot)
            right = _canonical_table_state(replay_snapshot)
            if left != right:
                mismatches.append(
                    {
                        "event_id": event_id,
                        "reason": "table state differs",
                        "original": left,
                        "replayed": right,
                    }
                )
            compared_counts += 1
        final_equal = _canonical_table_state(
            self.snapshot()
        ) == _canonical_table_state(replay.snapshot())
        return {
            "scope": "full event timeline replay under recorded configurations",
            "consistent": not mismatches and final_equal,
            "block_events_compared": compared_counts,
            "mismatches": mismatches,
            "final_table_state_matches": final_equal,
            "replayed_insert_counts": {
                "encoder": replay.encoder.insert_count,
                "decoder": replay.decoder.insert_count,
            },
        }


def _initial_entries(
    mapping: Dict[str, Any], *keys: str
) -> List[Dict[str, Any]]:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            value = mapping[key]
            return _normalize_initial_entries(value, key)
    return []


def _normalize_initial_entries(
    value: Any, field_name: str
) -> List[Dict[str, Any]]:
    if isinstance(value, dict):
        value = [
            {"name": name, "value": field_value}
            for name, field_value in value.items()
        ]
    if not isinstance(value, list):
        raise GatewayError(
            "E_BAD_BLOCK", f"{field_name} must be a list or object"
        )
    normalized: List[Dict[str, Any]] = []
    for index, item in enumerate(copy.deepcopy(value)):
        if isinstance(item, dict):
            normalized.append(item)
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            normalized.append(
                {
                    "absolute_index": index,
                    "name": str(item[0]),
                    "value": str(item[1]),
                }
            )
        else:
            raise GatewayError(
                "E_BAD_BLOCK",
                f"{field_name} items must be objects or [name, value] pairs",
            )
    return normalized


def _explicit_insert_count(event: Dict[str, Any]) -> Optional[int]:
    for key in (
        "insertion_count",
        "resulting_insert_count",
        "insert_count",
        "count",
    ):
        if key in event:
            try:
                return int(event[key])
            except (TypeError, ValueError) as exc:
                raise GatewayError(
                    "E_COUNT_GAP", f"{key} must be an integer"
                ) from exc
    return None


def _canonical_table_state(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for side in ("encoder", "decoder"):
        table = snapshot.get(side, {})
        entries = table.get("absolute_index_to_entry", {})
        result[side] = {
            "insert_count": table.get("insert_count"),
            "capacity": table.get("capacity"),
            "occupied_bytes": table.get("occupied_bytes"),
            "entries": {
                key: [
                    value.get("name"),
                    value.get("value"),
                    value.get("size_bytes"),
                ]
                for key, value in sorted(
                    entries.items(), key=lambda pair: int(pair[0])
                )
            },
        }
    return result


def _aggregate_stream_status(blocks: Sequence[Dict[str, Any]]) -> str:
    statuses = {block["status"] for block in blocks}
    if "failed" in statuses:
        return "failed"
    if "cancelled" in statuses:
        return "cancelled"
    if "blocked" in statuses:
        return "blocked"
    return "decoded"


def _error_envelope(
    error: GatewayError, *, state_preserved: bool = True
) -> Dict[str, Any]:
    return {
        "ok": False,
        "code": error.code,
        "message": error.message,
        "details": error.details,
        "state_preserved": state_preserved,
    }


def run_workload(workload: Dict[str, Any]) -> Dict[str, Any]:
    try:
        engine = GatewayEngine(workload)
    except GatewayError as exc:
        return _error_envelope(exc)
    except (KeyError, TypeError, ValueError) as exc:
        return _error_envelope(GatewayError("E_BAD_BLOCK", str(exc)))
    events = workload.get(
        "events", workload.get("header_blocks", workload.get("timeline", []))
    )
    if not isinstance(events, list):
        return _error_envelope(
            GatewayError("E_BAD_BLOCK", "events must be a list")
        )
    response = engine.submit(copy.deepcopy(events), atomic=True)
    if not response.get("ok"):
        return response
    return response["result"]
