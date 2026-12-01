#!/usr/bin/env python3
"""SQLite-backed session persistence and replay kernel."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence


BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "schema.sql"


class SessionNotFoundError(KeyError):
    """Raised when an operation targets an unknown session."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _command_json(command: Any) -> str:
    return json.dumps(
        command,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _decode_json(value: str) -> Any:
    return json.loads(value)


class PersistentSessionKernel:
    """Durable per-session queue, acknowledgement point and replay engine."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def initialize(self) -> None:
        schema = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._connect() as conn:
            conn.executescript(schema)
            self._ensure_column(
                conn, "sessions", "frozen_stream_index", "INTEGER"
            )
            self._ensure_column(
                conn,
                "session_snapshots",
                "frozen_stream_index",
                "INTEGER",
            )

    @staticmethod
    def _ensure_column(
        conn: sqlite3.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        columns = {
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} {definition}"
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            self.db_path,
            timeout=30.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = FULL")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    @staticmethod
    def _record_diagnostic_operation_tx(
        conn: sqlite3.Connection,
        session_id: str,
        action: str,
        source: str,
        reason: str | None = None,
    ) -> int:
        cursor_row = conn.execute(
            "SELECT value FROM runtime_state WHERE key = 'last_stream_index'"
        ).fetchone()
        after_stream_index = int(cursor_row["value"]) if cursor_row else -1
        now = utc_now()
        cursor = conn.execute(
            """
            INSERT INTO diagnostic_operations(
                after_stream_index, action, session_id, source, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                after_stream_index,
                action,
                session_id,
                source,
                reason,
                now,
            ),
        )
        return int(cursor.lastrowid)

    @staticmethod
    def _require_session(
        conn: sqlite3.Connection, session_id: str
    ) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if row is None:
            raise SessionNotFoundError(session_id)
        return row

    @staticmethod
    def _ensure_session(
        conn: sqlite3.Connection, session_id: str, device_id: str
    ) -> sqlite3.Row:
        now = utc_now()
        conn.execute(
            """
            INSERT INTO sessions(
                session_id, device_id, last_ack_seq, last_ingested_seq,
                connected, skipped_while_frozen, reconnect_count, updated_at
            ) VALUES (?, ?, 0, 0, 1, 0, 0, ?)
            ON CONFLICT(session_id) DO NOTHING
            """,
            (session_id, device_id, now),
        )
        row = conn.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        assert row is not None
        if row["device_id"] != device_id:
            raise ValueError(
                f"session {session_id!r} belongs to {row['device_id']!r}, "
                f"not {device_id!r}"
            )
        return row

    @staticmethod
    def _acknowledge_tx(
        conn: sqlite3.Connection, session_id: str, event_seq: int
    ) -> int:
        current = conn.execute(
            "SELECT last_ack_seq FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if current is None:
            raise SessionNotFoundError(session_id)
        new_ack = max(int(current["last_ack_seq"]), int(event_seq))
        now = utc_now()
        conn.execute(
            """
            UPDATE sessions
               SET last_ack_seq = ?, updated_at = ?
             WHERE session_id = ?
            """,
            (new_ack, now, session_id),
        )
        conn.execute(
            "DELETE FROM unacked_events WHERE session_id = ? AND event_seq <= ?",
            (session_id, new_ack),
        )
        return new_ack

    def _ingest_event_tx(
        self, conn: sqlite3.Connection, event: dict[str, Any]
    ) -> dict[str, Any]:
        session_id = str(event["session_id"])
        device_id = str(event["device_id"])
        event_seq = int(event["event_seq"])
        row = self._ensure_session(conn, session_id, device_id)

        if event_seq <= 0:
            raise ValueError("event_seq must be positive")

        conn.execute(
            """
            INSERT INTO event_catalog(
                stream_index, session_id, device_id, event_seq,
                event_type, command_json, ack_requested, cataloged_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(stream_index) DO NOTHING
            """,
            (
                int(event["stream_index"]),
                session_id,
                device_id,
                event_seq,
                str(event["event_type"]),
                _command_json(event.get("command", {})),
                1 if event.get("ack_requested", False) else 0,
                utc_now(),
            ),
        )
        conn.execute(
            """
            INSERT INTO runtime_state(key, value) VALUES ('last_stream_index', ?)
            ON CONFLICT(key) DO UPDATE SET value = CAST(
                MAX(
                    CAST(runtime_state.value AS INTEGER),
                    CAST(excluded.value AS INTEGER)
                ) AS TEXT
            )
            """,
            (str(int(event["stream_index"])),),
        )

        if not bool(row["connected"]):
            conn.execute(
                """
                UPDATE sessions
                   SET skipped_while_frozen = skipped_while_frozen + 1,
                       updated_at = ?
                 WHERE session_id = ?
                """,
                (utc_now(), session_id),
            )
            return {
                "session_id": session_id,
                "event_seq": event_seq,
                "status": "ignored_while_disconnected",
            }

        last_ack = int(row["last_ack_seq"])
        if event_seq <= last_ack:
            return {
                "session_id": session_id,
                "event_seq": event_seq,
                "status": "ignored_already_acknowledged",
            }

        now = utc_now()
        duplicate = conn.execute(
            """
            SELECT id FROM unacked_events
             WHERE session_id = ? AND event_seq = ?
             LIMIT 1
            """,
            (session_id, event_seq),
        ).fetchone()
        inserted = False
        if duplicate is None:
            position = conn.execute(
                """
                SELECT COALESCE(MAX(position), 0) + 1
                  FROM unacked_events
                 WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()[0]
            conn.execute(
                """
                INSERT INTO unacked_events(
                    session_id, event_seq, stream_index, device_id,
                    event_type, command_json, ack_requested, position,
                    replay_state, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    session_id,
                    event_seq,
                    int(event["stream_index"]),
                    device_id,
                    str(event["event_type"]),
                    _command_json(event.get("command", {})),
                    1 if event.get("ack_requested", False) else 0,
                    int(position),
                    now,
                ),
            )
            inserted = True

        conn.execute(
            """
            UPDATE sessions
               SET last_ingested_seq = MAX(last_ingested_seq, ?),
                   updated_at = ?
             WHERE session_id = ?
            """,
            (event_seq, now, session_id),
        )

        effective_ack = last_ack
        if event.get("ack_requested", False):
            effective_ack = self._acknowledge_tx(conn, session_id, event_seq)

        return {
            "session_id": session_id,
            "event_seq": event_seq,
            "status": "queued" if inserted else "duplicate_ignored",
            "acknowledged_through": effective_ack,
        }

    def ingest_event(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._transaction() as conn:
            return self._ingest_event_tx(conn, event)

    def acknowledge(self, session_id: str, event_seq: int) -> dict[str, Any]:
        with self._transaction() as conn:
            row = self._require_session(conn, session_id)
            if not bool(row["connected"]):
                raise ValueError(
                    "cannot acknowledge while session is disconnected; "
                    "acknowledgement point is frozen"
                )
            last_ingested = int(row["last_ingested_seq"])
            if event_seq > last_ingested:
                raise ValueError(
                    f"cannot acknowledge seq {event_seq}; "
                    f"last ingested seq is {last_ingested}"
                )
            new_ack = self._acknowledge_tx(conn, session_id, event_seq)
            return {
                "session_id": session_id,
                "acknowledged_through": new_ack,
                "queue": self._queue_rows(conn, session_id),
            }

    @staticmethod
    def _queue_rows(
        conn: sqlite3.Connection, session_id: str
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id, session_id, event_seq, stream_index, device_id,
                   event_type, command_json, ack_requested, position,
                   replay_state, inserted_at
              FROM unacked_events
             WHERE session_id = ?
             ORDER BY event_seq ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        queue: list[dict[str, Any]] = []
        for row in rows:
            queue.append(
                {
                    "row_id": row["id"],
                    "session_id": row["session_id"],
                    "event_seq": row["event_seq"],
                    "stream_index": row["stream_index"],
                    "device_id": row["device_id"],
                    "event_type": row["event_type"],
                    "command": _decode_json(row["command_json"]),
                    "ack_requested": bool(row["ack_requested"]),
                    "position": row["position"],
                    "replay_state": row["replay_state"],
                }
            )
        return queue

    def _disconnect_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        reason: str = "diagnostic_disconnect",
        frozen_stream_index: int | None = None,
    ) -> dict[str, Any]:
        row = self._require_session(conn, session_id)
        if not bool(row["connected"]):
            return {
                "session_id": session_id,
                "changed": False,
                "connected": False,
                "frozen_ack_seq": row["frozen_ack_seq"],
                "frozen_stream_index": row["frozen_stream_index"],
                "frozen_at": row["frozen_at"],
            }

        now = utc_now()
        frozen_ack = int(row["last_ack_seq"])
        if frozen_stream_index is None:
            cursor_row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = 'last_stream_index'"
            ).fetchone()
            frozen_stream_index = (
                int(cursor_row["value"]) if cursor_row is not None else -1
            )
        conn.execute(
            """
            UPDATE sessions
               SET connected = 0,
                   frozen_ack_seq = ?,
                   frozen_stream_index = ?,
                   frozen_at = ?,
                   skipped_while_frozen = 0,
                   updated_at = ?
             WHERE session_id = ?
            """,
            (frozen_ack, int(frozen_stream_index), now, now, session_id),
        )
        conn.execute(
            """
            INSERT INTO session_snapshots(
                session_id, frozen_ack_seq, frozen_stream_index, frozen_at,
                skipped_after_freeze, reason, created_at
            ) VALUES (?, ?, ?, ?, 0, ?, ?)
            """,
            (
                session_id,
                frozen_ack,
                int(frozen_stream_index),
                now,
                reason,
                now,
            ),
        )
        return {
            "session_id": session_id,
            "changed": True,
            "connected": False,
            "frozen_ack_seq": frozen_ack,
            "frozen_stream_index": int(frozen_stream_index),
            "frozen_at": now,
        }

    def disconnect(
        self, session_id: str, reason: str = "diagnostic_disconnect"
    ) -> dict[str, Any]:
        with self._transaction() as conn:
            result = self._disconnect_tx(conn, session_id, reason)
            if result["changed"]:
                result["diagnostic_id"] = self._record_diagnostic_operation_tx(
                    conn,
                    session_id,
                    "disconnect",
                    source="diagnostic_api",
                    reason=reason,
                )
            return result

    @staticmethod
    def _persisted_order_anomalies(
        rows: Sequence[sqlite3.Row],
    ) -> tuple[list[dict[str, Any]], list[sqlite3.Row]]:
        anomalies: list[dict[str, Any]] = []
        canonical_rows: dict[int, sqlite3.Row] = {}
        sequence_order: list[int] = []
        for row in rows:
            seq = int(row["event_seq"])
            if seq not in canonical_rows:
                canonical_rows[seq] = row
                sequence_order.append(seq)
                continue

            existing = canonical_rows[seq]
            if int(row["id"]) < int(existing["id"]):
                kept_row = row
                dropped_row = existing
                canonical_rows[seq] = row
            else:
                kept_row = existing
                dropped_row = row
            anomalies.append(
                {
                    "event_seq": seq,
                    "anomaly_type": "DUPLICATE_EVENT_SEQ",
                    "detail": {
                        "kept_row_id": kept_row["id"],
                        "dropped_row_id": dropped_row["id"],
                        "dropped_position": dropped_row["position"],
                    },
                }
            )

        unique_rows = [canonical_rows[seq] for seq in sequence_order]
        for previous, current in zip(unique_rows, unique_rows[1:]):
            if int(previous["event_seq"]) > int(current["event_seq"]):
                anomalies.append(
                    {
                        "event_seq": int(current["event_seq"]),
                        "anomaly_type": "OUT_OF_ORDER_EVENT_SEQ",
                        "detail": {
                            "previous_event_seq": int(previous["event_seq"]),
                            "current_position": current["position"],
                            "previous_position": previous["position"],
                        },
                    }
                )
        return anomalies, unique_rows

    def _repair_queue_tx(
        self, conn: sqlite3.Connection, session_id: str
    ) -> dict[str, Any]:
        session_row = self._require_session(conn, session_id)
        last_ack = int(session_row["last_ack_seq"])
        rows = conn.execute(
            """
            SELECT * FROM unacked_events
             WHERE session_id = ?
             ORDER BY position ASC, id ASC
            """,
            (session_id,),
        ).fetchall()
        anomalies, unique_rows = self._persisted_order_anomalies(rows)

        kept_ids = {int(row["id"]) for row in unique_rows}
        dropped_ids = [int(row["id"]) for row in rows if int(row["id"]) not in kept_ids]
        for row_id in dropped_ids:
            conn.execute("DELETE FROM unacked_events WHERE id = ?", (row_id,))

        live_rows: list[sqlite3.Row] = []
        for row in unique_rows:
            if int(row["event_seq"]) <= last_ack:
                anomalies.append(
                    {
                        "event_seq": int(row["event_seq"]),
                        "anomaly_type": "STALE_ACKED_EVENT",
                        "detail": {
                            "row_id": row["id"],
                            "position": row["position"],
                            "last_ack_seq": last_ack,
                        },
                    }
                )
                conn.execute(
                    "DELETE FROM unacked_events WHERE id = ?", (row["id"],)
                )
            else:
                live_rows.append(row)

        sorted_rows = sorted(
            live_rows, key=lambda row: (int(row["event_seq"]), int(row["id"]))
        )
        for position, row in enumerate(sorted_rows, start=1):
            if int(row["position"]) != position:
                conn.execute(
                    "UPDATE unacked_events SET position = ? WHERE id = ?",
                    (position, row["id"]),
                )

        return {
            "anomalies": anomalies,
            "deduplicated_count": len(dropped_ids),
            "rows": sorted_rows,
            "order_check": "REPAIRED" if anomalies else "PASS",
        }

    def _catch_up_events_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        frozen_stream_index: int | None,
        through_stream_index: int | None,
    ) -> list[int]:
        """Re-deliver bus events that arrived while the subscriber was frozen.

        These rows live in event_catalog, not in the unacknowledged queue, until
        reconnect. They are inserted exactly once and become part of the normal
        ordered replay queue.
        """

        if frozen_stream_index is None:
            return []
        if through_stream_index is None:
            cursor_row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = 'last_stream_index'"
            ).fetchone()
            through_stream_index = (
                int(cursor_row["value"]) if cursor_row is not None else -1
            )
        if through_stream_index <= frozen_stream_index:
            return []

        session_row = self._require_session(conn, session_id)
        last_ack = int(session_row["last_ack_seq"])
        existing_sequences = {
            int(row["event_seq"])
            for row in conn.execute(
                """
                SELECT event_seq FROM unacked_events
                 WHERE session_id = ?
                """,
                (session_id,),
            ).fetchall()
        }
        max_position = int(
            conn.execute(
                """
                SELECT COALESCE(MAX(position), 0)
                  FROM unacked_events
                 WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()[0]
        )
        catalog_rows = conn.execute(
            """
            SELECT * FROM event_catalog
             WHERE session_id = ?
               AND stream_index > ?
               AND stream_index <= ?
             ORDER BY stream_index ASC, event_seq ASC
            """,
            (session_id, frozen_stream_index, through_stream_index),
        ).fetchall()

        inserted_sequences: list[int] = []
        now = utc_now()
        highest_seq = int(session_row["last_ingested_seq"])
        for catalog_row in catalog_rows:
            event_seq = int(catalog_row["event_seq"])
            if event_seq <= last_ack or event_seq in existing_sequences:
                continue
            max_position += 1
            conn.execute(
                """
                INSERT INTO unacked_events(
                    session_id, event_seq, stream_index, device_id,
                    event_type, command_json, ack_requested, position,
                    replay_state, inserted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    session_id,
                    event_seq,
                    int(catalog_row["stream_index"]),
                    catalog_row["device_id"],
                    catalog_row["event_type"],
                    catalog_row["command_json"],
                    int(catalog_row["ack_requested"]),
                    max_position,
                    now,
                ),
            )
            existing_sequences.add(event_seq)
            inserted_sequences.append(event_seq)
            highest_seq = max(highest_seq, event_seq)

        if inserted_sequences:
            conn.execute(
                """
                UPDATE sessions
                   SET last_ingested_seq = ?, updated_at = ?
                 WHERE session_id = ?
                """,
                (highest_seq, now, session_id),
            )
        return inserted_sequences

    def _reconnect_tx(
        self,
        conn: sqlite3.Connection,
        session_id: str,
        through_stream_index: int | None = None,
    ) -> dict[str, Any]:
        row = self._require_session(conn, session_id)
        if bool(row["connected"]):
            return {
                "session_id": session_id,
                "changed": False,
                "already_connected": True,
                "replay_sequence": [],
                "replay_count": 0,
                "deduplicated_count": 0,
                "order_check": "NOT_APPLICABLE",
            }

        now = utc_now()
        caught_up_sequences = self._catch_up_events_tx(
            conn,
            session_id,
            (
                int(row["frozen_stream_index"])
                if row["frozen_stream_index"] is not None
                else None
            ),
            through_stream_index,
        )
        repaired = self._repair_queue_tx(conn, session_id)
        last_ack = int(row["last_ack_seq"])
        frozen_point = (
            int(row["frozen_ack_seq"])
            if row["frozen_ack_seq"] is not None
            else last_ack
        )

        replay_rows = [
            event_row
            for event_row in repaired["rows"]
            if int(event_row["event_seq"]) > last_ack
            and int(event_row["replay_state"]) == 0
        ]
        replay_rows.sort(key=lambda event_row: int(event_row["event_seq"]))
        replay_sequence = [int(event_row["event_seq"]) for event_row in replay_rows]

        for event_row in replay_rows:
            conn.execute(
                "UPDATE unacked_events SET replay_state = 1 WHERE id = ?",
                (event_row["id"],),
            )

        attempt_no = int(row["reconnect_count"]) + 1
        conn.execute(
            """
            UPDATE session_snapshots
               SET skipped_after_freeze = ?
             WHERE snapshot_id = (
                 SELECT snapshot_id
                   FROM session_snapshots
                  WHERE session_id = ?
                  ORDER BY snapshot_id DESC
                  LIMIT 1
             )
            """,
            (int(row["skipped_while_frozen"]), session_id),
        )
        for anomaly in repaired["anomalies"]:
            if anomaly["detail"].get("kept_row_id") is None:
                anomaly["detail"]["kept_row_id"] = next(
                    (
                        int(event_row["id"])
                        for event_row in repaired["rows"]
                        if int(event_row["event_seq"])
                        == int(anomaly["event_seq"])
                    ),
                    None,
                )

        conn.execute(
            """
            UPDATE sessions
               SET connected = 1,
                   reconnect_count = ?,
                   updated_at = ?
             WHERE session_id = ?
            """,
            (attempt_no, now, session_id),
        )
        cursor = conn.execute(
            """
            INSERT INTO recovery_episodes(
                session_id, attempt_no, recovery_point, frozen_point,
                replay_sequence_json, replay_count, deduplicated_count,
                order_check, anomalies_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session_id,
                attempt_no,
                last_ack,
                frozen_point,
                json.dumps(replay_sequence, separators=(",", ":")),
                len(replay_sequence),
                repaired["deduplicated_count"],
                repaired["order_check"],
                json.dumps(repaired["anomalies"], ensure_ascii=False, sort_keys=True),
                now,
            ),
        )
        episode_id = int(cursor.lastrowid)
        for anomaly in repaired["anomalies"]:
            conn.execute(
                """
                INSERT INTO recovery_anomalies(
                    episode_id, session_id, event_seq, anomaly_type,
                    detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    episode_id,
                    session_id,
                    int(anomaly["event_seq"]),
                    anomaly["anomaly_type"],
                    json.dumps(
                        anomaly["detail"],
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                    now,
                ),
            )

        return {
            "session_id": session_id,
            "changed": True,
            "already_connected": False,
            "episode_id": episode_id,
            "attempt_no": attempt_no,
            "connected": True,
            "recovery_point": last_ack,
            "frozen_point": frozen_point,
            "replay_sequence": replay_sequence,
            "replay_count": len(replay_sequence),
            "deduplicated_count": repaired["deduplicated_count"],
            "order_check": repaired["order_check"],
            "anomalies": repaired["anomalies"],
            "caught_up_sequences": caught_up_sequences,
            "caught_up_count": len(caught_up_sequences),
            "pending_queue": self._queue_rows(conn, session_id),
        }

    def reconnect(self, session_id: str) -> dict[str, Any]:
        with self._transaction() as conn:
            result = self._reconnect_tx(conn, session_id)
            if result["changed"]:
                result["diagnostic_id"] = self._record_diagnostic_operation_tx(
                    conn,
                    session_id,
                    "reconnect",
                    source="diagnostic_api",
                )
            return result

    def get_diagnostic_operations(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM diagnostic_operations
                 ORDER BY diagnostic_id ASC
                """
            ).fetchall()
        return [
            {
                "diagnostic_id": row["diagnostic_id"],
                "after_stream_index": row["after_stream_index"],
                "action": row["action"],
                "session_id": row["session_id"],
                "source": row["source"],
                "reason": row["reason"],
                "created_at": row["created_at"],
                # Applied after stream operations at the same stream index.
                "op_seq": 1_000_000 + int(row["diagnostic_id"]),
            }
            for row in rows
        ]

    def process_stream_step(
        self,
        stream: dict[str, Any],
        stream_index: int,
        crash_after_commit: bool = False,
    ) -> dict[str, Any]:
        events = stream["events"]
        if stream_index < 0 or stream_index >= len(events):
            raise IndexError(stream_index)
        event = events[stream_index]
        if int(event["stream_index"]) != stream_index:
            raise ValueError("event stream_index values must be contiguous")

        operations = [
            op
            for op in stream.get("operations", [])
            if int(op["after_stream_index"]) == stream_index
        ]
        operations.sort(key=lambda op: int(op["op_seq"]))

        with self._transaction() as conn:
            ingest_result = self._ingest_event_tx(conn, event)
            operation_results: list[dict[str, Any]] = []
            now = utc_now()
            for op in operations:
                session_id = str(op["session_id"])
                action = str(op["action"])
                operation_key = f"{stream_index}:{int(op['op_seq'])}:{action}:{session_id}"
                already = conn.execute(
                    "SELECT 1 FROM applied_operations WHERE operation_key = ?",
                    (operation_key,),
                ).fetchone()
                if already is not None:
                    operation_results.append(
                        {
                            "operation_key": operation_key,
                            "status": "already_applied",
                        }
                    )
                    continue
                if action == "disconnect":
                    result = self._disconnect_tx(
                        conn,
                        session_id,
                        reason="stream_injected_disconnect",
                        frozen_stream_index=stream_index,
                    )
                elif action == "reconnect":
                    result = self._reconnect_tx(
                        conn,
                        session_id,
                        through_stream_index=stream_index,
                    )
                else:
                    raise ValueError(f"unknown operation action: {action!r}")
                conn.execute(
                    """
                    INSERT INTO applied_operations(
                        operation_key, stream_index, action, session_id, applied_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (operation_key, stream_index, action, session_id, now),
                )
                result["operation_key"] = operation_key
                operation_results.append(result)
            conn.execute(
                """
                INSERT INTO runtime_state(key, value) VALUES ('last_stream_index', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(stream_index),),
            )

        if crash_after_commit:
            os._exit(137)
        return {
            "stream_index": stream_index,
            "ingest": ingest_result,
            "operations": operation_results,
        }

    def last_stream_index(self) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value FROM runtime_state WHERE key = 'last_stream_index'"
            ).fetchone()
        return int(row["value"]) if row is not None else -1

    def advance_stream(
        self,
        stream: dict[str, Any],
        until_index: int | None = None,
        crash_at_index: int | None = None,
        delay_ms: int = 0,
        progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> int:
        events = stream["events"]
        last_index = len(events) - 1
        target = last_index if until_index is None else min(until_index, last_index)
        start = self.last_stream_index() + 1
        if start > target:
            return self.last_stream_index()
        for index in range(start, target + 1):
            result = self.process_stream_step(
                stream,
                index,
                crash_after_commit=(index == crash_at_index),
            )
            if progress is not None:
                progress(result)
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)
        return self.last_stream_index()

    def get_session(self, session_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._require_session(conn, session_id)
            snapshot = conn.execute(
                """
                SELECT snapshot_id, frozen_ack_seq, frozen_stream_index, frozen_at,
                       skipped_after_freeze, reason, created_at
                  FROM session_snapshots
                 WHERE session_id = ?
                 ORDER BY snapshot_id DESC
                 LIMIT 1
                """,
                (session_id,),
            ).fetchone()
            queue = self._queue_rows(conn, session_id)
            episodes = self._episode_rows(conn, session_id)
        return {
            "session_id": row["session_id"],
            "device_id": row["device_id"],
            "connected": bool(row["connected"]),
            "last_ack_seq": int(row["last_ack_seq"]),
            "recovery_point": int(row["last_ack_seq"]),
            "last_ingested_seq": int(row["last_ingested_seq"]),
            "frozen_ack_seq": row["frozen_ack_seq"],
            "frozen_stream_index": row["frozen_stream_index"],
            "frozen_at": row["frozen_at"],
            "skipped_while_frozen": int(row["skipped_while_frozen"]),
            "reconnect_count": int(row["reconnect_count"]),
            "updated_at": row["updated_at"],
            "latest_snapshot": dict(snapshot) if snapshot is not None else None,
            "pending_queue": queue,
            "pending_event_count": len(queue),
            "episodes": episodes,
        }

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT session_id FROM sessions ORDER BY session_id"
            ).fetchall()
        return [self.get_session(row["session_id"]) for row in rows]

    @staticmethod
    def _episode_rows(
        conn: sqlite3.Connection, session_id: str
    ) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT * FROM recovery_episodes
             WHERE session_id = ?
             ORDER BY attempt_no ASC
            """,
            (session_id,),
        ).fetchall()
        episodes: list[dict[str, Any]] = []
        for row in rows:
            anomalies = conn.execute(
                """
                SELECT event_seq, anomaly_type, detail_json
                  FROM recovery_anomalies
                 WHERE episode_id = ?
                 ORDER BY anomaly_id ASC
                """,
                (row["episode_id"],),
            ).fetchall()
            episodes.append(
                {
                    "episode_id": row["episode_id"],
                    "attempt_no": row["attempt_no"],
                    "recovery_point": row["recovery_point"],
                    "frozen_point": row["frozen_point"],
                    "replay_sequence": _decode_json(row["replay_sequence_json"]),
                    "replay_count": row["replay_count"],
                    "deduplicated_count": row["deduplicated_count"],
                    "order_check": row["order_check"],
                    "event_anomalies": [
                        {
                            "event_seq": anomaly["event_seq"],
                            "anomaly_type": anomaly["anomaly_type"],
                            "detail": _decode_json(anomaly["detail_json"]),
                        }
                        for anomaly in anomalies
                    ],
                    "created_at": row["created_at"],
                }
            )
        return episodes

    def get_queue(self, session_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = self._require_session(conn, session_id)
            queue = self._queue_rows(conn, session_id)
        return {
            "session_id": session_id,
            "connected": bool(row["connected"]),
            "last_ack_seq": int(row["last_ack_seq"]),
            "recovery_point": int(row["last_ack_seq"]),
            "frozen_ack_seq": row["frozen_ack_seq"],
            "frozen_stream_index": row["frozen_stream_index"],
            "frozen_at": row["frozen_at"],
            "pending_event_count": len(queue),
            "pending_queue": queue,
        }

    def recovery_plan(self) -> list[dict[str, Any]]:
        """Read every session's durable replay start and pending events."""

        plans: list[dict[str, Any]] = []
        for session in self.list_sessions():
            queued_sequences = [
                int(item["event_seq"])
                for item in session["pending_queue"]
            ]
            replay_pending_sequences = [
                int(item["event_seq"])
                for item in session["pending_queue"]
                if int(item["event_seq"]) > int(session["last_ack_seq"])
                and int(item["replay_state"]) == 0
            ]
            plans.append(
                {
                    "session_id": session["session_id"],
                    "connected": session["connected"],
                    "recovery_point": int(session["last_ack_seq"]),
                    "replay_from": int(session["last_ack_seq"]) + 1,
                    "queued_sequences": queued_sequences,
                    "replay_pending_sequences": replay_pending_sequences,
                    "frozen_point": session["frozen_ack_seq"],
                    "frozen_stream_index": session["frozen_stream_index"],
                    "frozen_at": session["frozen_at"],
                }
            )
        return plans

    def recover_sessions(self) -> dict[str, Any]:
        """Load durable state and reconnect sessions frozen before a restart."""

        before = self.recovery_plan()
        reconnects: list[dict[str, Any]] = []
        for plan in before:
            if not plan["connected"]:
                reconnects.append(self.reconnect(plan["session_id"]))
        return {
            "before": before,
            "reconnects": reconnects,
            "after": self.recovery_plan(),
        }

    def inject_queue_corruption(
        self,
        session_id: str,
        duplicate_seq: int | None = None,
        reverse: bool = False,
        force_resend: bool = False,
    ) -> dict[str, Any]:
        """Inject duplicate/out-of-order rows to exercise reconnect repair."""

        with self._transaction() as conn:
            self._require_session(conn, session_id)
            rows = conn.execute(
                """
                SELECT * FROM unacked_events
                 WHERE session_id = ?
                 ORDER BY event_seq ASC, id ASC
                """,
                (session_id,),
            ).fetchall()
            if not rows:
                raise ValueError("session has no unacknowledged events to corrupt")

            inserted_duplicate_id: int | None = None
            if duplicate_seq is not None:
                source = next(
                    (
                        row
                        for row in rows
                        if int(row["event_seq"]) == int(duplicate_seq)
                    ),
                    None,
                )
                if source is None:
                    raise ValueError(
                        f"event_seq {duplicate_seq} is not in the unacked queue"
                    )
                cursor = conn.execute(
                    """
                    INSERT INTO unacked_events(
                        session_id, event_seq, stream_index, device_id,
                        event_type, command_json, ack_requested, position,
                        replay_state, inserted_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source["session_id"],
                        source["event_seq"],
                        source["stream_index"],
                        source["device_id"],
                        source["event_type"],
                        source["command_json"],
                        source["ack_requested"],
                        int(
                            conn.execute(
                                """
                                SELECT COALESCE(MAX(position), 0) + 1
                                  FROM unacked_events
                                 WHERE session_id = ?
                                """,
                                (session_id,),
                            ).fetchone()[0]
                        ),
                        source["replay_state"],
                        utc_now(),
                    ),
                )
                inserted_duplicate_id = int(cursor.lastrowid)

            if reverse and len(rows) >= 2:
                ordered = conn.execute(
                    """
                    SELECT id FROM unacked_events
                     WHERE session_id = ?
                     ORDER BY position ASC, id ASC
                    """,
                    (session_id,),
                ).fetchall()
                for position, row in enumerate(reversed(ordered), start=1):
                    conn.execute(
                        "UPDATE unacked_events SET position = ? WHERE id = ?",
                        (position, row["id"]),
                    )

            if force_resend:
                conn.execute(
                    "UPDATE unacked_events SET replay_state = 0 WHERE session_id = ?",
                    (session_id,),
                )

            queue = self._queue_rows(conn, session_id)
        return {
            "session_id": session_id,
            "inserted_duplicate_row_id": inserted_duplicate_id,
            "reversed_positions": reverse,
            "force_resend": force_resend,
            "pending_queue": queue,
        }

    def reset_runtime(self) -> None:
        with self._transaction() as conn:
            conn.execute("DELETE FROM recovery_anomalies")
            conn.execute("DELETE FROM recovery_episodes")
            conn.execute("DELETE FROM session_snapshots")
            conn.execute("DELETE FROM unacked_events")
            conn.execute("DELETE FROM event_catalog")
            conn.execute("DELETE FROM applied_operations")
            conn.execute("DELETE FROM diagnostic_operations")
            conn.execute("DELETE FROM sessions")
            conn.execute("DELETE FROM runtime_state")


def delete_database_files(db_path: str | Path) -> None:
    path = Path(db_path).expanduser().resolve()
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


def parse_command(value: str) -> Any:
    """Small helper used by diagnostics/CLI tests."""

    return json.loads(value)
