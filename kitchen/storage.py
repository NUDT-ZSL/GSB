from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _load(value: str | None) -> Any:
    return json.loads(value) if value else None


class Storage:
    """Small SQLite persistence layer for state, versions, events and audits."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
            timeout=30,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._initialize()

    def _initialize(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS plan_versions (
                    version INTEGER PRIMARY KEY,
                    event_id TEXT,
                    kind TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT UNIQUE NOT NULL,
                    kind TEXT NOT NULL,
                    event_time INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    result TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS compensations (
                    compensation_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reconciliations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT,
                    version INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_compensations_event
                    ON compensations(event_id);
                CREATE INDEX IF NOT EXISTS idx_reconciliations_version
                    ON reconciliations(version);
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def reset(self) -> None:
        with self._lock, self._conn:
            for table in ("compensations", "reconciliations", "events", "plan_versions", "state"):
                self._conn.execute(f"DELETE FROM {table}")
            self._conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('events','reconciliations')")

    def load_state(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT payload FROM state WHERE id = 1").fetchone()
        return _load(row["payload"]) if row else None

    def save_initial(self, state: dict[str, Any]) -> None:
        plan = state["plan"]
        now = _now()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO state(id, payload, updated_at) VALUES (1, ?, ?)",
                (_dump(state), now),
            )
            self._conn.execute(
                """
                INSERT OR REPLACE INTO plan_versions(version, event_id, kind, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (plan["version"], None, "sample_load", _dump(plan), now),
            )

    def save_event(
        self,
        *,
        state: dict[str, Any],
        event_record: dict[str, Any],
        compensations: list[dict[str, Any]],
        reconciliation: dict[str, Any] | None,
    ) -> None:
        now = _now()
        plan = state["plan"]
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO state(id, payload, updated_at) VALUES (1, ?, ?)",
                (_dump(state), now),
            )
            self._conn.execute(
                """
                INSERT OR REPLACE INTO plan_versions(version, event_id, kind, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    plan["version"],
                    event_record["event_id"],
                    event_record["type"],
                    _dump(plan),
                    now,
                ),
            )
            self._conn.execute(
                """
                INSERT INTO events(event_id, kind, event_time, status, payload, result, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_record["event_id"],
                    event_record["type"],
                    int(event_record["at"]),
                    event_record["status"],
                    _dump(event_record["request"]),
                    _dump(event_record["result"]),
                    now,
                ),
            )
            for compensation in compensations:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO compensations(
                        compensation_id, event_id, version, payload, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        compensation["compensation_id"],
                        compensation["event_id"],
                        compensation["version"],
                        _dump(compensation),
                        now,
                    ),
                )
            if reconciliation is not None:
                self._conn.execute(
                    """
                    INSERT INTO reconciliations(event_id, version, payload, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        reconciliation.get("event_id"),
                        plan["version"],
                        _dump(reconciliation),
                        now,
                    ),
                )

    def list_plan_versions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT version, event_id, kind, payload, created_at
                FROM plan_versions ORDER BY version DESC
                """
            ).fetchall()
        result = []
        for row in rows:
            plan = _load(row["payload"])
            result.append(
                {
                    "version": row["version"],
                    "event_id": row["event_id"],
                    "kind": row["kind"],
                    "created_at": row["created_at"],
                    "summary": plan.get("summary", {}) if plan else {},
                }
            )
        return result

    def get_plan_version(self, version: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload, created_at FROM plan_versions WHERE version = ?",
                (version,),
            ).fetchone()
        if not row:
            return None
        plan = _load(row["payload"])
        plan["_created_at"] = row["created_at"]
        return plan

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT event_seq, event_id, kind, event_time, status, payload, result, created_at
                FROM events ORDER BY event_seq DESC LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        return [
            {
                "event_seq": row["event_seq"],
                "event_id": row["event_id"],
                "type": row["kind"],
                "at": row["event_time"],
                "status": row["status"],
                "request": _load(row["payload"]),
                "result": _load(row["result"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT event_seq, event_id, kind, event_time, status, payload, result, created_at
                FROM events WHERE event_id = ?
                """,
                (event_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "event_seq": row["event_seq"],
            "event_id": row["event_id"],
            "type": row["kind"],
            "at": row["event_time"],
            "status": row["status"],
            "request": _load(row["payload"]),
            "result": _load(row["result"]),
            "created_at": row["created_at"],
        }

    def list_compensations(self, event_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if event_id:
                rows = self._conn.execute(
                    """
                    SELECT payload FROM compensations
                    WHERE event_id = ? ORDER BY version, compensation_id
                    """,
                    (event_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT payload FROM compensations ORDER BY version, compensation_id"
                ).fetchall()
        return [_load(row["payload"]) for row in rows]

    def latest_reconciliation(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM reconciliations ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return _load(row["payload"]) if row else None

    def list_reconciliations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM reconciliations ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [_load(row["payload"]) for row in rows]
