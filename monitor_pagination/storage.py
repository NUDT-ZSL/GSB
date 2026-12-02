"""Deterministic JSONL parsing and SQLite materialization."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    pollutant TEXT NOT NULL,
    sampled_at TEXT NOT NULL,
    concentration REAL NOT NULL,
    validation_status TEXT NOT NULL,
    commit_tick INTEGER NOT NULL,
    committed INTEGER NOT NULL CHECK (committed IN (0, 1)),
    source_line INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS correction_events (
    correction_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('correct', 'revoke')),
    target_version INTEGER,
    commit_tick INTEGER NOT NULL,
    committed INTEGER NOT NULL CHECK (committed IN (0, 1)),
    reason TEXT,
    payload_json TEXT NOT NULL,
    source_line INTEGER NOT NULL,
    UNIQUE (event_id, version_no),
    FOREIGN KEY (event_id) REFERENCES events(event_id)
);

CREATE TABLE IF NOT EXISTS row_versions (
    event_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('insert', 'correct', 'revoke')),
    commit_tick INTEGER NOT NULL,
    committed INTEGER NOT NULL CHECK (committed IN (0, 1)),
    target_version INTEGER,
    source_id TEXT NOT NULL,
    reason TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (event_id, version_no),
    FOREIGN KEY (event_id) REFERENCES events(event_id)
);

CREATE TABLE IF NOT EXISTS page_audit (
    audit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    page_no INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    request_index INTEGER NOT NULL,
    line_no INTEGER,
    snapshot_tick INTEGER NOT NULL,
    station_id TEXT NOT NULL,
    cursor_in_json TEXT NOT NULL,
    cursor_out_json TEXT NOT NULL,
    emitted_versions_json TEXT NOT NULL,
    visibility_details_json TEXT NOT NULL,
    rows_json TEXT NOT NULL,
    has_more INTEGER NOT NULL,
    UNIQUE (session_id, page_no)
);

CREATE TABLE IF NOT EXISTS rejected_request_audit (
    audit_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    request_id TEXT,
    request_index INTEGER NOT NULL,
    line_no INTEGER,
    request_json TEXT,
    error_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_station_sample
    ON events(station_id, sampled_at, event_id);
CREATE INDEX IF NOT EXISTS idx_versions_event
    ON row_versions(event_id, version_no);
"""


def _read_jsonl(path: Path) -> list[tuple[int, dict[str, Any]]]:
    records: list[tuple[int, dict[str, Any]]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                value = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"{path}:{line_no}: JSONL record must be an object")
            records.append((line_no, value))
    return records


def _require_text(record: dict[str, Any], field: str, *, path: str, line_no: int) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{path}:{line_no}: {field} must be a non-empty string")
    return value


def _require_int(record: dict[str, Any], field: str, *, path: str, line_no: int) -> int:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{path}:{line_no}: {field} must be an integer")
    return value


def _require_bool(record: dict[str, Any], field: str, *, path: str, line_no: int) -> bool:
    value = record.get(field)
    if not isinstance(value, bool):
        raise ValueError(f"{path}:{line_no}: {field} must be a boolean")
    return value


def _require_number(record: dict[str, Any], field: str, *, path: str, line_no: int) -> float:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{path}:{line_no}: {field} must be a number")
    return float(value)


def _parse_events(path: Path) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_no, record in _read_jsonl(path):
        event_id = _require_text(record, "event_id", path=str(path), line_no=line_no)
        if event_id in seen:
            raise ValueError(f"{path}:{line_no}: duplicate event_id {event_id}")
        seen.add(event_id)
        parsed.append(
            {
                "event_id": event_id,
                "station_id": _require_text(record, "station_id", path=str(path), line_no=line_no),
                "pollutant": _require_text(record, "pollutant", path=str(path), line_no=line_no),
                "sampled_at": _require_text(record, "sampled_at", path=str(path), line_no=line_no),
                "concentration": _require_number(
                    record, "concentration", path=str(path), line_no=line_no
                ),
                "validation_status": _require_text(
                    record, "validation_status", path=str(path), line_no=line_no
                ),
                "commit_tick": _require_int(
                    record, "commit_tick", path=str(path), line_no=line_no
                ),
                "committed": _require_bool(record, "committed", path=str(path), line_no=line_no),
                "source_line": line_no,
            }
        )
    return parsed


def _parse_corrections(path: Path) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_versions: set[tuple[str, int]] = set()
    for line_no, record in _read_jsonl(path):
        correction_id = _require_text(record, "correction_id", path=str(path), line_no=line_no)
        event_id = _require_text(record, "event_id", path=str(path), line_no=line_no)
        version_no = _require_int(record, "version_no", path=str(path), line_no=line_no)
        action = _require_text(record, "action", path=str(path), line_no=line_no)
        commit_tick = _require_int(record, "commit_tick", path=str(path), line_no=line_no)
        committed = _require_bool(record, "committed", path=str(path), line_no=line_no)
        reason_value = record.get("reason")
        reason = None if reason_value is None else str(reason_value)
        payload = record.get("payload")
        if not isinstance(payload, dict):
            raise ValueError(f"{path}:{line_no}: payload must be an object")
        if correction_id in seen_ids:
            raise ValueError(f"{path}:{line_no}: duplicate correction_id {correction_id}")
        if version_no <= 1:
            raise ValueError(f"{path}:{line_no}: correction version_no must be greater than 1")
        if action not in {"correct", "revoke"}:
            raise ValueError(f"{path}:{line_no}: action must be 'correct' or 'revoke'")
        if (event_id, version_no) in seen_versions:
            raise ValueError(
                f"{path}:{line_no}: duplicate version {version_no} for {event_id}"
            )
        target_version: int | None = None
        if action == "revoke":
            target_version = _require_int(
                record, "target_version", path=str(path), line_no=line_no
            )
            if target_version <= 1:
                raise ValueError(
                    f"{path}:{line_no}: revoke target_version must identify a correction"
                )
        else:
            if "target_version" in record and record["target_version"] is not None:
                raise ValueError(
                    f"{path}:{line_no}: target_version is only valid for revoke actions"
                )
            payload = {
                **payload,
                "concentration": _require_number(
                    payload, "concentration", path=str(path), line_no=line_no
                ),
                "validation_status": _require_text(
                    payload, "validation_status", path=str(path), line_no=line_no
                ),
            }
        seen_ids.add(correction_id)
        seen_versions.add((event_id, version_no))
        parsed.append(
            {
                "correction_id": correction_id,
                "event_id": event_id,
                "version_no": version_no,
                "action": action,
                "target_version": target_version,
                "commit_tick": commit_tick,
                "committed": committed,
                "reason": reason,
                "payload": payload,
                "source_line": line_no,
            }
        )
    return parsed


def _validate_references(
    events: list[dict[str, Any]], corrections: list[dict[str, Any]]
) -> None:
    event_map = {record["event_id"]: record for record in events}
    data_versions: dict[str, dict[int, dict[str, Any]]] = {
        event_id: {1: {"kind": "insert"}} for event_id in event_map
    }
    for correction in sorted(
        corrections, key=lambda item: (item["event_id"], item["version_no"])
    ):
        event_id = correction["event_id"]
        if event_id not in event_map:
            raise ValueError(
                f"correction_stream line {correction['source_line']}: "
                f"unknown event_id {event_id}"
            )
        version_no = correction["version_no"]
        existing = data_versions[event_id]
        if (version_no - 1) not in existing:
            raise ValueError(
                f"correction_stream line {correction['source_line']}: "
                f"version {version_no} for {event_id} is not contiguous"
            )
        if correction["action"] == "revoke":
            target = correction["target_version"]
            target_record = existing.get(target)
            if not target_record or target_record["kind"] != "correct":
                raise ValueError(
                    f"correction_stream line {correction['source_line']}: "
                    f"revoke target {target} for {event_id} is not a correction version"
                )
            existing[version_no] = {"kind": "revoke"}
        else:
            existing[version_no] = {"kind": "correct"}


_TABLES = (
    "page_audit",
    "rejected_request_audit",
    "row_versions",
    "correction_events",
    "events",
)


def build_database(
    db_path: str | Path,
    events_file: str | Path,
    corrections_file: str | Path,
    *,
    replace: bool = True,
) -> dict[str, int]:
    """Parse the two JSONL inputs and rebuild a materialized SQLite database."""

    db_path = Path(db_path)
    events_path = Path(events_file)
    corrections_path = Path(corrections_file)
    events = _parse_events(events_path)
    corrections = _parse_corrections(corrections_path)
    _validate_references(events, corrections)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if replace and db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(SCHEMA)
        with connection:
            if replace:
                for table in _TABLES:
                    connection.execute(f"DELETE FROM {table}")
            for event in events:
                connection.execute(
                    """
                    INSERT INTO events(
                        event_id, station_id, pollutant, sampled_at, concentration,
                        validation_status, commit_tick, committed, source_line
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event["event_id"],
                        event["station_id"],
                        event["pollutant"],
                        event["sampled_at"],
                        event["concentration"],
                        event["validation_status"],
                        event["commit_tick"],
                        int(event["committed"]),
                        event["source_line"],
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO row_versions(
                        event_id, version_no, kind, commit_tick, committed,
                        target_version, source_id, reason, payload_json
                    ) VALUES (?, 1, 'insert', ?, ?, NULL, ?, NULL, ?)
                    """,
                    (
                        event["event_id"],
                        event["commit_tick"],
                        int(event["committed"]),
                        f"EVENT:{event['event_id']}",
                        json.dumps(
                            {
                                "concentration": event["concentration"],
                                "validation_status": event["validation_status"],
                            },
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    ),
                )
            for correction in corrections:
                connection.execute(
                    """
                    INSERT INTO correction_events(
                        correction_id, event_id, version_no, action, target_version,
                        commit_tick, committed, reason, payload_json, source_line
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        correction["correction_id"],
                        correction["event_id"],
                        correction["version_no"],
                        correction["action"],
                        correction["target_version"],
                        correction["commit_tick"],
                        int(correction["committed"]),
                        correction["reason"],
                        json.dumps(
                            correction["payload"],
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        correction["source_line"],
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO row_versions(
                        event_id, version_no, kind, commit_tick, committed,
                        target_version, source_id, reason, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        correction["event_id"],
                        correction["version_no"],
                        correction["action"],
                        correction["commit_tick"],
                        int(correction["committed"]),
                        correction["target_version"],
                        correction["correction_id"],
                        correction["reason"],
                        json.dumps(
                            correction["payload"],
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    ),
                )
        result = {
            "events": len(events),
            "corrections": len(corrections),
        }
        return result
    finally:
        connection.close()


def copy_atomic(source: str | Path, destination: str | Path) -> None:
    """Copy a finished SQLite file next to its final destination."""

    source = Path(source)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_bytes(source.read_bytes())
    os.replace(temporary, destination)
