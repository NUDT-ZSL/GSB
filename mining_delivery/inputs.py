"""Input parsing and business-level validation."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .timeutil import InvalidLogicalTime, time_sort_key


RESULT_ALIASES = {
    "ack_success": "ack_success",
    "ack_ok": "ack_success",
    "success": "ack_success",
    "确认成功": "ack_success",
    "ack_lost": "ack_lost",
    "commit_lost": "ack_lost",
    "lost": "ack_lost",
    "确认丢失": "ack_lost",
    "rebalance": "rebalance",
    "rebalanced": "rebalance",
    "重平衡": "rebalance",
}


@dataclass(frozen=True)
class Message:
    partition: str
    offset: int
    message_id: str
    business_time: Any
    business_time_key: Tuple[int, Any]
    monitor_type: str
    source_index: int

    def as_reference(self) -> Dict[str, Any]:
        return {
            "partition": self.partition,
            "offset": self.offset,
            "message_id": self.message_id,
            "business_time": self.business_time,
            "monitor_type": self.monitor_type,
        }


@dataclass(frozen=True)
class Event:
    logical_time: Any
    logical_time_key: Tuple[int, Any]
    consumer_id: str
    group_id: str
    partition: str
    fetch_start: Optional[int]
    fetch_end: Optional[int]
    result: str
    source_index: int
    raw: Mapping[str, Any] = field(compare=False, repr=False)


@dataclass
class Dataset:
    messages: List[Message]
    events: List[Event]
    partitions: Dict[str, List[Message]]
    messages_by_offset: Dict[str, Dict[int, Message]]
    errors: List[Dict[str, Any]]


def _error(code: str, message: str, source_index: Any = None, raw: Any = None) -> Dict[str, Any]:
    result: Dict[str, Any] = {"code": code, "message": message}
    if source_index is not None:
        result["source_index"] = source_index
    if raw is not None:
        result["input"] = raw
    return result


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _messages_list(document: Any, errors: List[Dict[str, Any]]) -> Tuple[Any, Dict[str, Any]]:
    declared: Dict[str, Any] = {}
    if isinstance(document, list):
        return document, declared
    if not isinstance(document, dict):
        errors.append(_error("E_MESSAGES_SCHEMA", "messages document must be an object or array"))
        return [], declared

    if "messages" in document:
        messages = document.get("messages")
        partitions = document.get("partitions")
        if isinstance(partitions, dict):
            declared = partitions
        if not isinstance(messages, list):
            errors.append(_error("E_MESSAGES_SCHEMA", "messages field must be an array"))
            return [], declared
        return messages, declared

    partitions = document.get("partitions")
    if isinstance(partitions, dict):
        flattened: List[Any] = []
        for partition, records in partitions.items():
            if not isinstance(records, list):
                errors.append(
                    _error(
                        "E_MESSAGES_SCHEMA",
                        "partition message list must be an array",
                        raw={"partition": partition},
                    )
                )
                continue
            declared[partition] = records
            for record in records:
                if isinstance(record, dict):
                    if (
                        "partition" in record
                        and record.get("partition") != partition
                    ):
                        errors.append(
                            _error(
                                "E_PARTITION_MISMATCH",
                                "message partition does not match its partition key",
                                raw=record,
                            )
                        )
                        continue
                    if "partition" not in record:
                        record = dict(record)
                        record["partition"] = partition
                flattened.append(record)
        return flattened, declared

    errors.append(
        _error("E_MESSAGES_SCHEMA", "messages document needs 'messages' or 'partitions'")
    )
    return [], declared


def _parse_messages(document: Any, errors: List[Dict[str, Any]]) -> Tuple[List[Message], Dict[str, List[Message]]]:
    raw_messages, declared = _messages_list(document, errors)
    partitions: Dict[str, List[Message]] = {str(name): [] for name in declared}
    last_offset: Dict[str, int] = {}
    parsed: List[Message] = []

    for index, raw in enumerate(raw_messages):
        if not isinstance(raw, dict):
            errors.append(
                _error("E_MESSAGE_SCHEMA", "message must be an object", source_index=index, raw=raw)
            )
            continue

        partition = raw.get("partition")
        offset = raw.get("offset")
        message_id = raw.get("message_id")
        monitor_type = raw.get("monitor_type")
        business_time = raw.get("business_time")

        if not isinstance(partition, str) or not partition.strip():
            errors.append(
                _error("E_MESSAGE_SCHEMA", "message partition must be a non-empty string", index, raw)
            )
            continue
        if declared and partition not in declared:
            errors.append(
                _error(
                    "E_PARTITION_MISMATCH",
                    "message partition is not declared by the message document",
                    index,
                    raw,
                )
            )
            continue
        if not _is_int(offset) or offset < 0:
            errors.append(
                _error("E_MESSAGE_SCHEMA", "message offset must be a non-negative integer", index, raw)
            )
            continue
        if not isinstance(message_id, str) or not message_id.strip():
            errors.append(
                _error("E_MESSAGE_SCHEMA", "message_id must be a non-empty string", index, raw)
            )
            continue
        if not isinstance(monitor_type, str) or not monitor_type.strip():
            errors.append(
                _error("E_MESSAGE_SCHEMA", "monitor_type must be a non-empty string", index, raw)
            )
            continue
        try:
            business_time_key = time_sort_key(business_time)
        except InvalidLogicalTime:
            errors.append(
                _error("E_MESSAGE_TIME", "business_time must be an ISO-8601 or numeric tick", index, raw)
            )
            continue

        if partition in last_offset and offset <= last_offset[partition]:
            errors.append(
                _error(
                    "E_OFFSET_NOT_MONOTONIC",
                    "partition offsets must be strictly increasing in input order",
                    index,
                    raw,
                )
            )
            continue

        message = Message(
            partition=partition,
            offset=offset,
            message_id=message_id,
            business_time=business_time,
            business_time_key=business_time_key,
            monitor_type=monitor_type,
            source_index=index,
        )
        parsed.append(message)
        partitions.setdefault(partition, []).append(message)
        last_offset[partition] = offset

    for records in partitions.values():
        records.sort(key=lambda item: item.offset)
    parsed.sort(key=lambda item: (item.partition, item.offset))
    return parsed, partitions


def _events_list(document: Any, errors: List[Dict[str, Any]]) -> List[Any]:
    if isinstance(document, list):
        return document
    if isinstance(document, dict) and isinstance(document.get("events"), list):
        return document["events"]
    errors.append(_error("E_EVENTS_SCHEMA", "events document must be an array or contain an events array"))
    return []


def _parse_events(
    document: Any,
    partitions: Mapping[str, List[Message]],
    errors: List[Dict[str, Any]],
) -> List[Event]:
    raw_events = _events_list(document, errors)
    parsed: List[Event] = []

    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            errors.append(
                _error("E_EVENT_SCHEMA", "event must be an object", source_index=index, raw=raw)
            )
            continue

        logical_time = raw.get("logical_time")
        consumer_id = raw.get("consumer_id")
        group_id = raw.get("group_id", "default-group")
        partition = raw.get("partition")
        result = raw.get("result")

        if not isinstance(consumer_id, str) or not consumer_id.strip():
            errors.append(
                _error("E_EVENT_SCHEMA", "consumer_id must be a non-empty string", index, raw)
            )
            continue
        if not isinstance(group_id, str) or not group_id.strip():
            errors.append(
                _error("E_EVENT_SCHEMA", "group_id must be a non-empty string", index, raw)
            )
            continue
        if not isinstance(partition, str) or not partition.strip():
            errors.append(
                _error("E_EVENT_SCHEMA", "event partition must be a non-empty string", index, raw)
            )
            continue
        try:
            logical_key = time_sort_key(logical_time)
        except InvalidLogicalTime:
            errors.append(
                _error("E_EVENT_TIME", "logical_time must be an ISO-8601 or numeric tick", index, raw)
            )
            continue

        normalized_result = RESULT_ALIASES.get(result)
        if normalized_result is None:
            errors.append(
                _error("E_EVENT_RESULT", "result must be ack_success, ack_lost, or rebalance", index, raw)
            )
            continue

        if normalized_result == "rebalance":
            start = raw.get("fetch_start")
            end = raw.get("fetch_end")
            if start is None and end is None:
                fetch_start = None
                fetch_end = None
            elif _is_int(start) and _is_int(end) and 0 <= start <= end:
                fetch_start = start
                fetch_end = end
            else:
                errors.append(
                    _error(
                        "E_OFFSET_RANGE",
                        "rebalance fetch window must be null or non-negative start <= end",
                        index,
                        raw,
                    )
                )
                continue
        else:
            start = raw.get("fetch_start")
            end = raw.get("fetch_end")
            if not _is_int(start) or not _is_int(end) or start < 0 or start > end:
                errors.append(
                    _error(
                        "E_OFFSET_RANGE",
                        "fetch_start/fetch_end must satisfy 0 <= start <= end",
                        index,
                        raw,
                    )
                )
                continue
            fetch_start = start
            fetch_end = end

        if partition not in partitions:
            errors.append(
                _error(
                    "E_PARTITION_MISMATCH",
                    "event partition is not present in the message stream",
                    index,
                    raw,
                )
            )
            continue

        parsed.append(
            Event(
                logical_time=logical_time,
                logical_time_key=logical_key,
                consumer_id=consumer_id,
                group_id=group_id,
                partition=partition,
                fetch_start=fetch_start,
                fetch_end=fetch_end,
                result=normalized_result,
                source_index=index,
                raw=raw,
            )
        )
    return parsed


def parse_inputs(messages_document: Any, events_document: Any) -> Dataset:
    errors: List[Dict[str, Any]] = []
    messages, partitions = _parse_messages(messages_document, errors)
    events = _parse_events(events_document, partitions, errors)
    by_offset = {
        partition: {message.offset: message for message in records}
        for partition, records in partitions.items()
    }
    return Dataset(
        messages=messages,
        events=events,
        partitions=partitions,
        messages_by_offset=by_offset,
        errors=errors,
    )


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_input_files(messages_path: str, events_path: str) -> Dataset:
    return parse_inputs(
        _read_json(Path(messages_path)),
        _read_json(Path(events_path)),
    )


def event_sort_key(event: Event) -> Tuple[Any, ...]:
    """Canonical ordering independent of the order in the input file."""

    start = -1 if event.fetch_start is None else event.fetch_start
    end = -1 if event.fetch_end is None else event.fetch_end
    return (
        event.logical_time_key,
        event.partition,
        event.group_id,
        event.consumer_id,
        event.result,
        start,
        end,
        json.dumps(event.raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
    )


def canonical_events(events: Iterable[Event]) -> List[Event]:
    return sorted(events, key=event_sort_key)
