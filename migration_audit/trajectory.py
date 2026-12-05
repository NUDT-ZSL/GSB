"""SQLite-backed, replayable adjudication trajectory and savepoint journal."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

TRAJECTORY_DB_NAME = "trajectory.sqlite3"
RECORDED_AT = "2026-12-06T00:00:00+08:00"


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SavepointStack:
    """A persistent logical savepoint stack for one adjudication case."""

    def __init__(self, store: "TrajectoryStore", case_id: str):
        self.store = store
        self.conn = store.conn
        self.case_id = case_id
        self.stack: list[tuple[str, str, int]] = []
        self.sequence = 0

    def push(self, stage: str, state: Any) -> str:
        self.sequence += 1
        depth = len(self.stack) + 1
        savepoint_name = f"sp_{self.case_id}_{self.sequence}".replace("-", "_")
        self.conn.execute(f'SAVEPOINT "{savepoint_name}"')
        self.store._insert_savepoint(
            self.case_id, depth, stage, savepoint_name, "PUSHED", state, self.sequence
        )
        self.stack.append((savepoint_name, stage, self.sequence))
        return savepoint_name

    def release_all(self) -> None:
        while self.stack:
            savepoint_name, stage, sequence = self.stack.pop()
            self.conn.execute(f'RELEASE SAVEPOINT "{savepoint_name}"')
            self.store._insert_savepoint(
                self.case_id,
                len(self.stack) + 1,
                stage,
                savepoint_name,
                "RELEASED",
                {"released": True},
                sequence,
            )


class TrajectoryStore:
    def __init__(self, storage_root: str | Path = "storage", reset: bool = False):
        self.root = Path(storage_root)
        self.db_path = self.root / TRAJECTORY_DB_NAME
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if reset and self.db_path.exists():
            self.db_path.unlink()
        self.conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS run_metadata (
                run_id TEXT PRIMARY KEY,
                seed INTEGER,
                recorded_at TEXT NOT NULL,
                report_path TEXT,
                case_count INTEGER,
                comparison_count INTEGER
            );

            CREATE TABLE IF NOT EXISTS sessions (
                case_id TEXT PRIMARY KEY,
                query_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                bound_version INTEGER NOT NULL,
                version_code TEXT,
                session_started_at TEXT,
                binding_rule TEXT,
                status TEXT NOT NULL,
                error_code TEXT,
                error_column TEXT,
                error_field TEXT,
                error_message TEXT,
                result_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS column_resolutions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                parsed_columns_json TEXT NOT NULL,
                resolved_columns_json TEXT NOT NULL,
                undefined_columns_json TEXT NOT NULL,
                status TEXT NOT NULL,
                error_code TEXT
            );

            CREATE TABLE IF NOT EXISTS param_normalizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                parameter TEXT NOT NULL,
                mapped_column TEXT,
                version INTEGER NOT NULL,
                domain TEXT,
                raw_json TEXT NOT NULL,
                codes_json TEXT NOT NULL,
                canonical_keys_json TEXT NOT NULL,
                normalization_kind TEXT,
                ok INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS visibility_decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                partition_id TEXT NOT NULL,
                visible INTEGER NOT NULL,
                clip_reason_code TEXT,
                effective_at TEXT,
                dictionary_version INTEGER,
                decision_json TEXT NOT NULL,
                seq INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS partition_aggregates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                partition_id TEXT NOT NULL,
                group_key_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                seq INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS attribution_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comparison_id TEXT NOT NULL,
                attribution_id TEXT NOT NULL UNIQUE,
                reason_category TEXT NOT NULL,
                event_id TEXT,
                query_id TEXT NOT NULL,
                before_partition_id TEXT,
                after_partition_id TEXT,
                value_before_json TEXT,
                value_after_json TEXT,
                delta_json TEXT,
                item_json TEXT NOT NULL,
                seq INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS savepoint_journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                depth INTEGER NOT NULL,
                stage TEXT NOT NULL,
                savepoint_name TEXT NOT NULL,
                status TEXT NOT NULL,
                state_json TEXT NOT NULL,
                seq INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trajectory_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                bound_version INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                stage TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS case_snapshots (
                case_id TEXT PRIMARY KEY,
                result_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS comparison_snapshots (
                comparison_id TEXT PRIMARY KEY,
                result_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS replay_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                session_id TEXT,
                bound_version INTEGER,
                replayed_at TEXT NOT NULL,
                match_status INTEGER NOT NULL,
                report_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_steps_session_version
                ON trajectory_steps(session_id, bound_version, stage);
            CREATE INDEX IF NOT EXISTS idx_visibility_case
                ON visibility_decisions(case_id, partition_id);
            CREATE INDEX IF NOT EXISTS idx_attribution_comparison
                ON attribution_items(comparison_id, reason_category);
            """
        )

    def _insert_savepoint(self, case_id: str, depth: int, stage: str,
                          savepoint_name: str, status: str, state: Any, seq: int) -> None:
        self.conn.execute(
            """
            INSERT INTO savepoint_journal
                (case_id, depth, stage, savepoint_name, status, state_json, seq)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (case_id, depth, stage, savepoint_name, status, dumps(state), seq),
        )

    def _insert_step(self, case: dict[str, Any], seq: int, stage: str,
                     status: str, payload: Any) -> None:
        binding = case["binding"]
        self.conn.execute(
            """
            INSERT INTO trajectory_steps
                (case_id, session_id, bound_version, seq, stage, status, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case["case_id"],
                binding["session_id"],
                binding["bound_version"],
                seq,
                stage,
                status,
                dumps(payload),
            ),
        )

    def record_report(self, report: dict[str, Any], seed: int | None = None,
                      report_path: str = "storage/adjudication/adjudication_report.json") -> None:
        self.conn.execute("BEGIN")
        try:
            self.conn.execute(
                """
                INSERT OR REPLACE INTO run_metadata
                    (run_id, seed, recorded_at, report_path, case_count, comparison_count)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    f"RUN-{seed or report.get('seed', 'UNKNOWN')}",
                    seed or report.get("seed"),
                    RECORDED_AT,
                    report_path,
                    len(report.get("cases", [])),
                    len(report.get("comparisons", [])),
                ),
            )

            for case_index, case in enumerate(report.get("cases", []), start=1):
                self._record_case(case, case_index)

            for comparison_index, comparison in enumerate(report.get("comparisons", []), start=1):
                self._record_comparison(comparison, comparison_index)

            self.conn.commit()
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def _record_case(self, case: dict[str, Any], case_index: int) -> None:
        case_id = case["case_id"]
        binding = case["binding"]
        error = case.get("error") or {}
        stack = SavepointStack(self, case_id)

        stack.push("BIND", binding)
        self.conn.execute(
            """
            INSERT OR REPLACE INTO sessions
                (case_id, query_id, session_id, bound_version, version_code,
                 session_started_at, binding_rule, status, error_code, error_column,
                 error_field, error_message, result_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                case["query_id"],
                binding["session_id"],
                binding["bound_version"],
                binding.get("version_code"),
                binding.get("session_started_at"),
                binding.get("binding_rule"),
                case["status"],
                error.get("code"),
                error.get("column"),
                error.get("field"),
                error.get("message"),
                dumps(case),
            ),
        )

        stack.push(
            "COLUMN_RESOLUTION",
            {
                "parsed_sql_columns": case.get("parsed_sql_columns", []),
                "resolved_columns": case.get("resolved_columns", []),
                "undefined_columns": case.get("undefined_columns", []),
                "error": error if error.get("code") == "E_COL_UNDEFINED" else None,
            },
        )
        self.conn.execute(
            """
            INSERT INTO column_resolutions
                (case_id, version, seq, parsed_columns_json, resolved_columns_json,
                 undefined_columns_json, status, error_code)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                binding["bound_version"],
                case_index,
                dumps(case.get("parsed_sql_columns", [])),
                dumps(case.get("resolved_columns", [])),
                dumps(case.get("undefined_columns", [])),
                case["status"],
                error.get("code") if error.get("code") == "E_COL_UNDEFINED" else None,
            ),
        )

        for seq, normalization in enumerate(case.get("normalizations", []), start=1):
            self.conn.execute(
                """
                INSERT INTO param_normalizations
                    (case_id, seq, parameter, mapped_column, version, domain, raw_json,
                     codes_json, canonical_keys_json, normalization_kind, ok)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    seq,
                    normalization["field"],
                    normalization.get("mapped_column"),
                    normalization["version"],
                    normalization.get("domain"),
                    dumps(normalization.get("raw")),
                    dumps(normalization.get("codes", [])),
                    dumps(normalization.get("canonical_keys", [])),
                    normalization.get("normalization_kind"),
                    1,
                ),
            )

        stack.push("PARAM_NORMALIZATION", case.get("normalizations", []))
        visibility = case.get("visibility")
        if visibility:
            for seq, decision in enumerate(visibility.get("visible", []) + visibility.get("clipped", []), start=1):
                self.conn.execute(
                    """
                    INSERT INTO visibility_decisions
                        (case_id, partition_id, visible, clip_reason_code, effective_at,
                         dictionary_version, decision_json, seq)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        decision["partition_id"],
                        1 if decision["visible"] else 0,
                        decision.get("clip_reason_code"),
                        decision.get("effective_at"),
                        decision.get("dictionary_version"),
                        dumps(decision),
                        seq,
                    ),
                )
        stack.push("VISIBILITY", visibility)

        for seq, aggregate in enumerate(case.get("partition_aggregates", []), start=1):
            self.conn.execute(
                """
                INSERT INTO partition_aggregates
                    (case_id, partition_id, group_key_json, metrics_json, seq)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    aggregate["partition_id"],
                    dumps(aggregate["group_key"]),
                    dumps(aggregate["metrics"]),
                    seq,
                ),
            )
        stack.push(
            "AGGREGATION",
            {"rows": case.get("rows", []), "partition_aggregates": case.get("partition_aggregates", [])},
        )

        stages = [
            ("BIND", binding),
            (
                "COLUMN_RESOLUTION",
                {
                    "parsed_sql_columns": case.get("parsed_sql_columns", []),
                    "resolved_columns": case.get("resolved_columns", []),
                    "undefined_columns": case.get("undefined_columns", []),
                },
            ),
            ("PARAM_NORMALIZATION", case.get("normalizations", [])),
            ("VISIBILITY", visibility),
            ("AGGREGATION", {"rows": case.get("rows", []), "partition_aggregates": case.get("partition_aggregates", [])}),
            ("CASE_RESULT", case),
        ]
        for seq, (stage, payload) in enumerate(stages, start=1):
            self._insert_step(case, seq, stage, case["status"], payload)

        self.conn.execute(
            "INSERT OR REPLACE INTO case_snapshots(case_id, result_json) VALUES (?, ?)",
            (case_id, dumps(case)),
        )
        stack.push("CASE_RESULT_SNAPSHOT", {"case_id": case_id})
        stack.release_all()

    def _record_comparison(self, comparison: dict[str, Any], comparison_index: int) -> None:
        comparison_id = comparison["comparison_id"]
        stack = SavepointStack(self, comparison_id)
        stack.push("COMPARISON_ATTRIBUTION", comparison)
        for seq, item in enumerate(comparison.get("attribution_items", []), start=1):
            self.conn.execute(
                """
                INSERT INTO attribution_items
                    (comparison_id, attribution_id, reason_category, event_id, query_id,
                     before_partition_id, after_partition_id, value_before_json,
                     value_after_json, delta_json, item_json, seq)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(attribution_id) DO UPDATE SET
                    comparison_id=excluded.comparison_id,
                    reason_category=excluded.reason_category,
                    item_json=excluded.item_json
                """,
                (
                    comparison_id,
                    item["attribution_id"],
                    item["reason_category"],
                    item.get("event_id"),
                    item["query_id"],
                    item.get("before_partition_id"),
                    item.get("after_partition_id"),
                    dumps(item.get("value_before")),
                    dumps(item.get("value_after")),
                    dumps(item.get("delta")),
                    dumps(item),
                    seq,
                ),
            )
        self._insert_comparison_step(comparison, comparison_index)
        self.conn.execute(
            "INSERT OR REPLACE INTO comparison_snapshots(comparison_id, result_json) VALUES (?, ?)",
            (comparison_id, dumps(comparison)),
        )
        stack.release_all()

    def _insert_comparison_step(self, comparison: dict[str, Any], seq: int) -> None:
        self.conn.execute(
            """
            INSERT INTO trajectory_steps
                (case_id, session_id, bound_version, seq, stage, status, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                comparison["comparison_id"],
                comparison["before_binding"]["session_id"],
                comparison["before_binding"]["bound_version"],
                seq,
                "COMPARISON",
                "OK" if comparison.get("before_status") == "OK" and comparison.get("after_status") == "OK" else "ERROR",
                dumps(comparison),
            ),
        )

    def record_replay(self, scope: str, replay_report: dict[str, Any], match: bool,
                      session_id: str | None = None, bound_version: int | None = None) -> None:
        self.conn.execute(
            """
            INSERT INTO replay_log
                (scope, session_id, bound_version, replayed_at, match_status, report_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (scope, session_id, bound_version, RECORDED_AT, 1 if match else 0, dumps(replay_report)),
        )
        self.conn.commit()

    def replay_all(self) -> dict[str, Any]:
        read_conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        read_conn.row_factory = sqlite3.Row
        try:
            case_rows = read_conn.execute(
                "SELECT payload_json FROM trajectory_steps WHERE stage='CASE_RESULT' ORDER BY id"
            ).fetchall()
            comparison_rows = read_conn.execute(
                "SELECT payload_json FROM trajectory_steps WHERE stage='COMPARISON' ORDER BY id"
            ).fetchall()
            cases = [json.loads(row["payload_json"]) for row in case_rows]
            comparisons = [json.loads(row["payload_json"]) for row in comparison_rows]
            return {"cases": cases, "comparisons": comparisons}
        finally:
            read_conn.close()

    def replay_session(self, session_id: str, bound_version: int) -> dict[str, Any]:
        replay = self.replay_all()
        cases = [
            case for case in replay["cases"]
            if case["binding"]["session_id"] == session_id
            and case["binding"]["bound_version"] == bound_version
        ]
        case_ids = {case["case_id"] for case in cases}
        comparisons = [
            comparison for comparison in replay["comparisons"]
            if comparison["before_binding"]["session_id"] == session_id
            and comparison["before_binding"]["bound_version"] == bound_version
            or comparison["after_binding"]["session_id"] == session_id
            and comparison["after_binding"]["bound_version"] == bound_version
        ]
        return {"session_id": session_id, "bound_version": bound_version,
                "cases": cases, "comparisons": comparisons}

    def table_counts(self) -> dict[str, int]:
        tables = [
            "run_metadata", "sessions", "column_resolutions", "param_normalizations",
            "visibility_decisions", "partition_aggregates", "attribution_items",
            "savepoint_journal", "trajectory_steps", "case_snapshots",
            "comparison_snapshots", "replay_log",
        ]
        return {table: int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables}

    def close(self) -> None:
        self.conn.close()
