from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from .util import json_loads


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applied_batches (
    batch_id TEXT PRIMARY KEY,
    sequence_no INTEGER NOT NULL UNIQUE,
    signature TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS survey_partitions (
    table_name TEXT NOT NULL,
    community INTEGER NOT NULL,
    time_start TEXT NOT NULL,
    time_end TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    last_batch_id TEXT,
    PRIMARY KEY (table_name, community, time_start, time_end)
);

CREATE TABLE IF NOT EXISTS survey_records (
    record_id TEXT PRIMARY KEY,
    table_name TEXT NOT NULL,
    community INTEGER NOT NULL,
    age_group TEXT NOT NULL,
    submit_batch TEXT NOT NULL,
    submit_time TEXT NOT NULL,
    partition_time_start TEXT NOT NULL,
    partition_time_end TEXT NOT NULL,
    score REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_survey_records_partition
ON survey_records (table_name, community, partition_time_start, partition_time_end);

CREATE INDEX IF NOT EXISTS idx_survey_records_group
ON survey_records (community, age_group, submit_batch);

CREATE TABLE IF NOT EXISTS cache_entries (
    cache_key TEXT PRIMARY KEY,
    query_fingerprint TEXT NOT NULL,
    node_path TEXT NOT NULL,
    scan_node_path TEXT NOT NULL,
    table_name TEXT NOT NULL,
    partition_predicate_json TEXT NOT NULL,
    aggregate_keys_json TEXT NOT NULL,
    aggregate_spec_json TEXT NOT NULL,
    output_columns_json TEXT NOT NULL,
    table_version_vector_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    materialized_batch_id TEXT,
    invalidated_batch_id TEXT,
    created_order INTEGER NOT NULL,
    last_access_order INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_entries_fingerprint
ON cache_entries (query_fingerprint, last_access_order DESC);

CREATE TABLE IF NOT EXISTS cache_dependencies (
    cache_key TEXT NOT NULL,
    table_name TEXT NOT NULL,
    community INTEGER NOT NULL,
    time_start TEXT NOT NULL,
    time_end TEXT NOT NULL,
    version_at_materialization INTEGER NOT NULL,
    PRIMARY KEY (cache_key, table_name, community, time_start, time_end),
    FOREIGN KEY (cache_key) REFERENCES cache_entries(cache_key) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_cache_dependencies_partition
ON cache_dependencies (table_name, community, time_start, time_end, version_at_materialization);

CREATE TABLE IF NOT EXISTS cache_invalidations (
    invalidation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    batch_sequence INTEGER NOT NULL,
    cache_key TEXT NOT NULL,
    node_path TEXT NOT NULL,
    table_name TEXT NOT NULL,
    community INTEGER NOT NULL,
    time_start TEXT NOT NULL,
    time_end TEXT NOT NULL,
    version_before INTEGER NOT NULL,
    version_after INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_invalidations_batch
ON cache_invalidations (batch_id, invalidation_id);
"""


class Storage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.connection
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def get_meta(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: Any) -> None:
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.connection.commit()

    def next_order(self, name: str = "cache_order") -> int:
        current = int(self.get_meta(name) or "0") + 1
        self.set_meta(name, current)
        return current

    def applied_batches(self) -> list[sqlite3.Row]:
        return list(
            self.connection.execute(
                "SELECT batch_id, sequence_no, signature, applied_at "
                "FROM applied_batches ORDER BY sequence_no"
            ).fetchall()
        )

    def applied_batch_ids(self) -> set[str]:
        return {
            str(row["batch_id"])
            for row in self.connection.execute(
                "SELECT batch_id FROM applied_batches"
            ).fetchall()
        }

    def max_applied_sequence(self) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(sequence_no), 0) AS value FROM applied_batches"
        ).fetchone()
        return int(row["value"])

    def partition_versions(self, table_name: str | None = None) -> dict[tuple[str, int, str, str], int]:
        if table_name is None:
            rows = self.connection.execute(
                "SELECT table_name, community, time_start, time_end, version "
                "FROM survey_partitions ORDER BY table_name, community, time_start, time_end"
            ).fetchall()
        else:
            rows = self.connection.execute(
                "SELECT table_name, community, time_start, time_end, version "
                "FROM survey_partitions WHERE table_name = ? "
                "ORDER BY community, time_start, time_end",
                (table_name,),
            ).fetchall()
        return {
            (
                str(row["table_name"]),
                int(row["community"]),
                str(row["time_start"]),
                str(row["time_end"]),
            ): int(row["version"])
            for row in rows
        }

    def partitions_for_predicate(
        self, table_name: str, communities: Sequence[int], time_start: str, time_end: str
    ) -> list[sqlite3.Row]:
        if not communities:
            return []
        placeholders = ",".join("?" for _ in communities)
        query = (
            "SELECT table_name, community, time_start, time_end, version, last_batch_id "
            "FROM survey_partitions WHERE table_name = ? "
            f"AND community IN ({placeholders}) "
            "AND time_start < ? AND time_end > ? "
            "ORDER BY community, time_start, time_end"
        )
        params = [table_name, *communities, time_end, time_start]
        return list(self.connection.execute(query, params).fetchall())

    def partition_version(
        self, table_name: str, community: int, time_start: str, time_end: str
    ) -> int:
        row = self.connection.execute(
            "SELECT version FROM survey_partitions "
            "WHERE table_name=? AND community=? AND time_start=? AND time_end=?",
            (table_name, community, time_start, time_end),
        ).fetchone()
        return 0 if row is None else int(row["version"])

    def get_or_create_partition(
        self, table_name: str, community: int, time_start: str, time_end: str
    ) -> int:
        row = self.connection.execute(
            "SELECT version FROM survey_partitions "
            "WHERE table_name=? AND community=? AND time_start=? AND time_end=?",
            (table_name, community, time_start, time_end),
        ).fetchone()
        if row is None:
            self.connection.execute(
                "INSERT INTO survey_partitions"
                "(table_name, community, time_start, time_end, version, last_batch_id) "
                "VALUES(?, ?, ?, ?, 0, NULL)",
                (table_name, community, time_start, time_end),
            )
            return 0
        return int(row["version"])

    def advance_partition(
        self,
        table_name: str,
        community: int,
        time_start: str,
        time_end: str,
        batch_id: str,
    ) -> tuple[int, int]:
        before = self.get_or_create_partition(table_name, community, time_start, time_end)
        after = before + 1
        self.connection.execute(
            "UPDATE survey_partitions SET version=?, last_batch_id=? "
            "WHERE table_name=? AND community=? AND time_start=? AND time_end=?",
            (after, batch_id, table_name, community, time_start, time_end),
        )
        return before, after

    def insert_records(self, records: Sequence[dict[str, Any]]) -> None:
        self.connection.executemany(
            "INSERT INTO survey_records"
            "(record_id, table_name, community, age_group, submit_batch, submit_time, "
            "partition_time_start, partition_time_end, score) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    item["record_id"],
                    item["table_name"],
                    item["community"],
                    item["age_group"],
                    item["submit_batch"],
                    item["submit_time"],
                    item["partition_time_start"],
                    item["partition_time_end"],
                    item["score"],
                )
                for item in records
            ],
        )

    def rows_for_predicate(
        self,
        table_name: str,
        communities: Sequence[int],
        time_start: str,
        time_end: str,
    ) -> list[sqlite3.Row]:
        if not communities:
            return []
        placeholders = ",".join("?" for _ in communities)
        query = (
            "SELECT record_id, community, age_group, submit_batch, submit_time, score "
            "FROM survey_records WHERE table_name=? "
            f"AND community IN ({placeholders}) "
            "AND submit_time >= ? AND submit_time < ? "
            "ORDER BY community, age_group, submit_batch, record_id"
        )
        params = [table_name, *communities, time_start, time_end]
        return list(self.connection.execute(query, params).fetchall())

    def insert_cache_entry(self, entry: dict[str, Any], dependencies: Sequence[dict[str, Any]]) -> None:
        self.connection.execute(
            "INSERT OR REPLACE INTO cache_entries"
            "(cache_key, query_fingerprint, node_path, scan_node_path, table_name, "
            "partition_predicate_json, aggregate_keys_json, aggregate_spec_json, "
            "output_columns_json, table_version_vector_json, result_json, active, "
            "materialized_batch_id, invalidated_batch_id, created_order, last_access_order) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
            (
                entry["cache_key"],
                entry["query_fingerprint"],
                entry["node_path"],
                entry["scan_node_path"],
                entry["table_name"],
                entry["partition_predicate_json"],
                entry["aggregate_keys_json"],
                entry["aggregate_spec_json"],
                entry["output_columns_json"],
                entry["table_version_vector_json"],
                entry["result_json"],
                1,
                entry.get("materialized_batch_id"),
                entry["created_order"],
                entry["last_access_order"],
            ),
        )
        self.connection.execute(
            "DELETE FROM cache_dependencies WHERE cache_key=?", (entry["cache_key"],)
        )
        self.connection.executemany(
            "INSERT INTO cache_dependencies"
            "(cache_key, table_name, community, time_start, time_end, "
            "version_at_materialization) VALUES(?, ?, ?, ?, ?, ?)",
            [
                (
                    entry["cache_key"],
                    dep.get("table_name", dep["table"]),
                    dep["community"],
                    dep["time_start"],
                    dep["time_end"],
                    dep.get(
                        "version_at_materialization",
                        dep["version"],
                    ),
                )
                for dep in dependencies
            ],
        )

    def cache_entry(self, cache_key: str) -> sqlite3.Row | None:
        return self.connection.execute(
            "SELECT * FROM cache_entries WHERE cache_key=?", (cache_key,)
        ).fetchone()

    def active_cache_entries(self) -> list[sqlite3.Row]:
        return list(
            self.connection.execute(
                "SELECT * FROM cache_entries WHERE active=1 ORDER BY created_order"
            ).fetchall()
        )

    def all_cache_entries(self) -> list[sqlite3.Row]:
        return list(
            self.connection.execute(
                "SELECT * FROM cache_entries ORDER BY created_order"
            ).fetchall()
        )

    def latest_fingerprint_entry(
        self, query_fingerprint: str, exclude_key: str | None = None
    ) -> sqlite3.Row | None:
        if exclude_key is None:
            return self.connection.execute(
                "SELECT * FROM cache_entries WHERE query_fingerprint=? "
                "ORDER BY last_access_order DESC LIMIT 1",
                (query_fingerprint,),
            ).fetchone()
        return self.connection.execute(
            "SELECT * FROM cache_entries WHERE query_fingerprint=? AND cache_key<>? "
            "ORDER BY last_access_order DESC LIMIT 1",
            (query_fingerprint, exclude_key),
        ).fetchone()

    def cache_dependencies(self, cache_key: str) -> list[sqlite3.Row]:
        return list(
            self.connection.execute(
                "SELECT table_name, community, time_start, time_end, "
                "version_at_materialization FROM cache_dependencies "
                "WHERE cache_key=? ORDER BY table_name, community, time_start, time_end",
                (cache_key,),
            ).fetchall()
        )

    def touch_cache_entry(self, cache_key: str, access_order: int) -> None:
        self.connection.execute(
            "UPDATE cache_entries SET last_access_order=? WHERE cache_key=?",
            (access_order, cache_key),
        )

    def invalidate_cache_entry(self, cache_key: str, batch_id: str) -> None:
        self.connection.execute(
            "UPDATE cache_entries SET active=0, invalidated_batch_id=? WHERE cache_key=?",
            (batch_id, cache_key),
        )

    def evict_cache_entry(self, cache_key: str) -> None:
        self.connection.execute("UPDATE cache_entries SET active=0 WHERE cache_key=?", (cache_key,))

    def record_invalidations(self, rows: Sequence[dict[str, Any]]) -> None:
        self.connection.executemany(
            "INSERT INTO cache_invalidations"
            "(batch_id, batch_sequence, cache_key, node_path, table_name, community, "
            "time_start, time_end, version_before, version_after, reason, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    row["batch_id"],
                    row["batch_sequence"],
                    row["cache_key"],
                    row["node_path"],
                    row["table_name"],
                    row["community"],
                    row["time_start"],
                    row["time_end"],
                    row["version_before"],
                    row["version_after"],
                    row["reason"],
                    row["created_at"],
                )
                for row in rows
            ],
        )

    def mark_batch_applied(self, batch_id: str, sequence_no: int, signature: str, applied_at: str) -> None:
        self.connection.execute(
            "INSERT INTO applied_batches(batch_id, sequence_no, signature, applied_at) "
            "VALUES(?, ?, ?, ?)",
            (batch_id, sequence_no, signature, applied_at),
        )

    def cache_entries_as_dicts(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for row in self.all_cache_entries():
            result.append(
                {
                    "cache_key": row["cache_key"],
                    "query_fingerprint": row["query_fingerprint"],
                    "node_path": row["node_path"],
                    "scan_node_path": row["scan_node_path"],
                    "table_name": row["table_name"],
                    "partition_predicate": json_loads(row["partition_predicate_json"]),
                    "aggregate_keys": json_loads(row["aggregate_keys_json"]),
                    "aggregates": json_loads(row["aggregate_spec_json"]),
                    "output_columns": json_loads(row["output_columns_json"]),
                    "table_version_vector": json_loads(row["table_version_vector_json"]),
                    "active": bool(row["active"]),
                    "materialized_batch_id": row["materialized_batch_id"],
                    "invalidated_batch_id": row["invalidated_batch_id"],
                    "created_order": int(row["created_order"]),
                    "last_access_order": int(row["last_access_order"]),
                }
            )
        return result

    def row_to_json(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        if isinstance(row, sqlite3.Row):
            return {key: row[key] for key in row.keys()}
        return dict(row)
