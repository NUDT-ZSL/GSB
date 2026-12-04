import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .kernel import KernelResult
from .ownership import TimelineSegment, extract_leases
from .tasks import TaskManifest


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_file TEXT NOT NULL,
    line_no INTEGER NOT NULL,
    raw_row_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    UNIQUE(source_file, line_no)
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT NOT NULL,
    shard_key TEXT NOT NULL,
    period_seconds INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    idempotency_prefix TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_line INTEGER NOT NULL,
    PRIMARY KEY (shard_key, task_id)
);

CREATE TABLE IF NOT EXISTS event_log (
    event_id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    event_time INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    source_file TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS leases (
    lease_id TEXT PRIMARY KEY,
    shard_key TEXT NOT NULL,
    node_id TEXT NOT NULL,
    generation INTEGER NOT NULL,
    start_time INTEGER NOT NULL,
    end_time INTEGER NOT NULL,
    action TEXT NOT NULL,
    event_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS candidate_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shard_key TEXT NOT NULL,
    evaluated_at INTEGER NOT NULL,
    context TEXT NOT NULL,
    request_id TEXT,
    node_id TEXT NOT NULL,
    rank INTEGER,
    priority INTEGER NOT NULL,
    alive INTEGER NOT NULL,
    supports_shard INTEGER NOT NULL,
    included INTEGER NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ownership_timeline (
    timeline_id INTEGER PRIMARY KEY AUTOINCREMENT,
    shard_key TEXT NOT NULL,
    segment_start INTEGER NOT NULL,
    segment_end INTEGER,
    state TEXT NOT NULL,
    node_id TEXT,
    lease_generation INTEGER,
    lease_id TEXT,
    previous_node_id TEXT,
    previous_generation INTEGER,
    change_time INTEGER NOT NULL,
    trigger_event_id TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason_detail TEXT NOT NULL,
    candidate_sequence_json TEXT NOT NULL,
    reason_time INTEGER
);

CREATE TABLE IF NOT EXISTS ownership_current (
    shard_key TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    node_id TEXT,
    lease_generation INTEGER,
    lease_id TEXT,
    segment_start INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    reason_detail TEXT NOT NULL,
    reason_time INTEGER,
    updated_at TEXT NOT NULL,
    candidate_sequence_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    event_id TEXT,
    seq INTEGER NOT NULL,
    arrival_time INTEGER NOT NULL,
    shard_key TEXT NOT NULL,
    task_id TEXT NOT NULL,
    exec_seq INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL,
    submit_node_id TEXT NOT NULL,
    expected_json TEXT,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS receipts (
    receipt_id TEXT PRIMARY KEY,
    event_id TEXT,
    seq INTEGER NOT NULL,
    receipt_time INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    receipt_no TEXT NOT NULL,
    status TEXT NOT NULL,
    node_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    shard_key TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS request_decisions (
    request_id TEXT PRIMARY KEY,
    event_id TEXT,
    arrival_time INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    shard_key TEXT NOT NULL,
    task_id TEXT NOT NULL,
    exec_seq INTEGER NOT NULL,
    idempotency_key TEXT NOT NULL,
    submit_node_id TEXT NOT NULL,
    idem_check TEXT NOT NULL,
    idem_hit INTEGER NOT NULL,
    first_execution_node_id TEXT,
    first_execution_time INTEGER,
    first_receipt_id TEXT,
    first_receipt_no TEXT,
    decision TEXT NOT NULL,
    decision_reason_code TEXT NOT NULL,
    decision_reason_detail TEXT NOT NULL,
    block_type TEXT,
    block_category TEXT,
    arbitration_type TEXT,
    switch_window_start INTEGER,
    switch_window_end INTEGER,
    winner_request_id TEXT,
    winner_node_id TEXT,
    evaluated_owner_node_id TEXT,
    evaluated_generation INTEGER,
    exec_status TEXT NOT NULL,
    receipt_id TEXT,
    receipt_no TEXT,
    executed_time INTEGER
);

CREATE TABLE IF NOT EXISTS interceptions (
    interception_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL UNIQUE,
    interception_type TEXT NOT NULL,
    block_category TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason_detail TEXT NOT NULL,
    shard_key TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    request_time INTEGER NOT NULL,
    submit_node_id TEXT NOT NULL,
    first_execution_node_id TEXT,
    first_execution_time INTEGER,
    first_receipt_id TEXT,
    first_receipt_no TEXT,
    switch_window_start INTEGER,
    switch_window_end INTEGER,
    winner_request_id TEXT,
    winner_node_id TEXT,
    evidence_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    idempotency_key TEXT PRIMARY KEY,
    shard_key TEXT NOT NULL,
    first_request_id TEXT NOT NULL,
    first_node_id TEXT NOT NULL,
    first_time INTEGER NOT NULL,
    first_receipt_id TEXT NOT NULL,
    first_receipt_no TEXT NOT NULL,
    success_time INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS confirmed_executions (
    execution_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    receipt_id TEXT NOT NULL,
    receipt_no TEXT NOT NULL,
    confirmed_time INTEGER NOT NULL,
    shard_key TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    node_id TEXT NOT NULL,
    UNIQUE(receipt_id)
);

CREATE TABLE IF NOT EXISTS summary (
    shard_key TEXT PRIMARY KEY,
    request_total INTEGER NOT NULL,
    success_count INTEGER NOT NULL,
    duplicate_blocked_count INTEGER NOT NULL,
    switch_collision_blocked_count INTEGER NOT NULL,
    qualification_rejected_count INTEGER NOT NULL,
    ownership_rejected_count INTEGER NOT NULL,
    accepted_count INTEGER NOT NULL,
    pending_count INTEGER NOT NULL,
    failed_count INTEGER NOT NULL,
    unowned_duration_seconds INTEGER NOT NULL,
    observed_duration_seconds INTEGER NOT NULL,
    timeline_segment_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    command TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    independent_mismatch_count INTEGER NOT NULL,
    truth_mismatch_count INTEGER NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_mismatches (
    mismatch_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    check_name TEXT NOT NULL,
    request_id TEXT,
    expected_json TEXT,
    actual_json TEXT,
    detail TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_time_type ON event_log(event_time, event_type);
CREATE INDEX IF NOT EXISTS idx_candidates_shard_time ON candidate_evaluations(shard_key, evaluated_at);
CREATE INDEX IF NOT EXISTS idx_timeline_shard_time ON ownership_timeline(shard_key, segment_start);
CREATE INDEX IF NOT EXISTS idx_decisions_shard_time ON request_decisions(shard_key, arrival_time);
CREATE INDEX IF NOT EXISTS idx_decisions_decision ON request_decisions(decision);
CREATE INDEX IF NOT EXISTS idx_interceptions_shard ON interceptions(shard_key, request_time);
CREATE INDEX IF NOT EXISTS idx_requests_key ON requests(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_receipts_request ON receipts(request_id);
CREATE INDEX IF NOT EXISTS idx_executions_shard ON confirmed_executions(shard_key, confirmed_time);
"""


def connect_database(db_path: str | Path, reset: bool = True) -> sqlite3.Connection:
    target = Path(db_path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target))
    conn.row_factory = sqlite3.Row
    if reset:
        table_names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        for table_name in table_names:
            conn.execute(f"DROP TABLE IF EXISTS {table_name}")
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    return conn


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _segment_row(segment: TimelineSegment) -> tuple[Any, ...]:
    return (
        segment.shard_key,
        segment.start_time,
        segment.end_time,
        segment.state,
        segment.node_id,
        segment.lease_generation,
        segment.lease_id,
        segment.previous_node_id,
        segment.previous_generation,
        segment.change_time,
        segment.trigger_event_id,
        segment.reason_code,
        segment.reason_detail,
        _json_dumps(segment.candidate_sequence),
        segment.reason_time,
    )


def persist_result(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    manifest: TaskManifest,
    result: KernelResult,
    config_path: str | Path | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("DELETE FROM meta")
    meta_values = {
        "schema_version": str(config.get("schema_version", 1)),
        "seed": str(config.get("seed", "")),
        "config_path": str(config_path or config.get("_config_path", "")),
        "persisted_at_utc": now,
        "observation_start": str(config.get("observation", {}).get("start", "")),
        "observation_end": str(config.get("observation", {}).get("end", "")),
        "interval_boundary": str(config.get("kernel", {}).get("interval_boundary", "half_open")),
        "issues": _json_dumps(result.issues),
    }
    conn.executemany("INSERT INTO meta(key, value) VALUES(?, ?)", list(meta_values.items()))

    conn.execute("DELETE FROM task_rejections")
    conn.executemany(
        """
        INSERT INTO task_rejections(source_file, line_no, raw_row_json, reasons_json)
        VALUES (?, ?, ?, ?)
        """,
        [
            (
                rejection.source_file,
                rejection.line_no,
                _json_dumps(rejection.raw_row),
                _json_dumps(list(rejection.reasons)),
            )
            for rejection in manifest.rejections
        ],
    )

    conn.execute("DELETE FROM tasks")
    conn.executemany(
        """
        INSERT INTO tasks(task_id, shard_key, period_seconds, priority, idempotency_prefix,
                         source_file, source_line)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                task.task_id,
                task.shard_key,
                task.period_seconds,
                task.priority,
                task.idempotency_prefix,
                task.source_file,
                task.source_line,
            )
            for task in manifest.tasks
        ],
    )

    conn.execute("DELETE FROM event_log")
    conn.executemany(
        """
        INSERT INTO event_log(event_id, seq, event_time, event_type, source_file, payload_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                str(event.get("event_id", f"EVT-{index:05d}")),
                int(event.get("seq", index)),
                int(event.get("time", 0)),
                str(event.get("type", "")),
                None,
                _json_dumps(event),
            )
            for index, event in enumerate(result.events)
        ],
    )

    conn.execute("DELETE FROM leases")
    conn.executemany(
        """
        INSERT INTO leases(lease_id, shard_key, node_id, generation, start_time, end_time,
                           action, event_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                lease.lease_id,
                lease.shard_key,
                lease.node_id,
                lease.generation,
                lease.start_time,
                lease.end_time,
                lease.action,
                lease.event_id,
            )
            for lease in extract_leases(result.events)
        ],
    )

    conn.execute("DELETE FROM candidate_evaluations")
    conn.executemany(
        """
        INSERT INTO candidate_evaluations(shard_key, evaluated_at, context, request_id, node_id,
            rank, priority, alive, supports_shard, included, decision, reason, evidence_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                row["shard_key"],
                row["evaluated_at"],
                row["context"],
                row["request_id"],
                row["node_id"],
                row["rank"],
                row["priority"],
                row["alive"],
                row["supports_shard"],
                row["included"],
                row["decision"],
                row["reason"],
                _json_dumps(row["evidence_json"]),
            )
            for row in result.candidate_rows
        ],
    )

    conn.execute("DELETE FROM ownership_timeline")
    timeline_rows = [
        _segment_row(segment)
        for segments in result.timeline.values()
        for segment in segments
    ]
    conn.executemany(
        """
        INSERT INTO ownership_timeline(shard_key, segment_start, segment_end, state, node_id,
            lease_generation, lease_id, previous_node_id, previous_generation, change_time,
            trigger_event_id, reason_code, reason_detail, candidate_sequence_json, reason_time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        timeline_rows,
    )

    conn.execute("DELETE FROM ownership_current")
    for shard_key, segments in result.timeline.items():
        current = segments[-1]
        conn.execute(
            """
            INSERT INTO ownership_current(shard_key, state, node_id, lease_generation, lease_id,
                segment_start, reason_code, reason_detail, reason_time, updated_at, candidate_sequence_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                shard_key,
                current.state,
                current.node_id,
                current.lease_generation,
                current.lease_id,
                current.start_time,
                current.reason_code,
                current.reason_detail,
                current.reason_time,
                now,
                _json_dumps(current.candidate_sequence),
            ),
        )

    conn.execute("DELETE FROM requests")
    conn.executemany(
        """
        INSERT INTO requests(request_id, event_id, seq, arrival_time, shard_key, task_id,
            exec_seq, idempotency_key, submit_node_id, expected_json, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                request["request_id"],
                request["event_id"],
                request["seq"],
                request["time"],
                request["shard_key"],
                request["task_id"],
                int(request["exec_seq"]),
                request["idempotency_key"],
                request["node_id"],
                _json_dumps(request["expected"]) if request.get("expected") is not None else None,
                _json_dumps(request["raw_event"]),
            )
            for request in result.requests
        ],
    )

    conn.execute("DELETE FROM receipts")
    conn.executemany(
        """
        INSERT INTO receipts(receipt_id, event_id, seq, receipt_time, request_id, receipt_no,
            status, node_id, idempotency_key, shard_key, payload_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                receipt["receipt_id"],
                receipt["event_id"],
                receipt["seq"],
                receipt["time"],
                receipt["request_id"],
                receipt["receipt_no"],
                receipt["status"],
                receipt["node_id"],
                receipt["idempotency_key"],
                receipt["shard_key"],
                _json_dumps(receipt["raw_event"]),
            )
            for receipt in result.receipts
        ],
    )

    conn.execute("DELETE FROM request_decisions")
    decision_columns = [
        "request_id", "event_id", "arrival_time", "seq", "shard_key", "task_id", "exec_seq",
        "idempotency_key", "submit_node_id", "idem_check", "idem_hit",
        "first_execution_node_id", "first_execution_time", "first_receipt_id",
        "first_receipt_no", "decision", "decision_reason_code", "decision_reason_detail",
        "block_type", "block_category", "arbitration_type", "switch_window_start",
        "switch_window_end", "winner_request_id", "winner_node_id",
        "evaluated_owner_node_id", "evaluated_generation", "exec_status", "receipt_id",
        "receipt_no", "executed_time",
    ]
    conn.executemany(
        f"""
        INSERT INTO request_decisions ({", ".join(decision_columns)})
        VALUES ({", ".join("?" for _ in decision_columns)})
        """,
        [tuple(decision[column] for column in decision_columns) for decision in result.decisions],
    )

    conn.execute("DELETE FROM interceptions")
    interception_columns = [
        "request_id", "interception_type", "block_category", "reason_code", "reason_detail",
        "shard_key", "idempotency_key", "request_time", "submit_node_id",
        "first_execution_node_id", "first_execution_time", "first_receipt_id",
        "first_receipt_no", "switch_window_start", "switch_window_end",
        "winner_request_id", "winner_node_id", "evidence_json",
    ]
    conn.executemany(
        f"""
        INSERT INTO interceptions ({", ".join(interception_columns)})
        VALUES ({", ".join("?" for _ in interception_columns)})
        """,
        [
            tuple(
                _json_dumps(item[column]) if column == "evidence_json" else item[column]
                for column in interception_columns
            )
            for item in result.interceptions
        ],
    )

    conn.execute("DELETE FROM idempotency_keys")
    conn.executemany(
        """
        INSERT INTO idempotency_keys(idempotency_key, shard_key, first_request_id, first_node_id,
            first_time, first_receipt_id, first_receipt_no, success_time)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                item["idempotency_key"],
                item["shard_key"],
                item["first_request_id"],
                item["first_node_id"],
                item["first_time"],
                item["first_receipt_id"],
                item["first_receipt_no"],
                item["success_time"],
            )
            for item in result.idempotency_keys
        ],
    )

    conn.execute("DELETE FROM confirmed_executions")
    conn.executemany(
        """
        INSERT INTO confirmed_executions(request_id, receipt_id, receipt_no, confirmed_time,
            shard_key, idempotency_key, node_id)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        [
            (
                item["request_id"],
                item["receipt_id"],
                item["receipt_no"],
                item["confirmed_time"],
                item["shard_key"],
                item["idempotency_key"],
                item["node_id"],
            )
            for item in result.executions
        ],
    )

    conn.execute("DELETE FROM summary")
    summary_columns = [
        "shard_key", "request_total", "success_count", "duplicate_blocked_count",
        "switch_collision_blocked_count", "qualification_rejected_count",
        "ownership_rejected_count", "accepted_count", "pending_count", "failed_count",
        "unowned_duration_seconds", "observed_duration_seconds", "timeline_segment_count",
    ]
    conn.executemany(
        f"INSERT INTO summary ({', '.join(summary_columns)}) VALUES ({', '.join('?' for _ in summary_columns)})",
        [tuple(row[column] for column in summary_columns) for row in result.summary],
    )
    conn.commit()
