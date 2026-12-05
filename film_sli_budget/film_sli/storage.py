"""SQLite audit persistence and rollback lookup queries."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def ascii_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AuditStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.init_schema()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "AuditStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                mode TEXT NOT NULL,
                dataset_id TEXT,
                seed INTEGER,
                created_at TEXT NOT NULL,
                config_json TEXT NOT NULL,
                config_ascii TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS batch_events (
                run_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                asset_id TEXT,
                frame_type TEXT NOT NULL,
                frame_type_label TEXT,
                phase_id TEXT NOT NULL,
                logical_start INTEGER NOT NULL,
                logical_end INTEGER NOT NULL,
                total_frames INTEGER NOT NULL,
                success_frames INTEGER NOT NULL,
                failed_frames INTEGER NOT NULL,
                record_version INTEGER NOT NULL,
                event_hash TEXT,
                payload_json TEXT NOT NULL,
                payload_ascii TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, batch_id)
            );

            CREATE TABLE IF NOT EXISTS batch_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                source_index INTEGER,
                batch_id TEXT,
                accepted INTEGER NOT NULL,
                version INTEGER,
                change_type TEXT NOT NULL,
                business_code TEXT,
                event_hash TEXT,
                trace_json TEXT NOT NULL,
                trace_ascii TEXT NOT NULL,
                loaded_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS validation_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                business_code TEXT NOT NULL,
                message TEXT NOT NULL,
                batch_id TEXT,
                event_id TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS windows (
                run_id TEXT NOT NULL,
                window_id TEXT NOT NULL,
                window_index INTEGER NOT NULL,
                start_time INTEGER NOT NULL,
                end_time INTEGER NOT NULL,
                window_size_frames INTEGER NOT NULL,
                slide_frames INTEGER NOT NULL,
                is_partial INTEGER NOT NULL,
                observed_frames INTEGER NOT NULL,
                failed_frames INTEGER NOT NULL,
                success_frames INTEGER NOT NULL,
                failure_rate REAL,
                sli_value REAL,
                is_empty INTEGER NOT NULL,
                status TEXT NOT NULL,
                PRIMARY KEY (run_id, window_id)
            );

            CREATE TABLE IF NOT EXISTS batch_window_allocations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                frame_type TEXT NOT NULL,
                frame_type_label TEXT,
                phase_id TEXT NOT NULL,
                window_id TEXT NOT NULL,
                window_index INTEGER NOT NULL,
                window_start INTEGER NOT NULL,
                window_end INTEGER NOT NULL,
                segment_start INTEGER NOT NULL,
                segment_end INTEGER NOT NULL,
                attributed_frames INTEGER NOT NULL,
                attributed_failed_frames INTEGER NOT NULL,
                attributed_success_frames INTEGER NOT NULL,
                batch_window_failure_rate REAL NOT NULL,
                batch_window_sli REAL NOT NULL,
                allocation_method TEXT NOT NULL,
                batch_record_version INTEGER NOT NULL,
                UNIQUE(run_id, batch_id, window_id)
            );

            CREATE TABLE IF NOT EXISTS budget_ledger (
                run_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                window_id TEXT NOT NULL,
                window_start INTEGER NOT NULL,
                window_end INTEGER NOT NULL,
                logical_time INTEGER NOT NULL,
                deduction_frames INTEGER NOT NULL,
                cumulative_consumed INTEGER NOT NULL,
                remaining_budget INTEGER NOT NULL,
                quota_failed_frames INTEGER NOT NULL,
                window_failure_rate REAL,
                reference_window_id TEXT,
                projection_rate REAL NOT NULL,
                projected_additional_frames REAL,
                projected_exhaustion_time REAL,
                projection_status TEXT NOT NULL,
                is_empty_window INTEGER NOT NULL,
                PRIMARY KEY (run_id, window_id)
            );

            CREATE TABLE IF NOT EXISTS phase_decisions (
                run_id TEXT NOT NULL,
                segment_id TEXT NOT NULL,
                phase_id TEXT NOT NULL,
                active_phase_id TEXT NOT NULL,
                segment_start INTEGER NOT NULL,
                segment_end INTEGER NOT NULL,
                entry_event_id TEXT,
                entry_action TEXT NOT NULL,
                rollback_event_id TEXT,
                rollback_event_time INTEGER,
                verdict TEXT NOT NULL,
                verdict_label TEXT NOT NULL,
                rule_code TEXT NOT NULL,
                trigger_threshold REAL,
                trigger_window_id TEXT,
                peak_failure_rate REAL,
                latest_failure_rate REAL,
                cumulative_consumed_at_decision INTEGER NOT NULL,
                remaining_budget_at_decision INTEGER NOT NULL,
                budget_ratio_at_decision REAL NOT NULL,
                basis_json TEXT NOT NULL,
                basis_ascii TEXT NOT NULL,
                max_consumed_batch_id TEXT,
                max_consumed_frame_type TEXT,
                max_consumed_frame_type_label TEXT,
                max_consumed_frames INTEGER NOT NULL,
                PRIMARY KEY (run_id, segment_id)
            );

            CREATE TABLE IF NOT EXISTS allocation_summary (
                run_id TEXT PRIMARY KEY,
                quota_failed_frames INTEGER NOT NULL,
                consumed_budget INTEGER NOT NULL,
                remaining_before_allocation INTEGER NOT NULL,
                allocated_total INTEGER NOT NULL,
                conservation_ok INTEGER NOT NULL,
                type_rate_monotonic_ok INTEGER NOT NULL,
                conservation_equation TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS allocation_plans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                allocation_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                frame_type TEXT NOT NULL,
                frame_type_label TEXT,
                remaining_unlaunched_frames INTEGER NOT NULL,
                historical_failure_rate REAL NOT NULL,
                weight REAL NOT NULL,
                raw_allocation REAL NOT NULL,
                allocated_budget_frames INTEGER NOT NULL,
                allocation_per_planned_frame REAL,
                note TEXT,
                UNIQUE(run_id, allocation_id)
            );

            CREATE TABLE IF NOT EXISTS allocation_type_summary (
                run_id TEXT NOT NULL,
                frame_type TEXT NOT NULL,
                frame_type_label TEXT,
                historical_failure_rate REAL NOT NULL,
                allocated_budget_frames INTEGER NOT NULL,
                future_batch_count INTEGER NOT NULL,
                PRIMARY KEY (run_id, frame_type)
            );

            CREATE TABLE IF NOT EXISTS reconciliation_runs (
                run_id TEXT PRIMARY KEY,
                passed INTEGER NOT NULL,
                compared_batch_window_rows INTEGER NOT NULL,
                compared_windows INTEGER NOT NULL,
                diff_count INTEGER NOT NULL,
                material_diff_count INTEGER NOT NULL,
                phase_order_audit TEXT NOT NULL,
                duplicate_replacement_count INTEGER NOT NULL,
                conclusion TEXT NOT NULL,
                summary_ascii TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reconciliation_diffs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                scope TEXT NOT NULL,
                window_id TEXT,
                batch_id TEXT,
                metric TEXT NOT NULL,
                incremental_value TEXT,
                full_value TEXT,
                difference REAL,
                material INTEGER NOT NULL,
                attribution TEXT NOT NULL,
                UNIQUE(run_id, scope, window_id, batch_id, metric)
            );

            CREATE TABLE IF NOT EXISTS boundary_checks (
                run_id TEXT NOT NULL,
                sample_id TEXT NOT NULL,
                title TEXT NOT NULL,
                passed INTEGER NOT NULL,
                conclusion TEXT NOT NULL,
                details_json TEXT NOT NULL,
                details_ascii TEXT NOT NULL,
                checked_at TEXT NOT NULL,
                PRIMARY KEY (run_id, sample_id)
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                record_type TEXT NOT NULL,
                business_code TEXT,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                ascii_payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_batch_versions_run ON batch_versions(run_id, batch_id, version);
            CREATE INDEX IF NOT EXISTS idx_allocations_run_batch ON batch_window_allocations(run_id, batch_id);
            CREATE INDEX IF NOT EXISTS idx_phase_rollback ON phase_decisions(run_id, verdict, phase_id);
            CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_log(run_id, seq);

            CREATE VIEW IF NOT EXISTS v_rollback_phase_batch_consumption AS
            SELECT
                d.run_id AS run_id,
                d.phase_id AS phase_id,
                d.segment_id AS segment_id,
                d.rollback_event_id AS rollback_event_id,
                a.batch_id AS batch_id,
                b.frame_type AS frame_type,
                b.frame_type_label AS frame_type_label,
                SUM(a.attributed_failed_frames) AS consumed_failure_frames,
                SUM(a.attributed_frames) AS attributed_frames
            FROM phase_decisions d
            JOIN batch_window_allocations a
                ON a.run_id = d.run_id
            JOIN batch_events b
                ON b.run_id = a.run_id AND b.batch_id = a.batch_id
            WHERE d.verdict = 'ROLLBACK'
              AND b.phase_id = d.phase_id
            GROUP BY d.run_id, d.phase_id, d.segment_id, d.rollback_event_id,
                     a.batch_id, b.frame_type, b.frame_type_label;
            """,
        )
        allocation_columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(batch_window_allocations)")
        }
        if "batch_window_sli" not in allocation_columns:
            self.conn.execute(
                "ALTER TABLE batch_window_allocations ADD COLUMN batch_window_sli REAL NOT NULL DEFAULT 0"
            )
        self.conn.commit()

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def _replace_run_children(self, run_id: str) -> None:
        for table in (
            "batch_versions",
            "validation_issues",
            "windows",
            "batch_window_allocations",
            "budget_ledger",
            "phase_decisions",
            "allocation_plans",
            "allocation_type_summary",
            "allocation_summary",
            "reconciliation_diffs",
            "reconciliation_runs",
            "boundary_checks",
            "audit_log",
        ):
            self.conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
        self.conn.execute("DELETE FROM batch_events WHERE run_id = ?", (run_id,))

    def add_audit(
        self,
        run_id: str,
        seq: int,
        record_type: str,
        message: str,
        payload: dict[str, Any],
        business_code: str | None = None,
        severity: str = "INFO",
    ) -> dict[str, Any]:
        record = {
            "run_id": run_id,
            "seq": seq,
            "record_type": record_type,
            "business_code": business_code,
            "severity": severity,
            "message": message,
            "payload": payload,
            "created_at": utc_now(),
        }
        self.conn.execute(
            """
            INSERT INTO audit_log
              (run_id, seq, record_type, business_code, severity, message, ascii_payload, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                seq,
                record_type,
                business_code,
                severity,
                message,
                ascii_json(record),
                record["created_at"],
            ),
        )
        return record

    def persist_analysis(
        self,
        result: dict[str, Any],
        reconciliation: dict[str, Any] | None = None,
        mode: str = "main",
        dataset_id: str | None = None,
    ) -> list[dict[str, Any]]:
        run_id = result["run_id"]
        config = result["config"]
        now = utc_now()
        audit_records: list[dict[str, Any]] = []

        with self.conn:
            self._replace_run_children(run_id)
            self.conn.execute(
                """
                INSERT OR REPLACE INTO runs
                  (run_id, mode, dataset_id, seed, created_at, config_json, config_ascii)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    mode,
                    dataset_id or result.get("dataset_id", "dataset"),
                    int(config.get("seed", 0)),
                    now,
                    json.dumps(config, ensure_ascii=False, indent=2),
                    ascii_json(config),
                ),
            )

            seq = 1
            audit_records.append(
                self.add_audit(
                    run_id, seq, "RUN_START", f"开始持久化运行 {run_id}",
                    {"mode": mode, "dataset_id": dataset_id},
                )
            )

            for issue in result.get("issues", []):
                self.conn.execute(
                    """
                    INSERT INTO validation_issues
                      (run_id, business_code, message, batch_id, event_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, issue["business_code"], issue["message"],
                        issue.get("batch_id"), issue.get("event_id"), now,
                    ),
                )
                seq += 1
                audit_records.append(
                    self.add_audit(
                        run_id, seq, "VALIDATION_ISSUE",
                        f"校验跳过：{issue['business_code']}", issue,
                        business_code=issue["business_code"], severity="WARN",
                    )
                )

            for batch in result["batches"]:
                payload = {key: value for key, value in batch.items() if key not in {"event_hash"}}
                self.conn.execute(
                    """
                    INSERT INTO batch_events
                      (run_id, batch_id, asset_id, frame_type, frame_type_label, phase_id,
                       logical_start, logical_end, total_frames, success_frames, failed_frames,
                       record_version, event_hash, payload_json, payload_ascii, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, batch["batch_id"], batch.get("asset_id"),
                        batch["frame_type"], batch.get("frame_type_label"), batch["phase_id"],
                        batch["logical_start"], batch["logical_end"], batch["total_frames"],
                        batch["success_frames"], batch["failed_frames"],
                        int(batch.get("record_version", 1)), batch.get("event_hash"),
                        json.dumps(payload, ensure_ascii=False, sort_keys=True),
                        ascii_json(payload), now,
                    ),
                )

            for trace in result.get("load_traces", []):
                self.conn.execute(
                    """
                    INSERT INTO batch_versions
                      (run_id, source_index, batch_id, accepted, version, change_type,
                       business_code, event_hash, trace_json, trace_ascii, loaded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, trace.get("source_index"), trace.get("batch_id"),
                        1 if trace.get("accepted") else 0, trace.get("version"),
                        trace.get("change_type"), trace.get("business_code"),
                        trace.get("event_hash"),
                        json.dumps(trace, ensure_ascii=False, sort_keys=True),
                        ascii_json(trace), now,
                    ),
                )

            for window in result["windows"]:
                self.conn.execute(
                    """
                    INSERT INTO windows
                      (run_id, window_id, window_index, start_time, end_time,
                       window_size_frames, slide_frames, is_partial, observed_frames,
                       failed_frames, success_frames, failure_rate, sli_value,
                       is_empty, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, window["window_id"], window["window_index"],
                        window["start_time"], window["end_time"],
                        window["window_size_frames"], window["slide_frames"],
                        1 if window["is_partial"] else 0,
                        window["observed_frames"], window["failed_frames"],
                        window["success_frames"], window["failure_rate"], window["sli_value"],
                        1 if window["is_empty"] else 0, window["status"],
                    ),
                )

            for item in result["contributions"]:
                self.conn.execute(
                    """
                    INSERT INTO batch_window_allocations
                      (run_id, batch_id, frame_type, frame_type_label, phase_id, window_id,
                       window_index, window_start, window_end, segment_start, segment_end,
                       attributed_frames, attributed_failed_frames, attributed_success_frames,
                       batch_window_failure_rate, batch_window_sli, allocation_method,
                       batch_record_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, item["batch_id"], item["frame_type"],
                        item.get("frame_type_label"), item["phase_id"], item["window_id"],
                        item["window_index"], item["window_start"], item["window_end"],
                        item["segment_start"], item["segment_end"], item["attributed_frames"],
                        item["attributed_failed_frames"], item["attributed_success_frames"],
                        item["batch_window_failure_rate"],
                        1.0 - float(item["batch_window_failure_rate"]),
                        item["allocation_method"],
                        item["batch_record_version"],
                    ),
                )

            for entry in result["ledger"]:
                self.conn.execute(
                    """
                    INSERT INTO budget_ledger
                      (run_id, seq, window_id, window_start, window_end, logical_time,
                       deduction_frames, cumulative_consumed, remaining_budget,
                       quota_failed_frames, window_failure_rate, reference_window_id,
                       projection_rate, projected_additional_frames,
                       projected_exhaustion_time, projection_status, is_empty_window)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, entry["seq"], entry["window_id"], entry["window_start"],
                        entry["window_end"], entry["logical_time"], entry["deduction_frames"],
                        entry["cumulative_consumed"], entry["remaining_budget"],
                        entry["quota_failed_frames"], entry["window_failure_rate"],
                        entry["reference_window_id"], entry["projection_rate"],
                        entry["projected_additional_frames"],
                        entry["projected_exhaustion_time"], entry["projection_status"],
                        1 if entry["is_empty_window"] else 0,
                    ),
                )

            for decision in result["phase_decisions"]:
                basis = decision["basis"]
                self.conn.execute(
                    """
                    INSERT INTO phase_decisions
                      (run_id, segment_id, phase_id, active_phase_id, segment_start, segment_end,
                       entry_event_id, entry_action, rollback_event_id, rollback_event_time,
                       verdict, verdict_label, rule_code, trigger_threshold, trigger_window_id,
                       peak_failure_rate, latest_failure_rate, cumulative_consumed_at_decision,
                       remaining_budget_at_decision, budget_ratio_at_decision, basis_json,
                       basis_ascii, max_consumed_batch_id, max_consumed_frame_type,
                       max_consumed_frame_type_label, max_consumed_frames)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, decision["segment_id"], decision["phase_id"],
                        decision["active_phase_id"], decision["segment_start"],
                        decision["segment_end"], decision["entry_event_id"],
                        decision["entry_action"], decision.get("rollback_event_id"),
                        decision.get("rollback_event_time"), decision["verdict"],
                        decision["verdict_label"], decision["rule_code"],
                        decision["trigger_threshold"], decision["trigger_window_id"],
                        decision["peak_failure_rate"], decision["latest_failure_rate"],
                        decision["cumulative_consumed_at_decision"],
                        decision["remaining_budget_at_decision"],
                        decision["budget_ratio_at_decision"],
                        json.dumps(basis, ensure_ascii=False, indent=2),
                        ascii_json(basis), decision.get("max_consumed_batch_id"),
                        decision.get("max_consumed_frame_type"),
                        decision.get("max_consumed_frame_type_label"),
                        int(decision.get("max_consumed_frames") or 0),
                    ),
                )

            allocation = result["allocation"]
            self.conn.execute(
                """
                INSERT INTO allocation_summary
                  (run_id, quota_failed_frames, consumed_budget,
                   remaining_before_allocation, allocated_total, conservation_ok,
                   type_rate_monotonic_ok, conservation_equation)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, allocation["quota_failed_frames"], allocation["consumed_budget"],
                    allocation["remaining_before_allocation"], allocation["allocated_total"],
                    1 if allocation["conservation_ok"] else 0,
                    1 if allocation["type_rate_monotonic_ok"] else 0,
                    allocation["conservation_equation"],
                ),
            )
            for row in allocation["rows"]:
                self.conn.execute(
                    """
                    INSERT INTO allocation_plans
                      (run_id, allocation_id, batch_id, frame_type, frame_type_label,
                       remaining_unlaunched_frames, historical_failure_rate, weight,
                       raw_allocation, allocated_budget_frames, allocation_per_planned_frame,
                       note)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, row["allocation_id"], row["batch_id"], row["frame_type"],
                        row.get("frame_type_label"), row["remaining_unlaunched_frames"],
                        row["historical_failure_rate"], row["weight"], row["raw_allocation"],
                        row["allocated_budget_frames"], row["allocation_per_planned_frame"],
                        row.get("note"),
                    ),
                )
            for item in allocation["type_summary"]:
                self.conn.execute(
                    """
                    INSERT INTO allocation_type_summary
                      (run_id, frame_type, frame_type_label, historical_failure_rate,
                       allocated_budget_frames, future_batch_count)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, item["frame_type"], item.get("frame_type_label"),
                        item["historical_failure_rate"], item["allocated_budget_frames"],
                        item["future_batch_count"],
                    ),
                )

            if reconciliation is not None:
                self.conn.execute(
                    """
                    INSERT INTO reconciliation_runs
                      (run_id, passed, compared_batch_window_rows, compared_windows,
                       diff_count, material_diff_count, phase_order_audit,
                       duplicate_replacement_count, conclusion, summary_ascii)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, 1 if reconciliation["passed"] else 0,
                        reconciliation["compared_batch_window_rows"],
                        reconciliation["compared_windows"], reconciliation["diff_count"],
                        reconciliation["material_diff_count"],
                        reconciliation["phase_order_audit"],
                        reconciliation["duplicate_replacement_count_incremental"],
                        reconciliation["conclusion"], ascii_json(reconciliation),
                    ),
                )
                for diff in reconciliation["diffs"]:
                    self.conn.execute(
                        """
                        INSERT OR IGNORE INTO reconciliation_diffs
                          (run_id, scope, window_id, batch_id, metric, incremental_value,
                           full_value, difference, material, attribution)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id, diff["scope"], diff.get("window_id"), diff.get("batch_id"),
                            diff["metric"],
                            None if diff["incremental_value"] is None else str(diff["incremental_value"]),
                            None if diff["full_value"] is None else str(diff["full_value"]),
                            diff["difference"], 1 if diff["material"] else 0,
                            diff["attribution"],
                        ),
                    )

            seq += 1
            audit_records.append(
                self.add_audit(
                    run_id, seq, "RESULT_PERSISTED",
                    f"已写入窗口 {len(result['windows'])} 个、阶段裁决 {len(result['phase_decisions'])} 条、"
                    f"分配 {len(result['allocation']['rows'])} 行",
                    {
                        "windows": len(result["windows"]),
                        "phase_decisions": len(result["phase_decisions"]),
                        "allocation_rows": len(result["allocation"]["rows"]),
                        "reconciliation_passed": reconciliation["passed"] if reconciliation else None,
                    },
                )
            )
        return audit_records

    def persist_boundary_checks(self, run_id: str, checks: list[dict[str, Any]]) -> None:
        with self.conn:
            self._replace_run_children(run_id)
            for check in checks:
                details = {key: value for key, value in check.items() if key not in {"sample_id", "title", "passed", "conclusion"}}
                self.conn.execute(
                    """
                    INSERT INTO boundary_checks
                      (run_id, sample_id, title, passed, conclusion, details_json,
                       details_ascii, checked_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id, check["sample_id"], check["title"],
                        1 if check["passed"] else 0, check["conclusion"],
                        json.dumps(details, ensure_ascii=False, indent=2),
                        ascii_json(details), utc_now(),
                    ),
                )
            self.add_audit(
                run_id, 1, "BOUNDARY_CHECKS",
                f"边界校验 {sum(1 for c in checks if c['passed'])}/{len(checks)} 通过",
                {"checks": [{"sample_id": c["sample_id"], "passed": c["passed"]} for c in checks]},
            )

    def rollback_top_batches(self, run_id: str) -> list[dict[str, Any]]:
        return self.fetch_all(
            """
            SELECT run_id, phase_id, segment_id, rollback_event_id, batch_id, frame_type,
                   frame_type_label, consumed_failure_frames, attributed_frames
            FROM v_rollback_phase_batch_consumption
            WHERE run_id = ?
            ORDER BY phase_id, consumed_failure_frames DESC, batch_id
            """,
            (run_id,),
        )
