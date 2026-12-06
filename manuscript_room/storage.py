from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .engine import SessionRun


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _epoch_to_iso(epoch: float) -> str:
    moment = datetime.fromtimestamp(epoch, tz=timezone.utc)
    if moment.microsecond:
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


class SnapshotStore:
    """SQLite-backed versioned session snapshots.

    A session has exactly one current snapshot pointer.  Saving a materially
    different result inserts a complete new snapshot and switches the pointer
    inside one transaction; all older snapshot rows remain queryable.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._create_schema()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _create_schema(self) -> None:
        with self.connection:
            self.connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS session_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    trajectory_version INTEGER NOT NULL,
                    content_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE(session_id, trajectory_version)
                );

                CREATE TABLE IF NOT EXISTS session_current (
                    session_id TEXT PRIMARY KEY,
                    snapshot_id TEXT NOT NULL,
                    FOREIGN KEY(snapshot_id)
                        REFERENCES session_snapshots(snapshot_id)
                );

                CREATE TABLE IF NOT EXISTS session_topic_distribution (
                    snapshot_id TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    raw_score REAL NOT NULL,
                    normalized_score REAL NOT NULL,
                    PRIMARY KEY(snapshot_id, topic),
                    FOREIGN KEY(snapshot_id)
                        REFERENCES session_snapshots(snapshot_id)
                );

                CREATE TABLE IF NOT EXISTS recommendation_entries (
                    snapshot_id TEXT NOT NULL,
                    version_id TEXT NOT NULL,
                    rank INTEGER NOT NULL,
                    recommendation_score REAL NOT NULL,
                    topic_interest_score REAL NOT NULL,
                    similarity_score REAL NOT NULL,
                    interest_contribution REAL NOT NULL,
                    similarity_contribution REAL NOT NULL,
                    rank_basis_json TEXT NOT NULL,
                    version_interest_json TEXT NOT NULL,
                    PRIMARY KEY(snapshot_id, version_id),
                    FOREIGN KEY(snapshot_id)
                        REFERENCES session_snapshots(snapshot_id)
                );

                CREATE INDEX IF NOT EXISTS idx_snapshots_session_version
                    ON session_snapshots(session_id, trajectory_version);
                CREATE INDEX IF NOT EXISTS idx_recommendation_rank
                    ON recommendation_entries(snapshot_id, rank);
                """
            )

    def _current_row(self, session_id: str) -> sqlite3.Row | None:
        return self.connection.execute(
            """
            SELECT s.snapshot_id, s.session_id, s.trajectory_version,
                   s.content_hash, s.created_at, s.payload_json
              FROM session_current AS c
              JOIN session_snapshots AS s
                ON s.snapshot_id = c.snapshot_id
             WHERE c.session_id = ?
            """,
            (session_id,),
        ).fetchone()

    def save_snapshot(
        self,
        run: SessionRun,
        *,
        created_at: str | None = None,
        requested_trajectory_version: int | None = None,
    ) -> dict[str, Any]:
        payload = run.snapshot_payload()
        content_hash = hashlib.sha256(
            _canonical_json(payload).encode("utf-8")
        ).hexdigest()
        timestamp = created_at or _epoch_to_iso(run.final_time)

        with self.connection:
            current = self._current_row(run.session_id)
            if current is not None and current["content_hash"] == content_hash:
                return {
                    "status": "reused_current",
                    "session_id": run.session_id,
                    "trajectory_version": int(current["trajectory_version"]),
                    "snapshot_id": current["snapshot_id"],
                    "content_hash": content_hash,
                    "previous_trajectory_version": int(
                        current["trajectory_version"]
                    ),
                    "replaced": False,
                    "old_snapshot_preserved": True,
                }

            max_version = int(
                self.connection.execute(
                    """
                    SELECT COALESCE(MAX(trajectory_version), 0)
                      FROM session_snapshots
                     WHERE session_id = ?
                    """,
                    (run.session_id,),
                ).fetchone()[0]
            )
            if (
                requested_trajectory_version is not None
                and requested_trajectory_version > 0
            ):
                existing = self.connection.execute(
                    """
                    SELECT content_hash FROM session_snapshots
                     WHERE session_id = ? AND trajectory_version = ?
                    """,
                    (run.session_id, requested_trajectory_version),
                ).fetchone()
                if existing is not None and existing["content_hash"] != content_hash:
                    raise ValueError(
                        "requested trajectory_version already contains "
                        "different content"
                    )
                if existing is not None:
                    self.connection.execute(
                        """
                        INSERT INTO session_current(session_id, snapshot_id)
                        VALUES (?, ?)
                        ON CONFLICT(session_id)
                        DO UPDATE SET snapshot_id = excluded.snapshot_id
                        """,
                        (
                            run.session_id,
                            f"{run.session_id}:v{requested_trajectory_version}",
                        ),
                    )
                    return {
                        "status": "reused_requested_version_and_switched_current",
                        "session_id": run.session_id,
                        "trajectory_version": int(
                            requested_trajectory_version
                        ),
                        "snapshot_id": f"{run.session_id}:v{requested_trajectory_version}",
                        "content_hash": content_hash,
                        "previous_trajectory_version": (
                            int(current["trajectory_version"])
                            if current is not None
                            else None
                        ),
                        "previous_snapshot_id": (
                            current["snapshot_id"]
                            if current is not None
                            else None
                        ),
                        "replaced": current is not None,
                        "old_snapshot_preserved": current is not None,
                    }
                next_version = requested_trajectory_version
            else:
                next_version = max_version + 1

            snapshot_id = f"{run.session_id}:v{int(next_version)}"
            payload_json = _canonical_json(payload)
            self.connection.execute(
                """
                INSERT INTO session_snapshots
                    (snapshot_id, session_id, trajectory_version,
                     content_hash, created_at, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    run.session_id,
                    int(next_version),
                    content_hash,
                    timestamp,
                    payload_json,
                ),
            )
            for topic, raw_score in run.topic_scores.items():
                self.connection.execute(
                    """
                    INSERT INTO session_topic_distribution
                        (snapshot_id, topic, raw_score, normalized_score)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        topic,
                        float(raw_score),
                        float(run.distribution.get(topic, 0.0)),
                    ),
                )
            for entry in run.recommendations:
                self.connection.execute(
                    """
                    INSERT INTO recommendation_entries
                        (snapshot_id, version_id, rank,
                         recommendation_score, topic_interest_score,
                         similarity_score, interest_contribution,
                         similarity_contribution, rank_basis_json,
                         version_interest_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id,
                        entry["version_id"],
                        int(entry["rank"]),
                        float(entry["recommendation_score"]),
                        float(entry["topic_interest_score"]),
                        float(entry["similarity_score"]),
                        float(entry["interest_contribution"]),
                        float(entry["similarity_contribution"]),
                        _canonical_json(entry["rank_basis"]),
                        _canonical_json(entry["version_interest"]),
                    ),
                )
            self.connection.execute(
                """
                INSERT INTO session_current(session_id, snapshot_id)
                VALUES (?, ?)
                ON CONFLICT(session_id)
                DO UPDATE SET snapshot_id = excluded.snapshot_id
                """,
                (run.session_id, snapshot_id),
            )

            previous_version = (
                int(current["trajectory_version"]) if current is not None else None
            )
            previous_snapshot_id = (
                current["snapshot_id"] if current is not None else None
            )
            return {
                "status": (
                    "inserted_first"
                    if current is None
                    else "inserted_new_version_and_switched_current"
                ),
                "session_id": run.session_id,
                "trajectory_version": int(next_version),
                "snapshot_id": snapshot_id,
                "content_hash": content_hash,
                "previous_trajectory_version": previous_version,
                "previous_snapshot_id": previous_snapshot_id,
                "replaced": current is not None,
                "old_snapshot_preserved": previous_snapshot_id is not None,
            }

    def load_snapshot(
        self, session_id: str, trajectory_version: int
    ) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT * FROM session_snapshots
             WHERE session_id = ? AND trajectory_version = ?
            """,
            (session_id, int(trajectory_version)),
        ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "session_id": row["session_id"],
            "trajectory_version": int(row["trajectory_version"]),
            "content_hash": row["content_hash"],
            "created_at": row["created_at"],
            "payload": json.loads(row["payload_json"]),
        }

    def load_current(self, session_id: str) -> dict[str, Any] | None:
        row = self._current_row(session_id)
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "session_id": row["session_id"],
            "trajectory_version": int(row["trajectory_version"]),
            "content_hash": row["content_hash"],
            "created_at": row["created_at"],
            "payload": json.loads(row["payload_json"]),
        }

    def list_versions(self, session_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT snapshot_id, trajectory_version, content_hash, created_at
              FROM session_snapshots
             WHERE session_id = ?
             ORDER BY trajectory_version
            """,
            (session_id,),
        ).fetchall()
        return [
            {
                "snapshot_id": row["snapshot_id"],
                "trajectory_version": int(row["trajectory_version"]),
                "content_hash": row["content_hash"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def stats(self) -> dict[str, Any]:
        snapshot_count = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM session_snapshots"
            ).fetchone()[0]
        )
        current_count = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM session_current"
            ).fetchone()[0]
        )
        recommendation_count = int(
            self.connection.execute(
                "SELECT COUNT(*) FROM recommendation_entries"
            ).fetchone()[0]
        )
        return {
            "path": str(self.path),
            "snapshot_count": snapshot_count,
            "current_session_count": current_count,
            "persisted_recommendation_count": recommendation_count,
            "transaction_policy": (
                "完整快照插入、明细写入和 current 指针切换在同一事务中；"
                "旧 trajectory_version 保留"
            ),
        }
