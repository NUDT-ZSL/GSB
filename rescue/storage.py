"""SQLite persistence for the receiver recovery kernel.

All window contents, the expected sequence number, hole/timer state, pending
retransmit requests, delivered sequence and audit logs live in one local
SQLite database. Every kernel state transition is written through this layer
and committed at event boundaries, so a process killed (or a link outage)
leaves a resumable, consistent state.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS delivered (
        seq            INTEGER PRIMARY KEY,
        ord            INTEGER NOT NULL UNIQUE,
        payload_hex    TEXT NOT NULL,
        delivered_at_ms INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS buffered (
        seq          INTEGER PRIMARY KEY,
        payload_hex  TEXT NOT NULL,
        arrived_at_ms INTEGER NOT NULL,
        event_id     INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS holes (
        seq             INTEGER PRIMARY KEY,
        created_at_ms   INTEGER NOT NULL,
        deadline_ms     INTEGER NOT NULL,
        timeout_count   INTEGER NOT NULL DEFAULT 0,
        last_timeout_ms INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS requests (
        seq             INTEGER PRIMARY KEY,
        generated_at_ms INTEGER NOT NULL,
        timeout_count   INTEGER NOT NULL,
        last_timeout_ms INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS unrecoverable (
        seq             INTEGER PRIMARY KEY,
        last_timeout_ms INTEGER NOT NULL,
        timeout_count   INTEGER NOT NULL,
        reported_at_ms  INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS dup_events (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        seq           INTEGER NOT NULL,
        arrived_at_ms INTEGER NOT NULL,
        reason        TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ooo_events (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        seq           INTEGER NOT NULL,
        arrived_at_ms INTEGER NOT NULL,
        expected_seq  INTEGER NOT NULL,
        gap           INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS timeout_log (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        seq           INTEGER NOT NULL,
        fired_at_ms   INTEGER NOT NULL,
        timeout_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS diag_events (
        id     INTEGER PRIMARY KEY AUTOINCREMENT,
        kind   TEXT NOT NULL,
        seq    INTEGER,
        at_ms  INTEGER,
        detail TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS counters (
        key   TEXT PRIMARY KEY,
        value INTEGER NOT NULL
    )
    """,
)

COUNTER_KEYS = (
    "dup_count",
    "ooo_count",
    "retrans_request_total",
    "beyond_window",
    "late_unrecoverable",
    "out_of_range",
)

BUSINESS_TABLES = (
    "meta",
    "delivered",
    "buffered",
    "holes",
    "requests",
    "unrecoverable",
    "dup_events",
    "ooo_events",
    "timeout_log",
    "diag_events",
    "counters",
)


class StateStore:
    """Thin SQLite repository used by :class:`rescue.kernel.ReassemblyKernel`."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.init_schema()

    def init_schema(self) -> None:
        for statement in SCHEMA_STATEMENTS:
            self.conn.execute(statement)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    # -- meta / counters -------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row is not None else default

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    def meta_all(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in self.conn.execute("SELECT key, value FROM meta")}

    def get_counter(self, key: str, default: int = 0) -> int:
        row = self.conn.execute(
            "SELECT value FROM counters WHERE key = ?", (key,)
        ).fetchone()
        return int(row["value"]) if row is not None else default

    def set_counter(self, key: str, value: int) -> None:
        self.conn.execute(
            "INSERT INTO counters(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, int(value)),
        )

    def counters_all(self) -> dict[str, int]:
        return {
            row["key"]: int(row["value"])
            for row in self.conn.execute("SELECT key, value FROM counters")
        }

    def seed_counters(self) -> None:
        for key in COUNTER_KEYS:
            self.set_counter(key, 0)
        self.commit()

    # -- delivered --------------------------------------------------------
    def insert_delivered(self, seq: int, ordinal: int, payload_hex: str, at_ms: int) -> None:
        self.conn.execute(
            "INSERT INTO delivered(seq, ord, payload_hex, delivered_at_ms) "
            "VALUES(?, ?, ?, ?)",
            (seq, ordinal, payload_hex, at_ms),
        )

    # -- buffered ---------------------------------------------------------
    def upsert_buffered(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO buffered(seq, payload_hex, arrived_at_ms, event_id) "
            "VALUES(:seq, :payload_hex, :arrived_at_ms, :event_id) "
            "ON CONFLICT(seq) DO UPDATE SET payload_hex=excluded.payload_hex, "
            "arrived_at_ms=excluded.arrived_at_ms, event_id=excluded.event_id",
            row,
        )

    def delete_buffered(self, seq: int) -> None:
        self.conn.execute("DELETE FROM buffered WHERE seq = ?", (seq,))

    # -- holes / timers ---------------------------------------------------
    def upsert_hole(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO holes(seq, created_at_ms, deadline_ms, timeout_count, last_timeout_ms) "
            "VALUES(:seq, :created_at_ms, :deadline_ms, :timeout_count, :last_timeout_ms) "
            "ON CONFLICT(seq) DO UPDATE SET created_at_ms=excluded.created_at_ms, "
            "deadline_ms=excluded.deadline_ms, timeout_count=excluded.timeout_count, "
            "last_timeout_ms=excluded.last_timeout_ms",
            row,
        )

    def delete_hole(self, seq: int) -> None:
        self.conn.execute("DELETE FROM holes WHERE seq = ?", (seq,))

    # -- retransmit requests (latest per seq only) -----------------------
    def upsert_request(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO requests(seq, generated_at_ms, timeout_count, last_timeout_ms) "
            "VALUES(:seq, :generated_at_ms, :timeout_count, :last_timeout_ms) "
            "ON CONFLICT(seq) DO UPDATE SET generated_at_ms=excluded.generated_at_ms, "
            "timeout_count=excluded.timeout_count, last_timeout_ms=excluded.last_timeout_ms",
            row,
        )

    def delete_request(self, seq: int) -> None:
        self.conn.execute("DELETE FROM requests WHERE seq = ?", (seq,))

    # -- unrecoverable reports -------------------------------------------
    def insert_unrecoverable(self, row: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO unrecoverable(seq, last_timeout_ms, timeout_count, reported_at_ms) "
            "VALUES(:seq, :last_timeout_ms, :timeout_count, :reported_at_ms)",
            row,
        )

    # -- audit logs -------------------------------------------------------
    def insert_dup(self, seq: int, at_ms: int, reason: str) -> None:
        self.conn.execute(
            "INSERT INTO dup_events(seq, arrived_at_ms, reason) VALUES(?, ?, ?)",
            (seq, at_ms, reason),
        )

    def insert_ooo(self, seq: int, at_ms: int, expected_seq: int, gap: int) -> None:
        self.conn.execute(
            "INSERT INTO ooo_events(seq, arrived_at_ms, expected_seq, gap) "
            "VALUES(?, ?, ?, ?)",
            (seq, at_ms, expected_seq, gap),
        )

    def insert_timeout_log(self, seq: int, fired_at_ms: int, count: int) -> None:
        self.conn.execute(
            "INSERT INTO timeout_log(seq, fired_at_ms, timeout_count) VALUES(?, ?, ?)",
            (seq, fired_at_ms, count),
        )

    def insert_diag(self, kind: str, seq: int | None, at_ms: int | None, detail: str) -> None:
        self.conn.execute(
            "INSERT INTO diag_events(kind, seq, at_ms, detail) VALUES(?, ?, ?, ?)",
            (kind, seq, at_ms, detail),
        )

    # -- bulk load / snapshot --------------------------------------------
    def _table_dicts(self, table: str, order: str = "id") -> list[dict[str, Any]]:
        allowed = {
            "meta": "key",
            "delivered": "ord",
            "buffered": "seq",
            "holes": "seq",
            "requests": "seq",
            "unrecoverable": "seq",
            "dup_events": "id",
            "ooo_events": "id",
            "timeout_log": "id",
            "diag_events": "id",
            "counters": "key",
        }
        order_col = allowed[table] if order == "id" and table in ("meta", "counters") else order
        rows = self.conn.execute(f"SELECT * FROM {table} ORDER BY {order_col}").fetchall()
        return [dict(row) for row in rows]

    def load_state(self) -> dict[str, Any]:
        return {
            "meta": self.meta_all(),
            "counters": self.counters_all(),
            "delivered": self._table_dicts("delivered", order="ord"),
            "buffered": self._table_dicts("buffered", order="seq"),
            "holes": self._table_dicts("holes", order="seq"),
            "requests": self._table_dicts("requests", order="seq"),
            "unrecoverable": self._table_dicts("unrecoverable", order="seq"),
            "dup_events": self._table_dicts("dup_events"),
            "ooo_events": self._table_dicts("ooo_events"),
            "timeout_log": self._table_dicts("timeout_log"),
            "diag_events": self._table_dicts("diag_events"),
        }

    def snapshot(self) -> dict[str, Any]:
        """Full deterministic dump of every business table (for restart checks)."""
        return {table: self._table_dicts(table) for table in BUSINESS_TABLES}


def snapshot_database(path: str | Path) -> dict[str, Any]:
    """Open a database read-only and snapshot its business tables."""
    uri = f"file:{Path(path).resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        snapshot: dict[str, Any] = {}
        order_map = {
            "meta": "key",
            "delivered": "ord",
            "buffered": "seq",
            "holes": "seq",
            "requests": "seq",
            "unrecoverable": "seq",
            "dup_events": "id",
            "ooo_events": "id",
            "timeout_log": "id",
            "diag_events": "id",
            "counters": "key",
        }
        for table in BUSINESS_TABLES:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY {order_map[table]}").fetchall()
            snapshot[table] = [dict(row) for row in rows]
        return snapshot
    finally:
        conn.close()


def dumps_snapshot(path: str | Path) -> str:
    return json.dumps(snapshot_database(path), ensure_ascii=False, indent=2, sort_keys=True)
