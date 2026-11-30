"""SQLite-backed nonce idempotency and append-only audit ledger."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Callable, Iterator, Mapping, TypeVar


GENESIS_HASH = "0" * 64
T = TypeVar("T")


class StorageUnavailable(RuntimeError):
    """SQLite remained busy after the configured retry budget."""


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def compute_record_hash(previous_hash: str, payload_json: str) -> str:
    return hashlib.sha256(
        f"{previous_hash}\n{payload_json}".encode("utf-8")
    ).hexdigest()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS nonces (
    key_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    accepted_at INTEGER NOT NULL,
    request_timestamp INTEGER NOT NULL,
    window_seconds INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    audit_id TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (key_id, nonce)
);

CREATE INDEX IF NOT EXISTS idx_nonces_expiry
    ON nonces (expires_at, accepted_at);

CREATE TABLE IF NOT EXISTS audit_ledger (
    audit_id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL UNIQUE,
    previous_hash TEXT NOT NULL,
    record_hash TEXT NOT NULL UNIQUE,
    logged_at INTEGER NOT NULL,
    logged_at_utc TEXT NOT NULL,
    processed_at_wall INTEGER NOT NULL,
    request_method TEXT,
    request_path TEXT,
    raw_query TEXT,
    canonical_query TEXT,
    body_sha256 TEXT,
    timestamp_raw TEXT,
    timestamp_parsed INTEGER,
    nonce TEXT,
    key_id TEXT,
    signature TEXT,
    canonical_string TEXT,
    canonical_valid INTEGER NOT NULL,
    signature_valid INTEGER NOT NULL,
    window_valid INTEGER NOT NULL,
    timestamp_delta INTEGER,
    window_reason TEXT,
    nonce_unique INTEGER,
    nonce_check TEXT,
    final_decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    window_seconds INTEGER,
    config_version TEXT,
    config_status TEXT,
    config_error TEXT,
    competition_result TEXT,
    request_json TEXT,
    detail TEXT,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_nonce_lookup
    ON audit_ledger (key_id, nonce, final_decision, logical_time);
CREATE INDEX IF NOT EXISTS idx_audit_logical_time
    ON audit_ledger (logical_time);

CREATE TRIGGER IF NOT EXISTS audit_ledger_no_update
BEFORE UPDATE ON audit_ledger
BEGIN
    SELECT RAISE(ABORT, 'audit ledger is append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_ledger_no_delete
BEFORE DELETE ON audit_ledger
BEGIN
    SELECT RAISE(ABORT, 'audit ledger is append-only');
END;
"""


class Database:
    def __init__(
        self,
        db_path: str | Path,
        *,
        busy_timeout_seconds: float = 0.5,
        retry_seconds: float = 2.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.busy_timeout_seconds = max(0.01, float(busy_timeout_seconds))
        self.retry_seconds = max(0.0, float(retry_seconds))
        self._init_lock = threading.Lock()

    def initialize(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._init_lock:
            deadline = time.monotonic() + self.retry_seconds
            attempt = 0
            while True:
                conn: sqlite3.Connection | None = None
                try:
                    conn = self._connect()
                    conn.execute("PRAGMA journal_mode=WAL")
                    conn.execute("PRAGMA synchronous=FULL")
                    # executescript manages its own implicit transaction, so it
                    # must not be wrapped in our explicit BEGIN.
                    conn.executescript(SCHEMA_SQL)
                    return
                except sqlite3.OperationalError as exc:
                    if (
                        not self._is_busy_error(exc)
                        or time.monotonic() >= deadline
                    ):
                        raise StorageUnavailable(str(exc)) from exc
                    attempt += 1
                    time.sleep(min(0.005 * (2 ** min(attempt, 4)), 0.08))
                finally:
                    if conn is not None:
                        conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=self.busy_timeout_seconds,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(self.busy_timeout_seconds * 1000)}")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _run_transaction(
        self, operation: Callable[[sqlite3.Connection], T], *, mode: str = "IMMEDIATE"
    ) -> T:
        deadline = time.monotonic() + self.retry_seconds
        attempt = 0
        last_error: Exception | None = None
        while True:
            conn: sqlite3.Connection | None = None
            try:
                conn = self._connect()
                conn.execute(f"BEGIN {mode}")
                result = operation(conn)
                conn.execute("COMMIT")
                return result
            except sqlite3.OperationalError as exc:
                last_error = exc
                if conn is not None:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                if not self._is_busy_error(exc) or time.monotonic() >= deadline:
                    raise StorageUnavailable(str(exc)) from exc
                attempt += 1
                time.sleep(min(0.005 * (2 ** min(attempt, 4)), 0.08))
            except Exception:
                if conn is not None:
                    try:
                        conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        pass
                raise
            finally:
                if conn is not None:
                    conn.close()
        # Unreachable, but keeps type checkers comfortable.
        raise StorageUnavailable(str(last_error))

    @staticmethod
    def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
        text = str(exc).lower()
        return "locked" in text or "busy" in text

    def append_audit(self, fields: Mapping[str, Any]) -> dict[str, Any]:
        return self._run_transaction(
            lambda conn: self._append_audit_tx(conn, fields)
        )

    def _append_audit_tx(
        self, conn: sqlite3.Connection, fields: Mapping[str, Any]
    ) -> dict[str, Any]:
        latest = conn.execute(
            "SELECT sequence, record_hash FROM audit_ledger "
            "ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        if latest is None:
            sequence = 1
            previous_hash = GENESIS_HASH
        else:
            sequence = int(latest["sequence"]) + 1
            previous_hash = str(latest["record_hash"])

        logical_time = int(fields["logical_time"])
        logged_at_utc = datetime.fromtimestamp(
            logical_time, timezone.utc
        ).isoformat()
        request_payload = {
            "method": fields.get("method"),
            "path": fields.get("path"),
            "raw_query": fields.get("raw_query"),
            "canonical_query": fields.get("canonical_query"),
            "body_sha256": fields.get("body_sha256"),
            "timestamp": fields.get("timestamp_raw"),
            "nonce": fields.get("nonce"),
            "key_id": fields.get("key_id"),
            "signature": fields.get("signature"),
        }
        payload = {
            "schema": "cross-hospital-audit-v1",
            "sequence": sequence,
            "previous_hash": previous_hash,
            "logged_at": logical_time,
            "logged_at_utc": logged_at_utc,
            "processed_at_wall": int(time.time()),
            "request": request_payload,
            "canonical_string": fields.get("canonical_string", ""),
            "canonical_valid": bool(fields.get("canonical_valid", False)),
            "signature_valid": bool(fields.get("signature_valid", False)),
            "window_valid": bool(fields.get("window_valid", False)),
            "timestamp_parsed": fields.get("timestamp_parsed"),
            "timestamp_delta": fields.get("timestamp_delta"),
            "window_reason": fields.get("window_reason"),
            "nonce_unique": fields.get("nonce_unique"),
            "nonce_check": fields.get("nonce_check", "NOT_EVALUATED"),
            "final_decision": fields.get("final_decision", "REJECT"),
            "reason_code": fields.get("reason_code", "INVALID_REQUEST"),
            "window_seconds": fields.get("window_seconds"),
            "config_version": fields.get("config_version"),
            "config_status": fields.get("config_status"),
            "config_error": fields.get("config_error"),
            "competition_result": fields.get(
                "competition_result", "NOT_REACHED"
            ),
            "detail": fields.get("detail"),
        }
        payload_json = _canonical_json(payload)
        record_hash = compute_record_hash(previous_hash, payload_json)
        audit_id = f"AUD-{sequence:08d}-{record_hash[:16]}"

        conn.execute(
            """
            INSERT INTO audit_ledger (
                audit_id, sequence, previous_hash, record_hash,
                logged_at, logged_at_utc, processed_at_wall,
                request_method, request_path, raw_query, canonical_query,
                body_sha256, timestamp_raw, timestamp_parsed, nonce, key_id,
                signature, canonical_string, canonical_valid, signature_valid,
                window_valid, timestamp_delta, window_reason, nonce_unique,
                nonce_check, final_decision, reason_code, logical_time,
                window_seconds, config_version, config_status, config_error,
                competition_result, request_json, detail, payload_json
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                audit_id,
                sequence,
                previous_hash,
                record_hash,
                logical_time,
                logged_at_utc,
                int(time.time()),
                fields.get("method"),
                fields.get("path"),
                fields.get("raw_query"),
                fields.get("canonical_query"),
                fields.get("body_sha256"),
                fields.get("timestamp_raw"),
                fields.get("timestamp_parsed"),
                fields.get("nonce"),
                fields.get("key_id"),
                fields.get("signature"),
                fields.get("canonical_string"),
                1 if fields.get("canonical_valid") else 0,
                1 if fields.get("signature_valid") else 0,
                1 if fields.get("window_valid") else 0,
                fields.get("timestamp_delta"),
                fields.get("window_reason"),
                None
                if fields.get("nonce_unique") is None
                else (1 if fields.get("nonce_unique") else 0),
                fields.get("nonce_check", "NOT_EVALUATED"),
                fields.get("final_decision", "REJECT"),
                fields.get("reason_code", "INVALID_REQUEST"),
                logical_time,
                fields.get("window_seconds"),
                fields.get("config_version"),
                fields.get("config_status"),
                fields.get("config_error"),
                fields.get("competition_result", "NOT_REACHED"),
                _canonical_json(request_payload),
                fields.get("detail"),
                payload_json,
            ),
        )
        return {
            "audit_id": audit_id,
            "sequence": sequence,
            "record_hash": record_hash,
            "previous_hash": previous_hash,
            "payload": payload,
        }

    def reserve_nonce_and_append(
        self,
        fields: Mapping[str, Any],
        *,
        key_id: str,
        nonce: str,
        request_timestamp: int,
        logical_now: int,
        window_seconds: int,
    ) -> dict[str, Any]:
        """Atomically register a nonce and append the decision audit record."""

        def operation(conn: sqlite3.Connection) -> dict[str, Any]:
            threshold = logical_now - window_seconds
            # Delayed cleanup is safe because both the nonce table lookup and
            # the audit fallback use the current window threshold.
            conn.execute(
                "DELETE FROM nonces "
                "WHERE accepted_at < ? OR expires_at < ?",
                (threshold, logical_now),
            )
            existing = conn.execute(
                "SELECT audit_id, accepted_at FROM nonces "
                "WHERE key_id = ? AND nonce = ? AND accepted_at >= ? "
                "LIMIT 1",
                (key_id, nonce, threshold),
            ).fetchone()
            if existing is None:
                # An audit record may outlive a cleaned nonce row. Checking the
                # ledger closes the window-expansion race after config changes.
                existing = conn.execute(
                    "SELECT audit_id, logical_time AS accepted_at "
                    "FROM audit_ledger "
                    "WHERE key_id = ? AND nonce = ? "
                    "AND final_decision = 'ALLOW' AND logical_time >= ? "
                    "ORDER BY logical_time DESC LIMIT 1",
                    (key_id, nonce, threshold),
                ).fetchone()

            if existing is not None:
                duplicate_fields = dict(fields)
                duplicate_fields.update(
                    {
                        "nonce_unique": False,
                        "nonce_check": "REPLAY",
                        "final_decision": "DUPLICATE",
                        "reason_code": "NONCE_REPLAY",
                        "competition_result": "REPLAY_EXISTING",
                    }
                )
                audit = self._append_audit_tx(conn, duplicate_fields)
                return {
                    **audit,
                    "nonce_unique": False,
                    "nonce_check": "REPLAY",
                    "competition_result": "REPLAY_EXISTING",
                }

            try:
                conn.execute(
                    """
                    INSERT INTO nonces (
                        key_id, nonce, accepted_at, request_timestamp,
                        window_seconds, expires_at, audit_id
                    ) VALUES (?, ?, ?, ?, ?, ?, '')
                    """,
                    (
                        key_id,
                        nonce,
                        logical_now,
                        request_timestamp,
                        window_seconds,
                        logical_now + window_seconds,
                    ),
                )
            except sqlite3.IntegrityError:
                duplicate_fields = dict(fields)
                duplicate_fields.update(
                    {
                        "nonce_unique": False,
                        "nonce_check": "REPLAY",
                        "final_decision": "DUPLICATE",
                        "reason_code": "NONCE_REPLAY",
                        "competition_result": "UNIQUE_CONSTRAINT_CONFLICT",
                    }
                )
                audit = self._append_audit_tx(conn, duplicate_fields)
                return {
                    **audit,
                    "nonce_unique": False,
                    "nonce_check": "REPLAY",
                    "competition_result": "UNIQUE_CONSTRAINT_CONFLICT",
                }

            accepted_fields = dict(fields)
            accepted_fields.update(
                {
                    "nonce_unique": True,
                    "nonce_check": "NEW",
                    "final_decision": "ALLOW",
                    "reason_code": "OK",
                    "competition_result": "NONCE_REGISTERED",
                }
            )
            audit = self._append_audit_tx(conn, accepted_fields)
            conn.execute(
                "UPDATE nonces SET audit_id = ? WHERE key_id = ? AND nonce = ?",
                (audit["audit_id"], key_id, nonce),
            )
            return {
                **audit,
                "nonce_unique": True,
                "nonce_check": "NEW",
                "competition_result": "NONCE_REGISTERED",
            }

        return self._run_transaction(operation)

    def cleanup_nonces(self, logical_now: int, window_seconds: int) -> int:
        def operation(conn: sqlite3.Connection) -> int:
            threshold = logical_now - window_seconds
            cursor = conn.execute(
                "DELETE FROM nonces "
                "WHERE accepted_at < ? OR expires_at < ?",
                (threshold, logical_now),
            )
            return int(cursor.rowcount)

        return self._run_transaction(operation)

    def get_audit(self, audit_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM audit_ledger WHERE audit_id = ?", (audit_id,)
            ).fetchone()
            return self._row_to_public(row) if row is not None else None
        finally:
            conn.close()

    def get_audit_by_sequence(self, sequence: int) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM audit_ledger WHERE sequence = ?", (sequence,)
            ).fetchone()
            return self._row_to_public(row) if row is not None else None
        finally:
            conn.close()

    def list_audits(
        self, *, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_ledger ORDER BY sequence ASC "
                "LIMIT ? OFFSET ?",
                (max(1, min(limit, 1000)), max(0, offset)),
            ).fetchall()
            return [self._row_to_public(row) for row in rows]
        finally:
            conn.close()

    def all_audits(self) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM audit_ledger ORDER BY sequence ASC"
            ).fetchall()
            return [self._row_to_public(row) for row in rows]
        finally:
            conn.close()

    def _row_to_public(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = json.loads(row["payload_json"])
        return {
            "audit_id": row["audit_id"],
            "sequence": row["sequence"],
            "previous_hash": row["previous_hash"],
            "record_hash": row["record_hash"],
            "payload_json": row["payload_json"],
            "payload": payload,
        }


class EmergencyAuditLog:
    """Append-only JSONL fallback used when SQLite cannot be written.

    Pending records are drained into the SQLite ledger by the next successful
    adjudication. The fallback keeps the service from crashing during a write
    lock and still produces a durable decision record.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._thread_lock = threading.Lock()

    def append(self, fields: Mapping[str, Any]) -> str:
        payload_json = _canonical_json(fields)
        emergency_id = "EMG-" + hashlib.sha256(
            (payload_json + str(time.time_ns())).encode("utf-8")
        ).hexdigest()[:24]
        record = {
            "emergency_id": emergency_id,
            "created_wall_time": int(time.time()),
            "fields": dict(fields),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._thread_lock:
            with self._file_lock(exclusive=True):
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(_canonical_json(record) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
        return emergency_id

    def flush_into(self, callback: Callable[[Mapping[str, Any]], Any]) -> int:
        """Move pending records into the callback destination.

        If the destination is still unavailable the remaining records are kept.
        """

        if not self.path.exists():
            return 0
        moved = 0
        with self._thread_lock:
            with self._file_lock(exclusive=True):
                lines = self.path.read_text(encoding="utf-8").splitlines()
                remaining: list[str] = []
                destination_failed = False
                for line in lines:
                    if destination_failed:
                        remaining.append(line)
                        continue
                    try:
                        record = json.loads(line)
                        callback(record["fields"])
                        moved += 1
                    except StorageUnavailable:
                        destination_failed = True
                        remaining.append(line)
                    except Exception:
                        # Keep an unreadable line for manual investigation instead
                        # of discarding audit evidence.
                        remaining.append(line)
                temporary = self.path.with_suffix(self.path.suffix + ".tmp")
                text = "".join(item + "\n" for item in remaining)
                temporary.write_text(text, encoding="utf-8")
                os.replace(temporary, self.path)
        return moved

    @contextmanager
    def _file_lock(self, *, exclusive: bool) -> Iterator[None]:
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a+", encoding="utf-8") as lock_handle:
            try:
                import fcntl

                fcntl.flock(
                    lock_handle.fileno(),
                    fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH,
                )
            except (ImportError, OSError):
                pass
            try:
                yield
            finally:
                try:
                    import fcntl

                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
                except (ImportError, OSError):
                    pass
