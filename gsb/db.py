"""SQLite storage, ingestion validation, and physical index helpers."""

from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .config import format_hhmm, period_for_time


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY,
    arrival_seq INTEGER NOT NULL UNIQUE,
    team TEXT NOT NULL,
    service_type TEXT NOT NULL,
    flight_no TEXT NOT NULL,
    event_time INTEGER NOT NULL,
    period_id TEXT NOT NULL,
    batch_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_audit (
    audit_id INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    arrival_seq INTEGER,
    event_time INTEGER,
    team TEXT,
    service_type TEXT,
    flight_no TEXT,
    reason TEXT NOT NULL,
    detail TEXT NOT NULL,
    raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    seed INTEGER,
    start_arrival_seq INTEGER,
    end_arrival_seq INTEGER,
    accepted_rows INTEGER NOT NULL,
    rejected_rows INTEGER NOT NULL,
    affected_periods_json TEXT NOT NULL,
    source_file TEXT,
    probe_file TEXT
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.row_factory = sqlite3.Row
    return conn


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def batch_exists(conn: sqlite3.Connection, batch_id: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM batches WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    return row is not None


def _record_audit(conn: sqlite3.Connection, record: dict[str, Any],
                  reason: str, detail: str) -> None:
    conn.execute(
        """
        INSERT INTO ingest_audit
            (batch_id, arrival_seq, event_time, team, service_type, flight_no,
             reason, detail, raw_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            str(record.get("batch_id", "")),
            record.get("arrival_seq"),
            record.get("event_time"),
            record.get("team"),
            record.get("service_type"),
            record.get("flight_no"),
            reason,
            detail,
            json.dumps(record, ensure_ascii=False, sort_keys=True),
        ),
    )


def ingest_records(conn: sqlite3.Connection, records: Iterable[dict[str, Any]],
                   config: dict[str, Any]) -> dict[str, Any]:
    """Ingest records in arrival order and validate sequence and time boundaries."""
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    last_row = conn.execute("SELECT MAX(arrival_seq) AS seq FROM events").fetchone()
    last_seq = int(last_row["seq"] or 0)

    for record in records:
        try:
            seq = int(record["arrival_seq"])
            event_time = int(record["event_time"])
            team = str(record["team"])
            service_type = str(record["service_type"])
            flight_no = str(record["flight_no"])
            batch_id = str(record["batch_id"])
        except (KeyError, TypeError, ValueError) as exc:
            reason = "invalid_record"
            detail = f"record fields are incomplete or invalid: {exc}"
            _record_audit(conn, record, reason, detail)
            rejected.append({"record": record, "reason": reason, "detail": detail})
            continue

        if seq <= 0:
            reason = "invalid_arrival_seq"
            detail = f"arrival_seq must be positive, got {seq}"
            _record_audit(conn, record, reason, detail)
            rejected.append(
                {"arrival_seq": seq, "reason": reason, "detail": detail, "record": record}
            )
            continue

        if seq == last_seq + 1:
            period = period_for_time(config, event_time)
            if period is None:
                reason = "event_time_outside_periods"
                detail = (
                    f"event_time {event_time} is outside all half-open periods "
                    "[0,360), [360,600), [600,960), [960,1200), [1200,1440)"
                )
                _record_audit(conn, record, reason, detail)
                rejected.append(
                    {
                        "arrival_seq": seq,
                        "event_time": event_time,
                        "reason": reason,
                        "detail": detail,
                        "record": record,
                    }
                )
                continue
            try:
                conn.execute(
                    """
                    INSERT INTO events
                        (arrival_seq, team, service_type, flight_no, event_time,
                         period_id, batch_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seq,
                        team,
                        service_type,
                        flight_no,
                        event_time,
                        period["id"],
                        batch_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                reason = "duplicate_arrival_seq"
                detail = f"arrival_seq {seq} already exists: {exc}"
                _record_audit(conn, record, reason, detail)
                rejected.append(
                    {
                        "arrival_seq": seq,
                        "reason": reason,
                        "detail": detail,
                        "record": record,
                    }
                )
                continue
            accepted.append(
                {
                    "arrival_seq": seq,
                    "team": team,
                    "service_type": service_type,
                    "flight_no": flight_no,
                    "event_time": event_time,
                    "period_id": period["id"],
                    "batch_id": batch_id,
                    "event_time_hhmm": format_hhmm(event_time),
                }
            )
            last_seq = seq
            continue

        if seq < last_seq + 1:
            existing = conn.execute(
                "SELECT event_id FROM events WHERE arrival_seq = ?",
                (seq,),
            ).fetchone()
            if existing is not None:
                reason = "duplicate_arrival_seq"
                detail = (
                    f"arrival_seq {seq} already belongs to event_id "
                    f"{existing['event_id']}; expected next sequence {last_seq + 1}"
                )
            else:
                reason = "arrival_seq_out_of_order"
                detail = (
                    f"arrival_seq {seq} is behind the accepted frontier "
                    f"{last_seq}; expected next sequence {last_seq + 1}"
                )
        else:
            reason = "arrival_seq_gap"
            detail = f"arrival_seq {seq} skipped expected sequence {last_seq + 1}"

        _record_audit(conn, record, reason, detail)
        rejected.append(
            {
                "arrival_seq": seq,
                "event_time": event_time,
                "reason": reason,
                "detail": detail,
                "record": record,
            }
        )

    conn.commit()
    return {"accepted": accepted, "rejected": rejected, "last_arrival_seq": last_seq}


def record_batch(conn: sqlite3.Connection, batch_id: str, seed: int | None,
                 start_seq: int | None, end_seq: int | None,
                 accepted_rows: int, rejected_rows: int,
                 affected_periods: list[str], source_file: str | None,
                 probe_file: str | None) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO batches
            (batch_id, seed, start_arrival_seq, end_arrival_seq, accepted_rows,
             rejected_rows, affected_periods_json, source_file, probe_file)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            seed,
            start_seq,
            end_seq,
            accepted_rows,
            rejected_rows,
            json.dumps(affected_periods, ensure_ascii=False, sort_keys=True),
            source_file,
            probe_file,
        ),
    )
    conn.commit()


def list_rejections(conn: sqlite3.Connection,
                    batch_id: str | None = None) -> list[dict[str, Any]]:
    if batch_id is None:
        rows = conn.execute(
            "SELECT * FROM ingest_audit ORDER BY audit_id"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM ingest_audit WHERE batch_id = ? ORDER BY audit_id",
            (batch_id,),
        ).fetchall()
    return [
        {
            "audit_id": row["audit_id"],
            "batch_id": row["batch_id"],
            "arrival_seq": row["arrival_seq"],
            "event_time": row["event_time"],
            "event_time_hhmm": (
                format_hhmm(row["event_time"]) if row["event_time"] is not None else None
            ),
            "team": row["team"],
            "service_type": row["service_type"],
            "flight_no": row["flight_no"],
            "reason": row["reason"],
            "detail": row["detail"],
        }
        for row in rows
    ]


def create_candidate_indexes(conn: sqlite3.Connection,
                             candidates: list[dict[str, Any]]) -> None:
    for candidate in candidates:
        columns = ", ".join(candidate["columns"])
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {candidate['id']} "
            f"ON events ({columns})"
        )
    conn.commit()


def clone_database_with_indexes(source: Path, target: Path,
                                candidates: list[dict[str, Any]]) -> None:
    if target.exists():
        target.unlink()
    shutil.copy2(source, target)
    with closing(connect(target)) as conn:
        create_candidate_indexes(conn, candidates)


def fetch_all(conn: sqlite3.Connection, sql: str,
              params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    return conn.execute(sql, params).fetchall()


def scalar(conn: sqlite3.Connection, sql: str,
           params: tuple[Any, ...] = ()) -> Any:
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]
