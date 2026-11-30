"""SQLite persistence for task metadata and resumable per-shot state."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .settings import canonical_json


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TaskDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    storyboard TEXT NOT NULL,
                    storyboard_sha256 TEXT NOT NULL,
                    storyboard_source TEXT,
                    seed INTEGER NOT NULL,
                    config_version TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    parse_json TEXT NOT NULL,
                    expected_shot_count INTEGER NOT NULL,
                    report_json TEXT,
                    log_json TEXT,
                    error_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS shots (
                    task_id TEXT NOT NULL,
                    ordinal INTEGER NOT NULL,
                    shot_number INTEGER,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    error_json TEXT,
                    raw_path TEXT,
                    final_path TEXT,
                    raw_sha256 TEXT,
                    final_sha256 TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (task_id, ordinal),
                    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
                CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id);
                """
            )

    def create_task(
        self,
        task_id: str,
        fingerprint: str,
        storyboard: str,
        storyboard_sha256: str,
        storyboard_source: str | None,
        seed: int,
        config_version: str,
        config: dict[str, Any],
        parsed: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        now = utc_now()
        with self.connect() as connection:
            existing = connection.execute(
                "SELECT * FROM tasks WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            if existing is not None:
                return dict(existing), True
            connection.execute(
                """
                INSERT INTO tasks (
                    id, fingerprint, status, stage, storyboard,
                    storyboard_sha256, storyboard_source, seed, config_version,
                    config_json, parse_json, expected_shot_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    fingerprint,
                    "queued",
                    "queued",
                    storyboard,
                    storyboard_sha256,
                    storyboard_source,
                    int(seed),
                    config_version,
                    canonical_json(config),
                    canonical_json(parsed),
                    len(parsed["shots"]),
                    now,
                    now,
                ),
            )
            for shot in parsed["shots"]:
                connection.execute(
                    """
                    INSERT INTO shots (
                        task_id, ordinal, shot_number, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        shot["ordinal"],
                        shot["shot_number"],
                        "pending",
                        now,
                    ),
                )
            connection.execute(
                """
                INSERT INTO events (task_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    task_id,
                    "task_created",
                    canonical_json(
                        {
                            "seed": int(seed),
                            "config_version": config_version,
                            "shot_count": len(parsed["shots"]),
                        }
                    ),
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
            return dict(row), False

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_task_by_fingerprint(self, fingerprint: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
        return dict(row) if row else None

    def update_task(self, task_id: str, **fields: Any) -> None:
        allowed = {
            "status",
            "stage",
            "report_json",
            "log_json",
            "error_json",
        }
        values = {key: value for key, value in fields.items() if key in allowed}
        values["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in values)
        parameters = [
            canonical_json(value) if key in {"report_json", "log_json", "error_json"} and value is not None else value
            for key, value in values.items()
        ]
        with self.connect() as connection:
            connection.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?",
                (*parameters, task_id),
            )

    def append_event(self, task_id: str, event_type: str, payload: Any) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO events (task_id, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (task_id, event_type, canonical_json(payload), utc_now()),
            )

    def list_unfinished_tasks(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM tasks
                WHERE status IN ('queued', 'running', 'interrupted')
                ORDER BY created_at, id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def recover_interrupted_tasks(self) -> list[dict[str, Any]]:
        tasks = self.list_unfinished_tasks()
        with self.connect() as connection:
            for task in tasks:
                connection.execute(
                    """
                    UPDATE tasks
                    SET status = 'queued', stage = 'recovered_after_restart',
                        updated_at = ?
                    WHERE id = ? AND status IN ('running', 'interrupted', 'queued')
                    """,
                    (utc_now(), task["id"]),
                )
                connection.execute(
                    """
                    UPDATE shots
                    SET status = 'pending', updated_at = ?
                    WHERE task_id = ? AND status = 'running'
                    """,
                    (utc_now(), task["id"]),
                )
        return tasks

    def get_shots(self, task_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM shots WHERE task_id = ? ORDER BY ordinal", (task_id,)
            ).fetchall()
        return [self._decode_shot_row(dict(row)) for row in rows]

    def get_shot(self, task_id: str, ordinal: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM shots WHERE task_id = ? AND ordinal = ?",
                (task_id, ordinal),
            ).fetchone()
        return self._decode_shot_row(dict(row)) if row else None

    @staticmethod
    def _decode_shot_row(row: dict[str, Any]) -> dict[str, Any]:
        for key in ("result_json", "error_json"):
            value = row.get(key)
            if value:
                try:
                    row[key] = json.loads(value)
                except json.JSONDecodeError:
                    row[key] = {"raw": value}
            else:
                row[key] = None
        return row

    def update_shot(self, task_id: str, ordinal: int, **fields: Any) -> None:
        allowed = {
            "status",
            "shot_number",
            "result_json",
            "error_json",
            "raw_path",
            "final_path",
            "raw_sha256",
            "final_sha256",
        }
        values = {key: value for key, value in fields.items() if key in allowed}
        values["updated_at"] = utc_now()
        assignments = ", ".join(f"{key} = ?" for key in values)
        parameters = [
            canonical_json(value)
            if key in {"result_json", "error_json"} and value is not None
            else value
            for key, value in values.items()
        ]
        with self.connect() as connection:
            connection.execute(
                f"UPDATE shots SET {assignments} WHERE task_id = ? AND ordinal = ?",
                (*parameters, task_id, ordinal),
            )

    def mark_shot_running(self, task_id: str, ordinal: int) -> None:
        self.update_shot(task_id, ordinal, status="running", error_json=None)

    def mark_shot_completed(
        self,
        task_id: str,
        ordinal: int,
        result: dict[str, Any],
        raw_path: str,
        final_path: str,
        raw_sha256: str,
        final_sha256: str,
    ) -> None:
        self.update_shot(
            task_id,
            ordinal,
            status="completed",
            result_json=result,
            error_json=None,
            raw_path=raw_path,
            final_path=final_path,
            raw_sha256=raw_sha256,
            final_sha256=final_sha256,
        )

    def mark_shot_failed(
        self, task_id: str, ordinal: int, error: dict[str, Any]
    ) -> None:
        self.update_shot(
            task_id, ordinal, status="failed", error_json=error
        )

    def task_progress(self, task_id: str) -> dict[str, Any]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM shots WHERE task_id = ?
                GROUP BY status
                """,
                (task_id,),
            ).fetchall()
            total_row = connection.execute(
                "SELECT expected_shot_count FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        counts = {row["status"]: int(row["count"]) for row in rows}
        total = int(total_row["expected_shot_count"]) if total_row else 0
        completed = counts.get("completed", 0)
        failed = counts.get("failed", 0)
        pending = counts.get("pending", 0) + counts.get("running", 0)
        return {
            "total": total,
            "completed": completed,
            "failed": failed,
            "pending": pending,
            "processed": completed + failed,
        }

    def list_events(self, task_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT event_type, payload_json, created_at
                FROM events WHERE task_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (task_id, limit),
            ).fetchall()
        events = []
        for row in rows:
            events.append(
                {
                    "event_type": row["event_type"],
                    "payload": json.loads(row["payload_json"] or "null"),
                    "created_at": row["created_at"],
                }
            )
        return events

    def reset_task_for_retry(self, task_id: str) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE tasks SET status = 'queued', stage = 'retry_requested',
                    error_json = NULL, updated_at = ?
                WHERE id = ?
                """,
                (now, task_id),
            )
            connection.execute(
                """
                UPDATE shots SET status = 'pending', error_json = NULL, updated_at = ?
                WHERE task_id = ? AND status != 'completed'
                """,
                (now, task_id),
            )
