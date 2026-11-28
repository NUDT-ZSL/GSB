"""SQLite persistence for runs, per-frame parameters, reuse, and resume."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _loads(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    run_kind TEXT NOT NULL,
    seed INTEGER NOT NULL,
    frame_count INTEGER NOT NULL,
    source_width INTEGER NOT NULL,
    source_height INTEGER NOT NULL,
    baseline_run_id TEXT,
    fixture_signature TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    summary_json TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS frame_records (
    run_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    status TEXT NOT NULL,
    motion_json TEXT,
    trajectory_json TEXT,
    row_timing_json TEXT,
    row_offsets_json TEXT,
    correction_json TEXT,
    transform_json TEXT,
    quality_json TEXT,
    delivery_json TEXT,
    paths_json TEXT,
    truth_validation_json TEXT,
    reused INTEGER NOT NULL DEFAULT 0,
    source_run_id TEXT,
    source_frame_index INTEGER,
    error TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (run_id, frame_index),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_frame_status
    ON frame_records(run_id, status, frame_index);
CREATE INDEX IF NOT EXISTS idx_frame_reuse
    ON frame_records(run_id, reused, frame_index);

CREATE TABLE IF NOT EXISTS run_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    frame_index INTEGER,
    detail_json TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);
"""


class Repository:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def init_schema(self) -> None:
        with self.connection() as connection:
            connection.executescript(SCHEMA)

    def create_run(
        self,
        *,
        run_id: str,
        run_kind: str,
        seed: int,
        frame_count: int,
        source_width: int,
        source_height: int,
        baseline_run_id: str | None,
        fixture_signature: str,
        output_dir: str,
        frame_configs: list[dict[str, Any]],
    ) -> None:
        now = utc_now()
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO runs (
                    run_id, status, run_kind, seed, frame_count, source_width,
                    source_height, baseline_run_id, fixture_signature,
                    output_dir, summary_json, error, created_at, updated_at
                ) VALUES (?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
                """,
                (
                    run_id,
                    run_kind,
                    int(seed),
                    int(frame_count),
                    int(source_width),
                    int(source_height),
                    baseline_run_id,
                    fixture_signature,
                    output_dir,
                    now,
                    now,
                ),
            )
            connection.executemany(
                """
                INSERT INTO frame_records (
                    run_id, frame_index, config_json, status, reused, updated_at
                ) VALUES (?, ?, ?, 'pending', 0, ?)
                """,
                [
                    (run_id, index, _json(config), now)
                    for index, config in enumerate(frame_configs)
                ],
            )
            connection.execute(
                """
                INSERT INTO run_events (run_id, event_type, detail_json, created_at)
                VALUES (?, 'run_created', ?, ?)
                """,
                (run_id, _json({"kind": run_kind}), now),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["summary"] = _loads(result.pop("summary_json"), {})
        return result

    def list_runs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM runs ORDER BY created_at DESC, run_id DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["summary"] = _loads(item.pop("summary_json"), {})
            results.append(item)
        return results

    def update_run(
        self,
        run_id: str,
        *,
        status: str | None = None,
        summary: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        assignments = ["updated_at = ?"]
        values: list[Any] = [utc_now()]
        if status is not None:
            assignments.append("status = ?")
            values.append(status)
        if summary is not None:
            assignments.append("summary_json = ?")
            values.append(_json(summary))
        if error is not None:
            assignments.append("error = ?")
            values.append(error)
        values.append(run_id)
        with self.connection() as connection:
            connection.execute(
                f"UPDATE runs SET {', '.join(assignments)} WHERE run_id = ?", values
            )

    def add_event(
        self,
        run_id: str,
        event_type: str,
        frame_index: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO run_events (
                    run_id, event_type, frame_index, detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, event_type, frame_index, _json(detail or {}), utc_now()),
            )

    def get_frame(self, run_id: str, frame_index: int) -> dict[str, Any] | None:
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM frame_records
                WHERE run_id = ? AND frame_index = ?
                """,
                (run_id, int(frame_index)),
            ).fetchone()
        return self._decode_frame(row)

    def list_frames(
        self,
        run_id: str,
        start: int | None = None,
        end: int | None = None,
        status: str | None = None,
        reused: bool | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["run_id = ?"]
        values: list[Any] = [run_id]
        if start is not None:
            clauses.append("frame_index >= ?")
            values.append(int(start))
        if end is not None:
            clauses.append("frame_index <= ?")
            values.append(int(end))
        if status is not None:
            clauses.append("status = ?")
            values.append(status)
        if reused is not None:
            clauses.append("reused = ?")
            values.append(1 if reused else 0)
        query = (
            "SELECT * FROM frame_records WHERE "
            + " AND ".join(clauses)
            + " ORDER BY frame_index"
        )
        with self.connection() as connection:
            rows = connection.execute(query, values).fetchall()
        return [self._decode_frame(row) for row in rows]

    @staticmethod
    def _decode_frame(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        result = dict(row)
        result["config"] = _loads(result.pop("config_json"), {})
        for field in (
            "motion",
            "trajectory",
            "row_timing",
            "row_offsets",
            "correction",
            "transform",
            "quality",
            "delivery",
            "paths",
            "truth_validation",
        ):
            result[field] = _loads(result.pop(f"{field}_json"), None)
        result["reused"] = bool(result["reused"])
        return result

    def save_frame(self, run_id: str, frame_index: int, record: dict[str, Any]) -> None:
        """Atomically persist one complete frame record."""

        now = utc_now()
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE frame_records SET
                    config_json = ?,
                    status = ?,
                    motion_json = ?,
                    trajectory_json = ?,
                    row_timing_json = ?,
                    row_offsets_json = ?,
                    correction_json = ?,
                    transform_json = ?,
                    quality_json = ?,
                    delivery_json = ?,
                    paths_json = ?,
                    truth_validation_json = ?,
                    reused = ?,
                    source_run_id = ?,
                    source_frame_index = ?,
                    error = ?,
                    updated_at = ?
                WHERE run_id = ? AND frame_index = ?
                """,
                (
                    _json(record["config"]),
                    record.get("status", "complete"),
                    _json(record.get("motion")),
                    _json(record.get("trajectory")),
                    _json(record.get("row_timing")),
                    _json(record.get("row_offsets")),
                    _json(record.get("correction")),
                    _json(record.get("transform")),
                    _json(record.get("quality")),
                    _json(record.get("delivery")),
                    _json(record.get("paths")),
                    _json(record.get("truth_validation")),
                    1 if record.get("reused") else 0,
                    record.get("source_run_id"),
                    record.get("source_frame_index"),
                    record.get("error"),
                    now,
                    run_id,
                    int(frame_index),
                ),
            )

    def mark_frame_pending(
        self,
        run_id: str,
        frame_index: int,
        config: dict[str, Any],
    ) -> None:
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE frame_records SET
                    config_json = ?, status = 'pending', motion_json = NULL,
                    trajectory_json = NULL, row_timing_json = NULL,
                    row_offsets_json = NULL, correction_json = NULL,
                    transform_json = NULL, quality_json = NULL,
                    delivery_json = NULL, paths_json = NULL,
                    truth_validation_json = NULL, reused = 0,
                    source_run_id = NULL, source_frame_index = NULL,
                    error = NULL, updated_at = ?
                WHERE run_id = ? AND frame_index = ?
                """,
                (_json(config), utc_now(), run_id, int(frame_index)),
            )

    def reusable_frames(
        self,
        run_id: str,
        start: int,
        end: int,
    ) -> list[dict[str, Any]]:
        return self.list_frames(run_id, start=start, end=end, reused=True)

    def resume_index(self, run_id: str) -> int:
        rows = self.list_frames(run_id)
        for row in rows:
            if row["status"] != "complete":
                return int(row["frame_index"])
        return len(rows)

    def frame_status_counts(self, run_id: str) -> dict[str, int]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT status, COUNT(*) AS count
                FROM frame_records WHERE run_id = ? GROUP BY status
                """,
                (run_id,),
            ).fetchall()
        return {str(row["status"]): int(row["count"]) for row in rows}

    def list_events(self, run_id: str) -> list[dict[str, Any]]:
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT * FROM run_events WHERE run_id = ?
                ORDER BY event_id
                """,
                (run_id,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["detail"] = _loads(item.pop("detail_json"), {})
            result.append(item)
        return result
