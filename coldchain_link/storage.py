from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import canonical_hash, jsonable
from .loader import InputBundle


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    input_dir TEXT,
    seed TEXT,
    raw_event_count INTEGER NOT NULL,
    accepted_total INTEGER NOT NULL,
    rejected_total INTEGER NOT NULL,
    simulation_end_at TEXT,
    result_hash TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS link_configs (
    config_version TEXT PRIMARY KEY,
    effective_at TEXT NOT NULL,
    token_refill_rate TEXT NOT NULL,
    burst_capacity TEXT NOT NULL,
    window_seconds TEXT NOT NULL,
    window_step_seconds TEXT NOT NULL,
    queue_capacity INTEGER NOT NULL,
    one_way_delay_seconds TEXT NOT NULL,
    freshness_seconds TEXT NOT NULL,
    contract_rate TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    first_seen_run_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_configs (
    run_id TEXT NOT NULL,
    config_version TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (run_id, config_version)
);

CREATE TABLE IF NOT EXISTS rejections (
    run_id TEXT NOT NULL,
    input_index INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    sequence_no INTEGER,
    cabin_id TEXT,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    PRIMARY KEY (run_id, input_index, event_id)
);

CREATE TABLE IF NOT EXISTS event_accounts (
    run_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    cargo_key TEXT,
    cabin_id TEXT,
    sequence_no INTEGER,
    priority TEXT,
    priority_rank INTEGER,
    collected_at TEXT,
    sent_at TEXT,
    clock_skew INTEGER,
    config_version TEXT,
    deadline_at TEXT,
    enqueued_at TEXT,
    dequeued_at TEXT,
    bucket_at TEXT,
    timeout_at TEXT,
    dropped_at TEXT,
    actual_dequeue_at TEXT,
    window_id TEXT,
    disposition_window_id TEXT,
    tokens_before TEXT,
    tokens_after TEXT,
    tokens_consumed TEXT,
    queue_wait_seconds TEXT,
    excess_seconds TEXT,
    final_status TEXT NOT NULL,
    drop_id TEXT,
    timeout_id TEXT,
    drop_reason_code TEXT,
    drop_reason TEXT,
    account_json TEXT NOT NULL,
    PRIMARY KEY (run_id, event_id)
);

CREATE TABLE IF NOT EXISTS token_ledger (
    run_id TEXT NOT NULL,
    ledger_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sequence_no INTEGER,
    cabin_id TEXT,
    priority TEXT,
    bucket_at TEXT NOT NULL,
    config_version TEXT,
    token_cost TEXT,
    tokens_before TEXT,
    tokens_after TEXT,
    tokens_consumed TEXT,
    window_id TEXT,
    window_start_at TEXT,
    window_end_at TEXT,
    queue_wait_seconds TEXT,
    ledger_json TEXT NOT NULL,
    PRIMARY KEY (run_id, ledger_id)
);

CREATE TABLE IF NOT EXISTS queue_snapshots (
    run_id TEXT NOT NULL,
    snapshot_seq INTEGER NOT NULL,
    operation TEXT NOT NULL,
    at TEXT NOT NULL,
    event_id TEXT,
    sequence_no INTEGER,
    entry_json TEXT NOT NULL,
    PRIMARY KEY (run_id, snapshot_seq)
);

CREATE TABLE IF NOT EXISTS drop_records (
    run_id TEXT NOT NULL,
    drop_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sequence_no INTEGER,
    cabin_id TEXT,
    priority TEXT,
    dropped_at TEXT,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    window_id TEXT,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, drop_id)
);

CREATE TABLE IF NOT EXISTS timeout_records (
    run_id TEXT NOT NULL,
    timeout_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sequence_no INTEGER,
    cabin_id TEXT,
    priority TEXT,
    deadline_at TEXT,
    actual_dequeue_at TEXT,
    excess_seconds TEXT,
    window_id TEXT,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, timeout_id)
);

CREATE TABLE IF NOT EXISTS capacity_triggers (
    run_id TEXT NOT NULL,
    trigger_seq INTEGER NOT NULL,
    at TEXT NOT NULL,
    trigger_event_id TEXT,
    trigger_sequence_no INTEGER,
    cabin_id TEXT,
    config_version TEXT,
    queue_capacity INTEGER,
    queue_length_after_push INTEGER,
    trigger_json TEXT NOT NULL,
    PRIMARY KEY (run_id, trigger_seq)
);

CREATE TABLE IF NOT EXISTS window_accounts (
    run_id TEXT NOT NULL,
    window_id TEXT NOT NULL,
    window_number INTEGER,
    start_at TEXT,
    end_at TEXT,
    config_version TEXT,
    contract_rate TEXT,
    successful_event_count INTEGER,
    token_consumed TEXT,
    average_token_rate TEXT,
    verdict TEXT,
    account_json TEXT NOT NULL,
    PRIMARY KEY (run_id, window_id)
);

CREATE TABLE IF NOT EXISTS advice_records (
    run_id TEXT PRIMARY KEY,
    advice_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_run_cabin_window
    ON event_accounts(run_id, cabin_id, disposition_window_id, window_id);
CREATE INDEX IF NOT EXISTS idx_drops_run_cabin_window
    ON drop_records(run_id, cabin_id, window_id);
CREATE INDEX IF NOT EXISTS idx_timeouts_run_cabin_window
    ON timeout_records(run_id, cabin_id, window_id);
CREATE INDEX IF NOT EXISTS idx_ledger_run_cabin_window
    ON token_ledger(run_id, cabin_id, window_id);
"""


def connect_database(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def save_run(
    db_path: str | Path,
    bundle: InputBundle,
    result: dict[str, Any],
    advice: dict[str, Any] | None = None,
    run_id: str | None = None,
    created_at: str | None = None,
) -> str:
    """Atomically persist one complete run in a single SQLite transaction."""
    safe_result = jsonable(result)
    resolved_run_id = str(run_id or safe_result.get("run_id") or "RUN-COLDCHAIN")
    created = created_at or datetime.now(timezone.utc).isoformat()
    result_hash = canonical_hash(
        {
            key: value
            for key, value in safe_result.items()
            if key not in {"accounts", "queue_snapshots", "drop_records", "timeout_records"}
        }
    )

    conn = connect_database(db_path)
    try:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        # Idempotent rerun with the same run id replaces only that run's rows.
        for table in (
            "advice_records",
            "window_accounts",
            "capacity_triggers",
            "timeout_records",
            "drop_records",
            "queue_snapshots",
            "token_ledger",
            "event_accounts",
            "rejections",
            "run_configs",
            "runs",
        ):
            conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (resolved_run_id,))

        summary = {
            "run_id": resolved_run_id,
            "raw_event_count": safe_result["raw_event_count"],
            "accepted_total": safe_result["accepted_total"],
            "rejected_total": safe_result["rejected_total"],
            "counts": safe_result["counts"],
            "conservation_ok": safe_result["conservation_ok"],
            "window_verdicts": [
                {"window_id": w["window_id"], "verdict": w["verdict"]}
                for w in safe_result["window_accounts"]
            ],
        }
        conn.execute(
            """
            INSERT INTO runs (
                run_id, created_at, input_dir, seed, raw_event_count,
                accepted_total, rejected_total, simulation_end_at,
                result_hash, summary_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_run_id,
                created,
                safe_result.get("input_dir"),
                str(safe_result.get("seed") or ""),
                safe_result["raw_event_count"],
                safe_result["accepted_total"],
                safe_result["rejected_total"],
                safe_result.get("simulation_end_at"),
                result_hash,
                json.dumps(summary, ensure_ascii=False),
            ),
        )

        for position, config in enumerate(bundle.configs):
            config_dict = config.to_dict()
            conn.execute(
                """
                INSERT OR IGNORE INTO link_configs (
                    config_version, effective_at, token_refill_rate, burst_capacity,
                    window_seconds, window_step_seconds, queue_capacity,
                    one_way_delay_seconds, freshness_seconds, contract_rate,
                    raw_json, first_seen_run_id, first_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    config.config_version,
                    config_dict["effective_at"],
                    config_dict["token_refill_rate"],
                    config_dict["burst_capacity"],
                    config_dict["window_seconds"],
                    config_dict["window_step_seconds"],
                    config.queue_capacity,
                    config_dict["one_way_delay_seconds"],
                    config_dict["freshness_seconds"],
                    config_dict["contract_average_rate"],
                    json.dumps(config_dict, ensure_ascii=False),
                    resolved_run_id,
                    created,
                ),
            )
            conn.execute(
                "INSERT INTO run_configs(run_id, config_version, position) VALUES (?, ?, ?)",
                (resolved_run_id, config.config_version, position),
            )

        for rejection in bundle.rejections:
            row = rejection.to_dict()
            conn.execute(
                """
                INSERT INTO rejections (
                    run_id, input_index, event_id, sequence_no, cabin_id,
                    reason_code, reason, reasons_json, raw_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    rejection.input_index,
                    rejection.event_id,
                    rejection.sequence_no,
                    rejection.cabin_id,
                    rejection.reason_code,
                    rejection.reason,
                    json.dumps(rejection.reasons, ensure_ascii=False),
                    json.dumps(rejection.raw, ensure_ascii=False),
                ),
            )

        for account in safe_result["accounts"]:
            conn.execute(
                """
                INSERT INTO event_accounts (
                    run_id, event_id, cargo_key, cabin_id, sequence_no, priority,
                    priority_rank, collected_at, sent_at, clock_skew, config_version,
                    deadline_at, enqueued_at, dequeued_at, bucket_at, timeout_at,
                    dropped_at, actual_dequeue_at, window_id, disposition_window_id,
                    tokens_before, tokens_after, tokens_consumed, queue_wait_seconds,
                    excess_seconds, final_status, drop_id, timeout_id,
                    drop_reason_code, drop_reason, account_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    resolved_run_id,
                    account["event_id"],
                    account.get("cargo_key"),
                    account.get("cabin_id"),
                    account.get("sequence_no"),
                    account.get("priority"),
                    account.get("priority_rank"),
                    account.get("collected_at"),
                    account.get("sent_at"),
                    1 if account.get("clock_skew") else 0,
                    account.get("config_version"),
                    account.get("deadline_at"),
                    account.get("enqueued_at"),
                    account.get("dequeued_at"),
                    account.get("bucket_at"),
                    account.get("timeout_at"),
                    account.get("dropped_at"),
                    account.get("actual_dequeue_at"),
                    account.get("window_id"),
                    account.get("disposition_window_id"),
                    account.get("tokens_before"),
                    account.get("tokens_after"),
                    account.get("tokens_consumed"),
                    account.get("queue_wait_seconds"),
                    account.get("excess_seconds"),
                    account["final_status"],
                    account.get("drop_id"),
                    account.get("timeout_id"),
                    account.get("drop_reason_code"),
                    account.get("drop_reason"),
                    json.dumps(account, ensure_ascii=False),
                ),
            )

        for ledger in safe_result["token_ledger"]:
            conn.execute(
                """
                INSERT INTO token_ledger (
                    run_id, ledger_id, event_id, sequence_no, cabin_id, priority,
                    bucket_at, config_version, token_cost, tokens_before, tokens_after,
                    tokens_consumed, window_id, window_start_at, window_end_at,
                    queue_wait_seconds, ledger_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    ledger["ledger_id"],
                    ledger["event_id"],
                    ledger["sequence_no"],
                    ledger["cabin_id"],
                    ledger["priority"],
                    ledger["bucket_at"],
                    ledger["config_version"],
                    ledger["token_cost"],
                    ledger["tokens_before"],
                    ledger["tokens_after"],
                    ledger["tokens_consumed"],
                    ledger["window_id"],
                    ledger["window_start_at"],
                    ledger["window_end_at"],
                    ledger["queue_wait_seconds"],
                    json.dumps(ledger, ensure_ascii=False),
                ),
            )

        for snapshot in safe_result["queue_snapshots"]:
            conn.execute(
                """
                INSERT INTO queue_snapshots (run_id, snapshot_seq, operation, at, event_id, sequence_no, entry_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    snapshot["snapshot_seq"],
                    snapshot["operation"],
                    snapshot["at"],
                    snapshot.get("event_id"),
                    snapshot.get("sequence_no"),
                    json.dumps(snapshot, ensure_ascii=False),
                ),
            )

        for drop in safe_result["drop_records"]:
            conn.execute(
                """
                INSERT INTO drop_records (
                    run_id, drop_id, event_id, sequence_no, cabin_id, priority,
                    dropped_at, reason_code, reason, window_id, record_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    drop["drop_id"],
                    drop["event_id"],
                    drop["sequence_no"],
                    drop["cabin_id"],
                    drop["priority"],
                    drop["dropped_at"],
                    drop["reason_code"],
                    drop["reason"],
                    drop["window_id"],
                    json.dumps(drop, ensure_ascii=False),
                ),
            )

        for timeout in safe_result["timeout_records"]:
            conn.execute(
                """
                INSERT INTO timeout_records (
                    run_id, timeout_id, event_id, sequence_no, cabin_id, priority,
                    deadline_at, actual_dequeue_at, excess_seconds, window_id, record_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    timeout["timeout_id"],
                    timeout["event_id"],
                    timeout["sequence_no"],
                    timeout["cabin_id"],
                    timeout["priority"],
                    timeout["deadline_at"],
                    timeout["actual_dequeue_at"],
                    timeout["excess_seconds"],
                    timeout["window_id"],
                    json.dumps(timeout, ensure_ascii=False),
                ),
            )

        for trigger in safe_result["capacity_triggers"]:
            conn.execute(
                """
                INSERT INTO capacity_triggers (
                    run_id, trigger_seq, at, trigger_event_id, trigger_sequence_no,
                    cabin_id, config_version, queue_capacity,
                    queue_length_after_push, trigger_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    trigger["trigger_seq"],
                    trigger["at"],
                    trigger["trigger_event_id"],
                    trigger["trigger_sequence_no"],
                    trigger["trigger_cabin_id"],
                    trigger["config_version"],
                    trigger["queue_capacity"],
                    trigger["queue_length_after_push"],
                    json.dumps(trigger, ensure_ascii=False),
                ),
            )

        for window in safe_result["window_accounts"]:
            conn.execute(
                """
                INSERT INTO window_accounts (
                    run_id, window_id, window_number, start_at, end_at, config_version,
                    contract_rate, successful_event_count, token_consumed,
                    average_token_rate, verdict, account_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_run_id,
                    window["window_id"],
                    window["window_number"],
                    window["start_at"],
                    window["end_at"],
                    window["config_version"],
                    window["contract_rate"],
                    window["successful_event_count"],
                    window["token_consumed"],
                    window["average_token_rate"],
                    window["verdict"],
                    json.dumps(window, ensure_ascii=False),
                ),
            )

        if advice is not None:
            conn.execute(
                "INSERT INTO advice_records(run_id, advice_json, created_at) VALUES (?, ?, ?)",
                (resolved_run_id, json.dumps(jsonable(advice), ensure_ascii=False), created),
            )

        conn.commit()
        return resolved_run_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def latest_run_id(db_path: str | Path) -> str | None:
    conn = connect_database(db_path)
    try:
        row = conn.execute("SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
        return str(row["run_id"]) if row else None
    finally:
        conn.close()


def query_events(
    db_path: str | Path,
    *,
    run_id: str | None = None,
    cabin_id: str | None = None,
    window_id: str | None = None,
    window_from: str | None = None,
    window_to: str | None = None,
    event_id: str | None = None,
    sequence_no: int | None = None,
    final_status: str | None = None,
) -> list[dict[str, Any]]:
    resolved_run = run_id or latest_run_id(db_path)
    if resolved_run is None:
        return []
    clauses = ["run_id = ?"]
    params: list[Any] = [resolved_run]
    if cabin_id:
        clauses.append("cabin_id = ?")
        params.append(cabin_id)
    if event_id:
        clauses.append("event_id = ?")
        params.append(event_id)
    if sequence_no is not None:
        clauses.append("sequence_no = ?")
        params.append(sequence_no)
    if final_status:
        clauses.append("final_status = ?")
        params.append(final_status.upper())
    if window_id:
        clauses.append("COALESCE(window_id, disposition_window_id) = ?")
        params.append(window_id)
    if window_from:
        clauses.append("COALESCE(window_id, disposition_window_id) >= ?")
        params.append(window_from)
    if window_to:
        clauses.append("COALESCE(window_id, disposition_window_id) <= ?")
        params.append(window_to)
    sql = f"SELECT * FROM event_accounts WHERE {' AND '.join(clauses)} ORDER BY sequence_no"
    conn = connect_database(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["account"] = json.loads(item.pop("account_json"))
            result.append(item)
        return result
    finally:
        conn.close()


def query_table(
    db_path: str | Path,
    table: str,
    *,
    run_id: str | None = None,
    cabin_id: str | None = None,
    window_id: str | None = None,
) -> list[dict[str, Any]]:
    allowed = {"drop_records", "timeout_records", "token_ledger", "window_accounts", "rejections"}
    if table not in allowed:
        raise ValueError(f"table not queryable: {table}")
    resolved_run = run_id or latest_run_id(db_path)
    if resolved_run is None:
        return []
    clauses = ["run_id = ?"]
    params: list[Any] = [resolved_run]
    if cabin_id and table in {"drop_records", "timeout_records", "token_ledger"}:
        clauses.append("cabin_id = ?")
        params.append(cabin_id)
    if window_id and table in {"drop_records", "timeout_records", "token_ledger", "window_accounts"}:
        clauses.append("window_id = ?")
        params.append(window_id)
    conn = connect_database(db_path)
    try:
        rows = conn.execute(
            f"SELECT * FROM {table} WHERE {' AND '.join(clauses)} ORDER BY "
            + ("window_number" if table == "window_accounts" else "rowid"),
            params,
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            json_column = {
                "drop_records": "record_json",
                "timeout_records": "record_json",
                "token_ledger": "ledger_json",
                "window_accounts": "account_json",
                "rejections": "raw_json",
            }[table]
            if json_column in item:
                item["record"] = json.loads(item.pop(json_column))
            output.append(item)
        return output
    finally:
        conn.close()
