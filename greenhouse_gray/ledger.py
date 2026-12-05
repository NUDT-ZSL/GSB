"""SQLite-backed local adjudication ledger."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any


class LedgerNotFound(RuntimeError):
    pass


class Ledger:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def session(self):
        connection = self.connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    input_dir TEXT,
                    output_dir TEXT,
                    seed INTEGER,
                    config_valid INTEGER,
                    message_total INTEGER,
                    accepted_count INTEGER,
                    rejected_count INTEGER,
                    routed_count INTEGER,
                    mirror_selected_count INTEGER,
                    batch_count INTEGER,
                    consistency_all_consistent INTEGER,
                    expected_passed INTEGER,
                    summary_json TEXT
                );

                CREATE TABLE IF NOT EXISTS message_records (
                    run_id TEXT NOT NULL,
                    source_index INTEGER NOT NULL,
                    message_id TEXT,
                    terminal_id TEXT,
                    firmware_version TEXT,
                    config_digest TEXT,
                    logical_time_raw TEXT,
                    logical_epoch_ms INTEGER,
                    validation_status TEXT,
                    reject_code TEXT,
                    reject_reason TEXT,
                    routing_bucket INTEGER,
                    rule_id TEXT,
                    target_service_id TEXT,
                    route_decision TEXT,
                    mirror_selected INTEGER,
                    mirror_rule_id TEXT,
                    mirror_sample INTEGER,
                    batch_no INTEGER,
                    diagnostic_json TEXT NOT NULL,
                    adjudication_json TEXT,
                    PRIMARY KEY (run_id, source_index)
                );

                CREATE INDEX IF NOT EXISTS idx_messages_terminal
                    ON message_records(run_id, terminal_id);
                CREATE INDEX IF NOT EXISTS idx_messages_batch
                    ON message_records(run_id, batch_no);
                CREATE INDEX IF NOT EXISTS idx_messages_message
                    ON message_records(run_id, message_id);

                CREATE TABLE IF NOT EXISTS batches (
                    run_id TEXT NOT NULL,
                    batch_no INTEGER NOT NULL,
                    batch_code TEXT,
                    capacity INTEGER,
                    message_count INTEGER,
                    message_ids_json TEXT NOT NULL,
                    first_logical_time TEXT,
                    last_logical_time TEXT,
                    first_logical_epoch_ms INTEGER,
                    last_logical_epoch_ms INTEGER,
                    batch_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, batch_no)
                );

                CREATE TABLE IF NOT EXISTS consistency_reports (
                    run_id TEXT NOT NULL,
                    batch_no INTEGER NOT NULL,
                    status TEXT,
                    expected_message_count INTEGER,
                    receipt_record_count INTEGER,
                    missing_count INTEGER,
                    duplicate_message_count INTEGER,
                    first_inconsistent_message_id TEXT,
                    first_issue_type TEXT,
                    first_terminal_id TEXT,
                    report_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, batch_no)
                );

                CREATE TABLE IF NOT EXISTS terminal_diagnostics (
                    run_id TEXT NOT NULL,
                    terminal_id TEXT NOT NULL,
                    classification TEXT,
                    batch_numbers_json TEXT,
                    inconsistent_batch_numbers_json TEXT,
                    firmware_versions_json TEXT,
                    view_json TEXT NOT NULL,
                    PRIMARY KEY (run_id, terminal_id)
                );
                """
            )

    def save_run(
        self,
        *,
        run_id: str,
        created_at: str,
        input_dir: str,
        output_dir: str,
        seed: int | None,
        validation_report: dict[str, Any],
        diagnostics: list[dict[str, Any]],
        adjudications: list[dict[str, Any]],
        batches: list[dict[str, Any]],
        consistency_report: dict[str, Any] | None,
        terminal_view: dict[str, Any] | None,
        expected_verification: dict[str, Any] | None,
        summary: dict[str, Any],
    ) -> None:
        self.initialize()
        adjudication_by_id = {
            item["message"]["message_id"]: item for item in adjudications
        }
        batch_by_message: dict[str, int] = {}
        for batch in batches:
            for message_id in batch["message_ids"]:
                batch_by_message[message_id] = batch["batch_no"]

        with self.session() as connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO runs
                    (run_id, created_at, input_dir, output_dir, seed, config_valid,
                     message_total, accepted_count, rejected_count, routed_count,
                     mirror_selected_count, batch_count, consistency_all_consistent,
                     expected_passed, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    created_at,
                    input_dir,
                    output_dir,
                    seed,
                    1 if validation_report.get("config_valid") else 0,
                    summary.get("message_total", len(diagnostics)),
                    summary.get("accepted_count", 0),
                    summary.get("rejected_count", 0),
                    summary.get("routed_count", len(adjudications)),
                    summary.get("mirror_selected_count", 0),
                    len(batches),
                    1 if consistency_report and consistency_report.get("all_consistent") else 0,
                    1 if expected_verification and expected_verification.get("passed") else 0,
                    json.dumps(summary, ensure_ascii=False),
                ),
            )

            for diagnostic in diagnostics:
                message_id = diagnostic.get("message_id")
                adjudication = adjudication_by_id.get(message_id) if message_id else None
                routing = adjudication["routing"] if adjudication else {}
                mirror = adjudication["mirror"] if adjudication else {}
                reject_error = next(
                    (error for error in diagnostic.get("errors", []) if error.get("code") != "DUPLICATE_MESSAGE_ID"),
                    None,
                )
                if routing.get("status") == "rejected":
                    reject_code = routing.get("reject_code")
                    reject_reason = routing.get("reject_reason")
                elif diagnostic.get("status") == "rejected":
                    reject_code = reject_error.get("code") if reject_error else "VALIDATION_REJECTED"
                    reject_reason = reject_error.get("message") if reject_error else "消息未通过校验"
                else:
                    reject_code = None
                    reject_reason = None

                connection.execute(
                    """
                    INSERT OR REPLACE INTO message_records
                        (run_id, source_index, message_id, terminal_id, firmware_version,
                         config_digest, logical_time_raw, logical_epoch_ms,
                         validation_status, reject_code, reject_reason, routing_bucket,
                         rule_id, target_service_id, route_decision, mirror_selected,
                         mirror_rule_id, mirror_sample, batch_no, diagnostic_json,
                         adjudication_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        diagnostic["source_index"],
                        message_id,
                        diagnostic.get("terminal_id"),
                        diagnostic.get("firmware_version"),
                        diagnostic.get("config_digest"),
                        diagnostic.get("logical_time"),
                        diagnostic.get("logical_epoch_ms"),
                        diagnostic.get("status"),
                        reject_code,
                        reject_reason,
                        routing.get("routing_bucket"),
                        routing.get("rule_id"),
                        routing.get("target_service_id"),
                        routing.get("route_decision"),
                        1 if mirror.get("mirror_selected") else 0 if adjudication else None,
                        mirror.get("mirror_rule_id"),
                        mirror.get("mirror_sample"),
                        batch_by_message.get(message_id) if message_id else None,
                        json.dumps(diagnostic, ensure_ascii=False),
                        json.dumps(adjudication, ensure_ascii=False) if adjudication else None,
                    ),
                )

            for batch in batches:
                connection.execute(
                    """
                    INSERT OR REPLACE INTO batches
                        (run_id, batch_no, batch_code, capacity, message_count,
                         message_ids_json, first_logical_time, last_logical_time,
                         first_logical_epoch_ms, last_logical_epoch_ms, batch_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch["batch_no"],
                        batch["batch_code"],
                        batch["capacity"],
                        batch["message_count"],
                        json.dumps(batch["message_ids"], ensure_ascii=False),
                        batch["first_logical_time"],
                        batch["last_logical_time"],
                        batch["first_logical_epoch_ms"],
                        batch["last_logical_epoch_ms"],
                        json.dumps(batch, ensure_ascii=False),
                    ),
                )

            if consistency_report:
                for report in consistency_report["batch_reports"]:
                    connection.execute(
                        """
                        INSERT OR REPLACE INTO consistency_reports
                            (run_id, batch_no, status, expected_message_count,
                             receipt_record_count, missing_count, duplicate_message_count,
                             first_inconsistent_message_id, first_issue_type,
                             first_terminal_id, report_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            report["batch_no"],
                            report["status"],
                            report["expected_message_count"],
                            report["receipt_record_count"],
                            report["missing_count"],
                            report["duplicate_message_count"],
                            report["first_inconsistent_message_id"],
                            report["first_issue_type"],
                            report["first_terminal_id"],
                            json.dumps(report, ensure_ascii=False),
                        ),
                    )

            if terminal_view:
                for view in terminal_view["terminal_views"]:
                    connection.execute(
                        """
                        INSERT OR REPLACE INTO terminal_diagnostics
                            (run_id, terminal_id, classification, batch_numbers_json,
                             inconsistent_batch_numbers_json, firmware_versions_json, view_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            view["terminal_id"],
                            view["classification"],
                            json.dumps(view["batch_numbers"], ensure_ascii=False),
                            json.dumps(view["inconsistent_batch_numbers"], ensure_ascii=False),
                            json.dumps(view["firmware_version_groups"], ensure_ascii=False),
                            json.dumps(view, ensure_ascii=False),
                        ),
                    )

    def list_runs(self) -> list[dict[str, Any]]:
        self.initialize()
        with self.session() as connection:
            rows = connection.execute("SELECT * FROM runs ORDER BY rowid DESC").fetchall()
        return [dict(row) for row in rows]

    def latest_run_id(self) -> str:
        runs = self.list_runs()
        if not runs:
            raise LedgerNotFound(f"账目 {self.path} 中没有运行记录")
        return str(runs[0]["run_id"])

    def resolve_run_id(self, run_id: str | None) -> str:
        return run_id or self.latest_run_id()

    @staticmethod
    def _message_row(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        for json_field in ("diagnostic_json", "adjudication_json"):
            if result.get(json_field):
                parsed = json.loads(result[json_field])
                result[json_field[:-5]] = parsed
        result.pop("diagnostic_json", None)
        result.pop("adjudication_json", None)
        result.setdefault("logical_time", result.get("logical_time_raw"))
        result["mirror_selected"] = bool(result["mirror_selected"]) if result["mirror_selected"] is not None else None
        return result

    def query_terminal(self, terminal_id: str, run_id: str | None = None) -> dict[str, Any]:
        run_id = self.resolve_run_id(run_id)
        with self.session() as connection:
            rows = connection.execute(
                "SELECT * FROM message_records WHERE run_id = ? AND terminal_id = ? ORDER BY source_index",
                (run_id, terminal_id),
            ).fetchall()
            terminal_row = connection.execute(
                "SELECT view_json FROM terminal_diagnostics WHERE run_id = ? AND terminal_id = ?",
                (run_id, terminal_id),
            ).fetchone()
        if not rows and terminal_row is None:
            raise LedgerNotFound(f"运行 {run_id} 中找不到终端 {terminal_id}")
        return {
            "run_id": run_id,
            "query_type": "terminal",
            "terminal_id": terminal_id,
            "message_count": len(rows),
            "terminal_view": json.loads(terminal_row["view_json"]) if terminal_row else None,
            "messages": [self._message_row(row) for row in rows],
        }

    def query_batch(self, batch_no: int, run_id: str | None = None) -> dict[str, Any]:
        run_id = self.resolve_run_id(run_id)
        with self.session() as connection:
            batch_row = connection.execute(
                "SELECT * FROM batches WHERE run_id = ? AND batch_no = ?",
                (run_id, batch_no),
            ).fetchone()
            report_row = connection.execute(
                "SELECT * FROM consistency_reports WHERE run_id = ? AND batch_no = ?",
                (run_id, batch_no),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT * FROM message_records
                WHERE run_id = ? AND batch_no = ?
                ORDER BY logical_epoch_ms, message_id
                """,
                (run_id, batch_no),
            ).fetchall()
        if batch_row is None:
            raise LedgerNotFound(f"运行 {run_id} 中找不到批次 {batch_no}")
        batch = json.loads(batch_row["batch_json"])
        report = json.loads(report_row["report_json"]) if report_row else None
        return {
            "run_id": run_id,
            "query_type": "batch",
            "batch_no": batch_no,
            "batch": batch,
            "consistency_report": report,
            "messages": [self._message_row(row) for row in rows],
        }

    def query_message(self, message_id: str, run_id: str | None = None) -> dict[str, Any]:
        run_id = self.resolve_run_id(run_id)
        with self.session() as connection:
            row = connection.execute(
                "SELECT * FROM message_records WHERE run_id = ? AND message_id = ?",
                (run_id, message_id),
            ).fetchone()
        if row is None:
            raise LedgerNotFound(f"运行 {run_id} 中找不到消息 {message_id}")
        return {"run_id": run_id, "query_type": "message", "message": self._message_row(row)}
