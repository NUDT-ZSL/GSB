"""Independent reference implementation used only by the verifier.

This module intentionally duplicates parsing, ordering, and hashing logic instead
of importing it from :mod:`property_samples.core`.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable


REFERENCE_HASH_SCHEMA = "repair-sample-content/v1"


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,
        allow_nan=False,
    )


def _dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def _ts(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat(timespec="seconds")


def _normalized_ts(value: Any) -> str | None:
    parsed = _dt(value)
    return _ts(parsed) if parsed else None


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _ticket_fingerprint(ticket: dict[str, Any]) -> str:
    fields = [
        ticket.get("ticket_no"),
        _positive_int(ticket.get("report_seq")),
        _normalized_ts(ticket.get("reported_at")),
        ticket.get("building_id"),
        ticket.get("room_no"),
        ticket.get("facility_id"),
        ticket.get("facility_type"),
        ticket.get("description"),
        ticket.get("status"),
        ticket.get("resolution"),
        ticket.get("duration_minutes"),
        ticket.get("urgency_label"),
    ]
    return hashlib.sha256(_json(fields).encode("utf-8")).hexdigest()


def _pick_version(
    versions: Iterable[dict[str, Any]], at: datetime
) -> dict[str, Any] | None:
    candidates: list[tuple[datetime, dict[str, Any]]] = []
    for version in versions:
        start = _dt(version.get("effective_from"))
        if start is None or at < start:
            continue
        end_raw = version.get("effective_to")
        end = _dt(end_raw) if end_raw else None
        if end_raw and end is None:
            continue
        if end is not None and at >= end:
            continue
        candidates.append((start, version))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[-1][1]


def _window(version: dict[str, Any], at: datetime) -> tuple[str, str, int] | None:
    start = _dt(version.get("effective_from"))
    cycle = _positive_int(version.get("maintenance_cycle_days"))
    if start is None or cycle is None or cycle <= 0:
        return None
    cycle_seconds = cycle * 86400
    offset = int((at - start).total_seconds() // cycle_seconds)
    window_start = start + timedelta(seconds=offset * cycle_seconds)
    window_end = window_start + timedelta(seconds=cycle_seconds)
    end_raw = version.get("effective_to")
    end = _dt(end_raw) if end_raw else None
    if end_raw and end is None:
        return None
    if end is not None and end < window_end:
        window_end = end
    if window_end <= window_start:
        return None
    return _ts(window_start), _ts(window_end), cycle


def _sample_id(facility_id: str, window_start: str, window_end: str) -> str:
    payload = _json([facility_id, window_start, window_end]).encode("utf-8")
    return "S-" + hashlib.sha256(payload).hexdigest()[:24]


def reference_hash(sample: dict[str, Any]) -> str:
    payload = [
        REFERENCE_HASH_SCHEMA,
        sample["source_ticket_no"],
        sample["source_report_seq"],
        sample["reported_at"],
        sample["source_ticket_building_id"],
        sample["source_ticket_room_no"],
        sample["facility_id"],
        sample["source_ticket_facility_type"],
        sample["description"],
        sample["status"],
        sample["resolution"],
        sample["duration_minutes"],
        sample["urgency_label"],
        sample["facility_version"],
        sample["facility_building_id"],
        sample["facility_room_no"],
        sample["maintenance_cycle_days"],
        sample["window_start"],
        sample["window_end"],
    ]
    return "sha256:" + hashlib.sha256(_json(payload).encode("utf-8")).hexdigest()


def _error(
    ticket: dict[str, Any], source_line: int, code: str, detail: str
) -> dict[str, Any]:
    return {
        "error_code": code,
        "ticket_no": ticket.get("ticket_no"),
        "report_seq": ticket.get("report_seq"),
        "facility_id": ticket.get("facility_id"),
        "source_line": source_line,
        "detail": detail,
    }


def _parse_candidate(
    ticket: dict[str, Any],
    source_line: int,
    ledger_index: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    ticket_no = ticket.get("ticket_no")
    report_seq = _positive_int(ticket.get("report_seq"))
    if (
        not isinstance(ticket_no, str)
        or not ticket_no.strip()
        or report_seq is None
    ):
        return None, _error(
            ticket,
            source_line,
            "E_INVALID_TICKET",
            "ticket_no and positive report_seq are required",
        )
    at_raw = ticket.get("reported_at")
    if at_raw is None or (
        isinstance(at_raw, str) and not at_raw.strip()
    ):
        return None, _error(
            ticket,
            source_line,
            "E_MISSING_TIMESTAMP",
            "reported_at is required",
        )
    at = _dt(at_raw)
    if at is None:
        return None, _error(
            ticket,
            source_line,
            "E_INVALID_TIMESTAMP",
            "reported_at must be an ISO-8601 timestamp",
        )
    facility_id = ticket.get("facility_id")
    if not isinstance(facility_id, str) or not facility_id:
        return None, _error(
            ticket,
            source_line,
            "E_FACILITY_NOT_FOUND",
            "facility_id is missing",
        )
    versions = ledger_index.get(facility_id, [])
    if not versions:
        return None, _error(
            ticket,
            source_line,
            "E_FACILITY_NOT_FOUND",
            f"no ledger records for facility {facility_id}",
        )
    version = _pick_version(versions, at)
    if version is None:
        return None, _error(
            ticket,
            source_line,
            "E_LEDGER_VERSION_NOT_FOUND",
            f"no ledger version covers {_ts(at)}",
        )
    cycle = _positive_int(version.get("maintenance_cycle_days"))
    if cycle == 0:
        return None, _error(
            ticket,
            source_line,
            "E_ZERO_MAINTENANCE_CYCLE",
            "maintenance_cycle_days must be greater than zero",
        )
    if cycle is None or cycle < 0:
        return None, _error(
            ticket,
            source_line,
            "E_INVALID_MAINTENANCE_CYCLE",
            "maintenance_cycle_days must be a positive integer",
        )
    window = _window(version, at)
    if window is None:
        return None, _error(
            ticket,
            source_line,
            "E_LEDGER_VERSION_NOT_FOUND",
            "ledger validity does not produce a usable maintenance window",
        )
    window_start, window_end, cycle = window
    facility_version = _positive_int(version.get("version"))
    if facility_version is None:
        return None, _error(
            ticket,
            source_line,
            "E_LEDGER_VERSION_NOT_FOUND",
            "ledger version number is required",
        )
    facility_type = ticket.get("facility_type")
    if facility_type is None:
        facility_type = version.get("facility_type")
    candidate = {
        "sample_id": _sample_id(facility_id, window_start, window_end),
        "ordinal": 0,
        "content_hash": "",
        "source_ticket_no": ticket_no,
        "source_report_seq": report_seq,
        "source_ticket_building_id": ticket.get("building_id"),
        "source_ticket_room_no": ticket.get("room_no"),
        "source_ticket_facility_type": facility_type,
        "reported_at": _ts(at),
        "facility_id": facility_id,
        "facility_type": facility_type,
        "facility_version": facility_version,
        "facility_building_id": version.get("building_id"),
        "facility_room_no": version.get("room_no"),
        "building_id": version.get("building_id"),
        "room_no": version.get("room_no"),
        "maintenance_cycle_days": cycle,
        "window_start": window_start,
        "window_end": window_end,
        "description": ticket.get("description"),
        "status": ticket.get("status"),
        "resolution": ticket.get("resolution"),
        "duration_minutes": ticket.get("duration_minutes"),
        "urgency_label": ticket.get("urgency_label"),
        "source_line": source_line,
        "ticket_fingerprint": _ticket_fingerprint(ticket),
    }
    candidate["content_hash"] = reference_hash(candidate)
    candidate["_group"] = (facility_id, window_start, window_end)
    return candidate, None


def reference_build(
    tickets: Iterable[dict[str, Any]],
    ledger: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    ledger_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for version in ledger:
        if version.get("facility_id"):
            ledger_index[version["facility_id"]].append(version)
    for versions in ledger_index.values():
        versions.sort(
            key=lambda row: (
                _dt(row.get("effective_from")) or datetime.min,
                _positive_int(row.get("version")) or 0,
            )
        )
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    errors: list[dict[str, Any]] = []
    for line_no, ticket in enumerate(tickets, start=1):
        candidate, error = _parse_candidate(ticket, line_no, ledger_index)
        if candidate:
            groups[candidate["_group"]].append(candidate)
        if error:
            errors.append(error)
    samples: list[dict[str, Any]] = []
    for key in sorted(groups):
        candidates = groups[key]
        winner = max(
            candidates,
            key=lambda row: (
                row["source_ticket_no"],
                row["source_report_seq"],
                -row["source_line"],
            ),
        )
        sample = {
            field: value
            for field, value in winner.items()
            if not field.startswith("_")
        }
        samples.append(sample)
    samples.sort(
        key=lambda row: (
            row["reported_at"],
            row["facility_id"],
            row["window_start"],
            row["window_end"],
            row["sample_id"],
        )
    )
    for ordinal, sample in enumerate(samples, start=1):
        sample["ordinal"] = ordinal
    errors.sort(
        key=lambda row: (
            str(row.get("ticket_no") or ""),
            str(row.get("report_seq") or ""),
            int(row.get("source_line") or 0),
            row["error_code"],
        )
    )
    return {"samples": samples, "errors": errors}


def reference_apply_events(
    tickets: Iterable[dict[str, Any]],
    ledger: Iterable[dict[str, Any]],
    events: Iterable[dict[str, Any]],
    event_ids: Iterable[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ticket_rows = copy.deepcopy(list(tickets))
    ledger_rows = copy.deepcopy(list(ledger))
    event_index = {event["event_id"]: event for event in events}
    for event_id in event_ids:
        event = event_index[event_id]
        if event["kind"] == "ticket_status":
            matches = [
                row
                for row in ticket_rows
                if row.get("ticket_no") == event["ticket_no"]
                and row.get("report_seq") == event["report_seq"]
            ]
            for field in ("status", "resolution", "duration_minutes"):
                if field in event["patch"]:
                    for row in matches:
                        row[field] = event["patch"][field]
        elif event["kind"] == "ledger_version":
            facility_id = event["facility_id"]
            new_version = copy.deepcopy(event["new_version"])
            new_from = _dt(new_version.get("effective_from", event["effective_at"]))
            existing = [
                row for row in ledger_rows if row.get("facility_id") == facility_id
            ]
            latest = max(
                existing,
                key=lambda row: _dt(row["effective_from"]) or datetime.min,
            )
            old_end = latest.get("effective_to")
            if old_end is None or (_dt(old_end) and _dt(old_end) > new_from):
                latest["effective_to"] = _ts(new_from)
            new_version["facility_id"] = facility_id
            new_version["effective_from"] = _ts(new_from)
            if new_version.get("effective_to"):
                new_version["effective_to"] = _ts(_dt(new_version["effective_to"]))
            ledger_rows.append(new_version)
    return ticket_rows, ledger_rows
