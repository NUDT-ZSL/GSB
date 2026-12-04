from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .models import (
    Instance,
    ParsedInput,
    RenewalEvent,
    format_timestamp,
    parse_date,
    parse_integer,
    parse_timestamp,
)


_SUCCESS_RESULTS = {
    "success",
    "successful",
    "succeeded",
    "ok",
    "accepted",
    "renewed",
    "granted",
    "true",
}
_FAILURE_RESULTS = {
    "failure",
    "failed",
    "error",
    "timeout",
    "timed_out",
    "timedout",
    "rejected",
    "expired",
    "false",
}


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _clean_identifier(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name}须为非空字符串")
    return value.strip()


def _extract_records(document: Any, plural_key: str, aliases: Iterable[str] = ()) -> list[Any]:
    if isinstance(document, list):
        return document
    if isinstance(document, dict):
        candidates = (plural_key, *aliases)
        for key in candidates:
            if key in document:
                value = document[key]
                if not isinstance(value, list):
                    raise ValueError(f"字段 {key} 必须是数组")
                return value
        return []
    raise ValueError("输入根节点必须是数组或对象")


def _document_grace(document: Any) -> int | None:
    if not isinstance(document, dict):
        return None
    for key in ("default_grace_seconds", "grace_seconds"):
        if key in document and document[key] is not None:
            return parse_integer(document[key], minimum=0, field_name=key)
    return None


def _registration_error(
    *,
    org_id: Any,
    instance_id: Any,
    field_name: str,
    code: str,
    message: str,
    record_index: int,
) -> dict[str, Any]:
    return {
        "kind": "registration",
        "record_index": record_index,
        "org_id": org_id if isinstance(org_id, str) else None,
        "instance_id": instance_id if isinstance(instance_id, str) else None,
        "field": field_name,
        "code": code,
        "message": message,
    }


def _renewal_error(
    *,
    org_id: Any,
    instance_id: Any,
    field_name: str,
    code: str,
    message: str,
    record_index: int,
) -> dict[str, Any]:
    return {
        "kind": "renewal",
        "record_index": record_index,
        "org_id": org_id if isinstance(org_id, str) else None,
        "instance_id": instance_id if isinstance(instance_id, str) else None,
        "field": field_name,
        "code": code,
        "message": message,
    }


def _parse_registration(
    record: Any,
    *,
    record_index: int,
    default_grace_seconds: int,
) -> tuple[Instance | None, list[dict[str, Any]]]:
    if not isinstance(record, dict):
        return None, [
            _registration_error(
                org_id=None,
                instance_id=None,
                field_name="record",
                code="invalid_record",
                message="注册记录必须是对象",
                record_index=record_index,
            )
        ]

    org_id = record.get("org_id", record.get("institution_id"))
    org_id = org_id.strip() if isinstance(org_id, str) else org_id
    instance_id = record.get("instance_id", record.get("service_instance_id"))
    instance_id = instance_id.strip() if isinstance(instance_id, str) else instance_id
    errors: list[dict[str, Any]] = []

    def fail(field_name: str, code: str, message: str) -> None:
        errors.append(
            _registration_error(
                org_id=org_id,
                instance_id=instance_id,
                field_name=field_name,
                code=code,
                message=message,
                record_index=record_index,
            )
        )

    clean_org = None
    clean_instance = None
    try:
        clean_org = _clean_identifier(org_id, "org_id")
    except ValueError as exc:
        fail("org_id", "missing_field" if org_id is None else "invalid_field", str(exc))
    try:
        clean_instance = _clean_identifier(instance_id, "instance_id")
    except ValueError as exc:
        fail("instance_id", "missing_field" if instance_id is None else "invalid_field", str(exc))

    version = None
    if "version" not in record and "index_version" not in record:
        fail("version", "missing_field", "缺少索引版本号")
    else:
        raw_version = record.get("version", record.get("index_version"))
        try:
            version = parse_integer(raw_version, minimum=0, field_name="version")
        except ValueError as exc:
            fail("version", "missing_field" if raw_version is None else "invalid_field", str(exc))

    coverage_start = None
    if "coverage_start" not in record:
        fail("coverage_start", "missing_field", "缺少覆盖时间段起点")
    else:
        raw_start = record.get("coverage_start")
        try:
            coverage_start = parse_date(raw_start)
        except ValueError as exc:
            fail("coverage_start", "missing_field" if raw_start is None else "invalid_field", str(exc))

    coverage_end = None
    if "coverage_end" not in record:
        fail("coverage_end", "missing_field", "缺少覆盖时间段终点")
    else:
        raw_end = record.get("coverage_end")
        try:
            coverage_end = parse_date(raw_end)
        except ValueError as exc:
            fail("coverage_end", "missing_field" if raw_end is None else "invalid_field", str(exc))

    if coverage_start is not None and coverage_end is not None and coverage_start > coverage_end:
        fail("coverage_interval", "invalid_field", "覆盖时间段起点不得晚于终点")

    lease_seconds = None
    if "lease_seconds" not in record and "lease_duration_seconds" not in record:
        fail("lease_seconds", "missing_field", "缺少租约时长")
    else:
        raw_lease = record.get("lease_seconds", record.get("lease_duration_seconds"))
        try:
            lease_seconds = parse_integer(raw_lease, minimum=1, field_name="lease_seconds")
        except ValueError as exc:
            fail("lease_seconds", "missing_field" if raw_lease is None else "invalid_field", str(exc))

    registered_at = None
    if "registered_at" not in record and "registration_time" not in record:
        fail("registered_at", "missing_field", "缺少注册时刻")
    else:
        raw_registered_at = record.get("registered_at", record.get("registration_time"))
        try:
            registered_at = parse_timestamp(raw_registered_at)
        except ValueError as exc:
            fail(
                "registered_at",
                "missing_field" if raw_registered_at is None else "invalid_field",
                str(exc),
            )

    grace_seconds = default_grace_seconds
    if "grace_seconds" in record:
        raw_grace = record.get("grace_seconds")
        try:
            grace_seconds = parse_integer(raw_grace, minimum=0, field_name="grace_seconds")
        except ValueError as exc:
            fail("grace_seconds", "missing_field" if raw_grace is None else "invalid_field", str(exc))

    if errors:
        return None, errors

    assert clean_org is not None
    assert clean_instance is not None
    assert version is not None
    assert coverage_start is not None
    assert coverage_end is not None
    assert lease_seconds is not None
    assert registered_at is not None

    instance = Instance(
        instance_id=clean_instance,
        org_id=clean_org,
        version=version,
        coverage_start=coverage_start,
        coverage_end=coverage_end,
        lease_seconds=lease_seconds,
        registered_at=registered_at,
        grace_seconds=grace_seconds,
    )
    return instance, []


def _normalize_renewal_result(value: Any) -> str | None:
    if isinstance(value, bool):
        return "success" if value else "failure"
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower().replace(" ", "_")
    if normalized in _SUCCESS_RESULTS:
        return "success"
    if normalized in _FAILURE_RESULTS:
        return "failure"
    return None


def parse_documents(
    registrations_document: Any,
    renewals_document: Any = None,
    *,
    default_grace_seconds: int | None = None,
) -> ParsedInput:
    """Validate registrations and renewals into immutable engine inputs.

    Invalid registration records are skipped and represented in ``errors``.
    Renewal events are sorted by logical time and event sequence.
    """
    errors: list[dict[str, Any]] = []

    document_grace = None
    try:
        document_grace = _document_grace(registrations_document)
    except ValueError as exc:
        errors.append(
            {
                "kind": "catalog",
                "record_index": None,
                "org_id": None,
                "instance_id": None,
                "field": "grace_seconds",
                "code": "invalid_field",
                "message": str(exc),
            }
        )
    if default_grace_seconds is None:
        effective_grace = document_grace if document_grace is not None else 0
    else:
        try:
            effective_grace = parse_integer(
                default_grace_seconds, minimum=0, field_name="default_grace_seconds"
            )
        except ValueError as exc:
            errors.append(
                {
                    "kind": "catalog",
                    "record_index": None,
                    "org_id": None,
                    "instance_id": None,
                    "field": "default_grace_seconds",
                    "code": "invalid_field",
                    "message": str(exc),
                }
            )
            effective_grace = document_grace if document_grace is not None else 0

    try:
        registration_records = _extract_records(
            registrations_document, "registrations", aliases=("instances",)
        )
    except ValueError as exc:
        errors.append(
            {
                "kind": "catalog",
                "record_index": None,
                "org_id": None,
                "instance_id": None,
                "field": "registrations",
                "code": "invalid_document",
                "message": str(exc),
            }
        )
        registration_records = []

    instances: dict[str, Instance] = {}
    seen_ids: dict[str, int] = {}
    org_ids: set[str] = set()
    for record_index, record in enumerate(registration_records):
        if isinstance(record, dict):
            raw_org = record.get("org_id", record.get("institution_id"))
            if isinstance(raw_org, str) and raw_org.strip():
                org_ids.add(raw_org.strip())
        instance, record_errors = _parse_registration(
            record,
            record_index=record_index,
            default_grace_seconds=effective_grace,
        )
        errors.extend(record_errors)
        if instance is None:
            continue
        if instance.instance_id in instances:
            errors.append(
                _registration_error(
                    org_id=instance.org_id,
                    instance_id=instance.instance_id,
                    field_name="instance_id",
                    code="duplicate_instance_id",
                    message=(
                        f"实例标识重复；首次出现于注册记录 #{seen_ids[instance.instance_id]}"
                    ),
                    record_index=record_index,
                )
            )
            continue
        instances[instance.instance_id] = instance
        seen_ids[instance.instance_id] = record_index
        org_ids.add(instance.org_id)

    try:
        renewal_records = _extract_records(
            renewals_document if renewals_document is not None else {"renewals": []},
            "renewals",
            aliases=("events", "renewal_events"),
        )
    except ValueError as exc:
        errors.append(
            {
                "kind": "catalog",
                "record_index": None,
                "org_id": None,
                "instance_id": None,
                "field": "renewals",
                "code": "invalid_document",
                "message": str(exc),
            }
        )
        renewal_records = []

    candidate_events: list[RenewalEvent] = []
    for record_index, record in enumerate(renewal_records):
        if not isinstance(record, dict):
            errors.append(
                _renewal_error(
                    org_id=None,
                    instance_id=None,
                    field_name="record",
                    code="invalid_record",
                    message="续期事件必须是对象",
                    record_index=record_index,
                )
            )
            continue

        raw_instance_id = record.get("instance_id", record.get("service_instance_id"))
        instance_id = raw_instance_id.strip() if isinstance(raw_instance_id, str) else raw_instance_id
        known_instance = instances.get(instance_id) if isinstance(instance_id, str) else None
        org_id = known_instance.org_id if known_instance is not None else record.get("org_id")
        record_errors: list[dict[str, Any]] = []

        def fail(field_name: str, code: str, message: str) -> None:
            record_errors.append(
                _renewal_error(
                    org_id=org_id,
                    instance_id=instance_id,
                    field_name=field_name,
                    code=code,
                    message=message,
                    record_index=record_index,
                )
            )

        clean_instance_id = None
        try:
            clean_instance_id = _clean_identifier(instance_id, "instance_id")
        except ValueError as exc:
            fail("instance_id", "missing_field" if instance_id is None else "invalid_field", str(exc))

        event_seq = None
        if "event_seq" not in record and "sequence" not in record and "seq" not in record:
            fail("event_seq", "missing_field", "缺少事件序号")
        else:
            raw_seq = record.get("event_seq", record.get("sequence", record.get("seq")))
            try:
                event_seq = parse_integer(raw_seq, minimum=0, field_name="event_seq")
            except ValueError as exc:
                fail("event_seq", "missing_field" if raw_seq is None else "invalid_field", str(exc))

        event_at = None
        at_key = None
        for key in ("at", "requested_at", "timestamp", "renewed_at"):
            if key in record:
                at_key = key
                break
        if at_key is None:
            fail("at", "missing_field", "缺少续期请求时刻")
        else:
            try:
                event_at = parse_timestamp(record[at_key])
            except ValueError as exc:
                fail("at", "invalid_field", str(exc))

        result = None
        result_key = None
        for key in ("result", "outcome", "status"):
            if key in record:
                result_key = key
                break
        if result_key is None:
            fail("result", "missing_field", "缺少续期结果")
        else:
            result = _normalize_renewal_result(record[result_key])
            if result is None:
                fail("result", "invalid_field", "续期结果须表示 success 或 failure")

        if event_at is not None and known_instance is None:
            fail("instance_id", "unknown_instance", "续期事件引用了未通过校验的实例")
        if event_at is not None and known_instance is not None and event_at < known_instance.registered_at:
            fail("at", "renewal_before_registration", "续期事件早于实例注册时刻")

        errors.extend(record_errors)
        if record_errors:
            continue

        assert clean_instance_id is not None
        assert event_seq is not None
        assert event_at is not None
        assert result is not None
        candidate_events.append(
            RenewalEvent(
                instance_id=clean_instance_id,
                at=event_at,
                event_seq=event_seq,
                result=result,
                source_index=record_index,
            )
        )

    candidate_events.sort(key=lambda item: (item.at, item.event_seq, item.source_index))
    deduplicated: list[RenewalEvent] = []
    seen_event_keys: dict[tuple[datetime, int], int] = {}
    for event in candidate_events:
        key = (event.at, event.event_seq)
        if key in seen_event_keys:
            instance = instances[event.instance_id]
            errors.append(
                _renewal_error(
                    org_id=instance.org_id,
                    instance_id=event.instance_id,
                    field_name="event_seq",
                    code="duplicate_event_key",
                    message=(
                        "同一逻辑时刻的事件序号重复；"
                        f"首次出现于续期事件 #{seen_event_keys[key]}"
                    ),
                    record_index=event.source_index,
                )
            )
            continue
        seen_event_keys[key] = event.source_index
        deduplicated.append(event)

    return ParsedInput(
        instances=instances,
        events=deduplicated,
        errors=sorted(
            errors,
            key=lambda item: (
                item.get("kind", ""),
                item.get("record_index") if item.get("record_index") is not None else -1,
                item.get("field", ""),
            ),
        ),
        default_grace_seconds=effective_grace,
        org_ids=sorted(org_ids),
    )


def parsed_input_summary(parsed: ParsedInput) -> dict[str, Any]:
    return {
        "instances": {
            instance_id: {
                **instance.identity_dict(),
                "lease_seconds": instance.lease_seconds,
                "grace_seconds": instance.grace_seconds,
                "registered_at": format_timestamp(instance.registered_at),
                "initial_expires_at": format_timestamp(instance.initial_expires_at),
            }
            for instance_id, instance in sorted(parsed.instances.items())
        },
        "renewals": [
            {
                "instance_id": event.instance_id,
                "at": format_timestamp(event.at),
                "event_seq": event.event_seq,
                "result": event.result,
            }
            for event in parsed.events
        ],
        "validation_errors": parsed.errors,
        "default_grace_seconds": parsed.default_grace_seconds,
        "org_ids": parsed.org_ids,
    }
