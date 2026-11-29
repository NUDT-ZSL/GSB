from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import numpy as np


class WorkbenchStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notes (
                    note_id TEXT PRIMARY KEY,
                    ordinal INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS dependencies (
                    note_id TEXT NOT NULL,
                    depends_on TEXT NOT NULL,
                    affected_start INTEGER NOT NULL,
                    affected_end INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    PRIMARY KEY (note_id, depends_on, kind)
                );
                CREATE TABLE IF NOT EXISTS segments (
                    note_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    start_sample INTEGER NOT NULL,
                    end_sample INTEGER NOT NULL,
                    output_start INTEGER NOT NULL,
                    output_end INTEGER NOT NULL,
                    pcm BLOB NOT NULL,
                    sha256 TEXT NOT NULL,
                    PRIMARY KEY (note_id, kind)
                );
                CREATE TABLE IF NOT EXISTS arrays (
                    name TEXT PRIMARY KEY,
                    pcm BLOB NOT NULL,
                    sha256 TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS recompute_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    changed_notes TEXT NOT NULL,
                    summary_json TEXT NOT NULL
                );
                """
            )

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self._session() as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        return json.loads(row["value"])

    def set_meta_many(self, values: dict[str, Any]) -> None:
        with self._session() as connection:
            connection.executemany(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [
                    (key, json.dumps(value, ensure_ascii=False))
                    for key, value in values.items()
                ],
            )

    def load_notes(self) -> list[dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT payload FROM notes ORDER BY ordinal"
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_notes(self, notes: list[dict[str, Any]]) -> None:
        with self._session() as connection:
            connection.execute("DELETE FROM notes")
            connection.executemany(
                "INSERT INTO notes(note_id, ordinal, payload) VALUES(?, ?, ?)",
                [
                    (
                        note["note_id"],
                        int(index),
                        json.dumps(note, ensure_ascii=False),
                    )
                    for index, note in enumerate(notes)
                ],
            )

    def load_dependencies(self) -> list[dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM dependencies ORDER BY note_id, depends_on"
            ).fetchall()
        return [dict(row) for row in rows]

    def save_dependencies(self, dependencies: list[dict[str, Any]]) -> None:
        with self._session() as connection:
            connection.execute("DELETE FROM dependencies")
            connection.executemany(
                "INSERT INTO dependencies(note_id, depends_on, affected_start, "
                "affected_end, kind) VALUES(?, ?, ?, ?, ?)",
                [
                    (
                        item["note_id"],
                        item["depends_on"],
                        int(item["affected_start"]),
                        int(item["affected_end"]),
                        item["kind"],
                    )
                    for item in dependencies
                ],
            )

    def load_segments(self) -> dict[tuple[str, str], dict[str, Any]]:
        with self._session() as connection:
            rows = connection.execute("SELECT * FROM segments").fetchall()
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            result[(row["note_id"], row["kind"])] = {
                "start_sample": int(row["start_sample"]),
                "end_sample": int(row["end_sample"]),
                "output_start": int(row["output_start"]),
                "output_end": int(row["output_end"]),
                "sha256": row["sha256"],
                "pcm": np.frombuffer(row["pcm"], dtype="<i2").copy(),
            }
        return result

    def save_segments(self, segments: list[dict[str, Any]]) -> None:
        with self._session() as connection:
            connection.execute("DELETE FROM segments")
            connection.executemany(
                "INSERT INTO segments(note_id, kind, start_sample, end_sample, "
                "output_start, output_end, pcm, sha256) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        item["note_id"],
                        item["kind"],
                        int(item["start_sample"]),
                        int(item["end_sample"]),
                        int(item["output_start"]),
                        int(item["output_end"]),
                        np.asarray(item["pcm"], dtype="<i2").tobytes(),
                        item["sha256"],
                    )
                    for item in segments
                ],
            )

    def save_arrays(self, arrays: dict[str, tuple[np.ndarray, str]]) -> None:
        with self._session() as connection:
            for name, (array, digest) in arrays.items():
                connection.execute(
                    "INSERT INTO arrays(name, pcm, sha256) VALUES(?, ?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET pcm = excluded.pcm, "
                    "sha256 = excluded.sha256",
                    (name, np.asarray(array, dtype="<i2").tobytes(), digest),
                )

    def load_array(self, name: str) -> tuple[np.ndarray, str] | None:
        with self._session() as connection:
            row = connection.execute(
                "SELECT pcm, sha256 FROM arrays WHERE name = ?", (name,)
            ).fetchone()
        if row is None:
            return None
        return np.frombuffer(row["pcm"], dtype="<i2").copy(), row["sha256"]

    def record_run(self, changed_notes: list[str], summary: dict[str, Any]) -> int:
        with self._session() as connection:
            cursor = connection.execute(
                "INSERT INTO recompute_runs(changed_notes, summary_json) VALUES(?, ?)",
                (
                    json.dumps(changed_notes, ensure_ascii=False),
                    json.dumps(summary, ensure_ascii=False),
                ),
            )
            return int(cursor.lastrowid)

    def last_run_id(self) -> int:
        with self._session() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(run_id), 0) AS run_id FROM recompute_runs"
            ).fetchone()
        return int(row["run_id"])

    def clear_runs(self) -> None:
        with self._session() as connection:
            connection.execute("DELETE FROM recompute_runs")
            connection.execute(
                "DELETE FROM sqlite_sequence WHERE name = 'recompute_runs'"
            )
