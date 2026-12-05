"""SQLite persistence for the replay kernel.

Every ledger table has a deterministic key derived from partition and the
per-partition merged event sequence (or an equivalent natural key), so
re-running the kernel against the same database never creates duplicate rows.

A per-item checkpoint in ``meta`` lets an interrupted run resume from the
last persisted processing position; all state mutations and the checkpoint
advance commit in one transaction per merged item.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reject_record (
    dedup_key     TEXT PRIMARY KEY,
    code          TEXT NOT NULL,
    source        TEXT NOT NULL,
    source_file   TEXT,
    line_no       INTEGER,
    partition     INTEGER,
    batch_id      TEXT,
    offset_value  INTEGER,
    start_offset  INTEGER,
    end_offset    INTEGER,
    reason        TEXT,
    raw           TEXT,
    created_gseq  INTEGER
);

CREATE TABLE IF NOT EXISTS message (
    partition    INTEGER NOT NULL,
    offset_value INTEGER NOT NULL,
    msg_id       TEXT NOT NULL,
    barcode      TEXT NOT NULL,
    version      INTEGER NOT NULL,
    scan_ts      TEXT NOT NULL,
    arrival_time INTEGER NOT NULL,
    source_file  TEXT,
    line_no      INTEGER,
    PRIMARY KEY (partition, offset_value),
    UNIQUE (partition, msg_id)
);

CREATE TABLE IF NOT EXISTS event_record (
    event_seq     INTEGER PRIMARY KEY,
    logical_time  INTEGER NOT NULL,
    partition     INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    consumer      TEXT,
    batch_id      TEXT,
    start_offset  INTEGER,
    end_offset    INTEGER,
    reason        TEXT,
    raw           TEXT
);

CREATE TABLE IF NOT EXISTS processed_item (
    gseq         INTEGER PRIMARY KEY,
    partition    INTEGER NOT NULL,
    pseq         INTEGER NOT NULL,
    logical_time INTEGER NOT NULL,
    kind         TEXT NOT NULL,
    source_event_seq INTEGER,
    batch_id     TEXT,
    UNIQUE (partition, pseq)
);

CREATE TABLE IF NOT EXISTS partition_state (
    partition       INTEGER PRIMARY KEY,
    committed_offset INTEGER NOT NULL DEFAULT -1,
    message_end      INTEGER NOT NULL DEFAULT -1,
    last_logical_time INTEGER
);

CREATE TABLE IF NOT EXISTS consumer_state (
    partition                    INTEGER NOT NULL,
    consumer                     TEXT NOT NULL,
    last_success_offset          INTEGER,
    last_success_event_seq       INTEGER,
    last_success_batch_id        TEXT,
    PRIMARY KEY (partition, consumer)
);

CREATE TABLE IF NOT EXISTS batch (
    partition            INTEGER NOT NULL,
    batch_id             TEXT NOT NULL,
    consumer             TEXT,
    start_offset         INTEGER,
    end_offset           INTEGER,
    fetch_pseq           INTEGER,
    fetch_event_seq      INTEGER,
    fetch_logical_time   INTEGER,
    status               TEXT NOT NULL,
    reject_code          TEXT,
    outcome_event_seq    INTEGER,
    outcome_pseq         INTEGER,
    outcome_logical_time INTEGER,
    PRIMARY KEY (partition, batch_id)
);

CREATE TABLE IF NOT EXISTS admission (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    partition          INTEGER NOT NULL,
    batch_id           TEXT NOT NULL,
    offset_value       INTEGER NOT NULL,
    msg_id             TEXT NOT NULL,
    barcode            TEXT NOT NULL,
    version            INTEGER NOT NULL,
    fetch_pseq         INTEGER NOT NULL,
    fetch_event_seq    INTEGER,
    consumer           TEXT,
    fetch_logical_time INTEGER,
    outcome_status     TEXT NOT NULL DEFAULT 'pending',
    outcome_event_seq  INTEGER,
    UNIQUE (partition, batch_id, offset_value)
);
CREATE INDEX IF NOT EXISTS idx_admission_msg ON admission(msg_id);
CREATE INDEX IF NOT EXISTS idx_admission_barcode ON admission(barcode);

CREATE TABLE IF NOT EXISTS offset_pending (
    partition    INTEGER NOT NULL,
    offset_value INTEGER NOT NULL,
    batch_id     TEXT NOT NULL,
    reason       TEXT,
    pseq         INTEGER,
    event_seq    INTEGER,
    PRIMARY KEY (partition, offset_value, batch_id)
);

CREATE TABLE IF NOT EXISTS advance_entry (
    partition    INTEGER NOT NULL,
    pseq         INTEGER NOT NULL,
    gseq         INTEGER,
    logical_time INTEGER,
    event_seq    INTEGER,
    consumer     TEXT,
    batch_id     TEXT,
    start_offset INTEGER,
    end_offset   INTEGER,
    from_offset  INTEGER NOT NULL,
    to_offset    INTEGER NOT NULL,
    PRIMARY KEY (partition, pseq)
);

CREATE TABLE IF NOT EXISTS rollback_record (
    partition    INTEGER NOT NULL,
    pseq         INTEGER NOT NULL,
    gseq         INTEGER,
    logical_time INTEGER,
    event_seq    INTEGER,
    consumer     TEXT,
    reason       TEXT,
    before_offset INTEGER NOT NULL,
    after_offset  INTEGER NOT NULL,
    PRIMARY KEY (partition, pseq)
);

CREATE TABLE IF NOT EXISTS suppression (
    partition    INTEGER NOT NULL,
    pseq         INTEGER NOT NULL,
    gseq         INTEGER,
    logical_time INTEGER,
    event_seq    INTEGER,
    batch_id     TEXT,
    offset_value INTEGER NOT NULL,
    msg_id       TEXT NOT NULL,
    barcode      TEXT NOT NULL,
    version      INTEGER NOT NULL,
    reason_code  TEXT NOT NULL,
    reason       TEXT,
    PRIMARY KEY (partition, pseq, offset_value)
);
CREATE INDEX IF NOT EXISTS idx_suppression_barcode ON suppression(barcode);
CREATE INDEX IF NOT EXISTS idx_suppression_msg ON suppression(msg_id);

CREATE TABLE IF NOT EXISTS barcode_state (
    barcode              TEXT PRIMARY KEY,
    version              INTEGER NOT NULL,
    msg_id               TEXT NOT NULL,
    partition            INTEGER NOT NULL,
    offset_value         INTEGER NOT NULL,
    support_event_seq    INTEGER NOT NULL,
    support_pseq         INTEGER,
    support_batch_id     TEXT,
    logical_time         INTEGER
);

CREATE TABLE IF NOT EXISTS visibility_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode      TEXT NOT NULL,
    version      INTEGER NOT NULL,
    msg_id       TEXT NOT NULL,
    partition    INTEGER NOT NULL,
    offset_value INTEGER NOT NULL,
    event_seq    INTEGER,
    pseq         INTEGER,
    batch_id     TEXT,
    logical_time INTEGER,
    UNIQUE (barcode, version, partition, offset_value)
);

CREATE TABLE IF NOT EXISTS consumed_mark (
    partition     INTEGER NOT NULL,
    event_seq     INTEGER NOT NULL,
    logical_time  INTEGER,
    consumer      TEXT,
    offset_value  INTEGER NOT NULL,
    msg_id        TEXT,
    barcode       TEXT,
    UNIQUE (partition, event_seq, offset_value)
);

CREATE TABLE IF NOT EXISTS resend_plan (
    plan_id             TEXT PRIMARY KEY,
    barcode             TEXT NOT NULL,
    version             INTEGER NOT NULL,
    msg_id              TEXT NOT NULL,
    partition           INTEGER NOT NULL,
    target_offset       INTEGER NOT NULL,
    reason_code         TEXT NOT NULL,
    reason              TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
    revoke              INTEGER NOT NULL DEFAULT 0,
    created_logical_time INTEGER,
    UNIQUE (barcode, version)
);

CREATE TABLE IF NOT EXISTS resend_receipt (
    receipt_seq  INTEGER PRIMARY KEY,
    plan_id      TEXT,
    barcode      TEXT,
    version      INTEGER,
    status       TEXT NOT NULL,
    note         TEXT,
    logical_time INTEGER,
    applied      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS archive_entry (
    partition    INTEGER NOT NULL,
    offset_value INTEGER NOT NULL,
    msg_id       TEXT NOT NULL,
    barcode      TEXT,
    version      INTEGER,
    scan_ts      TEXT,
    reason_code  TEXT NOT NULL,
    reason       TEXT,
    PRIMARY KEY (partition, offset_value)
);

CREATE TABLE IF NOT EXISTS duplicate_delivery (
    partition        INTEGER NOT NULL,
    msg_id           TEXT NOT NULL,
    barcode          TEXT,
    offset_value     INTEGER,
    version          INTEGER,
    accept_count     INTEGER NOT NULL,
    sources_json     TEXT NOT NULL,
    source_detail_json TEXT,
    trail_json       TEXT,
    PRIMARY KEY (partition, msg_id)
);

CREATE TABLE IF NOT EXISTS lost_message (
    partition    INTEGER NOT NULL,
    msg_id       TEXT NOT NULL,
    barcode      TEXT,
    offset_value INTEGER,
    version      INTEGER,
    scan_ts      TEXT,
    reason       TEXT,
    PRIMARY KEY (partition, msg_id)
);

CREATE TABLE IF NOT EXISTS verification_violation (
    dedup_key  TEXT PRIMARY KEY,
    code       TEXT NOT NULL,
    severity   TEXT NOT NULL DEFAULT 'error',
    partition  INTEGER,
    event_seq  INTEGER,
    msg_id     TEXT,
    barcode    TEXT,
    offset_value INTEGER,
    detail     TEXT
);
"""

BUSINESS_TABLES = [
    "meta",
    "reject_record",
    "message",
    "event_record",
    "processed_item",
    "partition_state",
    "consumer_state",
    "batch",
    "admission",
    "offset_pending",
    "advance_entry",
    "rollback_record",
    "suppression",
    "barcode_state",
    "visibility_log",
    "consumed_mark",
    "resend_plan",
    "resend_receipt",
    "archive_entry",
    "duplicate_delivery",
    "lost_message",
    "verification_violation",
]


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: Any) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )


def add_reject(
    conn: sqlite3.Connection,
    *,
    code: str,
    source: str,
    source_file: str | None,
    line_no: int | None,
    reason: str,
    partition: int | None = None,
    batch_id: str | None = None,
    offset_value: int | None = None,
    start_offset: int | None = None,
    end_offset: int | None = None,
    raw: str | None = None,
    created_gseq: int | None = None,
) -> None:
    dedup_key = f"{code}|{source_file or ''}|{line_no if line_no is not None else ''}"
    conn.execute(
        """
        INSERT OR IGNORE INTO reject_record(
            dedup_key, code, source, source_file, line_no, partition, batch_id,
            offset_value, start_offset, end_offset, reason, raw, created_gseq
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            dedup_key, code, source, source_file, line_no, partition, batch_id,
            offset_value, start_offset, end_offset, reason, raw, created_gseq,
        ),
    )


def canonical_snapshot(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """Order-insensitive canonical dump used by resume-equivalence checks."""
    snapshot: dict[str, list[dict[str, Any]]] = {}
    for table in BUSINESS_TABLES:
        rows = [dict(row) for row in conn.execute(f"SELECT * FROM {table}").fetchall()]
        rows.sort(key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False, default=str))
        snapshot[table] = rows
    return snapshot


def snapshot_json(conn: sqlite3.Connection) -> str:
    return json.dumps(canonical_snapshot(conn), ensure_ascii=False, indent=2, default=str)
