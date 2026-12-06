from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


class SchemeVersionConflict(RuntimeError):
    def __init__(
        self,
        scheme_version: str,
        existing_run_id: int,
        reason: str,
    ) -> None:
        self.scheme_version = scheme_version
        self.existing_run_id = existing_run_id
        self.reason = reason
        super().__init__(
            f"scheme_version {scheme_version!r} already belongs to run "
            f"{existing_run_id}; {reason}. Change scheme_version before writing "
            "a different input or plan."
        )


def _canonical_json(payload: Any) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _sha256_json(payload: Any) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _drop_keys(row: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {
        key: row[key]
        for key in row.keys()
        if key not in keys
    }


class Ledger:
    """Append-only SQLite ledger for plan, accounting, and verification records."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            parent = Path(self.path).parent
            parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self.initialize()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    def initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                scheme_version TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                input_fingerprint TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                plan_hash TEXT NOT NULL,
                recommended_strategy TEXT,
                recommended_json TEXT NOT NULL,
                summary_json TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_runs_fingerprint
                ON runs(input_fingerprint);
            CREATE TABLE IF NOT EXISTS group_plans (
                run_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                strategy TEXT NOT NULL,
                row_blocks INTEGER NOT NULL,
                feature_blocks INTEGER NOT NULL,
                block_rows INTEGER NOT NULL,
                block_cols INTEGER NOT NULL,
                actual_block_shape TEXT NOT NULL,
                capacity_rows INTEGER NOT NULL,
                capacity_features INTEGER NOT NULL,
                alias_capacity INTEGER NOT NULL,
                allocated_elements INTEGER NOT NULL,
                padding_elements INTEGER NOT NULL,
                alignment_padding_elements INTEGER NOT NULL,
                implicit_zero_elements INTEGER NOT NULL,
                padding_rate REAL NOT NULL,
                alignment_padding_rate REAL NOT NULL,
                useful_ops INTEGER NOT NULL,
                padded_ops INTEGER NOT NULL,
                estimated_memory_bytes INTEGER NOT NULL,
                row_size_ratio REAL NOT NULL,
                footprint_size_ratio REAL NOT NULL,
                merge_chunk_id TEXT,
                merge_group_ids TEXT NOT NULL,
                rationale TEXT NOT NULL,
                selection_inputs_json TEXT NOT NULL,
                padding_cause TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                PRIMARY KEY (run_id, group_id),
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            CREATE INDEX IF NOT EXISTS idx_group_plans_strategy
                ON group_plans(run_id, strategy);
            CREATE TABLE IF NOT EXISTS strategy_comparisons (
                run_id INTEGER NOT NULL,
                strategy TEXT NOT NULL,
                label TEXT NOT NULL,
                total_seconds REAL NOT NULL,
                aggregate_padding_rate REAL NOT NULL,
                compute_fill_rate REAL NOT NULL,
                allocated_elements INTEGER NOT NULL,
                padding_elements INTEGER NOT NULL,
                useful_ops INTEGER NOT NULL,
                padded_ops INTEGER NOT NULL,
                estimated_memory_bytes INTEGER NOT NULL,
                weighted_objective REAL NOT NULL,
                groups_out_of_tolerance_json TEXT NOT NULL,
                max_relative_error REAL NOT NULL,
                all_groups_consistent INTEGER NOT NULL,
                per_group_json TEXT NOT NULL,
                comparison_json TEXT NOT NULL,
                PRIMARY KEY (run_id, strategy),
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS strategy_groups (
                run_id INTEGER NOT NULL,
                strategy TEXT NOT NULL,
                group_id TEXT NOT NULL,
                within_tolerance INTEGER NOT NULL,
                max_abs_error REAL,
                max_relative_error REAL,
                ranking_matches_adaptive INTEGER NOT NULL,
                score_consistent INTEGER NOT NULL,
                per_group_json TEXT NOT NULL,
                PRIMARY KEY (run_id, strategy, group_id),
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS verification_groups (
                run_id INTEGER NOT NULL,
                group_id TEXT NOT NULL,
                within_tolerance INTEGER NOT NULL,
                mismatch_count INTEGER NOT NULL,
                max_abs_error REAL NOT NULL,
                max_relative_error REAL NOT NULL,
                first_row INTEGER,
                first_col INTEGER,
                first_mismatch_json TEXT,
                verification_json TEXT NOT NULL,
                PRIMARY KEY (run_id, group_id),
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            CREATE TABLE IF NOT EXISTS verification_issues (
                run_id INTEGER NOT NULL,
                strategy TEXT NOT NULL,
                group_id TEXT NOT NULL,
                row_index INTEGER,
                col_index INTEGER,
                abs_error REAL,
                relative_error REAL,
                reason TEXT NOT NULL,
                first_mismatch_json TEXT,
                PRIMARY KEY (run_id, strategy, group_id),
                FOREIGN KEY (run_id) REFERENCES runs(run_id)
            );
            """
        )
        self.connection.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', '1')"
        )
        self.connection.commit()

    def _select_existing(self, scheme_version: str) -> sqlite3.Row | None:
        cursor = self.connection.execute(
            "SELECT * FROM runs WHERE scheme_version = ?", (scheme_version,)
        )
        return cursor.fetchone()

    def write_run(self, report: Mapping[str, Any]) -> dict[str, Any]:
        """Persist one report. Identical same-version writes are idempotent."""
        required = [
            "scheme_version",
            "input_fingerprint",
            "schedule",
            "plan_table",
            "accounting_table",
            "strategy_comparison",
            "verification",
            "recommended_config",
        ]
        missing = [key for key in required if key not in report]
        if missing:
            raise ValueError(f"report missing required fields: {missing}")
        scheme_version = str(report["scheme_version"])
        schedule = dict(report["schedule"])
        plan_table = list(report["plan_table"])
        input_fingerprint = str(report["input_fingerprint"])
        comparison = report["strategy_comparison"]
        recommended = report["recommended_config"]
        verification = report["verification"]
        strategy_rows = list(comparison.get("comparison_rows", []))

        config_hash = _sha256_json(schedule)
        plan_hash = _sha256_json(
            {
                "input_fingerprint": input_fingerprint,
                "plan_table": plan_table,
                "accounting_table": report["accounting_table"],
            }
        )

        self.connection.execute("BEGIN IMMEDIATE")
        try:
            existing = self._select_existing(scheme_version)
            if existing is not None:
                same_config = existing["config_hash"] == config_hash
                same_input = existing["input_fingerprint"] == input_fingerprint
                same_plan = existing["plan_hash"] == plan_hash
                if same_config and same_input and same_plan:
                    self.connection.commit()
                    return {
                        "run_id": int(existing["run_id"]),
                        "scheme_version": scheme_version,
                        "reused": True,
                        "message": (
                            "identical scheme_version/input/plan already present; "
                            "existing ledger row reused without overwrite"
                        ),
                    }
                reasons = []
                if not same_config:
                    reasons.append("schedule config changed")
                if not same_input:
                    reasons.append("input fingerprint changed")
                if not same_plan:
                    reasons.append("plan/account/comparison hash changed")
                raise SchemeVersionConflict(
                    scheme_version,
                    int(existing["run_id"]),
                    ", ".join(reasons),
                )

            summary = {
                "report_schema_version": report.get("report_schema_version", 1),
                "totals": report.get("totals", {}),
                "highest_padding_group": report.get("highest_padding_group"),
                "verification": verification,
                "recommended_config": recommended,
                "dataset": report.get("dataset", {}),
            }
            cursor = self.connection.execute(
                """
                INSERT INTO runs(
                    scheme_version, created_at, input_fingerprint, config_hash,
                    plan_hash, recommended_strategy, recommended_json, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scheme_version,
                    _utc_now(),
                    input_fingerprint,
                    config_hash,
                    plan_hash,
                    comparison.get("recommended_strategy"),
                    _canonical_json(recommended),
                    _canonical_json(summary),
                ),
            )
            run_id = int(cursor.lastrowid)
            self._write_group_plans(run_id, plan_table)
            self._write_strategy_rows(run_id, strategy_rows)
            self._write_verification(run_id, verification, strategy_rows)
            self.connection.commit()
            return {
                "run_id": run_id,
                "scheme_version": scheme_version,
                "reused": False,
                "message": "new ledger run appended",
            }
        except Exception:
            self.connection.rollback()
            raise

    def _write_group_plans(
        self, run_id: int, plan_table: list[Mapping[str, Any]]
    ) -> None:
        for plan in plan_table:
            self.connection.execute(
                """
                INSERT INTO group_plans(
                    run_id, group_id, strategy, row_blocks, feature_blocks,
                    block_rows, block_cols, actual_block_shape, capacity_rows,
                    capacity_features, alias_capacity, allocated_elements,
                    padding_elements, alignment_padding_elements,
                    implicit_zero_elements, padding_rate, alignment_padding_rate,
                    useful_ops, padded_ops, estimated_memory_bytes,
                    row_size_ratio, footprint_size_ratio, merge_chunk_id,
                    merge_group_ids, rationale, selection_inputs_json,
                    padding_cause, plan_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    run_id,
                    str(plan["group_id"]),
                    str(plan["strategy"]),
                    int(plan.get("row_blocks", 0)),
                    int(plan.get("feature_blocks", 0)),
                    int(plan.get("block_rows", 0)),
                    int(plan.get("block_cols", 0)),
                    _canonical_json(plan.get("actual_block_shape", [])),
                    int(plan.get("capacity_rows", 0)),
                    int(plan.get("capacity_features", 0)),
                    int(plan.get("alias_capacity", 0)),
                    int(plan.get("allocated_elements", 0)),
                    int(plan.get("padding_elements", 0)),
                    int(plan.get("alignment_padding_elements", 0)),
                    int(plan.get("implicit_zero_elements", 0)),
                    float(plan.get("padding_rate", 0.0)),
                    float(plan.get("alignment_padding_rate", 0.0)),
                    int(plan.get("useful_ops", 0)),
                    int(plan.get("padded_ops", 0)),
                    int(plan.get("estimated_bytes", 0)),
                    float(plan.get("row_size_ratio", 0.0)),
                    float(plan.get("footprint_size_ratio", 0.0)),
                    plan.get("merge_chunk_id"),
                    _canonical_json(plan.get("merge_group_ids", [])),
                    str(plan.get("rationale", "")),
                    _canonical_json(plan.get("selection_inputs", {})),
                    str(plan.get("padding_cause", "")),
                    _canonical_json(dict(plan)),
                ),
            )

    def _write_strategy_rows(
        self, run_id: int, rows: list[Mapping[str, Any]]
    ) -> None:
        for row in rows:
            self.connection.execute(
                """
                INSERT INTO strategy_comparisons(
                    run_id, strategy, label, total_seconds,
                    aggregate_padding_rate, compute_fill_rate,
                    allocated_elements, padding_elements, useful_ops, padded_ops,
                    estimated_memory_bytes, weighted_objective,
                    groups_out_of_tolerance_json, max_relative_error,
                    all_groups_consistent, per_group_json, comparison_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    str(row["strategy"]),
                    str(row.get("label", row["strategy"])),
                    float(row["total_seconds"]),
                    float(row["aggregate_padding_rate"]),
                    float(row["compute_fill_rate"]),
                    int(row["allocated_elements"]),
                    int(row["padding_elements"]),
                    int(row["useful_ops"]),
                    int(row["padded_ops"]),
                    int(row.get("estimated_memory_bytes", 0)),
                    float(row["weighted_objective"]),
                    _canonical_json(row.get("groups_out_of_tolerance", [])),
                    float(row.get("max_relative_error", 0.0)),
                    int(bool(row.get("all_groups_consistent", False))),
                    _canonical_json(row.get("per_group", [])),
                    _canonical_json(dict(row)),
                ),
            )
            for group in row.get("per_group", []):
                self.connection.execute(
                    """
                    INSERT INTO strategy_groups(
                        run_id, strategy, group_id, within_tolerance,
                        max_abs_error, max_relative_error,
                        ranking_matches_adaptive, score_consistent,
                        per_group_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(row["strategy"]),
                        str(group["group_id"]),
                        int(bool(group["within_tolerance"])),
                        group.get("max_abs_error"),
                        group.get("max_relative_error"),
                        int(bool(group.get("ranking_matches_adaptive", False))),
                        int(bool(group.get("score_consistent", False))),
                        _canonical_json(dict(group)),
                    ),
                )

    def _write_verification(
        self,
        run_id: int,
        verification: Mapping[str, Any],
        strategy_rows: list[Mapping[str, Any]],
    ) -> None:
        for group in verification.get("per_group", []):
            first = group.get("first_mismatch")
            self.connection.execute(
                """
                INSERT INTO verification_groups(
                    run_id, group_id, within_tolerance, mismatch_count,
                    max_abs_error, max_relative_error, first_row, first_col,
                    first_mismatch_json, verification_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    str(group["group_id"]),
                    int(bool(group["within_tolerance"])),
                    int(group.get("mismatch_count", 0)),
                    float(group.get("max_abs_error", 0.0)),
                    float(group.get("max_relative_error", 0.0)),
                    first.get("row") if first else None,
                    first.get("col") if first else None,
                    _canonical_json(first) if first else None,
                    _canonical_json(dict(group)),
                ),
            )
        issue_ids = set(verification.get("groups_out_of_tolerance", []))
        first_global = verification.get("first_mismatch")
        for group_id in issue_ids:
            first = first_global if first_global and first_global.get(
                "group_id"
            ) == group_id else None
            self.connection.execute(
                """
                INSERT INTO verification_issues(
                    run_id, strategy, group_id, row_index, col_index,
                    abs_error, relative_error, reason, first_mismatch_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    "adaptive",
                    str(group_id),
                    first.get("row") if first else None,
                    first.get("col") if first else None,
                    first.get("abs_error") if first else None,
                    first.get("relative_error") if first else None,
                    "adaptive score exceeded tolerance against dense reference",
                    _canonical_json(first) if first else None,
                ),
            )
        # Every fixed-strategy mismatch is preserved even if only the first
        # element of that group is available in the comparison row.
        for row in strategy_rows:
            for group_id in row.get("groups_out_of_tolerance", []):
                if row["strategy"] == "adaptive":
                    continue
                self.connection.execute(
                    """
                    INSERT OR REPLACE INTO verification_issues(
                        run_id, strategy, group_id, row_index, col_index,
                        abs_error, relative_error, reason, first_mismatch_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        str(row["strategy"]),
                        str(group_id),
                        None,
                        None,
                        None,
                        None,
                        "strategy score exceeded tolerance against dense reference",
                        None,
                    ),
                )

    def list_runs(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT run_id, scheme_version, created_at, input_fingerprint,
                   recommended_strategy, recommended_json, summary_json
            FROM runs ORDER BY run_id
            """
        ).fetchall()
        return [
            {
                **dict(row),
                "recommended": json.loads(row["recommended_json"]),
                "summary": json.loads(row["summary_json"]),
            }
            for row in rows
        ]

    def _latest_run(self, scheme_version: str | None = None) -> sqlite3.Row | None:
        if scheme_version is not None:
            return self.connection.execute(
                "SELECT * FROM runs WHERE scheme_version = ?",
                (scheme_version,),
            ).fetchone()
        return self.connection.execute(
            "SELECT * FROM runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()

    def query_group(
        self,
        group_id: str,
        *,
        scheme_version: str | None = None,
        strategy: str | None = None,
    ) -> dict[str, Any] | None:
        run = self._latest_run(scheme_version)
        if run is None:
            return None
        query = """
            SELECT * FROM group_plans
            WHERE run_id = ? AND group_id = ?
        """
        parameters: list[Any] = [int(run["run_id"]), group_id]
        if strategy is not None:
            query += " AND strategy = ?"
            parameters.append(strategy)
        plan_row = self.connection.execute(query, parameters).fetchone()
        if plan_row is None:
            return None
        comparison_rows = self.connection.execute(
            """
            SELECT strategy, within_tolerance, score_consistent,
                   ranking_matches_adaptive, per_group_json
            FROM strategy_groups
            WHERE run_id = ? AND group_id = ?
            ORDER BY strategy
            """,
            (int(run["run_id"]), group_id),
        ).fetchall()
        verification_row = self.connection.execute(
            """
            SELECT * FROM verification_groups
            WHERE run_id = ? AND group_id = ?
            """,
            (int(run["run_id"]), group_id),
        ).fetchone()
        return {
            "run_id": int(run["run_id"]),
            "scheme_version": run["scheme_version"],
            "created_at": run["created_at"],
            "input_fingerprint": run["input_fingerprint"],
            "group_id": group_id,
            "plan": json.loads(plan_row["plan_json"]),
            "selection_inputs": json.loads(plan_row["selection_inputs_json"]),
            "rationale": plan_row["rationale"],
            "padding_cause": plan_row["padding_cause"],
            "actual_block_shape": json.loads(plan_row["actual_block_shape"]),
            "merge_group_ids": json.loads(plan_row["merge_group_ids"]),
            "strategy_consistency": [
                {
                    **_drop_keys(item, "per_group_json"),
                    "per_group": json.loads(item["per_group_json"]),
                }
                for item in comparison_rows
            ],
            "verification": (
                {
                    **_drop_keys(
                        verification_row, "first_mismatch_json", "verification_json"
                    ),
                    "verification": json.loads(
                        verification_row["verification_json"]
                    ),
                }
                if verification_row is not None
                else None
            ),
        }

    def query_strategy(
        self,
        strategy: str,
        *,
        scheme_version: str | None = None,
    ) -> dict[str, Any] | None:
        run = self._latest_run(scheme_version)
        if run is None:
            return None
        comparison_row = self.connection.execute(
            """
            SELECT * FROM strategy_comparisons
            WHERE run_id = ? AND strategy = ?
            """,
            (int(run["run_id"]), strategy),
        ).fetchone()
        if comparison_row is None:
            return None
        if strategy == "adaptive":
            plan_rows = self.connection.execute(
                "SELECT * FROM group_plans WHERE run_id = ? ORDER BY group_id",
                (int(run["run_id"]),),
            ).fetchall()
        else:
            plan_rows = self.connection.execute(
                """
                SELECT * FROM group_plans
                WHERE run_id = ? AND strategy = ?
                ORDER BY group_id
                """,
                (int(run["run_id"]), strategy),
            ).fetchall()
        group_rows = self.connection.execute(
            """
            SELECT * FROM strategy_groups
            WHERE run_id = ? AND strategy = ?
            ORDER BY group_id
            """,
            (int(run["run_id"]), strategy),
        ).fetchall()
        return {
            "run_id": int(run["run_id"]),
            "scheme_version": run["scheme_version"],
            "strategy": strategy,
            "comparison": {
                **_drop_keys(
                    comparison_row,
                    "groups_out_of_tolerance_json",
                    "per_group_json",
                    "comparison_json",
                ),
                "groups_out_of_tolerance": json.loads(
                    comparison_row["groups_out_of_tolerance_json"]
                ),
                "per_group": json.loads(comparison_row["per_group_json"]),
            },
            "adaptive_group_plans": [
                {
                    "group_id": row["group_id"],
                    "strategy": row["strategy"],
                    "actual_block_shape": json.loads(row["actual_block_shape"]),
                    "padding_elements": row["padding_elements"],
                    "padding_rate": row["padding_rate"],
                    "merge_chunk_id": row["merge_chunk_id"],
                    "merge_group_ids": json.loads(row["merge_group_ids"]),
                    "rationale": row["rationale"],
                    "padding_cause": row["padding_cause"],
                }
                for row in plan_rows
            ],
            "per_group_consistency": [
                {
                    **_drop_keys(row, "per_group_json"),
                    "per_group": json.loads(row["per_group_json"]),
                }
                for row in group_rows
            ],
        }

    def verification_issues(
        self, *, scheme_version: str | None = None
    ) -> list[dict[str, Any]]:
        run = self._latest_run(scheme_version)
        if run is None:
            return []
        rows = self.connection.execute(
            """
            SELECT * FROM verification_issues
            WHERE run_id = ?
            ORDER BY strategy, group_id
            """,
            (int(run["run_id"]),),
        ).fetchall()
        return [dict(row) for row in rows]
