from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from .io_utils import canonical_json, sha256_bytes, sha256_text


HASH_SCHEMA = "repair-sample-content/v1"
WINNER_RULE = "max(ticket_no, report_seq); earliest source line on tie"
SORT_RULE = "(reported_at, facility_id, window_start, window_end, sample_id)"

TICKET_HASH_FIELDS = (
    "ticket_no",
    "report_seq",
    "reported_at",
    "building_id",
    "room_no",
    "facility_id",
    "facility_type",
    "description",
    "status",
    "resolution",
    "duration_minutes",
    "urgency_label",
)


class PipelineError(RuntimeError):
    pass


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def format_timestamp(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat(timespec="seconds")


def normalize_timestamp(value: Any) -> str | None:
    parsed = parse_timestamp(value)
    return format_timestamp(parsed) if parsed is not None else None


def _as_positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def ticket_identity(ticket: dict[str, Any]) -> tuple[str, int] | None:
    ticket_no = ticket.get("ticket_no")
    seq = _as_positive_int(ticket.get("report_seq"))
    if not isinstance(ticket_no, str) or not ticket_no.strip() or seq is None:
        return None
    return ticket_no, seq


def ticket_fingerprint(ticket: dict[str, Any]) -> str:
    normalized: list[Any] = []
    for field in TICKET_HASH_FIELDS:
        value = ticket.get(field)
        if field == "reported_at":
            value = normalize_timestamp(value)
        elif field == "report_seq":
            value = _as_positive_int(value)
        normalized.append(value)
    return sha256_text(canonical_json(normalized))


def _error(
    code: str,
    ticket: dict[str, Any],
    source_line: int,
    detail: str,
) -> dict[str, Any]:
    return {
        "error_code": code,
        "ticket_no": ticket.get("ticket_no"),
        "report_seq": ticket.get("report_seq"),
        "facility_id": ticket.get("facility_id"),
        "source_line": source_line,
        "detail": detail,
    }


def _ledger_index(
    ledger_versions: Iterable[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in ledger_versions:
        facility_id = row.get("facility_id")
        if isinstance(facility_id, str) and facility_id:
            result[facility_id].append(row)
    for versions in result.values():
        versions.sort(
            key=lambda row: (
                parse_timestamp(row.get("effective_from")) or datetime.min,
                _as_positive_int(row.get("version")) or 0,
            )
        )
    return dict(result)


def find_ledger_version(
    versions: Iterable[dict[str, Any]], at: datetime
) -> dict[str, Any] | None:
    matches: list[tuple[datetime, dict[str, Any]]] = []
    for row in versions:
        effective_from = parse_timestamp(row.get("effective_from"))
        if effective_from is None or at < effective_from:
            continue
        effective_to_raw = row.get("effective_to")
        effective_to = parse_timestamp(effective_to_raw) if effective_to_raw else None
        if effective_to_raw and effective_to is None:
            continue
        if effective_to is not None and at >= effective_to:
            continue
        matches.append((effective_from, row))
    if not matches:
        return None
    matches.sort(key=lambda item: item[0])
    return matches[-1][1]


def compute_window(
    version: dict[str, Any], reported_at: datetime
) -> tuple[str, str, int] | None:
    effective_from = parse_timestamp(version.get("effective_from"))
    if effective_from is None:
        return None
    cycle_days = _as_positive_int(version.get("maintenance_cycle_days"))
    if cycle_days is None or cycle_days <= 0:
        return None
    cycle_seconds = cycle_days * 86400
    elapsed = (reported_at - effective_from).total_seconds()
    if elapsed < 0:
        return None
    window_index = int(elapsed // cycle_seconds)
    window_start = effective_from + timedelta(seconds=window_index * cycle_seconds)
    window_end = window_start + timedelta(seconds=cycle_seconds)
    effective_to_raw = version.get("effective_to")
    effective_to = parse_timestamp(effective_to_raw) if effective_to_raw else None
    if effective_to_raw and effective_to is None:
        return None
    if effective_to is not None and window_end > effective_to:
        window_end = effective_to
    if window_end <= window_start:
        return None
    return (
        format_timestamp(window_start),
        format_timestamp(window_end),
        cycle_days,
    )


def sample_identity(facility_id: str, window_start: str, window_end: str) -> str:
    value = canonical_json([facility_id, window_start, window_end]).encode("utf-8")
    return "S-" + hashlib.sha256(value).hexdigest()[:24]


def _hash_payload(sample: dict[str, Any]) -> list[Any]:
    return [
        HASH_SCHEMA,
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


def content_hash(sample: dict[str, Any]) -> str:
    payload = canonical_json(_hash_payload(sample)).encode("utf-8")
    return "sha256:" + sha256_bytes(payload)


def sample_sort_key(sample: dict[str, Any]) -> tuple[str, str, str, str, str]:
    return (
        sample["reported_at"],
        sample["facility_id"],
        sample["window_start"],
        sample["window_end"],
        sample["sample_id"],
    )


def finalize_sample_order(samples: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(samples, key=sample_sort_key)
    for ordinal, sample in enumerate(ordered, start=1):
        sample["ordinal"] = ordinal
    return ordered


def _candidate_from_ticket(
    ticket: dict[str, Any],
    source_line: int,
    ledger_by_facility: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    identity = ticket_identity(ticket)
    if identity is None:
        return None, _error(
            "E_INVALID_TICKET",
            ticket,
            source_line,
            "ticket_no and positive report_seq are required",
        )
    ticket_no, report_seq = identity

    reported_at_raw = ticket.get("reported_at")
    if reported_at_raw is None or (
        isinstance(reported_at_raw, str) and not reported_at_raw.strip()
    ):
        return None, _error(
            "E_MISSING_TIMESTAMP",
            ticket,
            source_line,
            "reported_at is required",
        )
    reported_at = parse_timestamp(reported_at_raw)
    if reported_at is None:
        return None, _error(
            "E_INVALID_TIMESTAMP",
            ticket,
            source_line,
            "reported_at must be an ISO-8601 timestamp",
        )

    facility_id = ticket.get("facility_id")
    if not isinstance(facility_id, str) or not facility_id:
        return None, _error(
            "E_FACILITY_NOT_FOUND",
            ticket,
            source_line,
            "facility_id is missing",
        )
    versions = ledger_by_facility.get(facility_id, [])
    if not versions:
        return None, _error(
            "E_FACILITY_NOT_FOUND",
            ticket,
            source_line,
            f"no ledger records for facility {facility_id}",
        )

    version = find_ledger_version(versions, reported_at)
    if version is None:
        return None, _error(
            "E_LEDGER_VERSION_NOT_FOUND",
            ticket,
            source_line,
            f"no ledger version covers {format_timestamp(reported_at)}",
        )

    cycle_days = _as_positive_int(version.get("maintenance_cycle_days"))
    if cycle_days == 0:
        return None, _error(
            "E_ZERO_MAINTENANCE_CYCLE",
            ticket,
            source_line,
            "maintenance_cycle_days must be greater than zero",
        )
    if cycle_days is None or cycle_days < 0:
        return None, _error(
            "E_INVALID_MAINTENANCE_CYCLE",
            ticket,
            source_line,
            "maintenance_cycle_days must be a positive integer",
        )

    window = compute_window(version, reported_at)
    if window is None:
        return None, _error(
            "E_LEDGER_VERSION_NOT_FOUND",
            ticket,
            source_line,
            "ledger validity does not produce a usable maintenance window",
        )
    window_start, window_end, cycle_days = window

    facility_building_id = version.get("building_id")
    facility_room_no = version.get("room_no")
    facility_version = _as_positive_int(version.get("version"))
    if facility_version is None:
        return None, _error(
            "E_LEDGER_VERSION_NOT_FOUND",
            ticket,
            source_line,
            "ledger version number is required",
        )

    source_ticket_facility_type = ticket.get("facility_type")
    if source_ticket_facility_type is None:
        source_ticket_facility_type = version.get("facility_type")

    sample_key = sample_identity(facility_id, window_start, window_end)
    candidate: dict[str, Any] = {
        "sample_id": sample_key,
        "ordinal": 0,
        "content_hash": "",
        "source_ticket_no": ticket_no,
        "source_report_seq": report_seq,
        "source_ticket_building_id": ticket.get("building_id"),
        "source_ticket_room_no": ticket.get("room_no"),
        "source_ticket_facility_type": source_ticket_facility_type,
        "reported_at": format_timestamp(reported_at),
        "facility_id": facility_id,
        "facility_type": source_ticket_facility_type,
        "facility_version": facility_version,
        "facility_building_id": facility_building_id,
        "facility_room_no": facility_room_no,
        "building_id": facility_building_id,
        "room_no": facility_room_no,
        "maintenance_cycle_days": cycle_days,
        "window_start": window_start,
        "window_end": window_end,
        "description": ticket.get("description"),
        "status": ticket.get("status"),
        "resolution": ticket.get("resolution"),
        "duration_minutes": ticket.get("duration_minutes"),
        "urgency_label": ticket.get("urgency_label"),
        "source_line": source_line,
        "ticket_fingerprint": ticket_fingerprint(ticket),
    }
    candidate["content_hash"] = content_hash(candidate)
    candidate["_dedupe_key"] = (facility_id, window_start, window_end)
    candidate["_ledger_effective_from"] = normalize_timestamp(
        version.get("effective_from")
    )
    candidate["_ledger_effective_to"] = normalize_timestamp(
        version.get("effective_to")
    )
    return candidate, None


def _group_and_select(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        groups[candidate["_dedupe_key"]].append(candidate)

    samples: list[dict[str, Any]] = []
    for group_key in sorted(groups):
        group = groups[group_key]
        winner = max(
            group,
            key=lambda item: (
                item["source_ticket_no"],
                item["source_report_seq"],
                -item["source_line"],
            ),
        )
        candidates_trace = [
            {
                "ticket_no": item["source_ticket_no"],
                "report_seq": item["source_report_seq"],
                "reported_at": item["reported_at"],
                "content_hash": item["content_hash"],
                "source_line": item["source_line"],
            }
            for item in sorted(
                group,
                key=lambda item: (
                    item["source_ticket_no"],
                    item["source_report_seq"],
                    item["source_line"],
                ),
            )
        ]
        sample = {
            key: value
            for key, value in winner.items()
            if not key.startswith("_")
        }
        sample["trace"] = {
            "dedupe_group": f"{group_key[0]}|{group_key[1]}|{group_key[2]}",
            "dedupe_rule": WINNER_RULE,
            "candidate_count": len(group),
            "candidates": candidates_trace,
            "window_rule": (
                "maintenance-cycle windows anchored at ledger effective_from "
                "and clipped at effective_to"
            ),
            "ledger_effective_from": winner["_ledger_effective_from"],
            "ledger_effective_to": winner["_ledger_effective_to"],
        }
        samples.append(sample)
    return samples


def _build_candidates(
    tickets: Iterable[dict[str, Any]],
    ledger_versions: Iterable[dict[str, Any]],
    facility_filter: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ledger_by_facility = _ledger_index(ledger_versions)
    candidates: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for source_line, ticket in enumerate(tickets, start=1):
        if facility_filter is not None and ticket.get("facility_id") not in facility_filter:
            continue
        candidate, error = _candidate_from_ticket(
            ticket, source_line, ledger_by_facility
        )
        if candidate is not None:
            candidates.append(candidate)
        if error is not None:
            errors.append(error)
    errors.sort(
        key=lambda row: (
            str(row.get("ticket_no") or ""),
            str(row.get("report_seq") or ""),
            row["source_line"],
            row["error_code"],
        )
    )
    return candidates, errors


def build_full_samples(
    tickets: Iterable[dict[str, Any]],
    ledger_versions: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    candidates, errors = _build_candidates(tickets, ledger_versions)
    samples = finalize_sample_order(_group_and_select(candidates))
    return {
        "samples": samples,
        "errors": errors,
        "sort_rule": SORT_RULE,
        "hash_schema": HASH_SCHEMA,
    }


def build_samples_for_facilities(
    tickets: Iterable[dict[str, Any]],
    ledger_versions: Iterable[dict[str, Any]],
    facility_ids: Iterable[str],
) -> dict[str, Any]:
    facilities = set(facility_ids)
    candidates, errors = _build_candidates(
        tickets, ledger_versions, facility_filter=facilities
    )
    samples = finalize_sample_order(_group_and_select(candidates))
    return {
        "samples": samples,
        "errors": errors,
        "sort_rule": SORT_RULE,
        "hash_schema": HASH_SCHEMA,
    }
