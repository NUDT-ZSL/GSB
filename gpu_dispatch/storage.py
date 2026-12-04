"""SQLite accounting store with one atomic committed checkpoint per round."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .engine import SchedulerEngine

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    status TEXT NOT NULL,
    current_round INTEGER NOT NULL DEFAULT 0,
    finished_round INTEGER,
    input_snapshot TEXT NOT NULL,
    result_json TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS instances (
    run_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    memory_capacity INTEGER NOT NULL,
    compute_capacity INTEGER NOT NULL,
    resident_versions_json TEXT NOT NULL,
    role TEXT,
    PRIMARY KEY (run_id, instance_id)
);

CREATE TABLE IF NOT EXISTS diagnostics (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    code TEXT NOT NULL,
    reason_json TEXT NOT NULL,
    source_order INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id, source_order)
);

CREATE TABLE IF NOT EXISTS requests (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    slack_order INTEGER NOT NULL,
    model_type TEXT NOT NULL,
    model_version TEXT NOT NULL,
    arrival INTEGER NOT NULL,
    compute INTEGER NOT NULL,
    deadline INTEGER NOT NULL,
    slack INTEGER NOT NULL,
    memory_required INTEGER NOT NULL,
    preemptible INTEGER NOT NULL,
    duplicate_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS feasibility (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    feasible INTEGER NOT NULL,
    reason TEXT NOT NULL,
    version_resident INTEGER NOT NULL,
    memory_fits INTEGER NOT NULL,
    memory_required INTEGER NOT NULL,
    memory_capacity INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id, instance_id)
);

CREATE TABLE IF NOT EXISTS no_fit (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    code TEXT NOT NULL,
    category TEXT NOT NULL,
    evidence_code TEXT NOT NULL,
    evidence TEXT NOT NULL,
    candidate_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS assignments (
    run_id TEXT NOT NULL,
    assignment_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    instance_id TEXT NOT NULL,
    model_version TEXT NOT NULL,
    start_round INTEGER NOT NULL,
    end_round INTEGER,
    remaining_before INTEGER NOT NULL,
    executed_slots INTEGER NOT NULL,
    memory_required INTEGER NOT NULL,
    compute_occupancy INTEGER NOT NULL,
    state TEXT NOT NULL,
    preemption_id TEXT,
    recovery_id TEXT,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, assignment_id)
);

CREATE TABLE IF NOT EXISTS occupancy_curve (
    run_id TEXT NOT NULL,
    logical_round INTEGER NOT NULL,
    instance_id TEXT NOT NULL,
    memory_used INTEGER NOT NULL,
    compute_used INTEGER NOT NULL,
    version_groups_json TEXT NOT NULL,
    active_requests_json TEXT NOT NULL,
    PRIMARY KEY (run_id, logical_round, instance_id)
);

CREATE TABLE IF NOT EXISTS preemption_events (
    run_id TEXT NOT NULL,
    preemption_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    preemptor_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    at_round INTEGER NOT NULL,
    remaining_amount INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, preemption_id)
);

CREATE TABLE IF NOT EXISTS recovery_records (
    run_id TEXT NOT NULL,
    recovery_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    preemption_id TEXT NOT NULL,
    recovery_round INTEGER NOT NULL,
    instance_id TEXT NOT NULL,
    wait_before_recovery INTEGER NOT NULL,
    slack_at_recovery INTEGER NOT NULL,
    delay_candidate INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, recovery_id)
);

CREATE TABLE IF NOT EXISTS completions (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    completion_time INTEGER NOT NULL,
    first_start_round INTEGER,
    final_instance_id TEXT NOT NULL,
    executed_units INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS request_runtime (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    status TEXT NOT NULL,
    remaining INTEGER NOT NULL,
    executed_units INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL,
    preemption_count INTEGER NOT NULL,
    recovery_count INTEGER NOT NULL,
    completion_time INTEGER,
    delay_candidate INTEGER NOT NULL,
    updated_round INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS violations (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    category TEXT NOT NULL,
    overdue_amount INTEGER,
    completion_time INTEGER,
    reason_code TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS round_checkpoints (
    run_id TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    logical_round INTEGER NOT NULL,
    state_json TEXT NOT NULL,
    committed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (run_id, round_no)
);

CREATE INDEX IF NOT EXISTS idx_occupancy_round ON occupancy_curve(run_id, logical_round);
CREATE INDEX IF NOT EXISTS idx_violations_category ON violations(run_id, category);
"""


def remove_database_files(db_path: Path | str) -> None:
    path = Path(db_path)
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


class SchedulerStore:
    def __init__(self, db_path: Path | str):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=30000")

    def close(self) -> None:
        self.conn.close()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def initialize_run(
        self,
        run_id: str,
        bundle: dict[str, Any],
        initial_state: dict[str, Any],
    ) -> None:
        self.init_schema()
        seed = int(bundle.get("seed", 20261205))
        with self.conn:
            self.conn.execute("DELETE FROM runs WHERE run_id=?", (run_id,))
            self.conn.execute(
                """
                INSERT INTO runs(run_id, seed, status, current_round, input_snapshot)
                VALUES (?, ?, 'running', 0, ?)
                """,
                (run_id, seed, json.dumps(bundle, ensure_ascii=False, sort_keys=True)),
            )
            for instance in bundle["instances"]:
                self.conn.execute(
                    """
                    INSERT INTO instances
                        (run_id, instance_id, memory_capacity, compute_capacity,
                         resident_versions_json, role)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        instance["instance_id"],
                        instance["memory_capacity"],
                        instance["compute_capacity"],
                        json.dumps(instance["resident_versions"], ensure_ascii=False),
                        instance.get("role", ""),
                    ),
                )
            for source_order, diagnostic in enumerate(bundle.get("diagnostics", [])):
                self.conn.execute(
                    """
                    INSERT INTO diagnostics(run_id, request_id, code, reason_json, source_order)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        diagnostic["request_id"],
                        diagnostic["code"],
                        json.dumps(diagnostic, ensure_ascii=False, sort_keys=True),
                        source_order,
                    ),
                )
            for request in bundle["requests"]:
                self.conn.execute(
                    """
                    INSERT INTO requests
                        (run_id, request_id, slack_order, model_type, model_version,
                         arrival, compute, deadline, slack, memory_required,
                         preemptible, duplicate_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request["request_id"],
                        request["slack_order"],
                        request["model_type"],
                        request["model_version"],
                        request["arrival"],
                        request["compute"],
                        request["deadline"],
                        request["slack"],
                        request["memory_required"],
                        1 if request["preemptible"] else 0,
                        request.get("duplicate_count", 1),
                    ),
                )
            for match in bundle["feasibility"]:
                self.conn.execute(
                    """
                    INSERT INTO feasibility
                        (run_id, request_id, instance_id, feasible, reason,
                         version_resident, memory_fits, memory_required, memory_capacity)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        match["request_id"],
                        match["instance_id"],
                        1 if match["feasible"] else 0,
                        match["reason"],
                        1 if match["version_resident"] else 0,
                        1 if match["memory_fits_static_capacity"] else 0,
                        match["memory_required"],
                        match["memory_capacity"],
                    ),
                )
            for no_fit in bundle.get("no_fit", []):
                self.conn.execute(
                    """
                    INSERT INTO no_fit
                        (run_id, request_id, code, category, evidence_code, evidence,
                         candidate_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        no_fit["request_id"],
                        no_fit["code"],
                        no_fit["category"],
                        no_fit["evidence_code"],
                        no_fit["evidence"],
                        json.dumps(no_fit.get("candidate_instance_ids", []), ensure_ascii=False),
                    ),
                )
            self._upsert_checkpoint(run_id, 0, 0, initial_state)
            self.conn.execute(
                "UPDATE runs SET updated_at=CURRENT_TIMESTAMP WHERE run_id=?",
                (run_id,),
            )

    def _upsert_checkpoint(
        self, run_id: str, round_no: int, logical_round: int, state: dict[str, Any]
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO round_checkpoints(run_id, round_no, logical_round, state_json)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(run_id, round_no) DO UPDATE SET
                logical_round=excluded.logical_round,
                state_json=excluded.state_json,
                committed_at=CURRENT_TIMESTAMP
            """,
            (run_id, round_no, logical_round, json.dumps(state, ensure_ascii=False, sort_keys=True)),
        )

    def commit_round(self, engine: SchedulerEngine, run_id: str) -> None:
        state = engine.state
        round_no = int(state["current_round"])
        logical_round = round_no - 1
        last_curve = state["curves"][-1] if state["curves"] else None
        with self.conn:
            if last_curve is not None:
                for instance_row in last_curve["instances"]:
                    self.conn.execute(
                        """
                        INSERT OR REPLACE INTO occupancy_curve
                            (run_id, logical_round, instance_id, memory_used, compute_used,
                             version_groups_json, active_requests_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            int(last_curve["round"]),
                            instance_row["instance_id"],
                            instance_row["memory_used"],
                            instance_row["compute_used"],
                            json.dumps(instance_row["version_groups"], ensure_ascii=False, sort_keys=True),
                            json.dumps(instance_row["active_requests"], ensure_ascii=False, sort_keys=True),
                        ),
                    )

            for segment in state["assignments"]:
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO assignments
                        (run_id, assignment_id, request_id, attempt_no, instance_id,
                         model_version, start_round, end_round, remaining_before,
                         executed_slots, memory_required, compute_occupancy, state,
                         preemption_id, recovery_id, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        segment["assignment_id"],
                        segment["request_id"],
                        segment["attempt_no"],
                        segment["instance_id"],
                        segment["model_version"],
                        segment["start_round"],
                        segment.get("end_round"),
                        segment["remaining_before"],
                        segment["executed_slots"],
                        segment["memory_required"],
                        segment["compute_occupancy"],
                        segment["state"],
                        segment.get("preemption_id"),
                        segment.get("recovery_id"),
                        json.dumps(segment, ensure_ascii=False, sort_keys=True),
                    ),
                )

            for event in state["preemptions"]:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO preemption_events
                        (run_id, preemption_id, request_id, preemptor_id, instance_id,
                         at_round, remaining_amount, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        event["preemption_id"],
                        event["request_id"],
                        event["preemptor_id"],
                        event["instance_id"],
                        event["at_round"],
                        event["remaining_amount"],
                        json.dumps(event, ensure_ascii=False, sort_keys=True),
                    ),
                )

            for record in state["recoveries"]:
                self.conn.execute(
                    """
                    INSERT OR IGNORE INTO recovery_records
                        (run_id, recovery_id, request_id, preemption_id, recovery_round,
                         instance_id, wait_before_recovery, slack_at_recovery,
                         delay_candidate, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        record["recovery_id"],
                        record["request_id"],
                        record["preemption_id"],
                        record["recovery_round"],
                        record["instance_id"],
                        record["wait_before_recovery"],
                        record["slack_at_recovery"],
                        1 if record["delay_candidate"] else 0,
                        json.dumps(record, ensure_ascii=False, sort_keys=True),
                    ),
                )

            for completion in state["completions"].values():
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO completions
                        (run_id, request_id, completion_time, first_start_round,
                         final_instance_id, executed_units, attempt_count, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        completion["request_id"],
                        completion["completion_time"],
                        completion.get("first_start_round"),
                        completion["final_instance_id"],
                        completion["executed_units"],
                        completion["attempt_count"],
                        json.dumps(completion, ensure_ascii=False, sort_keys=True),
                    ),
                )

            for request_id, runtime in state["runtime"].items():
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO request_runtime
                        (run_id, request_id, status, remaining, executed_units,
                         attempt_count, preemption_count, recovery_count,
                         completion_time, delay_candidate, updated_round)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request_id,
                        runtime["status"],
                        runtime["remaining"],
                        runtime["executed_units"],
                        runtime["attempt_count"],
                        runtime["preemption_count"],
                        runtime["recovery_count"],
                        runtime.get("completion_time"),
                        1 if runtime.get("delay_candidate") else 0,
                        round_no,
                    ),
                )

            self._upsert_checkpoint(run_id, round_no, logical_round, state)
            self.conn.execute(
                "UPDATE runs SET current_round=?, updated_at=CURRENT_TIMESTAMP WHERE run_id=?",
                (round_no, run_id),
            )

    def write_final(self, engine: SchedulerEngine, result: dict[str, Any], run_id: str) -> None:
        state = engine.state
        with self.conn:
            self.conn.execute("DELETE FROM violations WHERE run_id=?", (run_id,))
            for violation in result["violations"]:
                overdue = violation.get("overdue_amount")
                self.conn.execute(
                    """
                    INSERT INTO violations
                        (run_id, request_id, category, overdue_amount, completion_time,
                         reason_code, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        violation["request_id"],
                        violation["category"],
                        int(overdue) if overdue is not None else None,
                        violation.get("completion_time"),
                        violation["reason_code"],
                        json.dumps(violation, ensure_ascii=False, sort_keys=True),
                    ),
                )
            self._upsert_checkpoint(
                run_id,
                int(state["current_round"]),
                int(state["current_round"]) - 1,
                state,
            )
            self.conn.execute(
                """
                UPDATE runs
                SET status='completed', finished_round=?, current_round=?,
                    result_json=?, updated_at=CURRENT_TIMESTAMP
                WHERE run_id=?
                """,
                (
                    int(state["current_round"]),
                    int(state["current_round"]),
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    run_id,
                ),
            )

    def latest_run(self) -> tuple[str, dict[str, Any]]:
        row = self.conn.execute(
            "SELECT run_id, input_snapshot FROM runs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if row is None:
            raise KeyError("No scheduler run found in database")
        return row["run_id"], json.loads(row["input_snapshot"])

    def latest_checkpoint(self, run_id: str | None = None) -> tuple[str, dict[str, Any]]:
        if run_id is None:
            run_id, _ = self.latest_run()
        row = self.conn.execute(
            """
            SELECT state_json FROM round_checkpoints
            WHERE run_id=? ORDER BY round_no DESC LIMIT 1
            """,
            (run_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"No checkpoint for run {run_id}")
        return run_id, json.loads(row["state_json"])

    def table_counts(self) -> dict[str, int]:
        tables = [
            "runs", "instances", "diagnostics", "requests", "feasibility", "no_fit",
            "assignments", "occupancy_curve", "preemption_events", "recovery_records",
            "completions", "request_runtime", "violations", "round_checkpoints",
        ]
        return {
            table: int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in tables
        }
