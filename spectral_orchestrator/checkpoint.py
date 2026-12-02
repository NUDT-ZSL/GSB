from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import BusinessError


CHECKPOINT_FORMAT_VERSION = 1


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _checksum(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _payload_is_complete(snapshot: dict[str, Any]) -> bool:
    required = {
        "schema_version",
        "checkpoint_version",
        "advance_sequence",
        "event_index",
        "generation",
        "devices",
        "members",
        "cursor",
        "stats",
        "history",
    }
    if not required.issubset(snapshot):
        return False
    if not isinstance(snapshot["generation"], dict):
        return False
    if "input_fingerprint" not in snapshot["generation"]:
        return False
    if "sample_stream_length" not in snapshot["generation"]:
        return False
    if not isinstance(snapshot["devices"], dict):
        return False
    if not isinstance(snapshot["members"], dict):
        return False
    if not isinstance(snapshot["stats"], dict):
        return False
    if not isinstance(snapshot["history"], list):
        return False
    if not isinstance(snapshot["cursor"], int):
        return False
    member_required = {
        "member_id",
        "instrument_type",
        "step_samples",
        "gpu_quota_mb",
        "status",
        "device_id",
        "consumed_samples",
        "consumed_intervals",
    }
    if any(
        not isinstance(member, dict)
        or not member_required.issubset(member)
        for member in snapshot["members"].values()
    ):
        return False
    device_required = {
        "device_id",
        "instrument_type",
        "gpu_capacity_mb",
        "max_step_samples",
        "online",
    }
    return not any(
        not isinstance(device, dict)
        or not device_required.issubset(device)
        for device in snapshot["devices"].values()
    )


@dataclass(slots=True)
class RestoreResult:
    snapshot: dict[str, Any] | None
    metadata: dict[str, Any] | None
    fallback_used: bool
    fallback_reason: str | None


class CheckpointStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            str(self.db_path),
            isolation_level=None,
            check_same_thread=False,
        )
        self._connection.row_factory = sqlite3.Row
        self._configure()
        self._create_schema()
        self.latest_metadata: dict[str, Any] | None = None

    def _configure(self) -> None:
        cursor = self._connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=FULL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")

    def _create_schema(self) -> None:
        schema = """
        CREATE TABLE IF NOT EXISTS checkpoints (
            checkpoint_id TEXT PRIMARY KEY,
            version INTEGER NOT NULL,
            event_index INTEGER NOT NULL,
            parent_checkpoint_id TEXT,
            format_version INTEGER NOT NULL,
            status TEXT NOT NULL,
            checksum TEXT NOT NULL,
            payload_bytes INTEGER NOT NULL,
            payload TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS checkpoint_audit (
            audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
            detected_at TEXT NOT NULL,
            checkpoint_id TEXT,
            version INTEGER,
            reason TEXT NOT NULL,
            details_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS checkpoint_members (
            checkpoint_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            status TEXT NOT NULL,
            device_id TEXT,
            instrument_type TEXT NOT NULL,
            step_samples INTEGER NOT NULL,
            gpu_quota_mb INTEGER NOT NULL,
            consumed_samples INTEGER NOT NULL,
            intervals_json TEXT NOT NULL,
            PRIMARY KEY (checkpoint_id, member_id)
        );

        CREATE TABLE IF NOT EXISTS checkpoint_sample_ranges (
            checkpoint_id TEXT NOT NULL,
            member_id TEXT NOT NULL,
            start_position INTEGER NOT NULL,
            end_position_exclusive INTEGER NOT NULL,
            PRIMARY KEY (checkpoint_id, member_id, start_position)
        );

        CREATE TABLE IF NOT EXISTS checkpoint_devices (
            checkpoint_id TEXT NOT NULL,
            device_id TEXT NOT NULL,
            instrument_type TEXT NOT NULL,
            online INTEGER NOT NULL,
            gpu_capacity_mb INTEGER NOT NULL,
            used_quota_mb INTEGER NOT NULL,
            remaining_quota_mb INTEGER NOT NULL,
            PRIMARY KEY (checkpoint_id, device_id)
        );

        CREATE TABLE IF NOT EXISTS checkpoint_stats (
            checkpoint_id TEXT PRIMARY KEY,
            events_processed INTEGER NOT NULL,
            reorg_triggers INTEGER NOT NULL,
            effective_training_steps INTEGER NOT NULL,
            training_rounds INTEGER NOT NULL,
            samples_consumed_total INTEGER NOT NULL,
            removed_members_total INTEGER NOT NULL,
            migrated_members_total INTEGER NOT NULL,
            remounted_members_total INTEGER NOT NULL,
            cursor_position INTEGER NOT NULL,
            sample_stream_length INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS checkpoint_reorgs (
            checkpoint_id TEXT NOT NULL,
            advance_sequence INTEGER NOT NULL,
            event_id TEXT NOT NULL,
            logical_time INTEGER NOT NULL,
            removed_members_json TEXT NOT NULL,
            migrations_json TEXT NOT NULL,
            waiting_members_json TEXT NOT NULL,
            training_json TEXT NOT NULL,
            PRIMARY KEY (checkpoint_id)
        );
        """
        self._connection.executescript(schema)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    @staticmethod
    def _maybe_crash(point: str) -> None:
        if os.environ.get("GSB_FAILPOINT") == point:
            os._exit(86)

    def _read_rows(self) -> list[sqlite3.Row]:
        cursor = self._connection.execute(
            """
            SELECT checkpoint_id, version, event_index, parent_checkpoint_id,
                   format_version, status, checksum, payload_bytes, payload,
                   created_at
            FROM checkpoints
            ORDER BY version ASC, rowid ASC
            """
        )
        return list(cursor.fetchall())

    def _validate_row(
        self,
        row: sqlite3.Row,
        expected_version: int,
        expected_parent_id: str | None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        if int(row["version"]) != expected_version:
            return None, (
                f"expected checkpoint version {expected_version}, "
                f"found {row['version']}"
            )
        if row["status"] != "committed":
            return None, f"checkpoint status is {row['status']}, not committed"
        if int(row["format_version"]) != CHECKPOINT_FORMAT_VERSION:
            return None, "checkpoint format version does not match this engine"
        if expected_version == 0 and row["parent_checkpoint_id"] is not None:
            return None, "baseline checkpoint has a parent"
        if expected_version > 0 and row["parent_checkpoint_id"] != expected_parent_id:
            return None, "checkpoint parent does not match the previous valid checkpoint"
        payload = row["payload"]
        if not isinstance(payload, str):
            return None, "checkpoint payload is not text"
        actual_checksum = _checksum(payload)
        if actual_checksum != row["checksum"]:
            return None, "checkpoint checksum mismatch"
        if len(payload.encode("utf-8")) != int(row["payload_bytes"]):
            return None, "checkpoint payload byte count mismatch"
        try:
            snapshot = json.loads(payload)
        except json.JSONDecodeError as exc:
            return None, f"checkpoint payload JSON is invalid: {exc}"
        if not isinstance(snapshot, dict):
            return None, "checkpoint payload is not an object"
        if snapshot.get("schema_version") != CHECKPOINT_FORMAT_VERSION:
            return None, "checkpoint payload schema version is unsupported"
        if not _payload_is_complete(snapshot):
            return None, "checkpoint payload is incomplete"
        if snapshot.get("checkpoint_version") != int(row["version"]):
            return None, "checkpoint version inside payload does not match metadata"
        if snapshot.get("advance_sequence") != int(row["version"]):
            return None, "advance sequence inside payload does not match metadata"
        if snapshot.get("event_index") != int(row["event_index"]):
            return None, "event index inside payload does not match metadata"
        return snapshot, None

    def _insert_audit(
        self,
        row: sqlite3.Row | None,
        version: int | None,
        reason: str,
        details: dict[str, Any],
    ) -> None:
        self._connection.execute(
            """
            INSERT INTO checkpoint_audit
                (detected_at, checkpoint_id, version, reason, details_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                None if row is None else row["checkpoint_id"],
                version,
                reason,
                _canonical_json(details),
            ),
        )

    def _insert_projections(self, checkpoint_id: str, snapshot: dict[str, Any]) -> None:
        members = snapshot["members"]
        devices = snapshot["devices"]
        cursor = self._connection.cursor()
        for member_id, member in sorted(members.items()):
            intervals = member.get("consumed_intervals", [])
            cursor.execute(
                """
                INSERT INTO checkpoint_members
                    (checkpoint_id, member_id, status, device_id, instrument_type,
                     step_samples, gpu_quota_mb, consumed_samples, intervals_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    member_id,
                    member["status"],
                    member["device_id"],
                    member["instrument_type"],
                    int(member["step_samples"]),
                    int(member["gpu_quota_mb"]),
                    int(member["consumed_samples"]),
                    _canonical_json(intervals),
                ),
            )
            for start, end in intervals:
                cursor.execute(
                    """
                    INSERT INTO checkpoint_sample_ranges
                        (checkpoint_id, member_id, start_position, end_position_exclusive)
                    VALUES (?, ?, ?, ?)
                    """,
                    (checkpoint_id, member_id, int(start), int(end)),
                )
        for device_id, device in sorted(devices.items()):
            used = sum(
                int(member["gpu_quota_mb"])
                for member in members.values()
                if member["status"] == "assigned" and member["device_id"] == device_id
            )
            cursor.execute(
                """
                INSERT INTO checkpoint_devices
                    (checkpoint_id, device_id, instrument_type, online,
                     gpu_capacity_mb, used_quota_mb, remaining_quota_mb)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    device_id,
                    device["instrument_type"],
                    1 if device["online"] else 0,
                    int(device["gpu_capacity_mb"]),
                    used,
                    int(device["gpu_capacity_mb"]) - used,
                ),
            )
        stats = snapshot["stats"]
        cursor.execute(
            """
            INSERT INTO checkpoint_stats
                (checkpoint_id, events_processed, reorg_triggers,
                 effective_training_steps, training_rounds, samples_consumed_total,
                 removed_members_total, migrated_members_total,
                 remounted_members_total, cursor_position, sample_stream_length)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                checkpoint_id,
                int(stats["events_processed"]),
                int(stats["reorg_triggers"]),
                int(stats["effective_training_steps"]),
                int(stats["training_rounds"]),
                int(stats["samples_consumed_total"]),
                int(stats["removed_members_total"]),
                int(stats["migrated_members_total"]),
                int(stats["remounted_members_total"]),
                int(snapshot["cursor"]),
                int(snapshot["generation"]["sample_stream_length"]),
            ),
        )
        history = snapshot.get("history", [])
        if history:
            latest = history[-1]
            cursor.execute(
                """
                INSERT INTO checkpoint_reorgs
                    (checkpoint_id, advance_sequence, event_id, logical_time,
                     removed_members_json, migrations_json, waiting_members_json,
                     training_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    checkpoint_id,
                    int(latest["advance_sequence"]),
                    latest["event_id"],
                    int(latest["logical_time"]),
                    _canonical_json(latest["removed_members"]),
                    _canonical_json(latest["migrations"]),
                    _canonical_json(latest["waiting_members"]),
                    _canonical_json(latest["training"]),
                ),
            )

    def _clear_projections(self) -> None:
        for table in (
            "checkpoint_members",
            "checkpoint_sample_ranges",
            "checkpoint_devices",
            "checkpoint_stats",
            "checkpoint_reorgs",
        ):
            self._connection.execute(f"DELETE FROM {table}")

    def _rebuild_projections(self, valid_rows: list[sqlite3.Row]) -> None:
        self._clear_projections()
        for row in valid_rows:
            snapshot = json.loads(row["payload"])
            self._insert_projections(row["checkpoint_id"], snapshot)

    def restore(self) -> RestoreResult:
        with self._lock:
            rows = self._read_rows()
            valid_rows: list[sqlite3.Row] = []
            valid_snapshots: list[dict[str, Any]] = []
            invalid_row: sqlite3.Row | None = None
            invalid_reason: str | None = None
            expected_version = 0
            expected_parent: str | None = None
            for row in rows:
                snapshot, reason = self._validate_row(
                    row,
                    expected_version,
                    expected_parent,
                )
                if reason is not None:
                    invalid_row = row
                    invalid_reason = reason
                    break
                assert snapshot is not None
                valid_rows.append(row)
                valid_snapshots.append(snapshot)
                expected_parent = row["checkpoint_id"]
                expected_version += 1

            fallback_used = False
            if invalid_row is not None:
                fallback_used = True
                self._connection.execute("BEGIN IMMEDIATE")
                try:
                    for row in rows[expected_version:]:
                        self._insert_audit(
                            row,
                            int(row["version"]) if row["version"] is not None else None,
                            "checkpoint rejected during restore",
                            {
                                "reason": invalid_reason
                                if row["checkpoint_id"] == invalid_row["checkpoint_id"]
                                else "descendant of rejected checkpoint",
                                "selected_version": expected_version - 1
                                if expected_version > 0
                                else None,
                            },
                        )
                    expired_ids = [row["checkpoint_id"] for row in rows[expected_version:]]
                    if expired_ids:
                        placeholders = ",".join("?" for _ in expired_ids)
                        self._connection.execute(
                            f"DELETE FROM checkpoints WHERE checkpoint_id IN ({placeholders})",
                            expired_ids,
                        )
                    self._rebuild_projections(valid_rows)
                    self._connection.execute("COMMIT")
                except Exception:
                    self._connection.execute("ROLLBACK")
                    raise
            elif valid_rows:
                self._rebuild_projections(valid_rows)

            if not valid_rows:
                self.latest_metadata = None
                return RestoreResult(
                    snapshot=None,
                    metadata=None,
                    fallback_used=fallback_used,
                    fallback_reason=invalid_reason,
                )

            row = valid_rows[-1]
            metadata = {
                "checkpoint_id": row["checkpoint_id"],
                "version": int(row["version"]),
                "event_index": int(row["event_index"]),
                "parent_checkpoint_id": row["parent_checkpoint_id"],
                "format_version": int(row["format_version"]),
                "checksum": row["checksum"],
                "payload_bytes": int(row["payload_bytes"]),
                "created_at": row["created_at"],
            }
            self.latest_metadata = metadata
            return RestoreResult(
                snapshot=valid_snapshots[-1],
                metadata=metadata,
                fallback_used=fallback_used,
                fallback_reason=invalid_reason,
            )

    def commit(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            version = int(snapshot["checkpoint_version"])
            expected_version = (
                0
                if self.latest_metadata is None
                else int(self.latest_metadata["version"]) + 1
            )
            if version != expected_version:
                raise BusinessError(
                    4001,
                    "checkpoint version is not the next expected version",
                    {"expected": expected_version, "actual": version},
                )
            payload = _canonical_json(snapshot)
            checksum = _checksum(payload)
            checkpoint_id = f"cp-{version:06d}-{checksum[:12]}"
            parent_id = (
                None
                if self.latest_metadata is None
                else self.latest_metadata["checkpoint_id"]
            )
            created_at = datetime.now(timezone.utc).isoformat()
            payload_bytes = len(payload.encode("utf-8"))
            self._maybe_crash("before_checkpoint_write")
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                self._connection.execute(
                    """
                    INSERT INTO checkpoints
                        (checkpoint_id, version, event_index, parent_checkpoint_id,
                         format_version, status, checksum, payload_bytes, payload,
                         created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        checkpoint_id,
                        version,
                        int(snapshot["event_index"]),
                        parent_id,
                        CHECKPOINT_FORMAT_VERSION,
                        "committed",
                        checksum,
                        payload_bytes,
                        payload,
                        created_at,
                    ),
                )
                self._insert_projections(checkpoint_id, snapshot)
                self._maybe_crash("checkpoint_before_commit")
                self._connection.execute("COMMIT")
            except BaseException:
                try:
                    self._connection.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            metadata = {
                "checkpoint_id": checkpoint_id,
                "version": version,
                "event_index": int(snapshot["event_index"]),
                "parent_checkpoint_id": parent_id,
                "format_version": CHECKPOINT_FORMAT_VERSION,
                "checksum": checksum,
                "payload_bytes": payload_bytes,
                "created_at": created_at,
            }
            self.latest_metadata = metadata
            self._maybe_crash("checkpoint_after_commit")
            return metadata

    def list_checkpoints(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._read_rows()
            result = []
            for row in rows:
                valid = (
                    _checksum(row["payload"]) == row["checksum"]
                    and len(row["payload"].encode("utf-8")) == int(row["payload_bytes"])
                    and row["status"] == "committed"
                )
                result.append(
                    {
                        "checkpoint_id": row["checkpoint_id"],
                        "version": int(row["version"]),
                        "event_index": int(row["event_index"]),
                        "parent_checkpoint_id": row["parent_checkpoint_id"],
                        "format_version": int(row["format_version"]),
                        "checksum": row["checksum"],
                        "payload_bytes": int(row["payload_bytes"]),
                        "created_at": row["created_at"],
                        "integrity_ok": valid,
                    }
                )
            return result

    def list_audit(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._connection.execute(
                """
                SELECT audit_id, detected_at, checkpoint_id, version, reason,
                       details_json
                FROM checkpoint_audit
                ORDER BY audit_id ASC
                """
            ).fetchall()
            return [
                {
                    "audit_id": int(row["audit_id"]),
                    "detected_at": row["detected_at"],
                    "checkpoint_id": row["checkpoint_id"],
                    "version": row["version"],
                    "reason": row["reason"],
                    "details": json.loads(row["details_json"]),
                }
                for row in rows
            ]

