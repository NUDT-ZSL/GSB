"""SQLite persistence for event-to-cluster mappings and traceback indexes."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .models import Cluster, Event


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_time REAL NOT NULL,
    arrival_seq INTEGER NOT NULL,
    node_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clusters (
    cluster_id TEXT PRIMARY KEY,
    window_index INTEGER NOT NULL,
    origin_cluster_id TEXT NOT NULL,
    start_time REAL NOT NULL,
    end_time REAL NOT NULL,
    member_count INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS event_cluster_map (
    event_id TEXT PRIMARY KEY,
    cluster_id TEXT NOT NULL REFERENCES clusters(cluster_id),
    window_index INTEGER NOT NULL,
    mapped_order INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_index (
    cluster_id TEXT NOT NULL REFERENCES clusters(cluster_id),
    arrival_seq INTEGER NOT NULL,
    event_id TEXT NOT NULL REFERENCES events(event_id),
    PRIMARY KEY (cluster_id, arrival_seq, event_id)
);

CREATE INDEX IF NOT EXISTS idx_trace_cluster_arrival
    ON trace_index(cluster_id, arrival_seq);

CREATE UNIQUE INDEX IF NOT EXISTS idx_trace_event
    ON trace_index(event_id);

CREATE TABLE IF NOT EXISTS split_records (
    split_id TEXT PRIMARY KEY,
    origin_cluster_id TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS late_events (
    event_id TEXT PRIMARY KEY,
    window_index INTEGER NOT NULL,
    payload TEXT NOT NULL
);
"""


class SQLiteStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def reset(self) -> None:
        for table in (
            "late_events",
            "split_records",
            "trace_index",
            "event_cluster_map",
            "clusters",
            "events",
            "meta",
        ):
            self.connection.execute(f"DELETE FROM {table}")
        self.connection.commit()

    def persist(
        self,
        events: Iterable[Event],
        clusters: Iterable[Cluster],
        *,
        meta: dict[str, Any],
        late_records: Iterable[dict[str, Any]] = (),
        split_records: Iterable[dict[str, Any]] = (),
    ) -> None:
        event_list = list(events)
        cluster_list = list(clusters)
        self.reset()
        cursor = self.connection.cursor()
        for event in event_list:
            cursor.execute(
                """
                INSERT INTO events(event_id, event_time, arrival_seq, node_id, event_type, payload)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.event_time,
                    event.arrival_seq,
                    event.node_id,
                    event.event_type,
                    json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True),
                ),
            )

        mapped_order = 0
        for cluster in cluster_list:
            aggregate = cluster.aggregate
            cursor.execute(
                """
                INSERT INTO clusters(
                    cluster_id, window_index, origin_cluster_id,
                    start_time, end_time, member_count, payload
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cluster.cluster_id,
                    cluster.window_index,
                    cluster.origin_cluster_id or cluster.cluster_id,
                    aggregate["start_time"],
                    aggregate["end_time"],
                    len(cluster.members),
                    json.dumps(cluster.to_dict(), ensure_ascii=False, sort_keys=True),
                ),
            )
            for event in sorted(
                cluster.members, key=lambda item: (item.arrival_seq, item.event_id)
            ):
                mapped_order += 1
                cursor.execute(
                    """
                    INSERT INTO event_cluster_map(
                        event_id, cluster_id, window_index, mapped_order
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (event.event_id, cluster.cluster_id, cluster.window_index, mapped_order),
                )
                cursor.execute(
                    """
                    INSERT INTO trace_index(cluster_id, arrival_seq, event_id)
                    VALUES (?, ?, ?)
                    """,
                    (cluster.cluster_id, event.arrival_seq, event.event_id),
                )

        for meta_key, meta_value in sorted(meta.items()):
            cursor.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?)",
                (meta_key, json.dumps(meta_value, ensure_ascii=False, sort_keys=True)),
            )

        for index, record in enumerate(sorted(split_records, key=lambda item: item.get("split_group_index", 0))):
            split_id = f"SPLIT-{index + 1:04d}"
            cursor.execute(
                """
                INSERT INTO split_records(split_id, origin_cluster_id, cluster_id, payload)
                VALUES (?, ?, ?, ?)
                """,
                (
                    split_id,
                    record.get("origin_cluster_id", ""),
                    record.get("cluster_id", ""),
                    json.dumps(record, ensure_ascii=False, sort_keys=True),
                ),
            )

        for record in late_records:
            cursor.execute(
                """
                INSERT INTO late_events(event_id, window_index, payload)
                VALUES (?, ?, ?)
                """,
                (
                    record["event_id"],
                    record["window_index"],
                    json.dumps(record, ensure_ascii=False, sort_keys=True),
                ),
            )
        self.connection.commit()

    def meta(self) -> dict[str, Any]:
        rows = self.connection.execute("SELECT key, value FROM meta ORDER BY key").fetchall()
        return {row["key"]: json.loads(row["value"]) for row in rows}

    def traceback(self, cluster_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT e.payload
              FROM trace_index t
              JOIN events e ON e.event_id = t.event_id
             WHERE t.cluster_id = ?
             ORDER BY t.arrival_seq, t.event_id
            """,
            (cluster_id,),
        ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def cluster_payload(self, cluster_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT payload FROM clusters WHERE cluster_id = ?", (cluster_id,)
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def all_cluster_ids(self) -> list[str]:
        rows = self.connection.execute("SELECT cluster_id FROM clusters ORDER BY cluster_id").fetchall()
        return [row["cluster_id"] for row in rows]

    def mapping(self, event_id: str) -> str | None:
        row = self.connection.execute(
            "SELECT cluster_id FROM event_cluster_map WHERE event_id = ?", (event_id,)
        ).fetchone()
        return row["cluster_id"] if row else None

    def coverage_report(self) -> dict[str, Any]:
        event_count = self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        mapping_count = self.connection.execute(
            "SELECT COUNT(*) FROM event_cluster_map"
        ).fetchone()[0]
        trace_count = self.connection.execute("SELECT COUNT(*) FROM trace_index").fetchone()[0]
        missing = [
            row["event_id"]
            for row in self.connection.execute(
                """
                SELECT event_id FROM events
                EXCEPT
                SELECT event_id FROM event_cluster_map
                ORDER BY event_id
                """
            )
        ]
        extra = [
            row["event_id"]
            for row in self.connection.execute(
                """
                SELECT event_id FROM event_cluster_map
                EXCEPT
                SELECT event_id FROM events
                ORDER BY event_id
                """
            )
        ]
        cluster_member_mismatch = []
        cluster_total = 0
        for row in self.connection.execute(
            """
            SELECT cluster_id, member_count, payload FROM clusters ORDER BY cluster_id
            """
        ):
            payload = json.loads(row["payload"])
            mapped = self.connection.execute(
                "SELECT COUNT(*) FROM event_cluster_map WHERE cluster_id = ?",
                (row["cluster_id"],),
            ).fetchone()[0]
            traced = self.connection.execute(
                "SELECT COUNT(*) FROM trace_index WHERE cluster_id = ?",
                (row["cluster_id"],),
            ).fetchone()[0]
            cluster_total += mapped
            expected = len(payload.get("member_event_ids", []))
            if mapped != row["member_count"] or traced != expected or mapped != expected:
                cluster_member_mismatch.append(
                    {
                        "cluster_id": row["cluster_id"],
                        "member_count": row["member_count"],
                        "payload_member_count": expected,
                        "mapped": mapped,
                        "traced": traced,
                    }
                )
        complete = (
            event_count == mapping_count == trace_count == cluster_total
            and not missing
            and not extra
            and not cluster_member_mismatch
        )
        return {
            "event_count": event_count,
            "mapping_count": mapping_count,
            "trace_count": trace_count,
            "cluster_member_total": cluster_total,
            "missing_event_ids": missing,
            "extra_event_ids": extra,
            "cluster_member_mismatches": cluster_member_mismatch,
            "complete": complete,
        }

    def reverse_cluster(self, cluster_id: str) -> dict[str, Any] | None:
        payload = self.cluster_payload(cluster_id)
        if payload is None:
            return None
        start, end = payload["aggregate"]["start_time"], payload["aggregate"]["end_time"]
        return {
            "cluster_id": cluster_id,
            "window_index": payload["window_index"],
            "start_time": start,
            "end_time": end,
            "member_count": payload["member_count"],
            "raw_events_by_arrival": self.traceback(cluster_id),
        }
