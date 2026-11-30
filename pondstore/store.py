"""SQLite-backed multipart upload, merge, cleanup, and version store."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .digests import (
    StreamingDigests,
    algorithm_for,
    algorithm_map,
    canonical_manifest,
    digest_bytes,
    digest_policy_description,
    manifest_digest,
    normalize_category,
    normalize_sha256_digest,
    verify_declared_digest,
)
from .errors import ApiError, business_error

TERMINAL_STATUSES = {"completed", "cancelled", "expired"}
STATUS_COMPLETED = "completed"
STATUS_CANCELLED = "cancelled"
STATUS_EXPIRED = "expired"
STATUS_IN_PROGRESS = "in_progress"


def _utc_timestamp() -> float:
    return time.time()


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _json_dumps(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


class UploadStore:
    """Persistent upload-session kernel.

    SQLite is the authoritative state source. Segment and object payloads live
    in sibling directories, while every accepted segment has exactly one row in
    ``segments``. A completed object becomes visible only after the version row
    and ``current_objects`` pointer are committed in the same transaction.
    """

    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.db_path = self.data_dir / "state.sqlite3"
        self.segments_dir = self.data_dir / "segments"
        self.tmp_dir = self.data_dir / "tmp"
        self.staging_dir = self.data_dir / "staging"
        self.objects_dir = self.data_dir / "objects"

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.segments_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.objects_dir.mkdir(parents=True, exist_ok=True)

        self._lock_guard = threading.Lock()
        self._session_locks: dict[str, threading.RLock] = {}

        self._initialize_database()
        self._recover_filesystem()

    # ------------------------------------------------------------------
    # Database and lock plumbing
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize_database(self) -> None:
        connection = self._connect()
        try:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    upload_id TEXT NOT NULL UNIQUE,
                    bucket TEXT NOT NULL,
                    object_key TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    category TEXT NOT NULL,
                    expected_parts INTEGER NOT NULL,
                    lease_deadline INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    expected_merge_digest TEXT,
                    expected_manifest_digest TEXT,
                    completed_at INTEGER,
                    terminal_at INTEGER,
                    version_id TEXT,
                    object_sha256 TEXT,
                    merge_order_digest TEXT,
                    size_bytes INTEGER,
                    part_count INTEGER
                );

                CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_active_bucket_key
                ON sessions(bucket, object_key)
                WHERE status = 'in_progress';

                CREATE TABLE IF NOT EXISTS segments (
                    session_id TEXT NOT NULL,
                    part_number INTEGER NOT NULL,
                    algorithm TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    storage_path TEXT NOT NULL,
                    received_at INTEGER NOT NULL,
                    PRIMARY KEY (session_id, part_number),
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    logical_time INTEGER NOT NULL,
                    created_at REAL NOT NULL,
                    details TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_events_session
                ON events(session_id, event_id);

                CREATE TABLE IF NOT EXISTS object_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bucket TEXT NOT NULL,
                    object_key TEXT NOT NULL,
                    version_no INTEGER NOT NULL,
                    version_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    category TEXT NOT NULL,
                    object_sha256 TEXT NOT NULL,
                    merge_order_digest TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    part_count INTEGER NOT NULL,
                    storage_path TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    UNIQUE (bucket, object_key, version_no),
                    UNIQUE (bucket, object_key, version_id)
                );

                CREATE INDEX IF NOT EXISTS idx_versions_object
                ON object_versions(bucket, object_key, version_no);

                CREATE TABLE IF NOT EXISTS current_objects (
                    bucket TEXT NOT NULL,
                    object_key TEXT NOT NULL,
                    version_row_id INTEGER NOT NULL,
                    version_id TEXT NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (bucket, object_key),
                    FOREIGN KEY (version_row_id) REFERENCES object_versions(id)
                );
                """
            )
            connection.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('logical_clock', '0')"
            )
        finally:
            connection.close()

    def _recover_filesystem(self) -> None:
        """Remove incomplete staging files and orphan segment files.

        A process can die between an atomic file rename and its SQLite commit.
        Since SQLite is authoritative, any final segment file without a row is
        an orphan and can be removed at startup. DB rows are never fabricated
        from files.
        """

        shutil.rmtree(self.staging_dir, ignore_errors=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)

        connection = self._connect()
        try:
            segment_rows = connection.execute(
                "SELECT session_id, part_number FROM segments"
            ).fetchall()
            session_rows = connection.execute(
                "SELECT session_id, upload_id, status FROM sessions"
            ).fetchall()
            object_rows = connection.execute(
                "SELECT storage_path FROM object_versions"
            ).fetchall()
        finally:
            connection.close()

        known_parts: dict[str, set[int]] = {}
        for row in segment_rows:
            known_parts.setdefault(str(row["session_id"]), set()).add(
                int(row["part_number"])
            )

        for session_dir in self.segments_dir.iterdir():
            if not session_dir.is_dir():
                continue
            session_id = session_dir.name
            accepted = known_parts.get(session_id, set())
            if not accepted:
                shutil.rmtree(session_dir, ignore_errors=True)
                continue
            for path in session_dir.iterdir():
                if not path.is_file():
                    shutil.rmtree(path, ignore_errors=True)
                    continue
                try:
                    part_number = int(path.stem)
                except ValueError:
                    path.unlink(missing_ok=True)
                    continue
                if part_number not in accepted:
                    path.unlink(missing_ok=True)

        uploads = {
            str(row["upload_id"]): (str(row["session_id"]), str(row["status"]))
            for row in session_rows
        }
        for temp_object_dir in self.tmp_dir.iterdir():
            if not temp_object_dir.is_dir():
                continue
            upload = uploads.get(temp_object_dir.name)
            if upload is None or upload[1] != STATUS_IN_PROGRESS:
                shutil.rmtree(temp_object_dir, ignore_errors=True)
            else:
                for child in temp_object_dir.iterdir():
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)

        for row in session_rows:
            if row["status"] == STATUS_IN_PROGRESS:
                (self.tmp_dir / str(row["upload_id"])).mkdir(
                    parents=True, exist_ok=True
                )

        known_objects = {
            str(self.data_dir / str(row["storage_path"]))
            for row in object_rows
        }
        for path in self.objects_dir.rglob("*"):
            if path.is_file() and str(path) not in known_objects:
                path.unlink(missing_ok=True)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @contextmanager
    def _session_lock(self, session_id: str) -> Iterator[threading.RLock]:
        with self._lock_guard:
            lock = self._session_locks.setdefault(
                session_id, threading.RLock()
            )
        with lock:
            yield lock

    @staticmethod
    def _next_tick(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = 'logical_clock'"
        ).fetchone()
        tick = int(row["value"]) + 1
        connection.execute(
            "UPDATE meta SET value = ? WHERE key = 'logical_clock'",
            (str(tick),),
        )
        return tick

    def get_clock(self) -> int:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT value FROM meta WHERE key = 'logical_clock'"
            ).fetchone()
            return int(row["value"])
        finally:
            connection.close()

    def _advance_clock_to(self, requested: int | None) -> int:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key = 'logical_clock'"
            ).fetchone()
            current = int(row["value"])
            if requested is None:
                effective = current + 1
            else:
                effective = max(current, requested)
            connection.execute(
                "UPDATE meta SET value = ? WHERE key = 'logical_clock'",
                (str(effective),),
            )
        return effective

    @staticmethod
    def _record_event(
        connection: sqlite3.Connection,
        session_id: str,
        event_type: str,
        logical_time: int,
        details: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO events(session_id, event_type, logical_time, created_at, details)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                session_id,
                event_type,
                logical_time,
                _utc_timestamp(),
                _json_dumps(details or {}),
            ),
        )

    @staticmethod
    def _get_session_row(
        connection: sqlite3.Connection, session_id: str
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise business_error(
                "E_SESSION_NOT_FOUND",
                f"upload session {session_id!r} does not exist",
                session_id=session_id,
            )
        return row

    @staticmethod
    def _segment_rows(
        connection: sqlite3.Connection, session_id: str
    ) -> list[sqlite3.Row]:
        return connection.execute(
            """
            SELECT * FROM segments
            WHERE session_id = ?
            ORDER BY part_number
            """,
            (session_id,),
        ).fetchall()

    @staticmethod
    def _accepted_parts(connection: sqlite3.Connection, session_id: str) -> list[int]:
        rows = connection.execute(
            """
            SELECT part_number FROM segments
            WHERE session_id = ?
            ORDER BY part_number
            """,
            (session_id,),
        ).fetchall()
        return [int(row["part_number"]) for row in rows]

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------
    def _segment_dir(self, session_id: str) -> Path:
        return self.segments_dir / session_id

    def _segment_path(self, session_id: str, part_number: int) -> Path:
        return self._segment_dir(session_id) / f"{part_number:08d}.seg"

    def _temp_object_dir(self, upload_id: str) -> Path:
        return self.tmp_dir / upload_id

    def _staging_session_dir(self, session_id: str) -> Path:
        return self.staging_dir / session_id

    def _relative_to_data(self, path: Path) -> str:
        return str(path.relative_to(self.data_dir))

    def _absolute_from_data(self, relative_path: str) -> Path:
        candidate = (self.data_dir / relative_path).resolve()
        try:
            candidate.relative_to(self.data_dir)
        except ValueError as exc:
            raise business_error("E_INTERNAL", "stored path escaped the data directory") from exc
        return candidate

    @staticmethod
    def _fsync_file(path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _fsync_directory(path: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(path, flags)
        except OSError:
            return
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _object_storage_dir(bucket: str, object_key: str) -> str:
        bucket_hash = hashlib.sha256(bucket.encode("utf-8")).hexdigest()[:16]
        key_hash = hashlib.sha256(object_key.encode("utf-8")).hexdigest()
        return f"objects/{bucket_hash}/{key_hash}"

    # ------------------------------------------------------------------
    # Session creation and query
    # ------------------------------------------------------------------
    def create_session(self, payload: dict[str, Any]) -> dict[str, Any]:
        metadata = payload.get("metadata", payload.get("object_metadata", {}))
        if metadata is None:
            metadata = {}
        if not isinstance(metadata, dict):
            raise business_error(
                "E_INVALID_REQUEST", "metadata must be a JSON object"
            )

        def field(*names: str) -> Any:
            for name in names:
                if payload.get(name) is not None:
                    return payload.get(name)
                if metadata.get(name) is not None:
                    return metadata.get(name)
            return None

        bucket = field("bucket", "bucket_name")
        object_key = field("key", "object_key", "objectKey")
        if not isinstance(bucket, str) or not bucket.strip():
            raise business_error("E_INVALID_REQUEST", "bucket must be a non-empty string")
        if not isinstance(object_key, str) or not object_key.strip():
            raise business_error(
                "E_INVALID_REQUEST", "key/object_key must be a non-empty string"
            )
        bucket = bucket.strip()
        object_key = object_key.strip()

        expected_raw = field(
            "expected_parts",
            "total_parts",
            "part_count",
            "expected_part_count",
            "expected_total_parts",
            "total_segments",
            "segment_count",
        )
        if not _is_int(expected_raw) or int(expected_raw) <= 0:
            raise business_error(
                "E_INVALID_PART_COUNT",
                "expected_parts must be a positive integer",
                expected_parts=expected_raw,
            )
        expected_parts = int(expected_raw)

        content_type = field("content_type", "contentType")
        if content_type is None:
            content_type = "application/octet-stream"
        if not isinstance(content_type, str) or not content_type.strip():
            raise business_error(
                "E_INVALID_REQUEST", "content_type must be a non-empty string"
            )
        content_type = content_type.strip()

        try:
            category = normalize_category(
                field(
                    "category",
                    "object_category",
                    "archive_category",
                    "kind",
                ),
                content_type,
            )
        except ValueError as exc:
            raise business_error("E_INVALID_CATEGORY", str(exc)) from exc

        try:
            expected_merge_digest = normalize_sha256_digest(
                field(
                    "expected_merge_digest",
                    "expected_object_digest",
                    "expected_object_sha256",
                )
            )
            expected_manifest_digest = normalize_sha256_digest(
                field("expected_manifest_digest")
            )
        except ValueError as exc:
            raise business_error("E_INVALID_REQUEST", str(exc)) from exc

        lease_raw = field(
            "lease_deadline",
            "lease_deadline_tick",
            "leaseDeadline",
            "lease_tick",
            "lease_expires_at",
        )
        if lease_raw is not None and not _is_int(lease_raw):
            raise business_error(
                "E_INVALID_REQUEST", "lease_deadline must be an integer logical time"
            )

        session_id = f"upl_{uuid.uuid4().hex}"
        upload_id = f"tmp_{uuid.uuid4().hex}"

        with self._transaction() as connection:
            active = connection.execute(
                """
                SELECT session_id, upload_id
                FROM sessions
                WHERE bucket = ? AND object_key = ? AND status = 'in_progress'
                """,
                (bucket, object_key),
            ).fetchone()
            if active is not None:
                raise business_error(
                    "E_SESSION_CONFLICT",
                    "an unfinished upload session already exists for this bucket/key",
                    bucket=bucket,
                    key=object_key,
                    existing_session_id=str(active["session_id"]),
                    existing_upload_id=str(active["upload_id"]),
                )

            tick = self._next_tick(connection)
            lease_deadline = tick + 3600 if lease_raw is None else int(lease_raw)
            connection.execute(
                """
                INSERT INTO sessions(
                    session_id, upload_id, bucket, object_key, content_type,
                    category, expected_parts, lease_deadline, status,
                    created_at, updated_at, expected_merge_digest,
                    expected_manifest_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'in_progress', ?, ?, ?, ?)
                """,
                (
                    session_id,
                    upload_id,
                    bucket,
                    object_key,
                    content_type,
                    category,
                    expected_parts,
                    lease_deadline,
                    tick,
                    tick,
                    expected_merge_digest or None,
                    expected_manifest_digest or None,
                ),
            )
            self._record_event(
                connection,
                session_id,
                "session_created",
                tick,
                {
                    "bucket": bucket,
                    "key": object_key,
                    "content_type": content_type,
                    "category": category,
                    "expected_parts": expected_parts,
                    "lease_deadline": lease_deadline,
                    "upload_id": upload_id,
                },
            )

        self._temp_object_dir(upload_id).mkdir(parents=True, exist_ok=True)
        self._segment_dir(session_id).mkdir(parents=True, exist_ok=True)

        view = self.get_session(session_id)
        view["logical_time"] = tick
        view["lease_deadline"] = lease_deadline
        view["temporary_object_id"] = upload_id
        view["temp_object_id"] = upload_id
        return view

    def _session_view(
        self,
        row: sqlite3.Row,
        accepted_parts: list[int],
    ) -> dict[str, Any]:
        expected_parts = int(row["expected_parts"])
        accepted_set = set(accepted_parts)
        missing_parts = [
            part for part in range(1, expected_parts + 1) if part not in accepted_set
        ]
        status = str(row["status"])
        available = status == STATUS_IN_PROGRESS
        result: dict[str, Any] = {
            "session_id": str(row["session_id"]),
            "upload_session_id": str(row["session_id"]),
            "upload_id": str(row["upload_id"]),
            "temporary_object_id": str(row["upload_id"]),
            "temp_object_id": str(row["upload_id"]),
            "bucket": str(row["bucket"]),
            "key": str(row["object_key"]),
            "object_key": str(row["object_key"]),
            "content_type": str(row["content_type"]),
            "category": str(row["category"]),
            "expected_parts": expected_parts,
            "total_parts": expected_parts,
            "lease_deadline": int(row["lease_deadline"]),
            "lease_deadline_tick": int(row["lease_deadline"]),
            "status": status,
            "available": available,
            "created_at": int(row["created_at"]),
            "updated_at": int(row["updated_at"]),
            "accepted_parts": sorted(accepted_set),
            "received_parts": sorted(accepted_set),
            "uploaded_parts": sorted(accepted_set),
            "missing_parts": missing_parts if available else [],
            "retry_parts": missing_parts if available else [],
            "missing_part_numbers": missing_parts if available else [],
            "retry_part_numbers": missing_parts if available else [],
            "suggested_retry_parts": missing_parts if available else [],
            "accepted_count": len(accepted_set),
            "part_algorithms": algorithm_map(str(row["category"]), expected_parts),
            "digest_policy": digest_policy_description(str(row["category"])),
            "expected_merge_digest": row["expected_merge_digest"],
            "expected_manifest_digest": row["expected_manifest_digest"],
            "version_id": row["version_id"],
            "object_sha256": row["object_sha256"],
            "merge_order_digest": row["merge_order_digest"],
            "size_bytes": row["size_bytes"],
            "part_count": row["part_count"],
            "completed_at": row["completed_at"],
            "terminal_at": row["terminal_at"],
        }
        return result

    def get_session(self, session_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = self._get_session_row(connection, session_id)
            accepted = self._accepted_parts(connection, session_id)
            return self._session_view(row, accepted)
        finally:
            connection.close()

    def digest_policy(self, category_value: str, part_number: int) -> dict[str, Any]:
        try:
            category = normalize_category(category_value)
        except ValueError as exc:
            raise business_error("E_INVALID_CATEGORY", str(exc)) from exc
        if not _is_int(part_number) or part_number < 1:
            raise business_error(
                "E_INVALID_PART", "part_number must be an integer greater than zero"
            )
        return {
            "category": category,
            "part_number": part_number,
            "algorithm": algorithm_for(category, part_number),
            "policy": digest_policy_description(category),
        }

    # ------------------------------------------------------------------
    # Segment acceptance
    # ------------------------------------------------------------------
    def prepare_part(self, session_id: str, part_number: int) -> dict[str, Any]:
        if not _is_int(part_number) or part_number < 1:
            raise business_error(
                "E_INVALID_PART", "part_number must be an integer greater than zero"
            )

        connection = self._connect()
        try:
            row = self._get_session_row(connection, session_id)
            status = str(row["status"])
            if status != STATUS_IN_PROGRESS:
                raise business_error(
                    "E_SESSION_CLOSED",
                    f"upload session is {status} and does not accept segments",
                    session_id=session_id,
                    status=status,
                )
            expected_parts = int(row["expected_parts"])
            if part_number > expected_parts:
                raise business_error(
                    "E_INVALID_PART",
                    f"part_number must be between 1 and {expected_parts}",
                    part_number=part_number,
                    expected_parts=expected_parts,
                )
            algorithm = algorithm_for(str(row["category"]), part_number)
            upload_id = str(row["upload_id"])
        finally:
            connection.close()

        staging_dir = self._staging_session_dir(session_id)
        staging_dir.mkdir(parents=True, exist_ok=True)
        staging_path = staging_dir / (
            f"{part_number:08d}.{uuid.uuid4().hex}.upload"
        )
        return {
            "session_id": session_id,
            "part_number": part_number,
            "algorithm": algorithm,
            "upload_id": upload_id,
            "staging_path": staging_path,
        }

    @staticmethod
    def discard_staging(staging_path: Path) -> None:
        try:
            Path(staging_path).unlink(missing_ok=True)
        except OSError:
            pass

    def commit_part(
        self,
        session_id: str,
        part_number: int,
        staging_path: str | os.PathLike[str],
        declared_digest: str,
        actual_digest: str,
        content_sha256: str,
        size_bytes: int,
    ) -> dict[str, Any]:
        staging = Path(staging_path)
        pending_error: ApiError | None = None
        result: dict[str, Any] | None = None
        final_path: Path | None = None
        final_moved = False

        try:
            with self._session_lock(session_id):
                connection = self._connect()
                try:
                    connection.execute("BEGIN IMMEDIATE")
                    try:
                        row = connection.execute(
                            "SELECT * FROM sessions WHERE session_id = ?",
                            (session_id,),
                        ).fetchone()
                        if row is None:
                            pending_error = business_error(
                                "E_SESSION_NOT_FOUND",
                                f"upload session {session_id!r} does not exist",
                                session_id=session_id,
                            )
                        elif str(row["status"]) != STATUS_IN_PROGRESS:
                            tick = self._next_tick(connection)
                            self._record_event(
                                connection,
                                session_id,
                                "segment_rejected_closed",
                                tick,
                                {
                                    "part_number": part_number,
                                    "status": str(row["status"]),
                                },
                            )
                            pending_error = business_error(
                                "E_SESSION_CLOSED",
                                f"upload session is {row['status']} and does not accept segments",
                                session_id=session_id,
                                status=str(row["status"]),
                            )
                        elif part_number > int(row["expected_parts"]):
                            pending_error = business_error(
                                "E_INVALID_PART",
                                "part_number exceeds expected_parts",
                                part_number=part_number,
                                expected_parts=int(row["expected_parts"]),
                            )
                        else:
                            algorithm = algorithm_for(
                                str(row["category"]), part_number
                            )
                            digest_matches, normalized_declared = (
                                verify_declared_digest(
                                    declared_digest, algorithm, actual_digest
                                )
                            )
                            if not digest_matches:
                                tick = self._next_tick(connection)
                                self._record_event(
                                    connection,
                                    session_id,
                                    "segment_digest_rejected",
                                    tick,
                                    {
                                        "part_number": part_number,
                                        "algorithm": algorithm,
                                        "declared_digest": declared_digest,
                                        "normalized_declared_digest": normalized_declared,
                                        "actual_digest": actual_digest,
                                        "size_bytes": size_bytes,
                                    },
                                )
                                pending_error = business_error(
                                    "E_SEGMENT_DIGEST",
                                    "declared segment digest does not match the received bytes",
                                    session_id=session_id,
                                    part_number=part_number,
                                    algorithm=algorithm,
                                    declared_digest=declared_digest,
                                    actual_digest=actual_digest,
                                )
                            else:
                                existing = connection.execute(
                                    """
                                    SELECT * FROM segments
                                    WHERE session_id = ? AND part_number = ?
                                    """,
                                    (session_id, part_number),
                                ).fetchone()
                                if existing is not None:
                                    same_content = (
                                        int(existing["size_bytes"]) == size_bytes
                                        and str(existing["content_sha256"])
                                        == content_sha256
                                        and str(existing["digest"]) == actual_digest
                                    )
                                    tick = self._next_tick(connection)
                                    if same_content:
                                        self._record_event(
                                            connection,
                                            session_id,
                                            "segment_idempotent",
                                            tick,
                                            {
                                                "part_number": part_number,
                                                "digest": actual_digest,
                                                "size_bytes": size_bytes,
                                                "content_sha256": content_sha256,
                                            },
                                        )
                                        result = {
                                            "session_id": session_id,
                                            "part_number": part_number,
                                            "algorithm": algorithm,
                                            "part_digest": actual_digest,
                                            "content_sha256": content_sha256,
                                            "size_bytes": size_bytes,
                                            "idempotent": True,
                                            "status": STATUS_IN_PROGRESS,
                                            "accepted_parts": self._accepted_parts(
                                                connection, session_id
                                            ),
                                        }
                                    else:
                                        self._record_event(
                                            connection,
                                            session_id,
                                            "segment_conflict",
                                            tick,
                                            {
                                                "part_number": part_number,
                                                "existing_digest": str(
                                                    existing["digest"]
                                                ),
                                                "existing_content_sha256": str(
                                                    existing["content_sha256"]
                                                ),
                                                "existing_size_bytes": int(
                                                    existing["size_bytes"]
                                                ),
                                                "submitted_digest": actual_digest,
                                                "submitted_content_sha256": content_sha256,
                                                "submitted_size_bytes": size_bytes,
                                            },
                                        )
                                        pending_error = business_error(
                                            "E_SEGMENT_CONFLICT",
                                            "a different segment is already stored for this part number",
                                            session_id=session_id,
                                            part_number=part_number,
                                            existing_digest=str(
                                                existing["digest"]
                                            ),
                                            submitted_digest=actual_digest,
                                        )
                                else:
                                    final_path = self._segment_path(
                                        session_id, part_number
                                    )
                                    final_path.parent.mkdir(
                                        parents=True, exist_ok=True
                                    )
                                    self._fsync_file(staging)
                                    os.replace(staging, final_path)
                                    self._fsync_directory(final_path.parent)
                                    final_moved = True
                                    tick = self._next_tick(connection)
                                    connection.execute(
                                        """
                                        INSERT INTO segments(
                                            session_id, part_number, algorithm,
                                            digest, content_sha256, size_bytes,
                                            storage_path, received_at
                                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                        """,
                                        (
                                            session_id,
                                            part_number,
                                            algorithm,
                                            actual_digest,
                                            content_sha256,
                                            size_bytes,
                                            self._relative_to_data(final_path),
                                            tick,
                                        ),
                                    )
                                    self._record_event(
                                        connection,
                                        session_id,
                                        "segment_accepted",
                                        tick,
                                        {
                                            "part_number": part_number,
                                            "algorithm": algorithm,
                                            "digest": actual_digest,
                                            "content_sha256": content_sha256,
                                            "size_bytes": size_bytes,
                                        },
                                    )
                                    result = {
                                        "session_id": session_id,
                                        "part_number": part_number,
                                        "algorithm": algorithm,
                                        "part_digest": actual_digest,
                                        "content_sha256": content_sha256,
                                        "size_bytes": size_bytes,
                                        "idempotent": False,
                                        "status": STATUS_IN_PROGRESS,
                                        "accepted_parts": self._accepted_parts(
                                            connection, session_id
                                        ),
                                    }
                        connection.execute("COMMIT")
                        final_moved = False
                    except BaseException:
                        if connection.in_transaction:
                            connection.execute("ROLLBACK")
                        raise
                finally:
                    connection.close()
        except OSError as exc:
            if final_path is not None:
                final_path.unlink(missing_ok=True)
            self.discard_staging(staging)
            raise business_error(
                "E_INTERNAL", f"could not commit segment payload: {exc}"
            ) from exc
        except BaseException:
            if final_moved and final_path is not None:
                final_path.unlink(missing_ok=True)
            raise
        finally:
            self.discard_staging(staging)

        if final_moved and final_path is not None:
            final_path.unlink(missing_ok=True)
        if pending_error is not None:
            raise pending_error
        if result is None:
            raise business_error("E_INTERNAL", "segment commit produced no result")

        session_view = self.get_session(session_id)
        result["missing_parts"] = session_view["missing_parts"]
        result["retry_parts"] = session_view["retry_parts"]
        return result

    def accept_part_bytes(
        self,
        session_id: str,
        part_number: int,
        data: bytes,
        declared_digest: str,
    ) -> dict[str, Any]:
        prepared = self.prepare_part(session_id, part_number)
        staging = Path(prepared["staging_path"])
        try:
            staging.write_bytes(data)
            actual_digest = digest_bytes(data, str(prepared["algorithm"]))
            content_sha256 = hashlib.sha256(data).hexdigest()
            return self.commit_part(
                session_id,
                part_number,
                staging,
                declared_digest,
                actual_digest,
                content_sha256,
                len(data),
            )
        except BaseException:
            self.discard_staging(staging)
            raise

    # ------------------------------------------------------------------
    # Merge completion
    # ------------------------------------------------------------------
    def _record_merge_rejection(
        self,
        session_id: str,
        reason: str,
        details: dict[str, Any],
    ) -> None:
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT session_id FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return
            tick = self._next_tick(connection)
            payload = {"reason": reason}
            payload.update(details)
            self._record_event(
                connection,
                session_id,
                "merge_digest_rejected",
                tick,
                payload,
            )

    def complete_session(
        self,
        session_id: str,
        request_expected_merge_digest: Any = None,
        request_expected_manifest_digest: Any = None,
    ) -> dict[str, Any]:
        with self._session_lock(session_id):
            connection = self._connect()
            try:
                session = connection.execute(
                    "SELECT * FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if session is None:
                    raise business_error(
                        "E_SESSION_NOT_FOUND",
                        f"upload session {session_id!r} does not exist",
                        session_id=session_id,
                    )
                status = str(session["status"])
                if status == STATUS_COMPLETED:
                    raise business_error(
                        "E_ALREADY_COMPLETED",
                        "upload session is already completed",
                        session_id=session_id,
                        status=status,
                        version_id=session["version_id"],
                    )
                if status != STATUS_IN_PROGRESS:
                    raise business_error(
                        "E_SESSION_CLOSED",
                        f"upload session is {status} and cannot be completed",
                        session_id=session_id,
                        status=status,
                    )
                expected_parts = int(session["expected_parts"])
                segments = self._segment_rows(connection, session_id)
                accepted = [int(row["part_number"]) for row in segments]
                accepted_set = set(accepted)
                missing = [
                    part
                    for part in range(1, expected_parts + 1)
                    if part not in accepted_set
                ]
                if missing:
                    raise business_error(
                        "E_INCOMPLETE",
                        "all expected parts must be accepted before completion",
                        session_id=session_id,
                        accepted_parts=accepted,
                        missing_parts=missing,
                        retry_parts=missing,
                    )
            finally:
                connection.close()

            expected_merge = session["expected_merge_digest"]
            expected_manifest = session["expected_manifest_digest"]
            try:
                if request_expected_merge_digest not in (None, ""):
                    requested_merge = normalize_sha256_digest(
                        request_expected_merge_digest
                    )
                    if expected_merge and requested_merge != expected_merge:
                        self._record_merge_rejection(
                            session_id,
                            "completion request contradicts the expected merged digest",
                            {
                                "expected_merge_digest": expected_merge,
                                "requested_merge_digest": requested_merge,
                            },
                        )
                        raise business_error(
                            "E_MERGE_DIGEST",
                            "expected merged digest differs from the session manifest",
                            expected_merge_digest=expected_merge,
                            requested_merge_digest=requested_merge,
                        )
                    expected_merge = requested_merge
                if request_expected_manifest_digest not in (None, ""):
                    requested_manifest = normalize_sha256_digest(
                        request_expected_manifest_digest
                    )
                    if expected_manifest and requested_manifest != expected_manifest:
                        self._record_merge_rejection(
                            session_id,
                            "completion request contradicts the expected manifest digest",
                            {
                                "expected_manifest_digest": expected_manifest,
                                "requested_manifest_digest": requested_manifest,
                            },
                        )
                        raise business_error(
                            "E_MERGE_DIGEST",
                            "expected manifest digest differs from the completion request",
                            expected_manifest_digest=expected_manifest,
                            requested_manifest_digest=requested_manifest,
                        )
                    expected_manifest = requested_manifest
            except ValueError as exc:
                raise business_error("E_INVALID_REQUEST", str(exc)) from exc

            upload_id = str(session["upload_id"])
            temp_object_dir = self._temp_object_dir(upload_id)
            temp_object_dir.mkdir(parents=True, exist_ok=True)
            merged_temp = temp_object_dir / f"merged.{uuid.uuid4().hex}.tmp"

            object_hasher = hashlib.sha256()
            recomputed_manifest: list[dict[str, Any]] = []
            mismatch: dict[str, Any] | None = None

            try:
                with merged_temp.open("wb") as merged_file:
                    for segment in segments:
                        part_number = int(segment["part_number"])
                        algorithm = str(segment["algorithm"])
                        segment_path = self._absolute_from_data(
                            str(segment["storage_path"])
                        )
                        digests = StreamingDigests(need_crc32c=True)
                        try:
                            with segment_path.open("rb") as segment_file:
                                while True:
                                    chunk = segment_file.read(1024 * 1024)
                                    if not chunk:
                                        break
                                    merged_file.write(chunk)
                                    object_hasher.update(chunk)
                                    digests.update(chunk)
                        except OSError as exc:
                            mismatch = {
                                "part_number": part_number,
                                "reason": "segment file could not be read",
                                "error": str(exc),
                            }
                            break

                        actual_digest = digests.digest(algorithm)
                        if (
                            actual_digest != str(segment["digest"])
                            or digests.size != int(segment["size_bytes"])
                            or digests.sha256_hex
                            != str(segment["content_sha256"])
                        ):
                            mismatch = {
                                "part_number": part_number,
                                "reason": "segment bytes no longer match the accepted digest",
                                "stored_digest": str(segment["digest"]),
                                "recomputed_digest": actual_digest,
                                "stored_size_bytes": int(segment["size_bytes"]),
                                "recomputed_size_bytes": digests.size,
                            }
                            break

                        recomputed_manifest.append(
                            {
                                "part_number": part_number,
                                "algorithm": algorithm,
                                "digest": actual_digest,
                                "size_bytes": digests.size,
                            }
                        )
                    merged_file.flush()
                    os.fsync(merged_file.fileno())
            except OSError as exc:
                merged_temp.unlink(missing_ok=True)
                raise business_error(
                    "E_INTERNAL", f"could not write temporary merged object: {exc}"
                ) from exc

            if mismatch is not None:
                merged_temp.unlink(missing_ok=True)
                self._record_merge_rejection(
                    session_id,
                    "recomputed segment digest mismatch",
                    mismatch,
                )
                raise business_error(
                    "E_MERGE_DIGEST",
                    "recomputed segment checksum did not match the accepted manifest",
                    session_id=session_id,
                    **mismatch,
                )

            manifest = canonical_manifest(recomputed_manifest)
            # hashlib objects expose digest(); construct the canonical value
            # without retaining another copy of the object bytes.
            object_digest = f"sha256:{object_hasher.hexdigest()}"
            merge_order_digest = manifest_digest(manifest)

            digest_mismatch: dict[str, Any] = {}
            if expected_merge and expected_merge != object_digest:
                digest_mismatch.update(
                    {
                        "expected_merge_digest": expected_merge,
                        "actual_object_digest": object_digest,
                    }
                )
            if expected_manifest and expected_manifest != merge_order_digest:
                digest_mismatch.update(
                    {
                        "expected_manifest_digest": expected_manifest,
                        "actual_manifest_digest": merge_order_digest,
                    }
                )
            if digest_mismatch:
                merged_temp.unlink(missing_ok=True)
                details = {
                    "manifest": manifest,
                    "merge_order_digest": merge_order_digest,
                    "object_digest": object_digest,
                }
                details.update(digest_mismatch)
                self._record_merge_rejection(
                    session_id,
                    "expected merged digest mismatch",
                    details,
                )
                raise business_error(
                    "E_MERGE_DIGEST",
                    "merged object digest differs from the expected digest",
                    session_id=session_id,
                    **digest_mismatch,
                )

            object_relative_dir = self._object_storage_dir(
                str(session["bucket"]), str(session["object_key"])
            )
            object_dir = self.data_dir / object_relative_dir
            object_dir.mkdir(parents=True, exist_ok=True)
            final_object_path = object_dir / f"{uuid.uuid4().hex}.bin"
            os.replace(merged_temp, final_object_path)
            self._fsync_directory(object_dir)

            try:
                completion = self._commit_completed_session(
                    session_id=session_id,
                    final_object_path=final_object_path,
                    object_digest=object_digest,
                    merge_order_digest=merge_order_digest,
                    manifest=manifest,
                    size_bytes=sum(
                        int(entry["size_bytes"]) for entry in manifest
                    ),
                )
            except BaseException:
                final_object_path.unlink(missing_ok=True)
                raise

            shutil.rmtree(temp_object_dir, ignore_errors=True)
            completion["segment_manifest"] = manifest
            return completion

    def _commit_completed_session(
        self,
        *,
        session_id: str,
        final_object_path: Path,
        object_digest: str,
        merge_order_digest: str,
        manifest: list[dict[str, Any]],
        size_bytes: int | None,
    ) -> dict[str, Any]:
        with self._transaction() as connection:
            session = self._get_session_row(connection, session_id)
            if str(session["status"]) != STATUS_IN_PROGRESS:
                raise business_error(
                    "E_SESSION_CLOSED",
                    f"upload session is {session['status']} and cannot be completed",
                    session_id=session_id,
                    status=str(session["status"]),
                )
            rows = self._segment_rows(connection, session_id)
            expected_parts = int(session["expected_parts"])
            if len(rows) != expected_parts:
                accepted_set = {int(row["part_number"]) for row in rows}
                missing = [
                    part
                    for part in range(1, expected_parts + 1)
                    if part not in accepted_set
                ]
                raise business_error(
                    "E_INCOMPLETE",
                    "all expected parts must be accepted before completion",
                    session_id=session_id,
                    missing_parts=missing,
                )
            actual_size = (
                int(size_bytes)
                if size_bytes is not None
                else sum(int(row["size_bytes"]) for row in rows)
            )
            version_row = connection.execute(
                """
                SELECT COALESCE(MAX(version_no), 0) + 1 AS next_version
                FROM object_versions
                WHERE bucket = ? AND object_key = ?
                """,
                (str(session["bucket"]), str(session["object_key"])),
            ).fetchone()
            version_no = int(version_row["next_version"])
            version_id = f"v{version_no}"
            tick = self._next_tick(connection)
            storage_path = self._relative_to_data(final_object_path)

            cursor = connection.execute(
                """
                INSERT INTO object_versions(
                    bucket, object_key, version_no, version_id, session_id,
                    content_type, category, object_sha256, merge_order_digest,
                    manifest_json, size_bytes, part_count, storage_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(session["bucket"]),
                    str(session["object_key"]),
                    version_no,
                    version_id,
                    session_id,
                    str(session["content_type"]),
                    str(session["category"]),
                    object_digest,
                    merge_order_digest,
                    _json_dumps(manifest),
                    actual_size,
                    expected_parts,
                    storage_path,
                    tick,
                ),
            )
            version_row_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO current_objects(
                    bucket, object_key, version_row_id, version_id, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(bucket, object_key) DO UPDATE SET
                    version_row_id = excluded.version_row_id,
                    version_id = excluded.version_id,
                    updated_at = excluded.updated_at
                """,
                (
                    str(session["bucket"]),
                    str(session["object_key"]),
                    version_row_id,
                    version_id,
                    tick,
                ),
            )
            connection.execute(
                """
                UPDATE sessions SET
                    status = 'completed',
                    updated_at = ?,
                    completed_at = ?,
                    terminal_at = ?,
                    version_id = ?,
                    object_sha256 = ?,
                    merge_order_digest = ?,
                    size_bytes = ?,
                    part_count = ?
                WHERE session_id = ?
                """,
                (
                    tick,
                    tick,
                    tick,
                    version_id,
                    object_digest,
                    merge_order_digest,
                    actual_size,
                    expected_parts,
                    session_id,
                ),
            )
            self._record_event(
                connection,
                session_id,
                "session_completed",
                tick,
                {
                    "version_id": version_id,
                    "version_no": version_no,
                    "object_sha256": object_digest,
                    "merge_order_digest": merge_order_digest,
                    "segment_manifest": manifest,
                    "size_bytes": actual_size,
                    "part_count": expected_parts,
                },
            )
            return {
                "session_id": session_id,
                "upload_session_id": session_id,
                "bucket": str(session["bucket"]),
                "key": str(session["object_key"]),
                "status": STATUS_COMPLETED,
                "version_id": version_id,
                "object_version_id": version_id,
                "version_no": version_no,
                "object_sha256": object_digest,
                "merge_order_digest": merge_order_digest,
                "size_bytes": actual_size,
                "part_count": expected_parts,
                "visible": True,
            }

    # ------------------------------------------------------------------
    # Cancellation and timeout cleanup
    # ------------------------------------------------------------------
    def _remove_session_artifacts(self, session_id: str, upload_id: str) -> None:
        shutil.rmtree(self._segment_dir(session_id), ignore_errors=True)
        shutil.rmtree(self._temp_object_dir(upload_id), ignore_errors=True)
        shutil.rmtree(self._staging_session_dir(session_id), ignore_errors=True)

    def cancel_session(self, session_id: str) -> dict[str, Any]:
        with self._session_lock(session_id):
            pending_error: ApiError | None = None
            already_cancelled = False
            upload_id = ""
            with self._transaction() as connection:
                row = connection.execute(
                    "SELECT * FROM sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise business_error(
                        "E_SESSION_NOT_FOUND",
                        f"upload session {session_id!r} does not exist",
                        session_id=session_id,
                    )
                upload_id = str(row["upload_id"])
                status = str(row["status"])
                if status == STATUS_COMPLETED:
                    pending_error = business_error(
                        "E_ALREADY_COMPLETED",
                        "completed upload sessions cannot be cancelled",
                        session_id=session_id,
                        status=status,
                        version_id=row["version_id"],
                    )
                elif status == STATUS_EXPIRED:
                    pending_error = business_error(
                        "E_SESSION_CLOSED",
                        "expired upload session is already closed",
                        session_id=session_id,
                        status=status,
                    )
                elif status == STATUS_CANCELLED:
                    already_cancelled = True
                elif status == STATUS_IN_PROGRESS:
                    tick = self._next_tick(connection)
                    connection.execute(
                        """
                        UPDATE sessions SET
                            status = 'cancelled',
                            updated_at = ?,
                            terminal_at = ?
                        WHERE session_id = ?
                        """,
                        (tick, tick, session_id),
                    )
                    connection.execute(
                        "DELETE FROM segments WHERE session_id = ?", (session_id,)
                    )
                    self._record_event(
                        connection,
                        session_id,
                        "session_cancelled",
                        tick,
                        {"upload_id": upload_id, "segments_deleted": True},
                    )
                else:
                    pending_error = business_error(
                        "E_SESSION_CLOSED",
                        f"upload session is {status}",
                        session_id=session_id,
                        status=status,
                    )

            if pending_error is None:
                self._remove_session_artifacts(session_id, upload_id)
            if pending_error is not None:
                raise pending_error

            view = self.get_session(session_id)
            view["cancelled"] = True
            view["idempotent"] = already_cancelled
            return view

    def cleanup_expired(self, logical_time: int | None = None) -> dict[str, Any]:
        if logical_time is not None and (
            not _is_int(logical_time) or int(logical_time) < 0
        ):
            raise business_error(
                "E_INVALID_REQUEST",
                "logical_time must be a non-negative integer",
            )
        effective_time = self._advance_clock_to(
            None if logical_time is None else int(logical_time)
        )

        connection = self._connect()
        try:
            candidates = connection.execute(
                """
                SELECT session_id
                FROM sessions
                WHERE status = 'in_progress' AND lease_deadline < ?
                ORDER BY created_at
                """,
                (effective_time,),
            ).fetchall()
        finally:
            connection.close()

        expired_sessions: list[str] = []
        for candidate in candidates:
            session_id = str(candidate["session_id"])
            with self._session_lock(session_id):
                upload_id = ""
                did_expire = False
                with self._transaction() as connection:
                    row = connection.execute(
                        "SELECT * FROM sessions WHERE session_id = ?",
                        (session_id,),
                    ).fetchone()
                    if (
                        row is None
                        or str(row["status"]) != STATUS_IN_PROGRESS
                        or int(row["lease_deadline"]) >= effective_time
                    ):
                        continue
                    upload_id = str(row["upload_id"])
                    connection.execute(
                        """
                        UPDATE sessions SET
                            status = 'expired',
                            updated_at = ?,
                            terminal_at = ?
                        WHERE session_id = ?
                        """,
                        (effective_time, effective_time, session_id),
                    )
                    connection.execute(
                        "DELETE FROM segments WHERE session_id = ?", (session_id,)
                    )
                    self._record_event(
                        connection,
                        session_id,
                        "session_expired",
                        effective_time,
                        {
                            "upload_id": upload_id,
                            "lease_deadline": int(row["lease_deadline"]),
                            "segments_deleted": True,
                        },
                    )
                    did_expire = True
                if did_expire:
                    self._remove_session_artifacts(session_id, upload_id)
                    expired_sessions.append(session_id)

        return {
            "logical_time": effective_time,
            "expired_count": len(expired_sessions),
            "expired_session_ids": expired_sessions,
        }

    # ------------------------------------------------------------------
    # Evidence export
    # ------------------------------------------------------------------
    def get_evidence(self, session_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            session = self._get_session_row(connection, session_id)
            accepted = self._accepted_parts(connection, session_id)
            session_view = self._session_view(session, accepted)
            rows = self._segment_rows(connection, session_id)
            manifests = canonical_manifest(
                [
                    {
                        "part_number": int(row["part_number"]),
                        "algorithm": str(row["algorithm"]),
                        "digest": str(row["digest"]),
                        "size_bytes": int(row["size_bytes"]),
                    }
                    for row in rows
                ]
            )
            event_rows = connection.execute(
                """
                SELECT * FROM events
                WHERE session_id = ?
                ORDER BY event_id
                """,
                (session_id,),
            ).fetchall()
            version = None
            if session["version_id"]:
                version_row = connection.execute(
                    """
                    SELECT * FROM object_versions
                    WHERE bucket = ? AND object_key = ? AND version_id = ?
                    """,
                    (
                        str(session["bucket"]),
                        str(session["object_key"]),
                        str(session["version_id"]),
                    ),
                ).fetchone()
                if version_row is not None:
                    version = self._version_view(connection, version_row)
        finally:
            connection.close()

        events: list[dict[str, Any]] = []
        for event_row in event_rows:
            try:
                details = json.loads(str(event_row["details"]))
            except json.JSONDecodeError:
                details = {"raw": str(event_row["details"])}
            events.append(
                {
                    "event_id": int(event_row["event_id"]),
                    "event_type": str(event_row["event_type"]),
                    "logical_time": int(event_row["logical_time"]),
                    "created_at": float(event_row["created_at"]),
                    "details": details,
                }
            )

        db_parts = sorted(int(row["part_number"]) for row in rows)
        disk_parts: list[int] = []
        segment_dir = self._segment_dir(session_id)
        if segment_dir.is_dir():
            for path in segment_dir.glob("*.seg"):
                try:
                    disk_parts.append(int(path.stem))
                except ValueError:
                    continue
        disk_parts.sort()

        missing_files = []
        for row in rows:
            path = self._absolute_from_data(str(row["storage_path"]))
            if not path.is_file():
                missing_files.append(int(row["part_number"]))

        visible_in_current = False
        if version is not None:
            check = self._connect()
            try:
                current = check.execute(
                    """
                    SELECT version_id FROM current_objects
                    WHERE bucket = ? AND object_key = ?
                    """,
                    (session_view["bucket"], session_view["key"]),
                ).fetchone()
                visible_in_current = (
                    current is not None
                    and str(current["version_id"]) == str(version["version_id"])
                )
            finally:
                check.close()

        terminal = str(session["status"]) in TERMINAL_STATUSES
        temp_cleaned = not self._temp_object_dir(
            str(session["upload_id"])
        ).exists()
        return {
            "code": "OK",
            "session": session_view,
            "events": events,
            "accepted_segments": [
                {
                    "part_number": int(row["part_number"]),
                    "algorithm": str(row["algorithm"]),
                    "digest": str(row["digest"]),
                    "content_sha256": str(row["content_sha256"]),
                    "size_bytes": int(row["size_bytes"]),
                    "received_at": int(row["received_at"]),
                }
                for row in rows
            ],
            "merge_order_manifest": manifests,
            "merge_order_digest": session["merge_order_digest"],
            "object_sha256": session["object_sha256"],
            "final_visible_version": version,
            "integrity": {
                "db_parts": db_parts,
                "disk_parts": disk_parts,
                "segment_set_consistent": db_parts == disk_parts,
                "missing_segment_files": missing_files,
                "visible_version_is_current": visible_in_current,
                "temporary_object_cleaned": temp_cleaned if terminal else None,
                "completed_manifest_recomputable": (
                    str(session["status"]) != STATUS_COMPLETED
                    or (
                        session["merge_order_digest"]
                        == manifest_digest(manifests)
                    )
                ),
            },
        }

    # ------------------------------------------------------------------
    # Visible object queries
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_manifest(value: str) -> list[dict[str, Any]]:
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []

    def _version_view(
        self,
        connection: sqlite3.Connection,
        row: sqlite3.Row,
    ) -> dict[str, Any]:
        current = connection.execute(
            """
            SELECT version_id FROM current_objects
            WHERE bucket = ? AND object_key = ?
            """,
            (str(row["bucket"]), str(row["object_key"])),
        ).fetchone()
        return {
            "bucket": str(row["bucket"]),
            "key": str(row["object_key"]),
            "version_no": int(row["version_no"]),
            "version_id": str(row["version_id"]),
            "object_version_id": str(row["version_id"]),
            "session_id": str(row["session_id"]),
            "content_type": str(row["content_type"]),
            "category": str(row["category"]),
            "object_sha256": str(row["object_sha256"]),
            "merge_order_digest": str(row["merge_order_digest"]),
            "segment_manifest": self._parse_manifest(str(row["manifest_json"])),
            "size_bytes": int(row["size_bytes"]),
            "part_count": int(row["part_count"]),
            "created_at": int(row["created_at"]),
            "current": (
                current is not None
                and str(current["version_id"]) == str(row["version_id"])
            ),
        }

    def get_current_object(self, bucket: str, object_key: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT version.*
                FROM current_objects AS current
                JOIN object_versions AS version
                  ON version.id = current.version_row_id
                WHERE current.bucket = ? AND current.object_key = ?
                """,
                (bucket, object_key),
            ).fetchone()
            if row is None:
                raise business_error(
                    "E_OBJECT_NOT_FOUND",
                    "no visible object exists for this bucket/key",
                    bucket=bucket,
                    key=object_key,
                )
            return self._version_view(connection, row)
        finally:
            connection.close()

    def list_object_versions(
        self, bucket: str, object_key: str
    ) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT * FROM object_versions
                WHERE bucket = ? AND object_key = ?
                ORDER BY version_no
                """,
                (bucket, object_key),
            ).fetchall()
            return [self._version_view(connection, row) for row in rows]
        finally:
            connection.close()

    def get_object_version(
        self, bucket: str, object_key: str, version_id: str
    ) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT * FROM object_versions
                WHERE bucket = ? AND object_key = ? AND version_id = ?
                """,
                (bucket, object_key, version_id),
            ).fetchone()
            if row is None:
                raise business_error(
                    "E_OBJECT_NOT_FOUND",
                    "object version does not exist",
                    bucket=bucket,
                    key=object_key,
                    version_id=version_id,
                )
            return self._version_view(connection, row)
        finally:
            connection.close()

    def object_content_path(
        self, bucket: str, object_key: str, version_id: str | None = None
    ) -> tuple[Path, dict[str, Any]]:
        if version_id is None:
            metadata = self.get_current_object(bucket, object_key)
        else:
            metadata = self.get_object_version(bucket, object_key, version_id)
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT storage_path FROM object_versions
                WHERE bucket = ? AND object_key = ? AND version_id = ?
                """,
                (bucket, object_key, metadata["version_id"]),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise business_error(
                "E_OBJECT_NOT_FOUND",
                "object version content is unavailable",
            )
        path = self._absolute_from_data(str(row["storage_path"]))
        if not path.is_file():
            raise business_error(
                "E_INTERNAL",
                "object version is recorded but its payload file is missing",
            )
        return path, metadata

