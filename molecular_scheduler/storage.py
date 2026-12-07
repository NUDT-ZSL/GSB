from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    seed INTEGER,
    engine_version TEXT,
    input_hash TEXT,
    status TEXT NOT NULL DEFAULT 'completed',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_batch ON runs(batch_id, created_at DESC);

CREATE TABLE IF NOT EXISTS job_accounts (
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    priority INTEGER,
    arrival_time REAL,
    first_start_time REAL,
    wait_to_first_start_seconds REAL,
    initial_planned_start_time REAL,
    initial_planned_delay_seconds REAL,
    requeue_wait_seconds REAL,
    disruption_wait_seconds REAL,
    running_seconds REAL,
    attempt_count INTEGER,
    business_failures INTEGER,
    preempt_count INTEGER,
    node_failure_restarts INTEGER,
    final_status TEXT,
    reason_chain_json TEXT NOT NULL,
    PRIMARY KEY (run_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_job_accounts_batch_job ON job_accounts(batch_id, job_id);

CREATE TABLE IF NOT EXISTS assignments (
    run_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    batch_id TEXT,
    attempt_no INTEGER,
    node_id TEXT NOT NULL,
    start_time REAL,
    end_time REAL,
    duration_seconds REAL,
    priority INTEGER,
    cpu_cores REAL,
    memory_mb REAL,
    storage_mb REAL,
    gpu_count INTEGER,
    gpu_memory_mb REAL,
    gpu_ids_json TEXT,
    status TEXT,
    reason_code TEXT,
    reason_detail_json TEXT,
    preempted_by TEXT,
    PRIMARY KEY (run_id, assignment_id)
);
CREATE INDEX IF NOT EXISTS idx_assignments_job ON assignments(run_id, job_id);
CREATE INDEX IF NOT EXISTS idx_assignments_node_time ON assignments(run_id, node_id, start_time);

CREATE TABLE IF NOT EXISTS event_records (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    time REAL,
    event_type TEXT,
    job_id TEXT,
    node_id TEXT,
    state_before TEXT,
    state_after TEXT,
    message TEXT,
    payload_json TEXT,
    PRIMARY KEY (run_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_job ON event_records(run_id, job_id);
CREATE INDEX IF NOT EXISTS idx_events_type_time ON event_records(run_id, event_type, time);

CREATE TABLE IF NOT EXISTS ledger_segments (
    run_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    interval_start REAL,
    interval_end REAL,
    cpu_allocated REAL,
    cpu_free REAL,
    memory_allocated_mb REAL,
    memory_free_mb REAL,
    storage_allocated_mb REAL,
    storage_free_mb REAL,
    gpu_memory_allocated_mb REAL,
    gpu_memory_free_mb REAL,
    gpu_count_allocated INTEGER,
    gpu_count_free INTEGER,
    PRIMARY KEY (run_id, node_id, segment_index)
);
CREATE INDEX IF NOT EXISTS idx_ledger_node ON ledger_segments(run_id, node_id);

CREATE TABLE IF NOT EXISTS hunger_reports (
    run_id TEXT NOT NULL,
    report_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    batch_id TEXT,
    wait_seconds REAL,
    candidate_node_id TEXT,
    gap_start_time REAL,
    gap_end_time REAL,
    release_time REAL,
    recommended_action TEXT,
    recommendation TEXT,
    report_json TEXT NOT NULL,
    PRIMARY KEY (run_id, report_id)
);
CREATE INDEX IF NOT EXISTS idx_hunger_job ON hunger_reports(run_id, job_id);

CREATE TABLE IF NOT EXISTS validation_issues (
    run_id TEXT NOT NULL,
    issue_index INTEGER NOT NULL,
    code TEXT,
    severity TEXT,
    job_id TEXT,
    node_id TEXT,
    field TEXT,
    message TEXT,
    detail_json TEXT,
    PRIMARY KEY (run_id, issue_index)
);

CREATE TABLE IF NOT EXISTS capacity_rejections (
    run_id TEXT NOT NULL,
    rejection_index INTEGER NOT NULL,
    job_id TEXT,
    node_id TEXT,
    capacity_item TEXT,
    requested REAL,
    capacity REAL,
    time REAL,
    reason_code TEXT,
    message TEXT,
    PRIMARY KEY (run_id, rejection_index)
);

CREATE TABLE IF NOT EXISTS schedule_snapshots (
    run_id TEXT NOT NULL,
    snapshot_seq INTEGER NOT NULL,
    time REAL,
    trigger TEXT,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY (run_id, snapshot_seq)
);
"""


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if path.parent and not path.parent.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA_SQL)
    return connection


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def save_run(db_path: str | Path, result: dict[str, Any]) -> str:
    run_id = result["run_id"]
    connection = connect_db(db_path)
    try:
        with connection:
            connection.execute(
                """
                INSERT INTO runs(run_id, batch_id, seed, engine_version, input_hash, status, result_json)
                VALUES (?, ?, ?, ?, ?, 'completed', ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    batch_id = excluded.batch_id,
                    seed = excluded.seed,
                    engine_version = excluded.engine_version,
                    input_hash = excluded.input_hash,
                    status = excluded.status,
                    result_json = excluded.result_json
                """,
                (
                    run_id,
                    result.get("batch_id"),
                    result.get("seed"),
                    result.get("engine_version"),
                    result.get("input_hash"),
                    _json(result),
                ),
            )
            for table in [
                "job_accounts",
                "assignments",
                "event_records",
                "ledger_segments",
                "hunger_reports",
                "validation_issues",
                "capacity_rejections",
                "schedule_snapshots",
            ]:
                connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))

            for row in result.get("wait_statistics", []):
                connection.execute(
                    """
                    INSERT INTO job_accounts(
                        run_id, job_id, batch_id, priority, arrival_time, first_start_time,
                        wait_to_first_start_seconds, initial_planned_start_time, initial_planned_delay_seconds,
                        requeue_wait_seconds, disruption_wait_seconds, running_seconds, attempt_count,
                        business_failures, preempt_count, node_failure_restarts, final_status, reason_chain_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        row["job_id"],
                        row["batch_id"],
                        row["priority"],
                        row["arrival_time"],
                        row["first_start_time"],
                        row["wait_to_first_start_seconds"],
                        row["initial_planned_start_time"],
                        row["initial_planned_delay_seconds"],
                        row["requeue_wait_seconds"],
                        row["disruption_wait_seconds"],
                        row["running_seconds"],
                        row["attempt_count"],
                        row["business_failures"],
                        row["preempt_count"],
                        row["node_failure_restarts"],
                        row["final_status"],
                        _json(row.get("assignment_reason_chain", [])),
                    ),
                )

            for assignment in result.get("assignment_history", []):
                connection.execute(
                    """
                    INSERT INTO assignments(
                        run_id, assignment_id, job_id, batch_id, attempt_no, node_id, start_time, end_time,
                        duration_seconds, priority, cpu_cores, memory_mb, storage_mb, gpu_count, gpu_memory_mb,
                        gpu_ids_json, status, reason_code, reason_detail_json, preempted_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        assignment["assignment_id"],
                        assignment["job_id"],
                        assignment.get("batch_id"),
                        assignment["attempt_no"],
                        assignment["node_id"],
                        assignment["start_time"],
                        assignment["end_time"],
                        assignment["duration_seconds"],
                        assignment["priority"],
                        assignment["cpu_cores"],
                        assignment["memory_mb"],
                        assignment["storage_mb"],
                        assignment["gpu_count"],
                        assignment["gpu_memory_mb"],
                        _json(assignment.get("gpu_ids", [])),
                        assignment["status"],
                        assignment["reason_code"],
                        _json(assignment.get("reason_detail", {})),
                        assignment.get("preempted_by"),
                    ),
                )

            for record in result.get("events", []):
                connection.execute(
                    """
                    INSERT INTO event_records(run_id, seq, time, event_type, job_id, node_id, state_before, state_after, message, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        record["seq"],
                        record["time"],
                        record["event_type"],
                        record.get("job_id"),
                        record.get("node_id"),
                        record.get("state_before"),
                        record.get("state_after"),
                        record["message"],
                        _json(record.get("payload", {})),
                    ),
                )

            for node_ledger in result.get("node_ledger", []):
                for index, segment in enumerate(node_ledger.get("segments", [])):
                    connection.execute(
                        """
                        INSERT INTO ledger_segments(
                            run_id, node_id, segment_index, interval_start, interval_end, cpu_allocated, cpu_free,
                            memory_allocated_mb, memory_free_mb, storage_allocated_mb, storage_free_mb,
                            gpu_memory_allocated_mb, gpu_memory_free_mb, gpu_count_allocated, gpu_count_free
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            node_ledger["node_id"],
                            index,
                            segment["interval_start"],
                            segment["interval_end"],
                            segment["cpu_allocated"],
                            segment["cpu_free"],
                            segment["memory_allocated_mb"],
                            segment["memory_free_mb"],
                            segment["storage_allocated_mb"],
                            segment["storage_free_mb"],
                            segment["gpu_memory_allocated_mb"],
                            segment["gpu_memory_free_mb"],
                            segment["gpu_count_allocated"],
                            segment["gpu_count_free"],
                        ),
                    )

            for report in result.get("hunger_reports", []):
                connection.execute(
                    """
                    INSERT INTO hunger_reports(
                        run_id, report_id, job_id, batch_id, wait_seconds, candidate_node_id, gap_start_time,
                        gap_end_time, release_time, recommended_action, recommendation, report_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        report["report_id"],
                        report["job_id"],
                        report.get("batch_id"),
                        report.get("wait_seconds"),
                        report.get("candidate_node_id"),
                        report.get("gap_start_time"),
                        report.get("gap_end_time"),
                        report.get("release_time"),
                        report.get("recommended_action"),
                        report.get("recommendation"),
                        _json(report),
                    ),
                )

            for index, issue in enumerate(result.get("validation_issues", [])):
                connection.execute(
                    """
                    INSERT INTO validation_issues(run_id, issue_index, code, severity, job_id, node_id, field, message, detail_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        index,
                        issue.get("code"),
                        issue.get("severity"),
                        issue.get("job_id"),
                        issue.get("node_id"),
                        issue.get("field"),
                        issue.get("message"),
                        _json(issue.get("detail", {})),
                    ),
                )

            for index, rejection in enumerate(result.get("capacity_rejections", [])):
                connection.execute(
                    """
                    INSERT INTO capacity_rejections(
                        run_id, rejection_index, job_id, node_id, capacity_item, requested, capacity, time,
                        reason_code, message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        index,
                        rejection.get("job_id"),
                        rejection.get("node_id"),
                        rejection.get("capacity_item"),
                        rejection.get("requested"),
                        rejection.get("capacity"),
                        rejection.get("time"),
                        rejection.get("reason_code"),
                        rejection.get("message"),
                    ),
                )

            for snapshot in result.get("reschedule_snapshots", []):
                connection.execute(
                    "INSERT INTO schedule_snapshots(run_id, snapshot_seq, time, trigger, snapshot_json) VALUES (?, ?, ?, ?, ?)",
                    (run_id, snapshot["snapshot_seq"], snapshot.get("time"), snapshot.get("trigger"), _json(snapshot)),
                )
        return run_id
    finally:
        connection.close()


def list_runs(db_path: str | Path, batch_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    connection = connect_db(db_path)
    try:
        if batch_id:
            rows = connection.execute(
                "SELECT run_id, batch_id, seed, engine_version, input_hash, status, created_at FROM runs WHERE batch_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (batch_id, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT run_id, batch_id, seed, engine_version, input_hash, status, created_at FROM runs ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def latest_run_id_for_batch(db_path: str | Path, batch_id: str) -> str | None:
    connection = connect_db(db_path)
    try:
        row = connection.execute(
            "SELECT run_id FROM runs WHERE batch_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
            (batch_id,),
        ).fetchone()
        return row["run_id"] if row else None
    finally:
        connection.close()


def get_run_result(db_path: str | Path, run_id: str) -> dict[str, Any] | None:
    connection = connect_db(db_path)
    try:
        row = connection.execute("SELECT result_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return json.loads(row["result_json"]) if row else None
    finally:
        connection.close()


def get_job_account(db_path: str | Path, batch_id: str, job_id: str, run_id: str | None = None) -> dict[str, Any] | None:
    connection = connect_db(db_path)
    try:
        if run_id is None:
            run_row = connection.execute(
                "SELECT run_id FROM runs WHERE batch_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (batch_id,),
            ).fetchone()
            if not run_row:
                return None
            run_id = run_row["run_id"]
        job_row = connection.execute(
            "SELECT * FROM job_accounts WHERE run_id = ? AND job_id = ?",
            (run_id, job_id),
        ).fetchone()
        if job_row is None:
            return None
        account = dict(job_row)
        account["reason_chain"] = json.loads(account.pop("reason_chain_json"))
        account["assignments"] = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM assignments WHERE run_id = ? AND job_id = ? ORDER BY attempt_no, assignment_id",
                (run_id, job_id),
            ).fetchall()
        ]
        for assignment in account["assignments"]:
            assignment["gpu_ids"] = json.loads(assignment.pop("gpu_ids_json") or "[]")
            assignment["reason_detail"] = json.loads(assignment.pop("reason_detail_json") or "{}")
        account["events"] = [
            dict(row)
            for row in connection.execute(
                "SELECT seq, time, event_type, node_id, state_before, state_after, message, payload_json FROM event_records WHERE run_id = ? AND job_id = ? ORDER BY seq",
                (run_id, job_id),
            ).fetchall()
        ]
        for event in account["events"]:
            event["payload"] = json.loads(event.pop("payload_json") or "{}")
        hunger_row = connection.execute(
            "SELECT report_json FROM hunger_reports WHERE run_id = ? AND job_id = ?",
            (run_id, job_id),
        ).fetchone()
        account["hunger_report"] = json.loads(hunger_row["report_json"]) if hunger_row else None
        run_row = connection.execute("SELECT run_id, batch_id, created_at FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        account["run"] = dict(run_row) if run_row else {"run_id": run_id}
        return account
    finally:
        connection.close()


def get_node_ledger(db_path: str | Path, batch_id: str, node_id: str, run_id: str | None = None) -> dict[str, Any] | None:
    connection = connect_db(db_path)
    try:
        if run_id is None:
            run_row = connection.execute(
                "SELECT run_id FROM runs WHERE batch_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (batch_id,),
            ).fetchone()
            if not run_row:
                return None
            run_id = run_row["run_id"]
        rows = connection.execute(
            "SELECT * FROM ledger_segments WHERE run_id = ? AND node_id = ? ORDER BY segment_index",
            (run_id, node_id),
        ).fetchall()
        if not rows:
            return None
        return {"run_id": run_id, "batch_id": batch_id, "node_id": node_id, "segments": [dict(row) for row in rows]}
    finally:
        connection.close()
