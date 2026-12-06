"""SQLite persistence and trace queries for batch runs."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .models import RunResult
from .util import json_default, json_number


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed TEXT,
    config_json TEXT NOT NULL,
    events_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS candidates (
    run_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    window_no INTEGER NOT NULL,
    window_start REAL NOT NULL,
    window_end REAL NOT NULL,
    member_count INTEGER NOT NULL,
    occupied_duration REAL NOT NULL,
    effective_duration REAL NOT NULL,
    fill_duration REAL NOT NULL,
    hole_duration REAL NOT NULL,
    hole_rate REAL NOT NULL,
    fill_cost REAL NOT NULL,
    cost_limit REAL NOT NULL,
    within_cost_limit INTEGER NOT NULL,
    status TEXT NOT NULL,
    capacity_chunk_index INTEGER NOT NULL,
    member_job_ids_json TEXT NOT NULL,
    child_batch_ids_json TEXT NOT NULL,
    deferred_job_ids_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS batches (
    run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    window_no INTEGER NOT NULL,
    window_start REAL NOT NULL,
    window_end REAL NOT NULL,
    dispatch_start REAL NOT NULL,
    dispatch_end REAL NOT NULL,
    sequence_within_window INTEGER NOT NULL,
    parent_batch_id TEXT,
    split_depth INTEGER NOT NULL,
    capacity INTEGER NOT NULL,
    member_count INTEGER NOT NULL,
    occupied_duration REAL NOT NULL,
    effective_duration REAL NOT NULL,
    fill_duration REAL NOT NULL,
    hole_duration REAL NOT NULL,
    hole_rate REAL NOT NULL,
    fill_cost REAL NOT NULL,
    cost_limit REAL NOT NULL,
    within_cost_limit INTEGER NOT NULL,
    generated_by TEXT NOT NULL,
    job_order_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, batch_id)
);

CREATE TABLE IF NOT EXISTS batch_members (
    run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    original_arrival_time REAL NOT NULL,
    origin_window_no INTEGER NOT NULL,
    audio_duration REAL NOT NULL,
    effective_duration REAL NOT NULL,
    target_text_length REAL NOT NULL,
    priority REAL NOT NULL,
    cost_allocation REAL NOT NULL,
    hole_allocation REAL NOT NULL,
    fill_contribution REAL NOT NULL,
    carried_over INTEGER NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, batch_id, job_id)
);

CREATE TABLE IF NOT EXISTS jobs (
    run_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    job_id TEXT NOT NULL,
    arrival_time REAL,
    audio_duration REAL,
    target_text_length REAL,
    priority REAL,
    origin_window_no INTEGER,
    outcome TEXT NOT NULL,
    reason_code TEXT,
    reason_text TEXT,
    target_window_no INTEGER,
    target_batch_id TEXT,
    validation_error_code TEXT,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, event_seq)
);

CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    job_id TEXT NOT NULL,
    outcome TEXT NOT NULL,
    reason_code TEXT,
    reason_text TEXT,
    origin_window_no INTEGER,
    target_window_no INTEGER,
    target_batch_id TEXT,
    deferred INTEGER NOT NULL,
    defer_history_json TEXT NOT NULL,
    validation_error_code TEXT,
    details_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, event_seq)
);

CREATE TABLE IF NOT EXISTS validation_errors (
    run_id TEXT NOT NULL,
    issue_seq INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    error_code TEXT NOT NULL,
    job_id TEXT NOT NULL,
    field TEXT,
    value_json TEXT,
    message TEXT NOT NULL,
    stage TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, issue_seq)
);

CREATE TABLE IF NOT EXISTS conservation_checks (
    run_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    window_no INTEGER NOT NULL,
    reference_id TEXT NOT NULL,
    parent_cost REAL NOT NULL,
    child_cost REAL NOT NULL,
    delta REAL NOT NULL,
    tolerance REAL NOT NULL,
    status TEXT NOT NULL,
    child_batch_ids_json TEXT NOT NULL,
    deferred_job_ids_json TEXT NOT NULL,
    details_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, check_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_job_id ON jobs(run_id, job_id);
CREATE INDEX IF NOT EXISTS idx_batches_window ON batches(run_id, window_no);
CREATE INDEX IF NOT EXISTS idx_candidates_window ON candidates(run_id, window_no);
CREATE INDEX IF NOT EXISTS idx_decisions_job ON decisions(run_id, job_id);
CREATE INDEX IF NOT EXISTS idx_decisions_window ON decisions(run_id, origin_window_no);
CREATE INDEX IF NOT EXISTS idx_validation_job ON validation_errors(run_id, job_id);
CREATE INDEX IF NOT EXISTS idx_conservation_window ON conservation_checks(run_id, window_no);
"""


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=json_default, separators=(",", ":"))


def _loads(value: str | None) -> Any:
    if value is None:
        return None
    return json.loads(value)


class SQLiteStore:
    """Persists a run and provides trace queries by job ID or window number."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            parent = Path(self.path).expanduser().resolve().parent
            parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(SCHEMA)

    def save_run(self, result: RunResult) -> str:
        result_dict = result.to_dict()
        config_dict = result.config.to_dict()
        created_at = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            for table in (
                "runs",
                "candidates",
                "batches",
                "batch_members",
                "jobs",
                "decisions",
                "validation_errors",
                "conservation_checks",
            ):
                connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (result.run_id,))

            connection.execute(
                """
                INSERT INTO runs(run_id, created_at, seed, config_json, events_json,
                                 summary_json, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result.run_id,
                    created_at,
                    str(result.seed) if result.seed is not None else None,
                    _dump(config_dict),
                    _dump(result.input_events),
                    _dump(result.summary),
                    _dump(result_dict),
                ),
            )

            for candidate in result.candidates:
                record = candidate.to_dict()
                connection.execute(
                    """
                    INSERT INTO candidates(
                        run_id, candidate_id, window_no, window_start, window_end,
                        member_count, occupied_duration, effective_duration,
                        fill_duration, hole_duration, hole_rate, fill_cost,
                        cost_limit, within_cost_limit, status, capacity_chunk_index,
                        member_job_ids_json, child_batch_ids_json,
                        deferred_job_ids_json, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        candidate.candidate_id,
                        candidate.window_no,
                        json_number(candidate.window_start),
                        json_number(candidate.window_end),
                        candidate.metrics.member_count,
                        json_number(candidate.metrics.occupied_duration),
                        json_number(candidate.metrics.effective_duration),
                        json_number(candidate.metrics.fill_duration),
                        json_number(candidate.metrics.hole_duration),
                        json_number(candidate.metrics.hole_rate),
                        json_number(candidate.metrics.fill_cost),
                        json_number(candidate.cost_limit),
                        int(candidate.within_cost_limit),
                        candidate.status,
                        candidate.capacity_chunk_index,
                        _dump(candidate.member_job_ids),
                        _dump(candidate.child_batch_ids),
                        _dump(candidate.deferred_job_ids),
                        _dump(record),
                    ),
                )

            for batch in result.batches:
                record = batch.to_dict()
                connection.execute(
                    """
                    INSERT INTO batches(
                        run_id, batch_id, window_no, window_start, window_end,
                        dispatch_start, dispatch_end, sequence_within_window,
                        parent_batch_id, split_depth, capacity, member_count,
                        occupied_duration, effective_duration, fill_duration,
                        hole_duration, hole_rate, fill_cost, cost_limit,
                        within_cost_limit, generated_by, job_order_json, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        batch.batch_id,
                        batch.window_no,
                        json_number(batch.window_start),
                        json_number(batch.window_end),
                        json_number(batch.dispatch_start),
                        json_number(batch.dispatch_end),
                        batch.sequence_within_window,
                        batch.parent_batch_id,
                        batch.split_depth,
                        batch.capacity,
                        batch.metrics.member_count,
                        json_number(batch.metrics.occupied_duration),
                        json_number(batch.metrics.effective_duration),
                        json_number(batch.metrics.fill_duration),
                        json_number(batch.metrics.hole_duration),
                        json_number(batch.metrics.hole_rate),
                        json_number(batch.metrics.fill_cost),
                        json_number(batch.cost_limit),
                        int(batch.within_cost_limit),
                        batch.generated_by,
                        _dump(batch.job_ids),
                        _dump(record),
                    ),
                )
                for member in batch.members:
                    member_record = member.to_dict()
                    connection.execute(
                        """
                        INSERT INTO batch_members(
                            run_id, batch_id, job_id, position,
                            original_arrival_time, origin_window_no,
                            audio_duration, effective_duration, target_text_length,
                            priority, cost_allocation, hole_allocation,
                            fill_contribution, carried_over, record_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            result.run_id,
                            batch.batch_id,
                            member.job.job_id,
                            member.position,
                            json_number(member.job.arrival_time),
                            member.job.origin_window_no,
                            json_number(member.job.audio_duration),
                            json_number(member.job.effective_duration),
                            json_number(member.job.target_text_length),
                            json_number(member.job.priority),
                            json_number(member.cost_allocation),
                            json_number(member.hole_allocation),
                            json_number(member.fill_contribution),
                            int(member.carried_over),
                            _dump(member_record),
                        ),
                    )

            decision_by_event: dict[int, Any] = {}
            for decision in result.decisions:
                decision_by_event[decision.event_seq] = decision
                record = decision.to_dict()
                connection.execute(
                    """
                    INSERT INTO decisions(
                        run_id, event_seq, job_id, outcome, reason_code, reason_text,
                        origin_window_no, target_window_no, target_batch_id, deferred,
                        defer_history_json, validation_error_code, details_json,
                        record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        decision.event_seq,
                        decision.job_id,
                        decision.outcome,
                        decision.reason_code,
                        decision.reason,
                        decision.origin_window_no,
                        decision.target_window_no,
                        decision.target_batch_id,
                        int(decision.deferred),
                        _dump([item.to_dict() for item in decision.defer_history]),
                        decision.validation_error_code,
                        _dump(decision.details),
                        _dump(record),
                    ),
                )

            for job in result.jobs:
                decision = decision_by_event.get(job.event_seq)
                record = job.to_dict()
                if decision is not None:
                    record.update(
                        {
                            "outcome": decision.outcome,
                            "reason_code": decision.reason_code,
                            "target_window_no": decision.target_window_no,
                            "target_batch_id": decision.target_batch_id,
                        }
                    )
                connection.execute(
                    """
                    INSERT INTO jobs(
                        run_id, event_seq, job_id, arrival_time, audio_duration,
                        target_text_length, priority, origin_window_no, outcome,
                        reason_code, reason_text, target_window_no, target_batch_id,
                        validation_error_code, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        job.event_seq,
                        job.job_id,
                        json_number(job.arrival_time),
                        json_number(job.audio_duration),
                        json_number(job.target_text_length),
                        json_number(job.priority),
                        job.origin_window_no,
                        decision.outcome if decision else "SCHEDULED",
                        decision.reason_code if decision else None,
                        decision.reason if decision else None,
                        decision.target_window_no if decision else None,
                        decision.target_batch_id if decision else None,
                        None,
                        _dump(record),
                    ),
                )

            for issue in result.validation_errors:
                raw = (
                    result.input_events[issue.event_seq]
                    if 0 <= issue.event_seq < len(result.input_events)
                    else {}
                )
                raw_dict = raw if isinstance(raw, dict) else {}
                raw_arrival = raw_dict.get("arrival_time")
                raw_audio = raw_dict.get("audio_duration")
                raw_text = raw_dict.get("target_text_length")
                raw_priority = raw_dict.get("priority")
                issue_record = issue.to_dict()
                connection.execute(
                    """
                    INSERT OR IGNORE INTO jobs(
                        run_id, event_seq, job_id, arrival_time, audio_duration,
                        target_text_length, priority, origin_window_no, outcome,
                        reason_code, reason_text, target_window_no, target_batch_id,
                        validation_error_code, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        issue.event_seq,
                        issue.job_id,
                        raw_arrival if isinstance(raw_arrival, (int, float)) else None,
                        raw_audio if isinstance(raw_audio, (int, float)) else None,
                        raw_text if isinstance(raw_text, (int, float)) else None,
                        raw_priority if isinstance(raw_priority, (int, float)) else None,
                        None,
                        "REJECTED",
                        "VALIDATION_ERROR",
                        issue.message,
                        None,
                        None,
                        issue.error_code,
                        _dump(issue_record),
                    ),
                )

            for seq, issue in enumerate(result.validation_errors):
                connection.execute(
                    """
                    INSERT INTO validation_errors(
                        run_id, issue_seq, event_seq, error_code, job_id, field,
                        value_json, message, stage, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        seq,
                        issue.event_seq,
                        issue.error_code,
                        issue.job_id,
                        issue.field,
                        _dump(issue.value),
                        issue.message,
                        issue.stage,
                        _dump(issue.to_dict()),
                    ),
                )

            for check in result.conservation_checks:
                connection.execute(
                    """
                    INSERT INTO conservation_checks(
                        run_id, check_id, scope, window_no, reference_id,
                        parent_cost, child_cost, delta, tolerance, status,
                        child_batch_ids_json, deferred_job_ids_json,
                        details_json, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.run_id,
                        check.check_id,
                        check.scope,
                        check.window_no,
                        check.reference_id,
                        json_number(check.parent_cost),
                        json_number(check.child_cost),
                        json_number(check.delta),
                        json_number(check.tolerance),
                        check.status,
                        _dump(check.child_batch_ids),
                        _dump(check.deferred_job_ids),
                        _dump(check.details),
                        _dump(check.to_dict()),
                    ),
                )
        return result.run_id

    def latest_run_id(self) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT run_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        return str(row["run_id"]) if row else None

    def list_runs(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT run_id, created_at, seed, summary_json
                FROM runs ORDER BY created_at DESC, rowid DESC
                """
            ).fetchall()
        return [
            {
                "run_id": row["run_id"],
                "created_at": row["created_at"],
                "seed": row["seed"],
                "summary": _loads(row["summary_json"]),
            }
            for row in rows
        ]

    def load_run(self, run_id: str | None = None) -> dict[str, Any] | None:
        run_id = run_id or self.latest_run_id()
        if not run_id:
            return None
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "run_id": row["run_id"],
            "created_at": row["created_at"],
            "seed": int(row["seed"]) if row["seed"] is not None else None,
            "config": _loads(row["config_json"]),
            "events": _loads(row["events_json"]),
            "summary": _loads(row["summary_json"]),
            "result": _loads(row["result_json"]),
        }

    def load_result(self, run_id: str | None = None) -> dict[str, Any] | None:
        record = self.load_run(run_id)
        return record["result"] if record else None

    def query_job(self, job_id: str, run_id: str | None = None) -> dict[str, Any]:
        run_id = run_id or self.latest_run_id()
        if not run_id:
            raise KeyError("no run stored in database")
        with self._connect() as connection:
            job_rows = connection.execute(
                """
                SELECT * FROM jobs
                WHERE run_id = ? AND job_id = ?
                ORDER BY event_seq
                """,
                (run_id, job_id),
            ).fetchall()
            if not job_rows:
                return {
                    "run_id": run_id,
                    "query_type": "job",
                    "job_id": job_id,
                    "found": False,
                    "matches": [],
                }

            matches: list[dict[str, Any]] = []
            for job_row in job_rows:
                event_seq = job_row["event_seq"]
                decision_row = connection.execute(
                    "SELECT record_json FROM decisions WHERE run_id = ? AND event_seq = ?",
                    (run_id, event_seq),
                ).fetchone()
                issue_rows = connection.execute(
                    """
                    SELECT record_json FROM validation_errors
                    WHERE run_id = ? AND job_id = ? AND event_seq = ?
                    ORDER BY issue_seq
                    """,
                    (run_id, job_id, event_seq),
                ).fetchall()
                target_batch_id = job_row["target_batch_id"]
                batch_row = (
                    connection.execute(
                        "SELECT record_json FROM batches WHERE run_id = ? AND batch_id = ?",
                        (run_id, target_batch_id),
                    ).fetchone()
                    if target_batch_id
                    else None
                )
                member_rows = (
                    connection.execute(
                        """
                        SELECT record_json FROM batch_members
                        WHERE run_id = ? AND batch_id = ?
                        ORDER BY position
                        """,
                        (run_id, target_batch_id),
                    ).fetchall()
                    if target_batch_id
                    else []
                )
                match = {
                    "event_seq": event_seq,
                    "job": _loads(job_row["record_json"]),
                    "decision": _loads(decision_row["record_json"])
                    if decision_row
                    else {
                        "event_seq": event_seq,
                        "job_id": job_id,
                        "outcome": job_row["outcome"],
                        "reason_code": job_row["reason_code"],
                        "reason": job_row["reason_text"],
                        "target_window_no": job_row["target_window_no"],
                        "target_batch_id": target_batch_id,
                        "validation_error_code": job_row["validation_error_code"],
                    },
                    "target_batch": _loads(batch_row["record_json"])
                    if batch_row
                    else None,
                    "target_batch_member_cost_breakdown": [
                        _loads(row["record_json"]) for row in member_rows
                    ],
                    "validation_errors": [
                        _loads(row["record_json"]) for row in issue_rows
                    ],
                    "reason_chain": (
                        _loads(decision_row["record_json"]).get("defer_history", [])
                        if decision_row
                        else []
                    ),
                }
                matches.append(match)
        root = {
            "run_id": run_id,
            "query_type": "job",
            "job_id": job_id,
            "found": True,
            "match_count": len(matches),
            "matches": matches,
        }
        first = matches[0]
        root.update(
            {
                "job": first["job"],
                "decision": first["decision"],
                "target_batch": first["target_batch"],
                "target_batch_member_cost_breakdown": first[
                    "target_batch_member_cost_breakdown"
                ],
                "validation_errors": first["validation_errors"],
            }
        )
        return root

    def query_window(
        self,
        window_no: int,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        run_id = run_id or self.latest_run_id()
        if not run_id:
            raise KeyError("no run stored in database")
        with self._connect() as connection:
            candidate_rows = connection.execute(
                """
                SELECT record_json FROM candidates
                WHERE run_id = ? AND window_no = ?
                ORDER BY candidate_id
                """,
                (run_id, window_no),
            ).fetchall()
            batch_rows = connection.execute(
                """
                SELECT record_json FROM batches
                WHERE run_id = ? AND window_no = ?
                ORDER BY sequence_within_window, batch_id
                """,
                (run_id, window_no),
            ).fetchall()
            decision_rows = connection.execute(
                """
                SELECT record_json FROM decisions
                WHERE run_id = ? AND origin_window_no = ?
                ORDER BY event_seq
                """,
                (run_id, window_no),
            ).fetchall()
            into_rows = connection.execute(
                """
                SELECT record_json FROM decisions
                WHERE run_id = ? AND target_window_no = ?
                ORDER BY event_seq
                """,
                (run_id, window_no),
            ).fetchall()
            check_rows = connection.execute(
                """
                SELECT record_json FROM conservation_checks
                WHERE run_id = ? AND window_no = ?
                ORDER BY scope, check_id
                """,
                (run_id, window_no),
            ).fetchall()
            member_rows = connection.execute(
                """
                SELECT batch_id, record_json FROM batch_members
                WHERE run_id = ? AND batch_id IN (
                    SELECT batch_id FROM batches WHERE run_id = ? AND window_no = ?
                )
                ORDER BY batch_id, position
                """,
                (run_id, run_id, window_no),
            ).fetchall()

        candidates = [_loads(row["record_json"]) for row in candidate_rows]
        batches = [_loads(row["record_json"]) for row in batch_rows]
        decisions = [_loads(row["record_json"]) for row in decision_rows]
        decisions_into = [_loads(row["record_json"]) for row in into_rows]
        checks = [_loads(row["record_json"]) for row in check_rows]
        members: dict[str, list[Any]] = {}
        for row in member_rows:
            members.setdefault(row["batch_id"], []).append(_loads(row["record_json"]))

        window_start = None
        window_end = None
        source = batches[0] if batches else candidates[0] if candidates else None
        if source:
            window_start = source.get("window_start")
            window_end = source.get("window_end")
        return {
            "run_id": run_id,
            "query_type": "window",
            "window_no": window_no,
            "found": bool(candidates or batches or decisions or decisions_into),
            "window_start": window_start,
            "window_end": window_end,
            "timeline": {
                "window_no": window_no,
                "window_start": window_start,
                "window_end": window_end,
                "batches": batches,
            },
            "candidates": candidates,
            "batches": batches,
            "decisions_for_jobs_originating_here": decisions,
            "decisions_into_this_window": decisions_into,
            "batch_member_cost_breakdown": members,
            "conservation_checks": checks,
        }

