from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    duration_seconds REAL,
    peak_rss_mib REAL,
    request_count INTEGER,
    success_count INTEGER,
    failure_count INTEGER,
    phase_count INTEGER,
    rollback_count INTEGER,
    summary_json TEXT,
    invariants_json TEXT
);

CREATE TABLE IF NOT EXISTS versions (
    run_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    peak_memory_mib REAL NOT NULL,
    init_ticks REAL NOT NULL,
    aliases_json TEXT NOT NULL,
    PRIMARY KEY (run_id, version_id)
);

CREATE TABLE IF NOT EXISTS requests (
    run_id TEXT NOT NULL,
    source_index INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    arrival_tick REAL,
    class_id TEXT NOT NULL,
    video_duration REAL NOT NULL,
    priority REAL NOT NULL,
    phase_id TEXT,
    in_switch_window INTEGER NOT NULL,
    rollback_id TEXT,
    window_version_set_json TEXT,
    assignment_reason TEXT,
    record_version TEXT,
    score_version TEXT,
    model_version_used TEXT,
    version_consistent INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    failure_reason TEXT,
    failure_detail TEXT,
    score REAL,
    completed_tick REAL,
    PRIMARY KEY (run_id, source_index)
);
CREATE INDEX IF NOT EXISTS idx_requests_run_request
    ON requests(run_id, request_id);
CREATE INDEX IF NOT EXISTS idx_requests_run_phase
    ON requests(run_id, phase_id);
CREATE INDEX IF NOT EXISTS idx_requests_run_failure
    ON requests(run_id, failure_reason);

CREATE TABLE IF NOT EXISTS phase_history (
    run_id TEXT NOT NULL,
    phase_id TEXT NOT NULL,
    phase_index INTEGER NOT NULL,
    start_tick REAL NOT NULL,
    end_tick REAL NOT NULL,
    window_start REAL NOT NULL,
    window_end REAL NOT NULL,
    target_ratios_json TEXT NOT NULL,
    expected_target_ratios_json TEXT NOT NULL,
    actual_ratios_json TEXT NOT NULL,
    deviation_pp_json TEXT NOT NULL,
    max_deviation_pp REAL NOT NULL,
    flagged INTEGER NOT NULL,
    flag_reasons_json TEXT NOT NULL,
    commit_status TEXT NOT NULL,
    entry_claimed INTEGER NOT NULL,
    progression_claimed INTEGER NOT NULL,
    stable_after_stage INTEGER NOT NULL,
    window_request_count INTEGER NOT NULL,
    window_actual_ratios_json TEXT NOT NULL,
    window_deflection_count INTEGER NOT NULL,
    post_window_request_count INTEGER NOT NULL,
    post_window_success_count INTEGER NOT NULL,
    post_window_failure_count INTEGER NOT NULL,
    rollback_override_count INTEGER NOT NULL,
    required_versions_json TEXT NOT NULL,
    required_memory_mib REAL NOT NULL,
    kept_versions_json TEXT NOT NULL,
    dropped_target_versions_json TEXT NOT NULL,
    failures_json TEXT NOT NULL,
    PRIMARY KEY (run_id, phase_id)
);

CREATE TABLE IF NOT EXISTS rollback_history (
    run_id TEXT NOT NULL,
    rollback_id TEXT NOT NULL,
    configured_effective_tick REAL,
    effective_tick REAL,
    target_version TEXT NOT NULL,
    source_versions_json TEXT NOT NULL,
    condition_json TEXT NOT NULL,
    trigger_reason TEXT NOT NULL,
    pre_request_count INTEGER NOT NULL,
    post_request_count INTEGER NOT NULL,
    post_success_count INTEGER NOT NULL,
    post_failure_count INTEGER NOT NULL,
    post_assignment_mismatch_count INTEGER NOT NULL,
    residual_to_source_count INTEGER NOT NULL,
    result_version_conflict_count INTEGER NOT NULL,
    failures_json TEXT NOT NULL,
    PRIMARY KEY (run_id, rollback_id)
);

CREATE TABLE IF NOT EXISTS residency_ledger (
    run_id TEXT NOT NULL,
    tick REAL NOT NULL,
    phase_id TEXT NOT NULL,
    in_switch_window INTEGER NOT NULL,
    rollback_target TEXT,
    resident_versions_json TEXT NOT NULL,
    resident_count INTEGER NOT NULL,
    memory_mib REAL NOT NULL,
    memory_limit_mib REAL NOT NULL,
    over_limit INTEGER NOT NULL,
    required_versions_json TEXT NOT NULL,
    required_memory_mib REAL NOT NULL,
    kept_versions_json TEXT NOT NULL,
    dropped_versions_json TEXT NOT NULL,
    pressure INTEGER NOT NULL,
    loading_versions_json TEXT NOT NULL,
    ready_versions_json TEXT NOT NULL,
    PRIMARY KEY (run_id, tick)
);

CREATE TABLE IF NOT EXISTS residency_segments (
    run_id TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    valid_from REAL NOT NULL,
    valid_to REAL NOT NULL,
    phase_id TEXT NOT NULL,
    resident_versions_json TEXT NOT NULL,
    resident_count INTEGER NOT NULL,
    memory_mib REAL NOT NULL,
    memory_limit_mib REAL NOT NULL,
    over_limit INTEGER NOT NULL,
    PRIMARY KEY (run_id, segment_index)
);
CREATE INDEX IF NOT EXISTS idx_segments_run_from
    ON residency_segments(run_id, valid_from, valid_to);

CREATE TABLE IF NOT EXISTS memory_decisions (
    run_id TEXT NOT NULL,
    tick REAL NOT NULL,
    phase_id TEXT NOT NULL,
    context TEXT NOT NULL,
    memory_limit_mib REAL NOT NULL,
    required_versions_json TEXT NOT NULL,
    required_memory_mib REAL NOT NULL,
    resident_before_json TEXT NOT NULL,
    resident_after_json TEXT NOT NULL,
    kept_versions_json TEXT NOT NULL,
    dropped_versions_json TEXT NOT NULL,
    decision_reason TEXT NOT NULL,
    basis TEXT NOT NULL,
    PRIMARY KEY (run_id, tick)
);

CREATE TABLE IF NOT EXISTS rate_overlap (
    run_id TEXT PRIMARY KEY,
    average_rate REAL NOT NULL,
    peak_rate REAL NOT NULL,
    peak_multiplier REAL NOT NULL,
    overlap_with_switch_window INTEGER NOT NULL,
    overlap_with_rollback INTEGER NOT NULL,
    memory_decision_ticks INTEGER NOT NULL,
    memory_decision_reason_counts_json TEXT NOT NULL,
    failure_reason_counts_json TEXT NOT NULL,
    memory_decisions_concentrated INTEGER NOT NULL,
    failures_concentrated INTEGER NOT NULL,
    same_reason_concentrated INTEGER NOT NULL,
    common_reason TEXT,
    judgement TEXT NOT NULL,
    details_json TEXT NOT NULL
);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


class SQLiteSink:
    """Batched, deterministic SQLite writer used by the engine."""

    def __init__(self, path: str | Path, run_id: str, replace_run: bool = True):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=OFF")
        self.connection.execute("PRAGMA temp_store=MEMORY")
        self.connection.execute("PRAGMA cache_size=-65536")
        self.connection.executescript(SCHEMA)
        self._ensure_columns()
        if replace_run:
            self.delete_run(run_id)
        self.connection.commit()
        self.run_id = run_id
        self._buffers: dict[str, list[tuple[Any, ...]]] = {}
        self._batch_size = 2000

    def _ensure_columns(self) -> None:
        additions = {
            "phase_history": {
                "entry_claimed": "INTEGER NOT NULL DEFAULT 0",
                "stable_after_stage": "INTEGER NOT NULL DEFAULT 0",
            }
        }
        for table, columns in additions.items():
            existing = {
                row[1]
                for row in self.connection.execute(f"PRAGMA table_info({table})").fetchall()
            }
            for column, declaration in columns.items():
                if column not in existing:
                    self.connection.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
                    )

    def delete_run(self, run_id: str) -> None:
        tables = (
            "runs",
            "versions",
            "requests",
            "phase_history",
            "rollback_history",
            "residency_ledger",
            "residency_segments",
            "memory_decisions",
            "rate_overlap",
        )
        for table in tables:
            self.connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
        self.connection.commit()

    def _add(self, table: str, row: Sequence[Any]) -> None:
        buffer = self._buffers.setdefault(table, [])
        buffer.append(tuple(row))
        if len(buffer) >= self._batch_size:
            self._flush_table(table)

    def _flush_table(self, table: str) -> None:
        rows = self._buffers.get(table)
        if not rows:
            return
        placeholders = ",".join("?" for _ in rows[0])
        self.connection.executemany(
            f"INSERT OR REPLACE INTO {table} VALUES ({placeholders})", rows
        )
        rows.clear()

    def flush(self) -> None:
        for table in list(self._buffers):
            self._flush_table(table)
        self.connection.commit()

    def close(self) -> None:
        self.flush()
        self.connection.close()

    def begin_run(self, started_at: str, request_count: int, phase_count: int, rollback_count: int) -> None:
        self._add(
            "runs",
            (
                self.run_id,
                started_at,
                None,
                None,
                None,
                request_count,
                None,
                None,
                phase_count,
                rollback_count,
                None,
                None,
            ),
        )

    def add_version(self, version: Any) -> None:
        self._add(
            "versions",
            (
                self.run_id,
                version.version_id,
                version.memory_mib,
                version.init_ticks,
                _json(list(version.aliases)),
            ),
        )

    def add_request(self, row: dict[str, Any]) -> None:
        self._add(
            "requests",
            (
                self.run_id,
                row["source_index"],
                row["request_id"],
                row["arrival_tick"],
                row["class_id"],
                row["video_duration"],
                row["priority"],
                row.get("phase_id"),
                int(bool(row.get("in_switch_window"))),
                row.get("rollback_id"),
                _json(row.get("window_version_set") or []),
                row.get("assignment_reason"),
                row.get("record_version"),
                row.get("score_version"),
                row.get("model_version_used"),
                int(bool(row.get("version_consistent", True))),
                row["outcome"],
                row.get("failure_reason"),
                row.get("failure_detail"),
                row.get("score"),
                row.get("completed_tick"),
            ),
        )

    def add_phase(self, row: dict[str, Any]) -> None:
        self._add(
            "phase_history",
            (
                self.run_id,
                row["phase_id"],
                row["phase_index"],
                row["start_tick"],
                row["end_tick"],
                row["window_start"],
                row["window_end"],
                _json(row["target_ratios"]),
                _json(row["expected_target_ratios"]),
                _json(row["actual_ratios"]),
                _json(row["deviation_pp"]),
                row["max_deviation_pp"],
                int(row["flagged"]),
                _json(row["flag_reasons"]),
                row["commit_status"],
                int(row["entry_claimed"]),
                int(row["progression_claimed"]),
                int(row["stable_after_stage"]),
                row["window_request_count"],
                _json(row["window_actual_ratios"]),
                row["window_deflection_count"],
                row["post_window_request_count"],
                row["post_window_success_count"],
                row["post_window_failure_count"],
                row["rollback_override_count"],
                _json(row["required_versions"]),
                row["required_memory_mib"],
                _json(row["kept_versions"]),
                _json(row["dropped_target_versions"]),
                _json(row["failures"]),
            ),
        )

    def add_rollback(self, row: dict[str, Any]) -> None:
        self._add(
            "rollback_history",
            (
                self.run_id,
                row["rollback_id"],
                row.get("configured_effective_tick"),
                row.get("effective_tick"),
                row["target_version"],
                _json(row["source_versions"]),
                _json(row["condition"]),
                row["trigger_reason"],
                row["pre_request_count"],
                row["post_request_count"],
                row["post_success_count"],
                row["post_failure_count"],
                row["post_assignment_mismatch_count"],
                row["residual_to_source_count"],
                row["result_version_conflict_count"],
                _json(row["failures"]),
            ),
        )

    def add_ledger(self, row: dict[str, Any]) -> None:
        self._add(
            "residency_ledger",
            (
                self.run_id,
                row["tick"],
                row["phase_id"],
                int(bool(row["in_switch_window"])),
                row.get("rollback_target"),
                _json(row["resident_versions"]),
                row["resident_count"],
                row["memory_mib"],
                row["memory_limit_mib"],
                int(bool(row["over_limit"])),
                _json(row["required_versions"]),
                row["required_memory_mib"],
                _json(row["kept_versions"]),
                _json(row["dropped_versions"]),
                int(bool(row["pressure"])),
                _json(row["loading_versions"]),
                _json(row["ready_versions"]),
            ),
        )

    def add_segment(self, row: dict[str, Any]) -> None:
        self._add(
            "residency_segments",
            (
                self.run_id,
                row["segment_index"],
                row["valid_from"],
                row["valid_to"],
                row["phase_id"],
                _json(row["resident_versions"]),
                row["resident_count"],
                row["memory_mib"],
                row["memory_limit_mib"],
                int(bool(row["over_limit"])),
            ),
        )

    def add_memory_decision(self, row: dict[str, Any]) -> None:
        self._add(
            "memory_decisions",
            (
                self.run_id,
                row["tick"],
                row["phase_id"],
                row["context"],
                row["memory_limit_mib"],
                _json(row["required_versions"]),
                row["required_memory_mib"],
                _json(row["resident_before"]),
                _json(row["resident_after"]),
                _json(row["kept_versions"]),
                _json(row["dropped_versions"]),
                row["decision_reason"],
                row["basis"],
            ),
        )

    def add_rate_overlap(self, row: dict[str, Any]) -> None:
        self._add(
            "rate_overlap",
            (
                self.run_id,
                row["average_rate"],
                row["peak_rate"],
                row["peak_multiplier"],
                int(bool(row["overlap_with_switch_window"])),
                int(bool(row["overlap_with_rollback"])),
                row["memory_decision_ticks"],
                _json(row["memory_decision_reason_counts"]),
                _json(row["failure_reason_counts"]),
                int(bool(row["memory_decisions_concentrated"])),
                int(bool(row["failures_concentrated"])),
                int(bool(row["same_reason_concentrated"])),
                row.get("common_reason"),
                row["judgement"],
                _json(row["details"]),
            ),
        )

    def finish_run(
        self,
        finished_at: str,
        duration_seconds: float,
        peak_rss_mib: float,
        success_count: int,
        failure_count: int,
        summary: dict[str, Any],
        invariants: dict[str, Any],
    ) -> None:
        self.flush()
        self.connection.execute(
            """
            UPDATE runs
               SET finished_at = ?, duration_seconds = ?, peak_rss_mib = ?,
                   success_count = ?, failure_count = ?, summary_json = ?,
                   invariants_json = ?
             WHERE run_id = ?
            """,
            (
                finished_at,
                duration_seconds,
                peak_rss_mib,
                success_count,
                failure_count,
                _json(summary),
                _json(invariants),
                self.run_id,
            ),
        )
        self.connection.commit()


def fetch_rows(
    db_path: str | Path,
    query: str,
    params: Sequence[Any] = (),
) -> list[dict[str, Any]]:
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    try:
        return [dict(row) for row in connection.execute(query, params).fetchall()]
    finally:
        connection.close()


def latest_run_id(db_path: str | Path) -> str | None:
    rows = fetch_rows(
        db_path,
        "SELECT run_id FROM runs WHERE finished_at IS NOT NULL ORDER BY finished_at DESC, rowid DESC LIMIT 1",
    )
    return rows[0]["run_id"] if rows else None

