from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .model import canonical_project_json, project_fingerprint, validate_project


class SnapshotError(RuntimeError):
    """Base class for snapshot/storage failures."""


class StaleSnapshotError(SnapshotError):
    """Raised when a snapshot does not belong to the current project version."""


class OptimisticLockError(SnapshotError):
    """Raised when a local edit is based on a superseded project version."""


class ProjectStore:
    """SQLite project-history and per-frame-snapshot store."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _open(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    @contextmanager
    def _connect(self):
        connection = self._open()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS project_versions (
                    version INTEGER PRIMARY KEY,
                    fingerprint TEXT NOT NULL UNIQUE,
                    project_json TEXT NOT NULL,
                    committed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS snapshot_meta (
                    version INTEGER PRIMARY KEY REFERENCES project_versions(version) ON DELETE CASCADE,
                    fingerprint TEXT NOT NULL,
                    frame_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frame_snapshots (
                    version INTEGER NOT NULL REFERENCES project_versions(version) ON DELETE CASCADE,
                    frame INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (version, frame)
                );
                CREATE TABLE IF NOT EXISTS store_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def reset(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                DELETE FROM frame_snapshots;
                DELETE FROM snapshot_meta;
                DELETE FROM project_versions;
                DELETE FROM store_meta;
                """
            )

    def current_version(self) -> int | None:
        with self._connect() as connection:
            row = connection.execute("SELECT value FROM store_meta WHERE key = 'current_version'").fetchone()
            return int(row["value"]) if row else None

    def commit_project(
        self,
        project: dict[str, Any],
        expected_base_version: int | None = None,
    ) -> str:
        validate_project(project)
        version = int(project["version"])
        fingerprint = project_fingerprint(project)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_row = connection.execute(
                "SELECT value FROM store_meta WHERE key = 'current_version'"
            ).fetchone()
            current = int(current_row["value"]) if current_row else None
            if expected_base_version != current:
                raise OptimisticLockError(
                    f"edit is based on version {expected_base_version}, but current version is {current}"
                )
            if current is None:
                if version != 1:
                    raise OptimisticLockError("first stored project version must be 1")
            elif version != current + 1:
                raise OptimisticLockError(
                    f"new project version must be {current + 1}, got {version}"
                )
            committed_at = datetime.now(timezone.utc).isoformat()
            connection.execute(
                "INSERT INTO project_versions(version, fingerprint, project_json, committed_at) VALUES (?, ?, ?, ?)",
                (version, fingerprint, canonical_project_json(project), committed_at),
            )
            connection.execute(
                "INSERT INTO store_meta(key, value) VALUES ('current_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(version),),
            )
        return fingerprint

    def commit_version(
        self,
        project: dict[str, Any],
        frames: list[dict[str, Any]],
        expected_base_version: int | None = None,
    ) -> str:
        """Atomically commit a project version and its complete frame snapshot."""

        validate_project(project)
        version = int(project["version"])
        fingerprint = project_fingerprint(project)
        committed_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_row = connection.execute(
                "SELECT value FROM store_meta WHERE key = 'current_version'"
            ).fetchone()
            current = int(current_row["value"]) if current_row else None
            if expected_base_version != current:
                raise OptimisticLockError(
                    f"edit is based on version {expected_base_version}, but current version is {current}"
                )
            if current is None:
                if version != 1:
                    raise OptimisticLockError("first stored project version must be 1")
            elif version != current + 1:
                raise OptimisticLockError(
                    f"new project version must be {current + 1}, got {version}"
                )
            connection.execute(
                "INSERT INTO project_versions(version, fingerprint, project_json, committed_at) VALUES (?, ?, ?, ?)",
                (version, fingerprint, canonical_project_json(project), committed_at),
            )
            connection.execute(
                "INSERT INTO store_meta(key, value) VALUES ('current_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(version),),
            )
            connection.executemany(
                "INSERT INTO frame_snapshots(version, frame, payload) VALUES (?, ?, ?)",
                [
                    (
                        version,
                        int(frame["frame"]),
                        json.dumps(frame, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    )
                    for frame in frames
                ],
            )
            connection.execute(
                "INSERT INTO snapshot_meta(version, fingerprint, frame_count, created_at) VALUES (?, ?, ?, ?)",
                (version, fingerprint, len(frames), committed_at),
            )
        return fingerprint

    def commit_snapshot(
        self,
        project: dict[str, Any],
        frames: list[dict[str, Any]],
        expected_base_version: int | None = None,
    ) -> None:
        """Atomically replace the complete frame snapshot for a new version."""

        version = int(project["version"])
        fingerprint = project_fingerprint(project)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current_row = connection.execute(
                "SELECT value FROM store_meta WHERE key = 'current_version'"
            ).fetchone()
            current = int(current_row["value"]) if current_row else None
            if expected_base_version is not None and current != expected_base_version + 1:
                raise OptimisticLockError(
                    f"snapshot base version {expected_base_version} is stale; current is {current}"
                )
            project_row = connection.execute(
                "SELECT fingerprint FROM project_versions WHERE version = ?",
                (version,),
            ).fetchone()
            if project_row is None:
                raise SnapshotError(f"project version {version} is not committed")
            if project_row["fingerprint"] != fingerprint:
                raise StaleSnapshotError(
                    f"snapshot fingerprint does not match committed project version {version}"
                )
            if current != version:
                raise StaleSnapshotError(
                    f"snapshot version {version} is stale; current version is {current}"
                )
            existing_meta = connection.execute(
                "SELECT fingerprint FROM snapshot_meta WHERE version = ?",
                (version,),
            ).fetchone()
            if existing_meta is not None and existing_meta["fingerprint"] != fingerprint:
                raise StaleSnapshotError(f"version {version} already has a different snapshot")
            connection.execute("DELETE FROM frame_snapshots WHERE version = ?", (version,))
            connection.executemany(
                "INSERT INTO frame_snapshots(version, frame, payload) VALUES (?, ?, ?)",
                [
                    (
                        version,
                        int(frame["frame"]),
                        json.dumps(frame, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    )
                    for frame in frames
                ],
            )
            connection.execute(
                "INSERT INTO snapshot_meta(version, fingerprint, frame_count, created_at) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(version) DO UPDATE SET fingerprint = excluded.fingerprint, "
                "frame_count = excluded.frame_count, created_at = excluded.created_at",
                (
                    version,
                    fingerprint,
                    len(frames),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def load_project(self, version: int | None = None) -> dict[str, Any]:
        with self._connect() as connection:
            if version is None:
                current_row = connection.execute(
                    "SELECT value FROM store_meta WHERE key = 'current_version'"
                ).fetchone()
                if current_row is None:
                    raise SnapshotError("store is empty")
                version = int(current_row["value"])
            row = connection.execute(
                "SELECT project_json FROM project_versions WHERE version = ?",
                (version,),
            ).fetchone()
            if row is None:
                raise SnapshotError(f"project version {version} is not stored")
            project = json.loads(row["project_json"])
            validate_project(project)
            return project

    def load_snapshot(
        self,
        version: int,
        expected_fingerprint: str | None = None,
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            current_row = connection.execute(
                "SELECT value FROM store_meta WHERE key = 'current_version'"
            ).fetchone()
            current = int(current_row["value"]) if current_row else None
            if version != current:
                raise StaleSnapshotError(
                    f"refusing stale snapshot version {version}; current version is {current}"
                )
            project_row = connection.execute(
                "SELECT fingerprint FROM project_versions WHERE version = ?",
                (version,),
            ).fetchone()
            if project_row is None:
                raise SnapshotError(f"project version {version} is not stored")
            if expected_fingerprint is not None and expected_fingerprint != project_row["fingerprint"]:
                raise StaleSnapshotError("expected fingerprint does not match the stored project")
            meta_row = connection.execute(
                "SELECT fingerprint, frame_count FROM snapshot_meta WHERE version = ?",
                (version,),
            ).fetchone()
            if meta_row is None:
                raise SnapshotError(f"no snapshot for version {version}")
            if meta_row["fingerprint"] != project_row["fingerprint"]:
                raise StaleSnapshotError("snapshot fingerprint does not match project version")
            rows = connection.execute(
                "SELECT frame, payload FROM frame_snapshots WHERE version = ? ORDER BY frame",
                (version,),
            ).fetchall()
            if len(rows) != int(meta_row["frame_count"]):
                raise StaleSnapshotError("snapshot frame count is incomplete")
            frames = [json.loads(row["payload"]) for row in rows]
            if [frame["frame"] for frame in frames] != list(range(len(frames))):
                raise StaleSnapshotError("snapshot frame indexes are not contiguous")
            return frames

