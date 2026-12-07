"""SQLite persistence and application-based evidence lookup."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping


SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_schedules (
    schedule_id TEXT PRIMARY KEY,
    seed INTEGER,
    scenario TEXT,
    report_sha256 TEXT NOT NULL,
    initial_cycle_count INTEGER NOT NULL,
    rollback_count INTEGER NOT NULL,
    final_serializable INTEGER NOT NULL,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS schedule_applications (
    schedule_id TEXT NOT NULL,
    application_id TEXT NOT NULL,
    PRIMARY KEY (schedule_id, application_id),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE TABLE IF NOT EXISTS audit_operations (
    schedule_id TEXT NOT NULL,
    schedule_index INTEGER NOT NULL,
    tx_op_index INTEGER NOT NULL,
    tx_id TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    role TEXT NOT NULL,
    application_id TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    object_key TEXT NOT NULL,
    object_type TEXT NOT NULL,
    PRIMARY KEY (schedule_id, schedule_index),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE TABLE IF NOT EXISTS audit_dependencies (
    schedule_id TEXT NOT NULL,
    edge_id TEXT NOT NULL,
    from_tx TEXT NOT NULL,
    to_tx TEXT NOT NULL,
    dependency_type TEXT NOT NULL,
    object_key TEXT NOT NULL,
    from_op_index INTEGER NOT NULL,
    to_op_index INTEGER NOT NULL,
    is_direct INTEGER NOT NULL,
    intermediate_versions_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (schedule_id, edge_id),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE TABLE IF NOT EXISTS audit_cycles (
    schedule_id TEXT NOT NULL,
    source TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    cycle_id TEXT NOT NULL,
    transaction_sequence_json TEXT NOT NULL,
    dependency_types_json TEXT NOT NULL,
    min_timestamp INTEGER NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (schedule_id, source, round_no, cycle_id),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE TABLE IF NOT EXISTS audit_rounds (
    schedule_id TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    cycle_paths_json TEXT NOT NULL,
    rollback_transactions_json TEXT NOT NULL,
    PRIMARY KEY (schedule_id, round_no),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE TABLE IF NOT EXISTS audit_rollbacks (
    schedule_id TEXT NOT NULL,
    rollback_sequence INTEGER NOT NULL,
    round_no INTEGER NOT NULL,
    tx_id TEXT NOT NULL,
    timestamp INTEGER NOT NULL,
    role TEXT NOT NULL,
    role_level INTEGER NOT NULL,
    application_id TEXT NOT NULL,
    trigger_cycle_ids_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (schedule_id, rollback_sequence),
    FOREIGN KEY (schedule_id) REFERENCES approval_schedules(schedule_id)
);

CREATE INDEX IF NOT EXISTS idx_schedule_applications_app
    ON schedule_applications(application_id, schedule_id);
CREATE INDEX IF NOT EXISTS idx_audit_rollbacks_app
    ON audit_rollbacks(application_id, schedule_id);
"""


def canonical_json(value: Any) -> Any:
    return json.loads(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    )


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def report_fingerprint(report: Mapping[str, Any]) -> str:
    encoded = json_text(report).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def field_differences(
    expected: Any,
    actual: Any,
    path: str = "$",
) -> list[dict[str, Any]]:
    """Recursively compare every key, list item, and scalar field."""

    differences: list[dict[str, Any]] = []
    if type(expected) is not type(actual):
        differences.append(
            {
                "path": path,
                "kind": "type",
                "expected_type": type(expected).__name__,
                "actual_type": type(actual).__name__,
            }
        )
        return differences
    if isinstance(expected, dict):
        expected_keys = set(expected)
        actual_keys = set(actual)
        for key in sorted(expected_keys - actual_keys):
            differences.append({"path": f"{path}.{key}", "kind": "missing", "expected": expected[key]})
        for key in sorted(actual_keys - expected_keys):
            differences.append({"path": f"{path}.{key}", "kind": "unexpected", "actual": actual[key]})
        for key in sorted(expected_keys & actual_keys):
            differences.extend(field_differences(expected[key], actual[key], f"{path}.{key}"))
        return differences
    if isinstance(expected, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": path,
                    "kind": "length",
                    "expected_length": len(expected),
                    "actual_length": len(actual),
                }
            )
        for index in range(min(len(expected), len(actual))):
            differences.extend(field_differences(expected[index], actual[index], f"{path}[{index}]"))
        return differences
    if expected != actual:
        differences.append({"path": path, "kind": "value", "expected": expected, "actual": actual})
    return differences


class AuditStore:
    def __init__(self, path: str | Path = "audit.db") -> None:
        self.path = Path(path)
        if self.path.parent != Path("."):
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def __enter__(self) -> "AuditStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    def save_report(self, report: Mapping[str, Any]) -> dict[str, Any]:
        normalized = canonical_json(report)
        schedule_id = normalized["schedule_id"]
        fingerprint = report_fingerprint(normalized)
        existing = self.connection.execute(
            "SELECT report_sha256, report_json FROM approval_schedules WHERE schedule_id = ?",
            (schedule_id,),
        ).fetchone()
        if existing is not None:
            stored = json.loads(existing["report_json"])
            differences = field_differences(normalized, stored)
            return {
                "schedule_id": schedule_id,
                "status": "unchanged" if not differences else "mismatch",
                "rerun_identical": not differences,
                "field_differences": differences,
                "stored_fingerprint": existing["report_sha256"],
                "computed_fingerprint": fingerprint,
            }

        try:
            self.connection.execute("BEGIN IMMEDIATE")
            self.connection.execute(
                """
                INSERT INTO approval_schedules (
                    schedule_id, seed, scenario, report_sha256, initial_cycle_count,
                    rollback_count, final_serializable, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule_id,
                    normalized.get("seed"),
                    normalized.get("scenario"),
                    fingerprint,
                    normalized.get("cycle_count", len(normalized.get("detected_cycles", []))),
                    len(normalized.get("adjudication", {}).get("rolled_back_transactions", [])),
                    int(bool(normalized.get("final_serializable", False))),
                    json_text(normalized),
                ),
            )
            self._insert_evidence(normalized)
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return {
            "schedule_id": schedule_id,
            "status": "inserted",
            "rerun_identical": True,
            "field_differences": [],
            "stored_fingerprint": fingerprint,
            "computed_fingerprint": fingerprint,
        }

    def _insert_evidence(self, report: Mapping[str, Any]) -> None:
        schedule_id = report["schedule_id"]
        for application_id in report.get("application_ids", []):
            self.connection.execute(
                "INSERT OR IGNORE INTO schedule_applications (schedule_id, application_id) VALUES (?, ?)",
                (schedule_id, application_id),
            )
        for operation in report.get("operation_order", []):
            self.connection.execute(
                """
                INSERT INTO audit_operations (
                    schedule_id, schedule_index, tx_op_index, tx_id, timestamp, role,
                    application_id, operation_type, object_key, object_type
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule_id,
                    operation["schedule_index"],
                    operation["tx_op_index"],
                    operation["tx_id"],
                    operation["timestamp"],
                    operation["role"],
                    operation["application_id"],
                    operation["type"],
                    operation["object_key"],
                    operation["object_type"],
                ),
            )
        for edge in report.get("dependencies", []):
            self.connection.execute(
                """
                INSERT INTO audit_dependencies (
                    schedule_id, edge_id, from_tx, to_tx, dependency_type, object_key,
                    from_op_index, to_op_index, is_direct, intermediate_versions_json,
                    evidence_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule_id,
                    edge["edge_id"],
                    edge["from_tx"],
                    edge["to_tx"],
                    edge["dependency_type"],
                    edge["object_key"],
                    edge["from_op_index"],
                    edge["to_op_index"],
                    int(edge["direct"]),
                    json_text(edge["intermediate_versions"]),
                    json_text(edge),
                ),
            )
        for cycle in report.get("detected_cycles", []):
            self._insert_cycle(schedule_id, "initial", 0, cycle)
        for round_data in report.get("adjudication", {}).get("rounds", []):
            round_no = round_data["round_no"]
            self.connection.execute(
                """
                INSERT INTO audit_rounds (
                    schedule_id, round_no, cycle_paths_json, rollback_transactions_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    schedule_id,
                    round_no,
                    json_text(round_data["cycle_paths"]),
                    json_text(round_data["rollback_transactions"]),
                ),
            )
            for cycle in round_data["trigger_cycles"]:
                self._insert_cycle(schedule_id, "round", round_no, cycle)
        for record in report.get("adjudication", {}).get("rolled_back_transactions", []):
            self.connection.execute(
                """
                INSERT INTO audit_rollbacks (
                    schedule_id, rollback_sequence, round_no, tx_id, timestamp,
                    role, role_level, application_id, trigger_cycle_ids_json, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    schedule_id,
                    record["rollback_sequence"],
                    record["rollback_round"],
                    record["tx_id"],
                    record["timestamp"],
                    record["role"],
                    record["role_level"],
                    record["application_id"],
                    json_text(record["trigger_cycle_ids"]),
                    record["rule"],
                ),
            )

    def _insert_cycle(
        self,
        schedule_id: str,
        source: str,
        round_no: int,
        cycle: Mapping[str, Any],
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO audit_cycles (
                schedule_id, source, round_no, cycle_id, transaction_sequence_json,
                dependency_types_json, min_timestamp, evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                schedule_id,
                source,
                round_no,
                cycle["cycle_id"],
                json_text(cycle["transaction_sequence"]),
                json_text(cycle["dependency_types"]),
                cycle["min_timestamp"],
                json_text(cycle),
            ),
        )

    def get_report(self, schedule_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT report_json FROM approval_schedules WHERE schedule_id = ?",
            (schedule_id,),
        ).fetchone()
        return json.loads(row["report_json"]) if row is not None else None

    def query_by_application(self, application_id: str) -> list[dict[str, Any]]:
        """Return all rollback reasons and conflict-cycle evidence for an application."""

        schedule_rows = self.connection.execute(
            """
            SELECT s.schedule_id, s.seed, s.scenario, s.final_serializable, s.report_json
            FROM approval_schedules AS s
            JOIN schedule_applications AS a ON a.schedule_id = s.schedule_id
            WHERE a.application_id = ?
            ORDER BY s.created_at, s.schedule_id
            """,
            (application_id,),
        ).fetchall()
        results: list[dict[str, Any]] = []
        for row in schedule_rows:
            report = json.loads(row["report_json"])
            relevant_tx_ids = {
                tx["tx_id"]
                for tx in report.get("transactions", [])
                if tx.get("application_id") == application_id
            }
            rollback_rows = self.connection.execute(
                """
                SELECT rollback_sequence, round_no, tx_id, timestamp, role, role_level,
                       trigger_cycle_ids_json, reason
                FROM audit_rollbacks
                WHERE schedule_id = ? AND application_id = ?
                ORDER BY rollback_sequence
                """,
                (row["schedule_id"], application_id),
            ).fetchall()
            relevant_cycles = [
                cycle
                for cycle in report.get("detected_cycles", [])
                if relevant_tx_ids.intersection(cycle["transactions"])
            ]
            relevant_rounds = []
            for round_data in report.get("adjudication", {}).get("rounds", []):
                cycles = [
                    cycle
                    for cycle in round_data["trigger_cycles"]
                    if relevant_tx_ids.intersection(cycle["transactions"])
                ]
                victims = [
                    record
                    for record in round_data["rollback_transactions"]
                    if record["application_id"] == application_id
                ]
                if cycles or victims:
                    relevant_rounds.append(
                        {
                            "round_no": round_data["round_no"],
                            "trigger_cycles": cycles,
                            "cycle_paths": [
                                {
                                    "cycle_id": cycle["cycle_id"],
                                    "transaction_sequence": cycle["transaction_sequence"],
                                    "dependency_types": cycle["dependency_types"],
                                }
                                for cycle in cycles
                            ],
                            "rollback_transactions": victims,
                        }
                    )
            results.append(
                {
                    "schedule_id": row["schedule_id"],
                    "seed": row["seed"],
                    "scenario": row["scenario"],
                    "application_id": application_id,
                    "final_serializable": bool(row["final_serializable"]),
                    "conclusion": report.get("conclusion"),
                    "initial_conflict_cycles": relevant_cycles,
                    "rollback_rounds": relevant_rounds,
                    "rollback_reasons": [
                        {
                            "rollback_sequence": record["rollback_sequence"],
                            "round_no": record["round_no"],
                            "tx_id": record["tx_id"],
                            "timestamp": record["timestamp"],
                            "role": record["role"],
                            "role_level": record["role_level"],
                            "trigger_cycle_ids": json.loads(record["trigger_cycle_ids_json"]),
                            "reason": record["reason"],
                        }
                        for record in rollback_rows
                    ],
                }
            )
        return results

    def table_counts(self) -> dict[str, int]:
        tables = (
            "approval_schedules",
            "schedule_applications",
            "audit_operations",
            "audit_dependencies",
            "audit_cycles",
            "audit_rounds",
            "audit_rollbacks",
        )
        return {
            table: self.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }
