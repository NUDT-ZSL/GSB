"""SQLite 持久化、事务与模式迁移。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from .constants import PHASE_ORDER, SCHEMA_VERSION


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS phases (
    phase TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN ('pending','running','complete')),
    started_at TEXT,
    completed_at TEXT,
    last_error TEXT,
    result_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    region TEXT NOT NULL,
    source_order INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS replicas (
    replica_id TEXT PRIMARY KEY,
    priority INTEGER NOT NULL,
    region TEXT NOT NULL,
    initial_status TEXT NOT NULL CHECK(initial_status IN ('online','offline','faulted'))
);

CREATE TABLE IF NOT EXISTS observation_events (
    event_id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    record_key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source_replica TEXT,
    operational INTEGER NOT NULL DEFAULT 1,
    source_order INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source_station_rows (
    source_order INTEGER PRIMARY KEY,
    raw_json TEXT NOT NULL,
    accepted INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source_observation_rows (
    source_order INTEGER PRIMARY KEY,
    raw_json TEXT NOT NULL,
    accepted INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source_log_rows (
    source_order INTEGER PRIMARY KEY,
    raw_json TEXT NOT NULL,
    accepted INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source_recovery_rows (
    source_order INTEGER PRIMARY KEY,
    raw_json TEXT NOT NULL,
    accepted INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS versions (
    version_id TEXT PRIMARY KEY,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    writer_replica TEXT NOT NULL,
    seq INTEGER NOT NULL,
    parent_version_id TEXT,
    parent_vector_json TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    origin TEXT NOT NULL CHECK(origin IN ('write','merge')),
    source_order INTEGER,
    dag_depth INTEGER NOT NULL DEFAULT 0,
    imported_at TEXT NOT NULL,
    FOREIGN KEY(parent_version_id) REFERENCES versions(version_id)
);

CREATE INDEX IF NOT EXISTS idx_versions_record ON versions(station_id, observed_at);
CREATE INDEX IF NOT EXISTS idx_versions_parent ON versions(parent_version_id);

CREATE TABLE IF NOT EXISTS version_components (
    version_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    counter INTEGER NOT NULL CHECK(counter >= 0),
    PRIMARY KEY(version_id, replica_id),
    FOREIGN KEY(version_id) REFERENCES versions(version_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS parent_components (
    version_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    counter INTEGER NOT NULL CHECK(counter >= 0),
    PRIMARY KEY(version_id, replica_id),
    FOREIGN KEY(version_id) REFERENCES versions(version_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS version_edges (
    version_id TEXT PRIMARY KEY,
    parent_version_id TEXT NOT NULL,
    FOREIGN KEY(version_id) REFERENCES versions(version_id) ON DELETE CASCADE,
    FOREIGN KEY(parent_version_id) REFERENCES versions(version_id)
);

CREATE TABLE IF NOT EXISTS rejected_versions (
    rejection_id TEXT PRIMARY KEY,
    source_kind TEXT NOT NULL,
    source_order INTEGER NOT NULL,
    station_id TEXT,
    observed_at TEXT,
    version_id TEXT,
    error_code TEXT NOT NULL,
    detail TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rejected_code ON rejected_versions(error_code);

CREATE TABLE IF NOT EXISTS replica_log_entries (
    log_id TEXT PRIMARY KEY,
    replica_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    record_key TEXT NOT NULL,
    log_seq INTEGER NOT NULL,
    action TEXT NOT NULL,
    version_id TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    availability INTEGER NOT NULL,
    source_order INTEGER NOT NULL,
    phase TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(replica_id, record_key, log_seq)
);

CREATE INDEX IF NOT EXISTS idx_log_tail
    ON replica_log_entries(replica_id, record_key, log_seq DESC);

CREATE TABLE IF NOT EXISTS replica_record_state (
    replica_id TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    version_id TEXT,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    available INTEGER NOT NULL,
    availability_reason TEXT NOT NULL,
    updated_phase TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(replica_id, record_key)
);

CREATE INDEX IF NOT EXISTS idx_state_record ON replica_record_state(record_key, available);

CREATE TABLE IF NOT EXISTS read_sessions (
    session_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS read_observations (
    session_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    read_phase TEXT NOT NULL CHECK(read_phase IN ('before','after')),
    readable INTEGER NOT NULL,
    version_id TEXT,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    details_json TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    PRIMARY KEY(session_id, replica_id, read_phase),
    FOREIGN KEY(session_id) REFERENCES read_sessions(session_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS comparison_results (
    comparison_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    left_version_id TEXT NOT NULL,
    right_version_id TEXT NOT NULL,
    relation TEXT NOT NULL,
    support_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_comparison_record
    ON comparison_results(phase, record_key);

CREATE TABLE IF NOT EXISTS diagnostic_results (
    diagnostic_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    status TEXT NOT NULL,
    version_id TEXT,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    relations_json TEXT NOT NULL,
    log_tail_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnostic_lists (
    diagnostic_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    lagging_json TEXT NOT NULL,
    conflict_json TEXT NOT NULL,
    latest_json TEXT NOT NULL,
    unreadable_json TEXT NOT NULL,
    online_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS repair_actions (
    action_id TEXT PRIMARY KEY,
    action_key TEXT NOT NULL UNIQUE,
    phase TEXT NOT NULL,
    action_type TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    target_replica TEXT NOT NULL,
    source_version_id TEXT,
    before_version_id TEXT,
    before_vector_json TEXT NOT NULL,
    after_vector_json TEXT NOT NULL,
    before_value_json TEXT NOT NULL,
    after_value_json TEXT NOT NULL,
    session_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('planned','applied')),
    detail_json TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    applied_at TEXT,
    applied_tx_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_actions_phase
    ON repair_actions(phase, status, action_id);

CREATE TABLE IF NOT EXISTS conflict_traces (
    conflict_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    session_id TEXT NOT NULL,
    winner_version_id TEXT NOT NULL,
    winner_replica TEXT NOT NULL,
    winner_observed_at TEXT NOT NULL,
    winner_value_json TEXT NOT NULL,
    merged_vector_json TEXT NOT NULL,
    candidates_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('planned','applied')),
    created_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE TABLE IF NOT EXISTS conflict_branches (
    conflict_id TEXT NOT NULL,
    branch_version_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    value_json TEXT NOT NULL,
    parent_vector_json TEXT NOT NULL,
    vector_json TEXT NOT NULL,
    suppression_reason TEXT NOT NULL,
    PRIMARY KEY(conflict_id, branch_version_id),
    FOREIGN KEY(conflict_id) REFERENCES conflict_traces(conflict_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS consistency_checks (
    check_id TEXT PRIMARY KEY,
    phase TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    expected_version_id TEXT,
    expected_vector_json TEXT NOT NULL,
    expected_value_json TEXT NOT NULL,
    actual_version_id TEXT,
    actual_vector_json TEXT NOT NULL,
    actual_value_json TEXT NOT NULL,
    ok INTEGER NOT NULL,
    diff_json TEXT NOT NULL,
    checked_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recovery_events (
    event_id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    from_time TEXT NOT NULL,
    to_time TEXT NOT NULL,
    recovered_replica TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('pending','applied')),
    source_order INTEGER NOT NULL,
    processed_at TEXT
);

CREATE TABLE IF NOT EXISTS state_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    available INTEGER NOT NULL,
    version_id TEXT,
    vector_json TEXT NOT NULL,
    value_json TEXT NOT NULL,
    row_hash TEXT NOT NULL,
    UNIQUE(stage, replica_id, record_key)
);

CREATE TABLE IF NOT EXISTS history_snapshots (
    history_id TEXT PRIMARY KEY,
    stage TEXT NOT NULL,
    record_key TEXT NOT NULL,
    version_count INTEGER NOT NULL,
    history_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(stage, record_key)
);

CREATE TABLE IF NOT EXISTS incremental_verifications (
    verification_id TEXT PRIMARY KEY,
    record_key TEXT NOT NULL,
    station_id TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    affected INTEGER NOT NULL,
    incremental_signature TEXT NOT NULL,
    full_signature TEXT NOT NULL,
    signature_equal INTEGER NOT NULL,
    incremental_final_json TEXT NOT NULL,
    full_final_json TEXT NOT NULL,
    final_equal INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = FULL")
        self._init_schema()

    def _init_schema(self) -> None:
        self.connection.executescript(SCHEMA)
        with self.transaction() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            for phase in PHASE_ORDER:
                connection.execute(
                    "INSERT OR IGNORE INTO phases(phase, status) VALUES(?, 'pending')",
                    (phase,),
                )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connection
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor:
        return self.connection.execute(sql, parameters)

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> sqlite3.Cursor:
        return self.connection.executemany(sql, rows)

    def query(self, sql: str, parameters: Sequence[Any] = ()) -> list[sqlite3.Row]:
        return list(self.connection.execute(sql, parameters).fetchall())

    def query_one(
        self, sql: str, parameters: Sequence[Any] = ()
    ) -> sqlite3.Row | None:
        return self.connection.execute(sql, parameters).fetchone()

    def get_meta(self, key: str) -> str | None:
        row = self.query_one("SELECT value FROM meta WHERE key = ?", (key,))
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def phase_status(self, phase: str) -> str:
        row = self.query_one("SELECT status FROM phases WHERE phase = ?", (phase,))
        return "pending" if row is None else str(row["status"])

    def begin_phase(self, phase: str, now: str) -> None:
        self.connection.execute(
            "UPDATE phases SET status='running', started_at=COALESCE(started_at, ?), "
            "last_error=NULL WHERE phase=?",
            (now, phase),
        )

    def complete_phase(self, phase: str, now: str, result_count: int) -> None:
        self.connection.execute(
            "UPDATE phases SET status='complete', completed_at=?, result_count=? "
            "WHERE phase=?",
            (now, result_count, phase),
        )

    def fail_phase(self, phase: str, error: str) -> None:
        self.connection.execute(
            "UPDATE phases SET last_error=? WHERE phase=?", (error[:4000], phase)
        )

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()
