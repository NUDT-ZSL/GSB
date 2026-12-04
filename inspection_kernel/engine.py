"""State adjudication engine backed by transactional SQLite checkpoints."""

from __future__ import annotations

import sqlite3
from typing import Any

from .models import Bundle, Device, Timeline, TimelineEvent
from .storage import Storage, canonical_json


class KernelError(Exception):
    pass


class Kernel:
    def __init__(self, storage: Storage, bundle: Bundle, timeline: Timeline) -> None:
        self.storage = storage
        self.bundle = bundle
        self.timeline = timeline

    @classmethod
    def create_fresh(
        cls,
        storage: Storage,
        bundle: Bundle,
        timeline: Timeline,
    ) -> "Kernel":
        if storage.row("SELECT 1 FROM run_state WHERE singleton = 1"):
            raise KernelError("run_state already initialized")
        with storage.transaction() as conn:
            for device in bundle.devices.values():
                conn.execute(
                    """
                    INSERT INTO devices
                    (device_key, name, retention_seconds, resend_delay_seconds, terminal_ids_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        device.device_key,
                        device.name,
                        device.retention_seconds,
                        device.resend_delay_seconds,
                        canonical_json(list(device.terminal_ids)),
                    ),
                )
            for image in bundle.images:
                key = image.get("device_key")
                version = image.get("version")
                if not isinstance(key, str) or not isinstance(version, int):
                    continue
                conn.execute(
                    """
                    INSERT OR IGNORE INTO inspection_images
                    (device_key, version, image_id, captured_at, storage_uri, sha256, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        version,
                        str(image.get("image_id", "")),
                        image.get("captured_at"),
                        image.get("storage_uri"),
                        image.get("sha256"),
                        canonical_json(image),
                    ),
                )
            for rejection in timeline.rejections:
                conn.execute(
                    """
                    INSERT INTO input_rejections
                    (stream, source_index, record_id, code, reason, raw_record)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rejection["stream"],
                        rejection["source_index"],
                        rejection.get("record_id"),
                        rejection["code"],
                        rejection["reason"],
                        rejection["raw_record"],
                    ),
                )
            conn.execute(
                """
                INSERT INTO run_state
                (singleton, status, seed, max_state_version, input_fingerprint, timeline_digest,
                 processed_event_seq, processed_message_seq, processed_logical_time,
                 total_events, total_messages)
                VALUES (1, 'fresh', ?, ?, ?, ?, 0, 0, NULL, ?, ?)
                """,
                (
                    bundle.seed,
                    bundle.max_state_version,
                    bundle.fingerprint,
                    timeline.digest,
                    len(timeline.events),
                    timeline.message_count,
                ),
            )
        return cls(storage, bundle, timeline)

    @classmethod
    def resume(cls, storage: Storage, bundle: Bundle, timeline: Timeline) -> "Kernel":
        state = storage.row("SELECT * FROM run_state WHERE singleton = 1")
        if state is None:
            raise KernelError("database has no run_state")
        if state["input_fingerprint"] != bundle.fingerprint:
            raise KernelError("input fingerprint differs from persisted run")
        if state["timeline_digest"] != timeline.digest:
            raise KernelError("timeline digest differs from persisted run")
        if state["seed"] != bundle.seed or state["max_state_version"] != bundle.max_state_version:
            raise KernelError("seed or version limit differs from persisted run")
        kernel = cls(storage, bundle, timeline)
        kernel._verify_checkpoint_prefix()
        return kernel

    def _verify_checkpoint_prefix(self) -> None:
        state = self._run_state()
        processed = int(state["processed_event_seq"])
        for event_seq in range(1, processed + 1):
            row = self.storage.row(
                "SELECT event_seq FROM processed_events WHERE event_seq = ?",
                (event_seq,),
            )
            if row is None:
                raise KernelError(f"checkpoint gap at event_seq {event_seq}")

    def process(self, *, interrupt_after: int | None = None) -> dict[str, Any]:
        state = self._run_state()
        if state["status"] == "complete":
            return self._result("complete", None, None, 0)
        if interrupt_after is not None and interrupt_after < 0:
            raise KernelError("interrupt_after must be non-negative")

        checkpoint = int(state["processed_event_seq"])
        if interrupt_after is not None and interrupt_after < checkpoint:
            raise KernelError("interrupt_after precedes persisted checkpoint")

        with self.storage.transaction() as conn:
            conn.execute("UPDATE run_state SET status = 'running' WHERE singleton = 1")

        total_events = len(self.timeline.events)
        if checkpoint >= total_events:
            with self.storage.transaction() as conn:
                conn.execute("UPDATE run_state SET status = 'complete' WHERE singleton = 1")
            return self._result("complete", checkpoint, None, 0)

        if interrupt_after == 0:
            with self.storage.transaction() as conn:
                conn.execute("UPDATE run_state SET status = 'interrupted' WHERE singleton = 1")
            next_event = self.timeline.event_by_seq.get(1)
            return self._result(
                "interrupted",
                checkpoint,
                next_event.logical_time if next_event else None,
                0,
            )

        processed_this_run = 0
        resumed_after = state["processed_logical_time"]
        first_unprocessed = checkpoint + 1
        next_logical_time = (
            self.timeline.event_by_seq[first_unprocessed].logical_time
            if first_unprocessed in self.timeline.event_by_seq
            else None
        )

        for event_seq in range(first_unprocessed, total_events + 1):
            event = self.timeline.event_by_seq[event_seq]
            previous = self.timeline.event_by_seq.get(event_seq - 1)
            following = self.timeline.event_by_seq.get(event_seq + 1)
            starts_group = previous is None or previous.logical_time != event.logical_time
            ends_group = following is None or following.logical_time != event.logical_time

            with self.storage.transaction() as conn:
                if starts_group:
                    self._expire_at(conn, event.logical_time, inclusive=False)
                self._handle_event(conn, event)
                processed_this_run += 1

                if ends_group:
                    self._expire_at(conn, event.logical_time, inclusive=True)

                after_cutoff = (
                    interrupt_after is not None and event_seq >= interrupt_after
                )
                if after_cutoff and event_seq < total_events:
                    new_status = "interrupted"
                elif event_seq == total_events:
                    new_status = "complete"
                else:
                    new_status = "running"
                self._advance_checkpoint(conn, event, new_status)

            if after_cutoff and event_seq < total_events:
                return self._result(
                    "interrupted",
                    resumed_after,
                    self.timeline.event_by_seq.get(event_seq + 1).logical_time
                    if self.timeline.event_by_seq.get(event_seq + 1)
                    else None,
                    processed_this_run,
                )

        return self._result("complete", resumed_after, next_logical_time, processed_this_run)

    def _run_state(self) -> sqlite3.Row:
        state = self.storage.row("SELECT * FROM run_state WHERE singleton = 1")
        if state is None:
            raise KernelError("database has no run_state")
        return state

    def _advance_checkpoint(
        self,
        conn: sqlite3.Connection,
        event: TimelineEvent,
        status: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO processed_events
            (event_seq, kind, record_id, logical_time, message_seq, device_key, version)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.event_seq,
                event.kind,
                event.record_id,
                event.logical_time,
                event.message_seq,
                event.device_key,
                event.version,
            ),
        )
        conn.execute(
            """
            UPDATE run_state
            SET status = ?,
                processed_event_seq = ?,
                processed_message_seq = ?,
                processed_logical_time = ?
            WHERE singleton = 1
            """,
            (
                status,
                event.event_seq,
                event.message_seq or self._run_state()["processed_message_seq"],
                event.logical_time,
            ),
        )

    def _handle_event(self, conn: sqlite3.Connection, event: TimelineEvent) -> None:
        if event.kind == "ack":
            self._handle_ack(conn, event)
        else:
            self._handle_message(conn, event)

    def _record_delivery(self, conn: sqlite3.Connection, event: TimelineEvent) -> None:
        existing = conn.execute(
            """
            SELECT * FROM dedup_versions WHERE device_key = ? AND version = ?
            """,
            (event.device_key, event.version),
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO dedup_versions
                (device_key, version, first_message_seq, first_logical_time, target_terminal,
                 delivery_count, last_message_seq, last_logical_time, last_target_terminal)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (
                    event.device_key,
                    event.version,
                    event.message_seq,
                    event.logical_time,
                    event.target_terminal,
                    event.message_seq,
                    event.logical_time,
                    event.target_terminal,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE dedup_versions
                SET delivery_count = delivery_count + 1,
                    last_message_seq = ?,
                    last_logical_time = ?,
                    last_target_terminal = ?
                WHERE device_key = ? AND version = ?
                """,
                (
                    event.message_seq,
                    event.logical_time,
                    event.target_terminal,
                    event.device_key,
                    event.version,
                ),
            )

    def _handle_message(self, conn: sqlite3.Connection, event: TimelineEvent) -> None:
        self._record_delivery(conn, event)
        device = self.bundle.devices[event.device_key]
        assert event.produced_at is not None
        assert event.message_seq is not None
        candidate_window_end = event.produced_at + device.retention_seconds
        current = conn.execute(
            "SELECT * FROM device_state WHERE device_key = ?",
            (event.device_key,),
        ).fetchone()

        reason = self._suppression_reason(event, candidate_window_end, current)
        if reason is not None:
            current_version = current["visible_version"] if current else None
            current_message_seq = current["message_seq"] if current else None
            window_end = current["window_end"] if current else candidate_window_end
            details = {
                "produced_at": event.produced_at,
                "candidate_window_end": candidate_window_end,
                "current_version": current_version,
                "current_message_seq": current_message_seq,
                "trigger_window_end": window_end,
                "target_terminal": event.target_terminal,
            }
            conn.execute(
                """
                INSERT INTO suppressions
                (device_key, message_seq, event_seq, logical_time, version, produced_at,
                 current_version, current_message_seq, window_end, candidate_window_end,
                 reason, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.device_key,
                    event.message_seq,
                    event.event_seq,
                    event.logical_time,
                    event.version,
                    event.produced_at,
                    current_version,
                    current_message_seq,
                    window_end,
                    candidate_window_end,
                    reason,
                    canonical_json(details),
                ),
            )
            self._write_ledger(
                conn,
                device_key=event.device_key,
                action="SUPPRESSED",
                logical_time=event.logical_time,
                event_seq=event.event_seq,
                message_seq=event.message_seq,
                version=event.version,
                target_terminal=event.target_terminal,
                reason=reason,
                details=details,
            )
            return

        old_version = current["visible_version"] if current else None
        old_message_seq = current["message_seq"] if current else None
        details = {
            "produced_at": event.produced_at,
            "window_end": candidate_window_end,
            "target_terminal": event.target_terminal,
            "superseded_version": old_version,
            "superseded_message_seq": old_message_seq,
        }
        self._write_ledger(
            conn,
            device_key=event.device_key,
            action="VISIBLE",
            logical_time=event.logical_time,
            event_seq=event.event_seq,
            message_seq=event.message_seq,
            version=event.version,
            target_terminal=event.target_terminal,
            reason="NEWER_VERSION_INSIDE_RETENTION_WINDOW",
            details=details,
        )

        if old_version is not None:
            conn.execute(
                """
                UPDATE state_history
                SET status = 'history'
                WHERE device_key = ? AND version = ? AND status = 'current'
                """,
                (event.device_key, old_version),
            )
            self._revoke_pending(
                conn,
                device_key=event.device_key,
                max_version=event.version,
                reason="SUPERSEDED_BY_HIGHER_VERSION",
                logical_time=event.logical_time,
                event_seq=event.event_seq,
            )

        conn.execute(
            """
            INSERT INTO state_history
            (device_key, version, produced_at, visible_logical_time, message_seq,
             target_terminal, payload_json, window_end, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'current')
            ON CONFLICT (device_key, version) DO UPDATE SET
                produced_at = excluded.produced_at,
                visible_logical_time = excluded.visible_logical_time,
                message_seq = excluded.message_seq,
                target_terminal = excluded.target_terminal,
                payload_json = excluded.payload_json,
                window_end = excluded.window_end,
                status = 'current'
            """,
            (
                event.device_key,
                event.version,
                event.produced_at,
                event.logical_time,
                event.message_seq,
                event.target_terminal,
                canonical_json(event.payload),
                candidate_window_end,
            ),
        )
        conn.execute(
            """
            INSERT INTO device_state
            (device_key, visible_version, produced_at, visible_logical_time, message_seq,
             target_terminal, payload_json, window_end, window_active, updated_logical_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT (device_key) DO UPDATE SET
                visible_version = excluded.visible_version,
                produced_at = excluded.produced_at,
                visible_logical_time = excluded.visible_logical_time,
                message_seq = excluded.message_seq,
                target_terminal = excluded.target_terminal,
                payload_json = excluded.payload_json,
                window_end = excluded.window_end,
                window_active = 1,
                updated_logical_time = excluded.updated_logical_time
            """,
            (
                event.device_key,
                event.version,
                event.produced_at,
                event.logical_time,
                event.message_seq,
                event.target_terminal,
                canonical_json(event.payload),
                candidate_window_end,
                event.logical_time,
            ),
        )

        acked = conn.execute(
            """
            SELECT 1 FROM ack_events
            WHERE device_key = ? AND version = ? AND terminal_id = ?
              AND confirmed_at <= ?
            LIMIT 1
            """,
            (
                event.device_key,
                event.version,
                event.target_terminal,
                event.logical_time,
            ),
        ).fetchone()
        if acked is None:
            self._create_resend(conn, event, device, candidate_window_end)

    def _suppression_reason(
        self,
        event: TimelineEvent,
        candidate_window_end: int,
        current: sqlite3.Row | None,
    ) -> str | None:
        assert event.produced_at is not None
        if current is None:
            if candidate_window_end < event.logical_time:
                return "RETENTION_WINDOW_EXPIRED"
            return None
        if event.version < current["visible_version"]:
            return "VERSION_OLDER_THAN_VISIBLE"
        if event.version == current["visible_version"]:
            if event.logical_time == current["visible_logical_time"]:
                return "DUPLICATE_SAME_LOGICAL_TIME"
            return "DUPLICATE_VERSION"
        if event.produced_at < current["produced_at"]:
            return "PRODUCED_BEFORE_VISIBLE"
        if candidate_window_end < event.logical_time:
            return "RETENTION_WINDOW_EXPIRED"
        return None

    def _create_resend(
        self,
        conn: sqlite3.Connection,
        event: TimelineEvent,
        device: Device,
        window_end: int,
    ) -> None:
        assert event.message_seq is not None
        earliest = event.logical_time + device.resend_delay_seconds
        if earliest > window_end:
            earliest = window_end
        remaining = max(0, window_end - event.logical_time)
        details = {
            "earliest_send_at": earliest,
            "window_end": window_end,
            "remaining_seconds_at_creation": remaining,
        }
        existing = conn.execute(
            """
            SELECT resend_id FROM resend_entries
            WHERE device_key = ? AND version = ? AND target_terminal = ?
            """,
            (event.device_key, event.version, event.target_terminal),
        ).fetchone()
        if existing is not None:
            return
        cursor = conn.execute(
            """
            INSERT INTO resend_entries
            (device_key, version, target_terminal, message_seq, created_logical_time,
             earliest_send_at, window_end, initial_remaining_seconds, status, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                event.device_key,
                event.version,
                event.target_terminal,
                event.message_seq,
                event.logical_time,
                earliest,
                window_end,
                remaining,
                canonical_json(details),
            ),
        )
        resend_id = cursor.lastrowid
        self._write_ledger(
            conn,
            device_key=event.device_key,
            action="RESEND",
            logical_time=event.logical_time,
            event_seq=event.event_seq,
            message_seq=event.message_seq,
            version=event.version,
            target_terminal=event.target_terminal,
            resend_id=resend_id,
            reason="VISIBLE_STATE_NOT_ACKNOWLEDGED",
            details=details,
        )

    def _handle_ack(self, conn: sqlite3.Connection, event: TimelineEvent) -> None:
        assert event.confirmed_at is not None
        current_seq = conn.execute(
            """
            SELECT message_seq FROM state_history
            WHERE device_key = ? AND version = ?
            LIMIT 1
            """,
            (event.device_key, event.version),
        ).fetchone()
        if current_seq:
            message_seq = current_seq["message_seq"]
        else:
            dedup_seq = conn.execute(
                """
                SELECT last_message_seq FROM dedup_versions
                WHERE device_key = ? AND version = ?
                """,
                (event.device_key, event.version),
            ).fetchone()
            message_seq = dedup_seq["last_message_seq"] if dedup_seq else None
        conn.execute(
            """
            INSERT INTO ack_events
            (device_key, version, terminal_id, confirmed_at, logical_time, event_seq, message_seq)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.device_key,
                event.version,
                event.terminal_id,
                event.confirmed_at,
                event.logical_time,
                event.event_seq,
                message_seq,
            ),
        )
        pending = conn.execute(
            """
            SELECT * FROM resend_entries
            WHERE device_key = ? AND version = ? AND target_terminal = ?
              AND status = 'pending'
            ORDER BY resend_id
            """,
            (event.device_key, event.version, event.terminal_id),
        ).fetchall()
        if not pending:
            self._write_ledger(
                conn,
                device_key=event.device_key,
                action="ACKNOWLEDGED",
                logical_time=event.logical_time,
                event_seq=event.event_seq,
                message_seq=message_seq,
                version=event.version,
                target_terminal=event.terminal_id,
                reason="NO_PENDING_RESEND",
                details={
                    "confirmed_at": event.confirmed_at,
                    "terminal_id": event.terminal_id,
                },
            )
            return
        for entry in pending:
            conn.execute(
                """
                UPDATE resend_entries
                SET status = 'acknowledged',
                    closed_logical_time = ?,
                    closed_event_seq = ?,
                    close_reason = 'TERMINAL_ACKNOWLEDGED'
                WHERE resend_id = ?
                """,
                (event.logical_time, event.event_seq, entry["resend_id"]),
            )
            details = {
                "confirmed_at": event.confirmed_at,
                "terminal_id": event.terminal_id,
                "resend_id": entry["resend_id"],
            }
            self._write_ledger(
                conn,
                device_key=event.device_key,
                action="ACKNOWLEDGED",
                logical_time=event.logical_time,
                event_seq=event.event_seq,
                message_seq=message_seq or entry["message_seq"],
                version=event.version,
                target_terminal=event.terminal_id,
                resend_id=entry["resend_id"],
                reason="RESEND_CANCELLED",
                details=details,
            )

    def _revoke_pending(
        self,
        conn: sqlite3.Connection,
        *,
        device_key: str,
        max_version: int,
        reason: str,
        logical_time: int,
        event_seq: int | None,
    ) -> None:
        pending = conn.execute(
            """
            SELECT * FROM resend_entries
            WHERE device_key = ? AND version < ? AND status = 'pending'
            ORDER BY resend_id
            """,
            (device_key, max_version),
        ).fetchall()
        for entry in pending:
            conn.execute(
                """
                UPDATE resend_entries
                SET status = 'revoked',
                    closed_logical_time = ?,
                    closed_event_seq = ?,
                    close_reason = ?
                WHERE resend_id = ?
                """,
                (logical_time, event_seq, reason, entry["resend_id"]),
            )
            details = {
                "resend_id": entry["resend_id"],
                "revoked_version": entry["version"],
                "target_terminal": entry["target_terminal"],
                "replacement_max_version": max_version,
            }
            self._write_ledger(
                conn,
                device_key=device_key,
                action="REVOKED",
                logical_time=logical_time,
                event_seq=event_seq,
                message_seq=entry["message_seq"],
                version=entry["version"],
                target_terminal=entry["target_terminal"],
                resend_id=entry["resend_id"],
                reason=reason,
                details=details,
            )

    def _expire_at(
        self,
        conn: sqlite3.Connection,
        now: int,
        *,
        inclusive: bool,
    ) -> None:
        operator = "<=" if inclusive else "<"
        pending = conn.execute(
            f"""
            SELECT * FROM resend_entries
            WHERE status = 'pending' AND window_end {operator} ?
            ORDER BY resend_id
            """,
            (now,),
        ).fetchall()
        for entry in pending:
            conn.execute(
                """
                UPDATE resend_entries
                SET status = 'expired',
                    closed_logical_time = ?,
                    closed_event_seq = NULL,
                    close_reason = 'RESEND_WINDOW_EXPIRED'
                WHERE resend_id = ?
                """,
                (now, entry["resend_id"]),
            )
            details = {
                "resend_id": entry["resend_id"],
                "window_end": entry["window_end"],
                "target_terminal": entry["target_terminal"],
            }
            self._write_ledger(
                conn,
                device_key=entry["device_key"],
                action="REVOKED",
                logical_time=now,
                event_seq=None,
                message_seq=entry["message_seq"],
                version=entry["version"],
                target_terminal=entry["target_terminal"],
                resend_id=entry["resend_id"],
                reason="RESEND_WINDOW_EXPIRED",
                details=details,
            )

        conn.execute(
            f"""
            UPDATE device_state
            SET window_active = 0
            WHERE window_end {operator} ?
            """,
            (now,),
        )

        history = conn.execute(
            f"""
            SELECT * FROM state_history
            WHERE status = 'history' AND window_end {operator} ?
            ORDER BY device_key, message_seq
            """,
            (now,),
        ).fetchall()
        if not history:
            return

        by_device: dict[str, list[sqlite3.Row]] = {}
        for row in history:
            by_device.setdefault(row["device_key"], []).append(row)
        for device_key, rows in sorted(by_device.items()):
            versions = sorted(row["version"] for row in rows)
            sequences = [row["message_seq"] for row in rows]
            boundary_rows = conn.execute(
                """
                SELECT version, window_end FROM resend_entries
                WHERE device_key = ? AND status = 'pending'
                ORDER BY version, resend_id
                """,
                (device_key,),
            ).fetchall()
            resendable_versions = [row["version"] for row in boundary_rows]
            boundary_version = max(resendable_versions) if resendable_versions else None
            boundary_window = None
            if boundary_version is not None:
                matching = [
                    row["window_end"]
                    for row in boundary_rows
                    if row["version"] == boundary_version
                ]
                boundary_window = max(matching) if matching else None
            current = conn.execute(
                "SELECT * FROM device_state WHERE device_key = ?",
                (device_key,),
            ).fetchone()
            retained_version = current["visible_version"] if current else None
            retained_seq = current["message_seq"] if current else None
            expiration_time = max(row["window_end"] for row in rows)
            details = {
                "archived_versions": versions,
                "archived_message_seqs": sequences,
                "retained_version": retained_version,
                "retained_message_seq": retained_seq,
                "resendable_versions": resendable_versions,
                "resendable_max_version": boundary_version,
                "resendable_window_end": boundary_window,
            }
            conn.execute(
                """
                INSERT INTO archives
                (device_key, version_min, version_max, versions_json, message_seq_min,
                 message_seq_max, archived_at, expiration_time, retained_version,
                 retained_message_seq, resendable_max_version, resendable_window_end,
                 resendable_versions_json, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    device_key,
                    min(versions),
                    max(versions),
                    canonical_json(versions),
                    min(sequences),
                    max(sequences),
                    now,
                    expiration_time,
                    retained_version,
                    retained_seq,
                    boundary_version,
                    boundary_window,
                    canonical_json(resendable_versions),
                    canonical_json(details),
                ),
            )
            for archived_row in rows:
                conn.execute(
                    """
                    DELETE FROM state_history
                    WHERE device_key = ? AND version = ? AND message_seq = ?
                      AND status = 'history'
                    """,
                    (
                        device_key,
                        archived_row["version"],
                        archived_row["message_seq"],
                    ),
                )
            self._write_ledger(
                conn,
                device_key=device_key,
                action="ARCHIVED",
                logical_time=now,
                event_seq=None,
                message_seq=max(sequences),
                version=max(versions),
                target_terminal=None,
                reason="RETENTION_WINDOW_EXPIRED",
                details=details,
            )

    def _write_ledger(
        self,
        conn: sqlite3.Connection,
        *,
        device_key: str,
        action: str,
        logical_time: int,
        event_seq: int | None,
        message_seq: int | None,
        version: int | None,
        target_terminal: str | None,
        reason: str,
        details: dict[str, Any],
        resend_id: int | None = None,
    ) -> None:
        conn.execute(
            """
            INSERT INTO ledger
            (device_key, action, logical_time, event_seq, message_seq, version,
             target_terminal, resend_id, reason, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                device_key,
                action,
                logical_time,
                event_seq,
                message_seq,
                version,
                target_terminal,
                resend_id,
                reason,
                canonical_json(details),
            ),
        )

    def _result(
        self,
        status: str,
        resumed_after_logical_time: int | None,
        next_logical_time: int | None,
        processed_this_run: int,
    ) -> dict[str, Any]:
        state = self._run_state()
        counts = {}
        for row in self.storage.rows(
            "SELECT action, COUNT(*) AS count FROM ledger GROUP BY action ORDER BY action"
        ):
            counts[row["action"]] = row["count"]
        return {
            "ok": True,
            "status": status,
            "checkpoint": {
                "processed_event_seq": state["processed_event_seq"],
                "processed_message_seq": state["processed_message_seq"],
                "processed_logical_time": state["processed_logical_time"],
                "total_events": state["total_events"],
                "total_messages": state["total_messages"],
            },
            "processing": {
                "processed_this_run": processed_this_run,
                "resumed_after_logical_time": resumed_after_logical_time,
                "next_logical_time": next_logical_time if status != "complete" else None,
            },
            "timeline": {
                "digest": self.timeline.digest,
                "accepted_events": len(self.timeline.events),
                "accepted_messages": self.timeline.message_count,
                "rejections": len(self.timeline.rejections),
            },
            "ledger_counts": counts,
        }

