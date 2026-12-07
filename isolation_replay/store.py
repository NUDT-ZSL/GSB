"""SQLite persistence and evidence-chain query helpers."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Mapping, Optional

if TYPE_CHECKING:
    from .engine import RunResult


def _json_dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_load(value: str) -> Any:
    return json.loads(value)


def ensure_database_writable(path: str | Path) -> Path:
    """Create the parent directory and verify SQLite can commit a probe."""

    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        connection = sqlite3.connect(db_path)
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("CREATE TABLE IF NOT EXISTS _write_probe (id INTEGER)")
        connection.execute("DELETE FROM _write_probe")
        connection.commit()
        connection.execute("DROP TABLE IF EXISTS _write_probe")
        connection.commit()
        connection.close()
    except sqlite3.Error as exc:
        raise PermissionError(f"SQLite 数据库路径不可写: {db_path}") from exc
    return db_path


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    config_hash TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    source_line INTEGER NOT NULL,
    record_type TEXT NOT NULL,
    source_team TEXT NOT NULL,
    target_team TEXT NOT NULL,
    equipment_id TEXT NOT NULL,
    topic TEXT NOT NULL,
    request_time TEXT NOT NULL,
    operation TEXT NOT NULL,
    wants_subscription INTEGER NOT NULL,
    wants_write INTEGER NOT NULL,
    labels_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS load_errors (
    run_id TEXT NOT NULL,
    error_seq INTEGER NOT NULL,
    source_file TEXT NOT NULL,
    source_line INTEGER NOT NULL,
    request_id TEXT NOT NULL,
    team TEXT NOT NULL,
    field TEXT NOT NULL,
    reason TEXT NOT NULL,
    raw_value TEXT NOT NULL,
    PRIMARY KEY (run_id, error_seq)
);
CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    target_team TEXT NOT NULL,
    target_channel TEXT,
    admitted INTEGER NOT NULL,
    subscription_admitted INTEGER,
    subscription_rule_id TEXT,
    subscription_reason TEXT NOT NULL,
    write_admitted INTEGER,
    write_rule_id TEXT,
    write_reason TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    missing_rules_json TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS violations (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    source_team TEXT NOT NULL,
    target_team TEXT NOT NULL,
    topic TEXT NOT NULL,
    request_time TEXT NOT NULL,
    violation_types_json TEXT NOT NULL,
    boundary_rule_ids_json TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    cross_team INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS deliveries (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    delivery_seq INTEGER NOT NULL,
    channel_name TEXT,
    status TEXT NOT NULL,
    delivered INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    message_id TEXT NOT NULL,
    sender_account_id TEXT,
    receiver_account_id TEXT,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS team_reports (
    run_id TEXT NOT NULL,
    team TEXT NOT NULL,
    valid_request_count INTEGER NOT NULL,
    admitted_count INTEGER NOT NULL,
    subscription_intercepted_count INTEGER NOT NULL,
    write_intercepted_count INTEGER NOT NULL,
    load_error_count INTEGER NOT NULL,
    violation_count INTEGER NOT NULL,
    subscription_violation_count INTEGER NOT NULL,
    write_violation_count INTEGER NOT NULL,
    delivered_count INTEGER NOT NULL,
    delivery_failed_count INTEGER NOT NULL,
    not_admitted_count INTEGER NOT NULL,
    report_json TEXT NOT NULL,
    PRIMARY KEY (run_id, team)
);
CREATE TABLE IF NOT EXISTS reports (
    run_id TEXT PRIMARY KEY,
    report_json TEXT NOT NULL
);
"""


class EvidenceStore:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = ensure_database_writable(database_path)
        with self.connect() as connection:
            connection.executescript(_SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    def save_run(self, result: "RunResult") -> None:
        run_meta = result.run_metadata
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            for table in (
                "requests",
                "load_errors",
                "decisions",
                "violations",
                "deliveries",
                "team_reports",
                "reports",
            ):
                connection.execute(
                    f"DELETE FROM {table} WHERE run_id = ?", (result.run_id,)
                )
            connection.execute(
                """
                INSERT INTO runs (run_id, seed, config_hash, input_fingerprint)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    seed = excluded.seed,
                    config_hash = excluded.config_hash,
                    input_fingerprint = excluded.input_fingerprint
                """,
                (
                    result.run_id,
                    run_meta["seed"],
                    run_meta["config_hash"],
                    run_meta["input_fingerprint"],
                ),
            )

            connection.executemany(
                """
                INSERT INTO requests (
                    run_id, request_id, sequence, source_file, source_line,
                    record_type, source_team, target_team, equipment_id, topic,
                    request_time, operation, wants_subscription, wants_write,
                    labels_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        request.request_id,
                        request.sequence,
                        request.source_file,
                        request.source_line,
                        request.record_type,
                        request.source_team,
                        request.target_team,
                        request.equipment_id,
                        request.topic,
                        request.request_time,
                        request.operation,
                        int(request.wants_subscription),
                        int(request.wants_write),
                        _json_dump(dict(request.labels)),
                    )
                    for request in result.requests
                ],
            )
            connection.executemany(
                """
                INSERT INTO load_errors (
                    run_id, error_seq, source_file, source_line, request_id,
                    team, field, reason, raw_value
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        error.error_seq,
                        error.source_file,
                        error.source_line,
                        error.request_id,
                        error.team,
                        error.field,
                        error.reason,
                        error.raw_value,
                    )
                    for error in result.load_errors
                ],
            )
            connection.executemany(
                """
                INSERT INTO decisions (
                    run_id, request_id, sequence, target_team, target_channel,
                    admitted, subscription_admitted, subscription_rule_id,
                    subscription_reason, write_admitted, write_rule_id,
                    write_reason, reason_code, reason, missing_rules_json,
                    trace_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        decision.request_id,
                        decision.sequence,
                        decision.target_team,
                        decision.target_channel,
                        int(decision.admitted),
                        (
                            None
                            if decision.subscription_admitted is None
                            else int(decision.subscription_admitted)
                        ),
                        decision.subscription_rule_id,
                        decision.subscription_reason,
                        (
                            None
                            if decision.write_admitted is None
                            else int(decision.write_admitted)
                        ),
                        decision.write_rule_id,
                        decision.write_reason,
                        decision.reason_code,
                        decision.reason,
                        _json_dump(list(decision.missing_rules)),
                        _json_dump(dict(decision.trace)),
                    )
                    for decision in result.decisions
                ],
            )
            connection.executemany(
                """
                INSERT INTO violations (
                    run_id, request_id, sequence, source_team, target_team, topic,
                    request_time, violation_types_json, boundary_rule_ids_json,
                    reasons_json, cross_team
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        violation.request_id,
                        violation.sequence,
                        violation.source_team,
                        violation.target_team,
                        violation.topic,
                        violation.request_time,
                        _json_dump(list(violation.violation_types)),
                        _json_dump(list(violation.boundary_rule_ids)),
                        _json_dump(list(violation.reasons)),
                        int(violation.cross_team),
                    )
                    for violation in result.violations
                ],
            )
            connection.executemany(
                """
                INSERT INTO deliveries (
                    run_id, request_id, delivery_seq, channel_name, status,
                    delivered, reason_code, reason, message_id,
                    sender_account_id, receiver_account_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        delivery.request_id,
                        delivery.delivery_seq,
                        delivery.channel_name,
                        delivery.status,
                        int(delivery.delivered),
                        delivery.reason_code,
                        delivery.reason,
                        delivery.message_id,
                        delivery.sender_account_id,
                        delivery.receiver_account_id,
                    )
                    for delivery in result.deliveries
                ],
            )
            connection.executemany(
                """
                INSERT INTO team_reports (
                    run_id, team, valid_request_count, admitted_count,
                    subscription_intercepted_count, write_intercepted_count,
                    load_error_count, violation_count,
                    subscription_violation_count, write_violation_count,
                    delivered_count, delivery_failed_count, not_admitted_count,
                    report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        result.run_id,
                        report.team,
                        report.valid_request_count,
                        report.admitted_count,
                        report.subscription_intercepted_count,
                        report.write_intercepted_count,
                        report.load_error_count,
                        report.violation_count,
                        report.subscription_violation_count,
                        report.write_violation_count,
                        report.delivered_count,
                        report.delivery_failed_count,
                        report.not_admitted_count,
                        _json_dump(report.to_dict()),
                    )
                    for report in result.team_reports
                ],
            )
            connection.execute(
                "INSERT INTO reports (run_id, report_json) VALUES (?, ?)",
                (result.run_id, _json_dump(result.report)),
            )
            connection.commit()

    def _latest_run(self, connection: sqlite3.Connection, table: str, column: str, value: str) -> Optional[str]:
        row = connection.execute(
            f"SELECT run_id FROM {table} WHERE {column} = ? ORDER BY rowid DESC LIMIT 1",
            (value,),
        ).fetchone()
        return str(row["run_id"]) if row else None

    def latest_run_id(self) -> Optional[str]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT run_id FROM runs ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            return str(row["run_id"]) if row else None

    def get_run_report(self, run_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self.connect() as connection:
            selected = run_id or self.latest_run_id()
            if selected is None:
                return None
            row = connection.execute(
                "SELECT report_json FROM reports WHERE run_id = ?", (selected,)
            ).fetchone()
            return _json_load(row["report_json"]) if row else None

    def get_request_evidence(
        self, request_id: str, run_id: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        with self.connect() as connection:
            selected = run_id or self._latest_run(
                connection, "requests", "request_id", request_id
            )
            if selected is None:
                selected = self._latest_run(
                    connection, "load_errors", "request_id", request_id
                )
            if selected is None:
                return None
            request_row = connection.execute(
                "SELECT * FROM requests WHERE run_id = ? AND request_id = ?",
                (selected, request_id),
            ).fetchone()
            decision_row = connection.execute(
                "SELECT * FROM decisions WHERE run_id = ? AND request_id = ?",
                (selected, request_id),
            ).fetchone()
            violation_row = connection.execute(
                "SELECT * FROM violations WHERE run_id = ? AND request_id = ?",
                (selected, request_id),
            ).fetchone()
            delivery_row = connection.execute(
                "SELECT * FROM deliveries WHERE run_id = ? AND request_id = ?",
                (selected, request_id),
            ).fetchone()
            error_rows = connection.execute(
                "SELECT * FROM load_errors WHERE run_id = ? AND request_id = ? ORDER BY error_seq",
                (selected, request_id),
            ).fetchall()
            run_row = connection.execute(
                "SELECT * FROM runs WHERE run_id = ?", (selected,)
            ).fetchone()
            if request_row is None and not error_rows:
                return None
            return {
                "run": dict(run_row) if run_row else None,
                "request": self._request_dict(request_row) if request_row else None,
                "decision": self._decision_dict(decision_row) if decision_row else None,
                "violation": self._violation_dict(violation_row) if violation_row else None,
                "delivery": self._delivery_dict(delivery_row) if delivery_row else None,
                "load_errors": [dict(row) for row in error_rows],
            }

    def get_team_evidence(
        self, team: str, run_id: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        with self.connect() as connection:
            selected = run_id or self._latest_run(
                connection, "team_reports", "team", team
            )
            if selected is None:
                return None
            report_row = connection.execute(
                "SELECT report_json FROM team_reports WHERE run_id = ? AND team = ?",
                (selected, team),
            ).fetchone()
            if report_row is None:
                return None
            request_rows = connection.execute(
                """
                SELECT request_id FROM requests
                WHERE run_id = ? AND (source_team = ? OR target_team = ?)
                ORDER BY sequence
                """,
                (selected, team, team),
            ).fetchall()
            chains = [
                self.get_request_evidence(str(row["request_id"]), selected)
                for row in request_rows
            ]
            errors = connection.execute(
                "SELECT * FROM load_errors WHERE run_id = ? AND team = ? ORDER BY error_seq",
                (selected, team),
            ).fetchall()
            return {
                "run_id": selected,
                "team_report": _json_load(report_row["report_json"]),
                "load_errors": [dict(row) for row in errors],
                "evidence_chains": [chain for chain in chains if chain is not None],
            }

    @staticmethod
    def _request_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "sequence": row["sequence"],
            "source_file": row["source_file"],
            "source_line": row["source_line"],
            "record_type": row["record_type"],
            "source_team": row["source_team"],
            "target_team": row["target_team"],
            "equipment_id": row["equipment_id"],
            "topic": row["topic"],
            "request_time": row["request_time"],
            "operation": row["operation"],
            "wants_subscription": bool(row["wants_subscription"]),
            "wants_write": bool(row["wants_write"]),
            "labels": _json_load(row["labels_json"]),
        }

    @staticmethod
    def _decision_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "sequence": row["sequence"],
            "target_team": row["target_team"],
            "target_channel": row["target_channel"],
            "admitted": bool(row["admitted"]),
            "subscription_admitted": (
                None
                if row["subscription_admitted"] is None
                else bool(row["subscription_admitted"])
            ),
            "subscription_rule_id": row["subscription_rule_id"],
            "subscription_reason": row["subscription_reason"],
            "write_admitted": (
                None if row["write_admitted"] is None else bool(row["write_admitted"])
            ),
            "write_rule_id": row["write_rule_id"],
            "write_reason": row["write_reason"],
            "reason_code": row["reason_code"],
            "reason": row["reason"],
            "missing_rules": _json_load(row["missing_rules_json"]),
            "trace": _json_load(row["trace_json"]),
        }

    @staticmethod
    def _violation_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "request_id": row["request_id"],
            "sequence": row["sequence"],
            "source_team": row["source_team"],
            "target_team": row["target_team"],
            "topic": row["topic"],
            "request_time": row["request_time"],
            "violation_types": _json_load(row["violation_types_json"]),
            "boundary_rule_ids": _json_load(row["boundary_rule_ids_json"]),
            "reasons": _json_load(row["reasons_json"]),
            "cross_team": bool(row["cross_team"]),
        }

    @staticmethod
    def _delivery_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "delivery_seq": row["delivery_seq"],
            "request_id": row["request_id"],
            "channel_name": row["channel_name"],
            "status": row["status"],
            "delivered": bool(row["delivered"]),
            "reason_code": row["reason_code"],
            "reason": row["reason"],
            "message_id": row["message_id"],
            "sender_account_id": row["sender_account_id"],
            "receiver_account_id": row["receiver_account_id"],
        }
