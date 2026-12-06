"""Validation, de-duplication and minute-level aggregation."""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .constants import DIMENSION_META, DIMENSIONS
from .utils import (
    contiguous_ranges,
    floor_minute,
    format_datetime,
    parse_datetime,
    safe_float,
    safe_int,
)

RAW_REQUIRED_FIELDS = (
    "terminal_id",
    "reported_at",
    "message_bytes",
    "processing_latency_ms",
    "connection_count",
    "command_count",
    "event_status",
)


def _row_number(reader: csv.DictReader) -> int:
    return int(getattr(reader, "line_num", 0))


def _read_raw_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [field for field in RAW_REQUIRED_FIELDS if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"report stream is missing columns: {', '.join(missing)}")
        for raw in reader:
            row = dict(raw)
            row["_row_number"] = _row_number(reader)
            rows.append(row)
    return rows


def _validate_row(row: dict[str, Any], limits: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not str(row.get("terminal_id", "")).strip():
        issues.append("missing_terminal_id")
    try:
        reported_at = parse_datetime(str(row.get("reported_at", "")))
    except (TypeError, ValueError):
        reported_at = None
        issues.append("invalid_reported_at")

    message_bytes = safe_float(row.get("message_bytes"))
    max_bytes = float(limits.get("max_message_bytes", 65536))
    if not math.isfinite(message_bytes) or message_bytes <= 0:
        issues.append("invalid_message_bytes")
    elif message_bytes > max_bytes:
        issues.append("message_bytes_out_of_range")

    latency = safe_float(row.get("processing_latency_ms"))
    max_latency = float(limits.get("max_latency_ms", 60000))
    if not math.isfinite(latency) or latency <= 0:
        issues.append("invalid_latency")
    elif latency > max_latency:
        issues.append("latency_out_of_range")

    connection_count = safe_int(row.get("connection_count"), default=-1)
    max_connections = int(limits.get("max_connection_count_per_record", 16))
    if connection_count < 0:
        issues.append("invalid_connection_count")
    elif connection_count > max_connections:
        issues.append("connection_count_out_of_range")

    command_count = safe_int(row.get("command_count"), default=-1)
    max_commands = int(limits.get("max_command_count_per_record", 100))
    if command_count < 0:
        issues.append("invalid_command_count")
    elif command_count > max_commands:
        issues.append("command_count_out_of_range")

    status = str(row.get("event_status", "")).strip().lower()
    if status not in {"online", "offline"}:
        issues.append("invalid_event_status")

    if reported_at is not None and row.get("_parsed_at") is None:
        row["_parsed_at"] = reported_at
    return issues


def _normalise_row(row: dict[str, Any]) -> dict[str, Any]:
    reported_at = row["_parsed_at"]
    return {
        "row_number": int(row["_row_number"]),
        "terminal_id": str(row["terminal_id"]).strip(),
        "reported_at": reported_at,
        "minute": floor_minute(reported_at),
        "message_bytes": float(safe_float(row["message_bytes"])),
        "processing_latency_ms": float(safe_float(row["processing_latency_ms"])),
        "connection_count": int(safe_int(row["connection_count"])),
        "command_count": int(safe_int(row["command_count"])),
        "is_error": str(row.get("is_error", "false")).strip().lower()
        in {"1", "true", "yes", "y"},
        "event_status": str(row["event_status"]).strip().lower(),
        "source": str(row.get("source", "reported")).strip() or "reported",
        "ingest_sequence": int(safe_int(row.get("ingest_sequence"), default=row["_row_number"])),
    }


def _build_minute_rows(
    accepted: list[dict[str, Any]],
    start: datetime,
    minutes: int,
) -> tuple[list[dict[str, Any]], list[datetime]]:
    terminal_minute: dict[tuple[str, datetime], list[dict[str, Any]]] = defaultdict(list)
    for row in accepted:
        terminal_minute[(row["terminal_id"], row["minute"])].append(row)

    by_minute: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
    for group in terminal_minute.values():
        first = group[0]
        connection_count = max(item["connection_count"] for item in group)
        terminal_state = {
            "minute": first["minute"],
            "terminal_id": first["terminal_id"],
            "connection_count": connection_count,
            "report_count": len(group),
            "command_count": sum(item["command_count"] for item in group),
            "message_bytes": sum(item["message_bytes"] for item in group),
            "latency_sum": sum(item["processing_latency_ms"] for item in group),
            "error_count": sum(1 for item in group if item["is_error"]),
        }
        by_minute[first["minute"]].append(terminal_state)

    expected = [start + timedelta(minutes=index) for index in range(minutes)]
    series: list[dict[str, Any]] = []
    gaps: list[datetime] = []
    for minute in expected:
        states = by_minute.get(minute, [])
        if not states:
            gaps.append(minute)
            series.append(
                {
                    "minute_start": format_datetime(minute),
                    "report_count": None,
                    "active_terminal_count": None,
                    "connection_count": None,
                    "message_bytes": None,
                    "processing_latency_ms": None,
                    "error_rate": None,
                    "command_count": None,
                    "is_gap": True,
                }
            )
            continue
        report_count = sum(item["report_count"] for item in states)
        error_count = sum(item["error_count"] for item in states)
        latency_sum = sum(item["latency_sum"] for item in states)
        series.append(
            {
                "minute_start": format_datetime(minute),
                "report_count": report_count,
                "active_terminal_count": len(states),
                "connection_count": sum(item["connection_count"] for item in states),
                "message_bytes": sum(item["message_bytes"] for item in states),
                "processing_latency_ms": latency_sum / report_count,
                "error_rate": error_count / report_count,
                "command_count": sum(item["command_count"] for item in states),
                "is_gap": False,
            }
        )
    return series, gaps


def _build_terminal_ledger(
    rows: list[dict[str, Any]],
    verdicts: dict[int, str],
    duplicate_groups: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    terminal_stats: dict[str, dict[str, Any]] = {}
    affected: dict[str, set[datetime]] = defaultdict(set)

    for row in rows:
        terminal_id = str(row.get("terminal_id", "")).strip() or "<missing>"
        stats = terminal_stats.setdefault(
            terminal_id,
            {
                "terminal_id": terminal_id,
                "input_rows": 0,
                "accepted_rows": 0,
                "excluded_offline": 0,
                "rejected_outlier": 0,
                "duplicate_rows_removed": 0,
                "merged_events": 0,
            },
        )
        stats["input_rows"] += 1
        verdict = verdicts.get(row["_row_number"], "accepted")
        if verdict == "accepted":
            stats["accepted_rows"] += 1
        elif verdict == "excluded_offline":
            stats["excluded_offline"] += 1
            if row.get("_parsed_at") is not None:
                affected[terminal_id].add(floor_minute(row["_parsed_at"]))
        elif verdict == "rejected_outlier":
            stats["rejected_outlier"] += 1
            if row.get("_parsed_at") is not None:
                affected[terminal_id].add(floor_minute(row["_parsed_at"]))
        elif verdict == "duplicate_removed":
            stats["duplicate_rows_removed"] += 1
            if row.get("_parsed_at") is not None:
                affected[terminal_id].add(floor_minute(row["_parsed_at"]))

    for group in duplicate_groups:
        terminal_id = group["terminal_id"]
        stats = terminal_stats.get(terminal_id)
        if stats:
            stats["merged_events"] += 1
            affected[terminal_id].add(floor_minute(parse_datetime(group["reported_at"])))

    ledger: list[dict[str, Any]] = []
    for terminal_id, stats in sorted(terminal_stats.items()):
        minutes = sorted(affected.get(terminal_id, set()))
        ledger.append(
            {
                **stats,
                "affected_minutes": [format_datetime(value) for value in minutes],
                "affected_minute_ranges": contiguous_ranges(minutes),
            }
        )
    return ledger


def _flagged_records(
    rows: list[dict[str, Any]],
    verdicts: dict[int, str],
    issues_by_row: dict[int, list[str]],
) -> list[dict[str, Any]]:
    flagged: list[dict[str, Any]] = []
    for row in rows:
        verdict = verdicts.get(row["_row_number"], "accepted")
        if verdict in {"accepted", "duplicate_removed"}:
            continue
        reported_at = row.get("_parsed_at")
        flagged.append(
            {
                "row_number": row["_row_number"],
                "terminal_id": row.get("terminal_id"),
                "reported_at": format_datetime(reported_at) if reported_at else None,
                "minute": format_datetime(floor_minute(reported_at)) if reported_at else None,
                "verdict": verdict,
                "issues": issues_by_row.get(row["_row_number"], []),
                "source": row.get("source"),
            }
        )
    return flagged


def _compare_minute_series(
    derived: list[dict[str, Any]], source_path: Path | None
) -> dict[str, Any]:
    if source_path is None or not source_path.exists():
        return {
            "provided": False,
            "status": "not_available",
            "note": "Only raw terminal reports were available; minute series was derived.",
        }

    with source_path.open("r", encoding="utf-8", newline="") as handle:
        source_rows = list(csv.DictReader(handle))

    derived_by_minute = {
        row["minute_start"]: row for row in derived if not row["is_gap"]
    }
    mismatches: dict[str, int] = {
        "report_count": 0,
        "connection_count": 0,
        "command_count": 0,
        "processing_latency_ms": 0,
        "error_rate": 0,
    }
    max_abs_diff: dict[str, float] = {key: 0.0 for key in mismatches}
    examples: list[dict[str, Any]] = []

    for source in source_rows:
        if str(source.get("is_gap", "false")).strip().lower() in {"1", "true", "yes"}:
            continue
        minute = source.get("minute_start")
        expected = derived_by_minute.get(minute)
        if expected is None:
            mismatches["report_count"] += 1
            examples.append({"minute_start": minute, "issue": "unexpected_non_gap_row"})
            continue
        tolerance = 0.01
        for field in mismatches:
            actual = safe_float(source.get(field))
            wanted = float(expected[field]) if expected[field] is not None else math.nan
            diff = abs(actual - wanted)
            max_abs_diff[field] = max(max_abs_diff[field], diff)
            if not math.isfinite(diff) or diff > tolerance:
                mismatches[field] += 1
                if len(examples) < 5:
                    examples.append(
                        {
                            "minute_start": minute,
                            "field": field,
                            "provided": actual,
                            "derived": wanted,
                        }
                    )

    provided_minutes = {
        row.get("minute_start")
        for row in source_rows
        if str(row.get("is_gap", "false")).strip().lower()
        not in {"1", "true", "yes"}
    }
    missing_non_gap = len(set(derived_by_minute) - provided_minutes)
    if missing_non_gap:
        mismatches["report_count"] += missing_non_gap
    return {
        "provided": True,
        "source_file": str(source_path),
        "status": "match" if all(value == 0 for value in mismatches.values()) else "mismatch",
        "mismatch_counts": mismatches,
        "max_abs_difference": max_abs_diff,
        "examples": examples,
        "missing_derived_minutes": max(0, missing_non_gap),
    }


def aggregate_reports(
    config: dict[str, Any],
    report_path: Path,
    minute_series_path: Path | None = None,
) -> dict[str, Any]:
    """Validate raw reports and return a derived minute series plus an audit ledger."""

    window = config["window"]
    start = parse_datetime(window["start"])
    minutes = int(window["minutes"])
    rows = _read_raw_rows(report_path)
    limits = config.get("validation", {})

    issues_by_row: dict[int, list[str]] = {}
    verdicts: dict[int, str] = {}
    parsed_rows: list[dict[str, Any]] = []
    for row in rows:
        issues = _validate_row(row, limits)
        issues_by_row[row["_row_number"]] = issues
        if issues:
            verdicts[row["_row_number"]] = "rejected_outlier"
            if row.get("_parsed_at") is None:
                continue
        normalised = _normalise_row(row)
        parsed_rows.append(normalised)
        if normalised["event_status"] == "offline":
            verdicts[normalised["row_number"]] = "excluded_offline"

    valid_rows = [
        row
        for row in parsed_rows
        if verdicts.get(row["row_number"], "accepted") == "accepted"
    ]
    valid_rows.sort(
        key=lambda row: (row["ingest_sequence"], row["terminal_id"], row["reported_at"])
    )

    dedup: dict[tuple[str, datetime], dict[str, Any]] = {}
    duplicate_groups: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    for row in valid_rows:
        key = (row["terminal_id"], row["reported_at"])
        if key in dedup:
            kept = dedup[key]
            verdicts[row["row_number"]] = "duplicate_removed"
            duplicate_groups.append(
                {
                    "terminal_id": row["terminal_id"],
                    "reported_at": format_datetime(row["reported_at"]),
                    "minute": format_datetime(row["minute"]),
                    "kept_row_number": kept["row_number"],
                    "removed_row_number": row["row_number"],
                }
            )
        else:
            dedup[key] = row
            accepted.append(row)

    accepted.sort(key=lambda row: (row["reported_at"], row["terminal_id"]))
    series, gaps = _build_minute_rows(accepted, start, minutes)

    late_arrivals: list[dict[str, Any]] = []
    latest_seen_minute: datetime | None = None
    for row in valid_rows:
        if (
            row["source"] != "duplicate_arrival"
            and latest_seen_minute is not None
            and row["minute"] < latest_seen_minute
        ):
            late_arrivals.append(
                {
                    "row_number": row["row_number"],
                    "terminal_id": row["terminal_id"],
                    "reported_at": format_datetime(row["reported_at"]),
                    "max_minute_seen": format_datetime(latest_seen_minute),
                    "source": row["source"],
                }
            )
        if latest_seen_minute is None or row["minute"] > latest_seen_minute:
            latest_seen_minute = row["minute"]

    ledger = _build_terminal_ledger(rows, verdicts, duplicate_groups)
    flagged = _flagged_records(rows, verdicts, issues_by_row)
    provided_series = minute_series_path if minute_series_path and minute_series_path.exists() else None
    crosscheck = _compare_minute_series(series, provided_series)

    totals = Counter(verdicts.values())
    accepted_count = len(accepted)
    input_count = len(rows)
    terminal_ids = {str(row.get("terminal_id", "")).strip() for row in rows}
    gap_ranges = contiguous_ranges(gaps)
    issue_counts: Counter[str] = Counter()
    for issues in issues_by_row.values():
        issue_counts.update(issues)

    return {
        "schema_version": "1.0",
        "source": {
            "report_stream": str(report_path),
            "minute_series": str(minute_series_path) if minute_series_path else None,
        },
        "summary": {
            "input_rows": input_count,
            "accepted_rows": accepted_count,
            "accepted_minutes": minutes - len(gaps),
            "gap_minutes": len(gaps),
            "terminals": len(terminal_ids),
            "excluded_offline": totals.get("excluded_offline", 0),
            "rejected_outliers": totals.get("rejected_outlier", 0),
            "duplicate_rows_removed": totals.get("duplicate_removed", 0),
            "merged_events": len(duplicate_groups),
            "late_arrivals": len(late_arrivals),
            "issue_counts": dict(sorted(issue_counts.items())),
        },
        "dedup_rule": "keep one record per (terminal_id, reported_at); lowest ingest_sequence wins",
        "connection_rule": "sum max(connection_count) per terminal-minute after de-duplication",
        "gap_minutes": [format_datetime(value) for value in gaps],
        "gap_ranges": gap_ranges,
        "terminal_ledger": ledger,
        "flagged_records": flagged,
        "duplicate_groups": duplicate_groups,
        "late_arrivals": late_arrivals,
        "minute_series": series,
        "source_minute_crosscheck": crosscheck,
        "dimension_load_columns": {
            dimension: DIMENSION_META[dimension]["load_key"] for dimension in DIMENSIONS
        },
    }

