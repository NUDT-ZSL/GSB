from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from adjudicator.models import UTC, format_timestamp
from adjudicator.parser import parse_documents


BASE = datetime(2026, 1, 1, tzinfo=UTC)


def ts(seconds: int) -> str:
    return format_timestamp(BASE + timedelta(seconds=seconds))


def registration(
    instance_id: str,
    org_id: str,
    *,
    version: int,
    start: str = "1990-01-01",
    end: str = "2000-12-31",
    lease: int = 600,
    grace: int = 100,
    registered_at: str | None = None,
) -> dict[str, Any]:
    return {
        "instance_id": instance_id,
        "org_id": org_id,
        "version": version,
        "coverage_start": start,
        "coverage_end": end,
        "lease_seconds": lease,
        "grace_seconds": grace,
        "registered_at": registered_at or ts(0),
    }


def renewal(
    instance_id: str,
    event_seq: int,
    at: str,
    result: str = "success",
) -> dict[str, Any]:
    return {
        "instance_id": instance_id,
        "event_seq": event_seq,
        "at": at,
        "result": result,
    }


def parsed(
    registrations: list[dict[str, Any]],
    renewals: list[dict[str, Any]] | None = None,
    *,
    grace: int = 0,
):
    return parse_documents(
        {"default_grace_seconds": grace, "registrations": registrations},
        {"renewals": renewals or []},
        default_grace_seconds=grace,
    )
