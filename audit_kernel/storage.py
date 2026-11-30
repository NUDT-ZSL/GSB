"""JSONL log and SQLite checkpoint persistence."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .canonical import GENESIS_HASH, canonical_json, validate_record
from .errors import AuditError

SCHEMA_VERSION = "1"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@dataclass
class LogLoad:
    path: Path
    exists: bool
    raw_bytes: bytes
    records: list[dict[str, Any]] = field(default_factory=list)
    malformed: list[dict[str, Any]] = field(default_factory=list)
    partial_tail: bool = False

    @property
    def has_issues(self) -> bool:
        return bool(self.malformed) or self.partial_tail


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def read_log(path: str | Path, *, strict: bool = False) -> LogLoad:
    """Read JSONL records while identifying malformed or partial trailing lines."""

    log_path = Path(path)
    if not log_path.exists():
        if strict:
            raise AuditError("E_AUDIT_LOG_IO", f"log file does not exist: {log_path}")
        return LogLoad(path=log_path, exists=False, raw_bytes=b"")
    try:
        raw = log_path.read_bytes()
    except OSError as exc:
        raise AuditError("E_AUDIT_LOG_IO", f"cannot read log {log_path}: {exc}") from exc

    loaded = LogLoad(path=log_path, exists=True, raw_bytes=raw)
    if not raw:
        return loaded

    ends_with_newline = raw.endswith(b"\n")
    parts = raw.split(b"\n")
    if ends_with_newline:
        parts = parts[:-1]

    for index, raw_line in enumerate(parts, start=1):
        is_unterminated_last = index == len(parts) and not ends_with_newline
        if raw_line == b"":
            if is_unterminated_last:
                loaded.partial_tail = True
                loaded.malformed.append(
                    {"line": index, "kind": "partial_tail", "reason": "empty trailing fragment"}
                )
            else:
                loaded.malformed.append(
                    {"line": index, "kind": "blank_line", "reason": "unexpected blank log line"}
                )
            continue
        try:
            decoded = raw_line.decode("utf-8")
            parsed = json.loads(decoded)
            record = validate_record(parsed, index)
        except (UnicodeDecodeError, json.JSONDecodeError, AuditError) as exc:
            if is_unterminated_last:
                loaded.partial_tail = True
                loaded.malformed.append(
                    {"line": index, "kind": "partial_tail", "reason": str(exc)}
                )
            else:
                loaded.malformed.append(
                    {"line": index, "kind": "malformed_record", "reason": str(exc)}
                )
            continue
        loaded.records.append(record)

    if strict and loaded.has_issues:
        first = loaded.malformed[0]
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"invalid audit log at line {first['line']}: {first['reason']}",
        )
    return loaded


def serialize_log(records: Iterable[dict[str, Any]]) -> bytes:
    lines = [canonical_json(record) for record in records]
    if not lines:
        return b""
    return ("\n".join(lines) + "\n").encode("utf-8")


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    """Write a file through fsync + rename, cleaning the temporary file on failure."""

    target = Path(path)
    ensure_parent(target)
    descriptor = -1
    temporary: str | None = None
    try:
        descriptor, temporary = tempfile.mkstemp(
            prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
        )
        with os.fdopen(descriptor, "wb") as handle:
            descriptor = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
        temporary = None
        try:
            directory_fd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        except OSError:
            pass
    except OSError as exc:
        raise AuditError("E_AUDIT_IO", f"cannot write {target}: {exc}") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass


def restore_path(path: str | Path, previous: bytes | None) -> None:
    """Restore bytes captured before an operation, or remove a newly-created file."""

    target = Path(path)
    if previous is None:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        return
    try:
        atomic_write_bytes(target, previous)
    except AuditError:
        # The primary error is more useful; the caller will still report it.
        pass


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    ensure_parent(path)
    try:
        conn = sqlite3.connect(str(path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        ensure_schema(conn)
        return conn
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot open SQLite database {path}: {exc}") from exc


def ensure_schema(conn: sqlite3.Connection) -> None:
    try:
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit_metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recovery_operations (
                    operation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    start_record_seq INTEGER NOT NULL,
                    start_batch_seq INTEGER NOT NULL,
                    trusted_checkpoint_batch_seq INTEGER NOT NULL,
                    trusted_record_seq INTEGER NOT NULL,
                    before_chain_head TEXT NOT NULL,
                    after_chain_head TEXT NOT NULL,
                    record_count INTEGER NOT NULL,
                    affected_start_seq INTEGER,
                    affected_end_seq INTEGER,
                    affected_record_count INTEGER,
                    missing_seq_start INTEGER,
                    missing_seq_end INTEGER,
                    checkpoint_batches TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS checkpoints (
                    batch_seq INTEGER PRIMARY KEY,
                    first_seq INTEGER NOT NULL,
                    last_seq INTEGER NOT NULL,
                    cumulative_count INTEGER NOT NULL,
                    end_chain_hash TEXT NOT NULL,
                    chain_hashes TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    invalidated_at TEXT,
                    invalidation_reason TEXT,
                    recovery_operation_id INTEGER,
                    UNIQUE (batch_seq),
                    FOREIGN KEY (recovery_operation_id)
                        REFERENCES recovery_operations(operation_id)
                );

                CREATE TABLE IF NOT EXISTS checkpoint_history (
                    archive_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    archived_at TEXT NOT NULL,
                    archive_reason TEXT NOT NULL,
                    batch_seq INTEGER NOT NULL,
                    first_seq INTEGER NOT NULL,
                    last_seq INTEGER NOT NULL,
                    cumulative_count INTEGER NOT NULL,
                    end_chain_hash TEXT NOT NULL,
                    chain_hashes TEXT NOT NULL,
                    generated_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    invalidated_at TEXT,
                    invalidation_reason TEXT,
                    recovery_operation_id INTEGER
                );

                CREATE INDEX IF NOT EXISTS idx_checkpoint_history_batch
                    ON checkpoint_history(batch_seq, archive_id);
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO audit_metadata(key, value) VALUES('schema_version', ?)",
                (SCHEMA_VERSION,),
            )
            conn.execute(
                "INSERT OR IGNORE INTO audit_metadata(key, value) VALUES('algorithm', ?)",
                ("sha256-canonical-json-v1",),
            )
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot initialize SQLite schema: {exc}") from exc


def get_metadata(conn: sqlite3.Connection) -> dict[str, str]:
    try:
        return {
            row["key"]: row["value"]
            for row in conn.execute("SELECT key, value FROM audit_metadata ORDER BY key")
        }
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot read audit metadata: {exc}") from exc


def set_metadata(conn: sqlite3.Connection, values: dict[str, str]) -> None:
    try:
        for key, value in sorted(values.items()):
            conn.execute(
                """
                INSERT INTO audit_metadata(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot write audit metadata: {exc}") from exc


def _decode_chain_hashes(raw: str, batch_seq: int) -> list[str]:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuditError(
            "E_AUDIT_DB_STATE", f"checkpoint batch {batch_seq} has invalid chain_hashes JSON"
        ) from exc
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise AuditError(
            "E_AUDIT_DB_STATE", f"checkpoint batch {batch_seq} chain_hashes must be a string list"
        )
    return value


def load_checkpoints(conn: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    try:
        rows = conn.execute(
            """
            SELECT batch_seq, first_seq, last_seq, cumulative_count, end_chain_hash,
                   chain_hashes, generated_at, status, invalidated_at,
                   invalidation_reason, recovery_operation_id
            FROM checkpoints
            ORDER BY batch_seq
            """
        ).fetchall()
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot read checkpoints: {exc}") from exc

    result: dict[int, dict[str, Any]] = {}
    for row in rows:
        checkpoint = dict(row)
        checkpoint["chain_hashes"] = _decode_chain_hashes(
            checkpoint["chain_hashes"], checkpoint["batch_seq"]
        )
        result[int(checkpoint["batch_seq"])] = checkpoint
    return result


def load_recovery_operations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    try:
        rows = conn.execute(
            "SELECT * FROM recovery_operations ORDER BY operation_id"
        ).fetchall()
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot read recovery operations: {exc}") from exc
    operations: list[dict[str, Any]] = []
    for row in rows:
        operation = dict(row)
        try:
            operation["checkpoint_batches"] = json.loads(operation["checkpoint_batches"])
        except json.JSONDecodeError as exc:
            raise AuditError(
                "E_AUDIT_DB_STATE",
                f"recovery operation {operation['operation_id']} has invalid checkpoint_batches",
            ) from exc
        operations.append(operation)
    return operations


def insert_checkpoint(
    conn: sqlite3.Connection,
    *,
    batch_seq: int,
    first_seq: int,
    last_seq: int,
    cumulative_count: int,
    end_chain_hash: str,
    chain_hashes: list[str],
    generated_at: str,
    status: str = "valid",
    invalidated_at: str | None = None,
    invalidation_reason: str | None = None,
    recovery_operation_id: int | None = None,
) -> None:
    try:
        conn.execute(
            """
            INSERT INTO checkpoints(
                batch_seq, first_seq, last_seq, cumulative_count, end_chain_hash,
                chain_hashes, generated_at, status, invalidated_at,
                invalidation_reason, recovery_operation_id
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_seq,
                first_seq,
                last_seq,
                cumulative_count,
                end_chain_hash,
                canonical_json(chain_hashes),
                generated_at,
                status,
                invalidated_at,
                invalidation_reason,
                recovery_operation_id,
            ),
        )
    except sqlite3.Error as exc:
        raise AuditError(
            "E_AUDIT_SQLITE", f"cannot insert checkpoint batch {batch_seq}: {exc}"
        ) from exc


def update_checkpoint(
    conn: sqlite3.Connection,
    *,
    batch_seq: int,
    first_seq: int,
    last_seq: int,
    cumulative_count: int,
    end_chain_hash: str,
    chain_hashes: list[str],
    generated_at: str,
    status: str = "valid",
    invalidated_at: str | None = None,
    invalidation_reason: str | None = None,
    recovery_operation_id: int | None = None,
) -> None:
    try:
        conn.execute(
            """
            UPDATE checkpoints
               SET first_seq = ?, last_seq = ?, cumulative_count = ?,
                   end_chain_hash = ?, chain_hashes = ?, generated_at = ?,
                   status = ?, invalidated_at = ?, invalidation_reason = ?,
                   recovery_operation_id = ?
             WHERE batch_seq = ?
            """,
            (
                first_seq,
                last_seq,
                cumulative_count,
                end_chain_hash,
                canonical_json(chain_hashes),
                generated_at,
                status,
                invalidated_at,
                invalidation_reason,
                recovery_operation_id,
                batch_seq,
            ),
        )
    except sqlite3.Error as exc:
        raise AuditError(
            "E_AUDIT_SQLITE", f"cannot update checkpoint batch {batch_seq}: {exc}"
        ) from exc


def archive_checkpoint(
    conn: sqlite3.Connection,
    checkpoint: dict[str, Any],
    *,
    archived_at: str,
    archive_reason: str,
    status: str | None = None,
    invalidation_reason: str | None = None,
) -> None:
    try:
        conn.execute(
            """
            INSERT INTO checkpoint_history(
                archived_at, archive_reason, batch_seq, first_seq, last_seq,
                cumulative_count, end_chain_hash, chain_hashes, generated_at,
                status, invalidated_at, invalidation_reason, recovery_operation_id
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                archived_at,
                archive_reason,
                checkpoint["batch_seq"],
                checkpoint["first_seq"],
                checkpoint["last_seq"],
                checkpoint["cumulative_count"],
                checkpoint["end_chain_hash"],
                canonical_json(checkpoint["chain_hashes"]),
                checkpoint["generated_at"],
                status or checkpoint["status"],
                checkpoint["invalidated_at"],
                (
                    invalidation_reason
                    if invalidation_reason is not None
                    else checkpoint["invalidation_reason"]
                ),
                checkpoint["recovery_operation_id"],
            ),
        )
    except sqlite3.Error as exc:
        raise AuditError(
            "E_AUDIT_SQLITE",
            f"cannot archive checkpoint batch {checkpoint['batch_seq']}: {exc}",
        ) from exc


def delete_checkpoint(conn: sqlite3.Connection, batch_seq: int) -> None:
    try:
        conn.execute("DELETE FROM checkpoints WHERE batch_seq = ?", (batch_seq,))
    except sqlite3.Error as exc:
        raise AuditError(
            "E_AUDIT_SQLITE", f"cannot delete checkpoint batch {batch_seq}: {exc}"
        ) from exc


def update_checkpoint_status(
    conn: sqlite3.Connection,
    *,
    batch_seq: int,
    status: str,
    invalidation_reason: str | None,
) -> None:
    try:
        conn.execute(
            """
            UPDATE checkpoints
               SET status = ?,
                   invalidated_at = CASE
                       WHEN ? = 'invalid' OR ? = 'missing' THEN COALESCE(invalidated_at, ?)
                       ELSE NULL
                   END,
                   invalidation_reason = ?
             WHERE batch_seq = ?
            """,
            (
                status,
                status,
                status,
                utc_now(),
                invalidation_reason,
                batch_seq,
            ),
        )
    except sqlite3.Error as exc:
        raise AuditError(
            "E_AUDIT_SQLITE", f"cannot update checkpoint status for batch {batch_seq}: {exc}"
        ) from exc


def insert_recovery_operation(
    conn: sqlite3.Connection,
    *,
    created_at: str,
    reason: str,
    start_record_seq: int,
    start_batch_seq: int,
    trusted_checkpoint_batch_seq: int,
    trusted_record_seq: int,
    before_chain_head: str,
    after_chain_head: str,
    record_count: int,
    affected_start_seq: int | None,
    affected_end_seq: int | None,
    affected_record_count: int | None,
    missing_seq_start: int | None,
    missing_seq_end: int | None,
    checkpoint_batches: list[int],
) -> int:
    try:
        cursor = conn.execute(
            """
            INSERT INTO recovery_operations(
                created_at, reason, start_record_seq, start_batch_seq,
                trusted_checkpoint_batch_seq, trusted_record_seq,
                before_chain_head, after_chain_head, record_count,
                affected_start_seq, affected_end_seq, affected_record_count,
                missing_seq_start, missing_seq_end, checkpoint_batches
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                created_at,
                reason,
                start_record_seq,
                start_batch_seq,
                trusted_checkpoint_batch_seq,
                trusted_record_seq,
                before_chain_head,
                after_chain_head,
                record_count,
                affected_start_seq,
                affected_end_seq,
                affected_record_count,
                missing_seq_start,
                missing_seq_end,
                canonical_json(checkpoint_batches),
            ),
        )
        return int(cursor.lastrowid)
    except sqlite3.Error as exc:
        raise AuditError("E_AUDIT_SQLITE", f"cannot insert recovery operation: {exc}") from exc


def latest_recovery_operation(conn: sqlite3.Connection) -> dict[str, Any] | None:
    operations = load_recovery_operations(conn)
    return operations[-1] if operations else None


def genesis_if_empty(records: list[dict[str, Any]]) -> str:
    return records[-1]["chain_hash"] if records else GENESIS_HASH
