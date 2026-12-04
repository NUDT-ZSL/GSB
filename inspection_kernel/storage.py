"""SQLite persistence for timeline checkpoints, ledgers, and device state."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS run_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    status TEXT NOT NULL,
    seed INTEGER NOT NULL,
    max_state_version INTEGER NOT NULL,
    input_fingerprint TEXT NOT NULL,
    timeline_digest TEXT NOT NULL,
    processed_event_seq INTEGER NOT NULL DEFAULT 0,
    processed_message_seq INTEGER NOT NULL DEFAULT 0,
    processed_logical_time INTEGER,
    total_events INTEGER NOT NULL,
    total_messages INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    device_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    retention_seconds INTEGER NOT NULL,
    resend_delay_seconds INTEGER NOT NULL,
    terminal_ids_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inspection_images (
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    image_id TEXT NOT NULL,
    captured_at INTEGER,
    storage_uri TEXT,
    sha256 TEXT,
    metadata_json TEXT NOT NULL,
    PRIMARY KEY (device_key, version)
);

CREATE TABLE IF NOT EXISTS input_rejections (
    rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
    stream TEXT NOT NULL,
    source_index INTEGER NOT NULL,
    record_id TEXT,
    code TEXT NOT NULL,
    reason TEXT NOT NULL,
    raw_record TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_seq INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    record_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    message_seq INTEGER,
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS device_state (
    device_key TEXT PRIMARY KEY,
    visible_version INTEGER NOT NULL,
    produced_at INTEGER NOT NULL,
    visible_logical_time INTEGER NOT NULL,
    message_seq INTEGER NOT NULL,
    target_terminal TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    window_end INTEGER NOT NULL,
    window_active INTEGER NOT NULL,
    updated_logical_time INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS state_history (
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    produced_at INTEGER NOT NULL,
    visible_logical_time INTEGER NOT NULL,
    message_seq INTEGER NOT NULL,
    target_terminal TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    window_end INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('current', 'history')),
    PRIMARY KEY (device_key, version)
);

CREATE TABLE IF NOT EXISTS suppressions (
    suppression_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_key TEXT NOT NULL,
    message_seq INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    logical_time INTEGER NOT NULL,
    version INTEGER NOT NULL,
    produced_at INTEGER NOT NULL,
    current_version INTEGER,
    current_message_seq INTEGER,
    window_end INTEGER,
    candidate_window_end INTEGER,
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resend_entries (
    resend_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    target_terminal TEXT NOT NULL,
    message_seq INTEGER NOT NULL,
    created_logical_time INTEGER NOT NULL,
    earliest_send_at INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    initial_remaining_seconds INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'acknowledged', 'revoked', 'expired')),
    closed_logical_time INTEGER,
    closed_event_seq INTEGER,
    close_reason TEXT,
    details_json TEXT NOT NULL,
    UNIQUE (device_key, version, target_terminal)
);

CREATE TABLE IF NOT EXISTS ack_events (
    ack_event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    confirmed_at INTEGER NOT NULL,
    logical_time INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    message_seq INTEGER
);

CREATE TABLE IF NOT EXISTS archives (
    archive_id INTEGER PRIMARY KEY AUTOINCREMENT,
    device_key TEXT NOT NULL,
    version_min INTEGER NOT NULL,
    version_max INTEGER NOT NULL,
    versions_json TEXT NOT NULL,
    message_seq_min INTEGER NOT NULL,
    message_seq_max INTEGER NOT NULL,
    archived_at INTEGER NOT NULL,
    expiration_time INTEGER NOT NULL,
    retained_version INTEGER,
    retained_message_seq INTEGER,
    resendable_max_version INTEGER,
    resendable_window_end INTEGER,
    resendable_versions_json TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dedup_versions (
    device_key TEXT NOT NULL,
    version INTEGER NOT NULL,
    first_message_seq INTEGER NOT NULL,
    first_logical_time INTEGER NOT NULL,
    target_terminal TEXT NOT NULL,
    delivery_count INTEGER NOT NULL,
    last_message_seq INTEGER NOT NULL,
    last_logical_time INTEGER NOT NULL,
    last_target_terminal TEXT NOT NULL,
    PRIMARY KEY (device_key, version)
);

CREATE TABLE IF NOT EXISTS ledger (
    ledger_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    device_key TEXT NOT NULL,
    action TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    event_seq INTEGER,
    message_seq INTEGER,
    version INTEGER,
    target_terminal TEXT,
    resend_id INTEGER,
    reason TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ledger_device_seq ON ledger (device_key, ledger_seq);
CREATE INDEX IF NOT EXISTS idx_suppression_device ON suppressions (device_key, message_seq);
CREATE INDEX IF NOT EXISTS idx_resend_device_status ON resend_entries (device_key, status);
CREATE INDEX IF NOT EXISTS idx_archive_device ON archives (device_key, archive_id);
"""


class Storage:
    def __init__(self, path: str | Path, *, create: bool = True) -> None:
        self.path = Path(path)
        if not create and not self.path.exists():
            raise FileNotFoundError(str(self.path))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path), isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = FULL")
        if create:
            self.connection.executescript(SCHEMA_SQL)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield self.connection
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        else:
            self.connection.execute("COMMIT")

    def row(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        return self.connection.execute(sql, params).fetchone()

    def rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, params).fetchall())


def reset_database(path: str | Path) -> None:
    target = Path(path)
    for candidate in (target, Path(str(target) + "-wal"), Path(str(target) + "-shm")):
        try:
            candidate.unlink()
        except FileNotFoundError:
            pass

