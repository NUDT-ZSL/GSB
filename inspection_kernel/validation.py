"""Field validation and deterministic timeline construction."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .models import Bundle, Timeline, TimelineEvent


E_MSG_FIELD = "E_MSG_FIELD"
E_MSG_VERSION = "E_MSG_VERSION"


class _Reject(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _json_canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def build_timeline(bundle: Bundle) -> Timeline:
    accepted: list[dict[str, Any]] = []
    rejections: list[dict[str, Any]] = []

    for stream_name, records in (("message", bundle.messages), ("ack", bundle.acks)):
        last_logical_time: int | None = None
        for wrapped in records:
            source_index = wrapped["_source_index"]
            raw_text = wrapped["_raw_text"]
            data = wrapped["_data"]
            parse_error = wrapped["_parse_error"]
            if parse_error is not None:
                rejections.append(
                    _rejection(stream_name, source_index, None, E_MSG_FIELD, f"invalid_json: {parse_error}", raw_text)
                )
                continue
            if not isinstance(data, dict):
                rejections.append(
                    _rejection(stream_name, source_index, data, E_MSG_FIELD, "record_not_object", raw_text)
                )
                continue

            record_id = data.get("record_id")
            logical_time = data.get("logical_time")
            try:
                if not isinstance(record_id, str) or not record_id:
                    raise _Reject(E_MSG_FIELD, "record_id_missing_or_not_string")
                if not _is_int(logical_time) or logical_time < 0:
                    raise _Reject(E_MSG_FIELD, "logical_time_missing_or_invalid")
                if last_logical_time is not None and logical_time < last_logical_time:
                    raise _Reject(E_MSG_FIELD, "logical_time_regressed")

                device_key = data.get("device_key")
                if not isinstance(device_key, str) or not device_key:
                    raise _Reject(E_MSG_FIELD, "device_key_missing_or_not_string")
                device = bundle.devices.get(device_key)
                if device is None:
                    raise _Reject(E_MSG_FIELD, "device_key_not_in_inventory")

                if "version" not in data:
                    raise _Reject(E_MSG_FIELD, "version_missing")
                version = data.get("version")
                if not _is_int(version):
                    raise _Reject(E_MSG_VERSION, "version_not_integer")
                if version < 0 or version > bundle.max_state_version:
                    raise _Reject(E_MSG_VERSION, "version_out_of_bounds")

                if stream_name == "message":
                    produced_at = data.get("produced_at")
                    if not _is_int(produced_at) or produced_at < 0:
                        raise _Reject(E_MSG_FIELD, "produced_at_missing_or_invalid")
                    if produced_at > logical_time:
                        raise _Reject(E_MSG_FIELD, "produced_at_is_in_future")
                    target = data.get("target_terminal")
                    if not isinstance(target, str) or target not in device.terminal_ids:
                        raise _Reject(E_MSG_FIELD, "target_terminal_unknown")
                    payload = data.get("payload")
                    if not isinstance(payload, dict):
                        raise _Reject(E_MSG_FIELD, "payload_missing_or_not_object")
                    accepted.append(
                        {
                            "kind": "message",
                            "record_id": record_id,
                            "logical_time": logical_time,
                            "device_key": device_key,
                            "version": version,
                            "produced_at": produced_at,
                            "confirmed_at": None,
                            "target_terminal": target,
                            "terminal_id": None,
                            "payload": payload,
                            "source_index": source_index,
                            "raw": data,
                        }
                    )
                else:
                    confirmed_at = data.get("confirmed_at")
                    if not _is_int(confirmed_at) or confirmed_at < 0:
                        raise _Reject(E_MSG_FIELD, "confirmed_at_missing_or_invalid")
                    if confirmed_at > logical_time:
                        raise _Reject(E_MSG_FIELD, "confirmed_at_is_in_future")
                    terminal = data.get("terminal_id")
                    if not isinstance(terminal, str) or terminal not in device.terminal_ids:
                        raise _Reject(E_MSG_FIELD, "terminal_id_unknown")
                    accepted.append(
                        {
                            "kind": "ack",
                            "record_id": record_id,
                            "logical_time": logical_time,
                            "device_key": device_key,
                            "version": version,
                            "produced_at": None,
                            "confirmed_at": confirmed_at,
                            "target_terminal": None,
                            "terminal_id": terminal,
                            "payload": {},
                            "source_index": source_index,
                            "raw": data,
                        }
                    )
                last_logical_time = logical_time
            except _Reject as exc:
                rejections.append(
                    _rejection(stream_name, source_index, data, exc.code, exc.reason, raw_text)
                )

    def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        return (
            item["logical_time"],
            0 if item["kind"] == "ack" else 1,
            item["device_key"],
            item["version"],
            item.get("target_terminal") or item.get("terminal_id") or "",
            item["source_index"],
            item["record_id"],
        )

    accepted.sort(key=sort_key)
    events: list[TimelineEvent] = []
    message_seq = 0
    for event_seq, item in enumerate(accepted, start=1):
        if item["kind"] == "message":
            message_seq += 1
            current_message_seq: int | None = message_seq
        else:
            current_message_seq = None
        events.append(
            TimelineEvent(
                event_seq=event_seq,
                message_seq=current_message_seq,
                kind=item["kind"],
                record_id=item["record_id"],
                logical_time=item["logical_time"],
                device_key=item["device_key"],
                version=item["version"],
                produced_at=item["produced_at"],
                confirmed_at=item["confirmed_at"],
                target_terminal=item["target_terminal"],
                terminal_id=item["terminal_id"],
                payload=item["payload"],
                source_index=item["source_index"],
            )
        )

    digest_payload = [
        {
            "event_seq": event.event_seq,
            "message_seq": event.message_seq,
            "kind": event.kind,
            "record_id": event.record_id,
            "logical_time": event.logical_time,
            "device_key": event.device_key,
            "version": event.version,
            "produced_at": event.produced_at,
            "confirmed_at": event.confirmed_at,
            "target_terminal": event.target_terminal,
            "terminal_id": event.terminal_id,
            "payload": event.payload,
            "source_index": event.source_index,
        }
        for event in events
    ]
    digest = hashlib.sha256(_json_canonical(digest_payload).encode("utf-8")).hexdigest()
    rejections.sort(key=lambda item: (item["stream"], item["source_index"]))
    return Timeline(
        events=events,
        rejections=rejections,
        message_count=message_seq,
        digest=digest,
    )


def _rejection(
    stream: str,
    source_index: int,
    data: Any,
    code: str,
    reason: str,
    raw_text: str,
) -> dict[str, Any]:
    record_id = data.get("record_id") if isinstance(data, dict) else None
    return {
        "stream": stream,
        "source_index": source_index,
        "record_id": record_id,
        "code": code,
        "reason": reason,
        "raw_record": raw_text,
    }

