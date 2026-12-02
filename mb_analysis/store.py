from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .data import Dataset, canonical_json, sha256_text
from .engine import PlanManager, _plan_summary
from .errors import QueryError
from .expr import serialize_node


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    expression_digest TEXT NOT NULL,
    batches_digest TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    expression_count INTEGER NOT NULL,
    batch_count INTEGER NOT NULL,
    seed INTEGER,
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    snapshot_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    frame_start INTEGER NOT NULL,
    frame_end INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    batch_digest TEXT NOT NULL,
    schema_json TEXT NOT NULL,
    metadata_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, batch_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS plans (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    plan_seq INTEGER NOT NULL,
    plan_kind TEXT NOT NULL,
    expression_text TEXT NOT NULL,
    variable_types_json TEXT NOT NULL,
    node_count INTEGER NOT NULL,
    tree_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, plan_seq, plan_kind),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS expression_ledger (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    category TEXT,
    expression_text TEXT NOT NULL,
    original_node_count INTEGER NOT NULL,
    folded_node_count INTEGER NOT NULL,
    saved_evals_per_batch INTEGER NOT NULL,
    saved_evals_total INTEGER NOT NULL,
    benefit_status TEXT NOT NULL,
    benefit_reason TEXT NOT NULL,
    unfolded_variables_json TEXT NOT NULL,
    fold_count INTEGER NOT NULL,
    reuse_count INTEGER NOT NULL,
    reuse_reasons_json TEXT NOT NULL,
    fold_reasons_json TEXT NOT NULL,
    node_records_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS fold_records (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    plan_seq INTEGER NOT NULL,
    record_index INTEGER NOT NULL,
    node_id INTEGER NOT NULL,
    start_pos INTEGER NOT NULL,
    end_pos INTEGER NOT NULL,
    replaced_node_count INTEGER NOT NULL,
    folded_value_json TEXT NOT NULL,
    folded_dtype TEXT NOT NULL,
    variables_not_folded_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, plan_seq, record_index),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS plan_events (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    variable_types_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, event_seq),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS execution_nodes (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    plan_kind TEXT NOT NULL,
    node_id INTEGER NOT NULL,
    source_node_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    eval_count INTEGER NOT NULL,
    elapsed_ns INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, plan_kind, node_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS batch_results (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    plan_kind TEXT NOT NULL,
    dtype TEXT NOT NULL,
    values_json TEXT NOT NULL,
    mask_json TEXT NOT NULL,
    null_count INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, batch_id, plan_kind),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE TABLE IF NOT EXISTS comparisons (
    snapshot_id TEXT NOT NULL,
    expression_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    consistent INTEGER NOT NULL,
    divergence_index INTEGER,
    divergence_node INTEGER NOT NULL,
    folded_node INTEGER NOT NULL,
    folded_eval_count INTEGER NOT NULL,
    unfolded_eval_count INTEGER NOT NULL,
    folded_elapsed_ns INTEGER NOT NULL,
    unfolded_elapsed_ns INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, expression_id, batch_id),
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE INDEX IF NOT EXISTS idx_plans_expression
    ON plans (expression_id, snapshot_id);
CREATE INDEX IF NOT EXISTS idx_results_batch
    ON batch_results (batch_id, snapshot_id);
CREATE INDEX IF NOT EXISTS idx_fold_records_expression
    ON fold_records (expression_id, snapshot_id);
"""


def _json(value: Any) -> str:
    return canonical_json(value)


class ResultStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA_SQL)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def snapshot_exists(self, snapshot_id: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM snapshots WHERE snapshot_id = ?",
            (snapshot_id,),
        ).fetchone()
        return row is not None

    def save_analysis(
        self,
        *,
        dataset: Dataset,
        manager: PlanManager,
        result_rows: list[dict[str, Any]],
        comparison_rows: list[dict[str, Any]],
        node_accounts: list[dict[str, Any]],
    ) -> bool:
        if self.snapshot_exists(dataset.snapshot_id):
            return False
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        try:
            with self.connection:
                self.connection.execute(
                    """
                    INSERT INTO snapshots (
                        snapshot_id, expression_digest, batches_digest, content_digest,
                        expression_count, batch_count, seed, schema_version, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dataset.snapshot_id,
                        dataset.expression_digest,
                        dataset.batches_digest,
                        dataset.snapshot_id,
                        len(dataset.expressions),
                        len(dataset.batches),
                        dataset.seed,
                        dataset.schema_version,
                        created_at,
                    ),
                )
                self._insert_batches(dataset)
                self._insert_expressions(dataset, manager, node_accounts)
                self._insert_results(dataset, result_rows)
                self._insert_comparisons(dataset, comparison_rows)
                self._insert_execution_nodes(dataset, node_accounts)
        except sqlite3.IntegrityError as exc:
            raise QueryError(f"failed to persist snapshot: {exc}") from exc
        return True

    def _insert_batches(self, dataset: Dataset) -> None:
        for batch in dataset.batches:
            self.connection.execute(
                """
                INSERT INTO batches (
                    snapshot_id, batch_id, frame_start, frame_end, device_id,
                    row_count, batch_digest, schema_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset.snapshot_id,
                    batch.batch_id,
                    batch.frame_start,
                    batch.frame_end,
                    batch.device_id,
                    batch.row_count,
                    sha256_text(canonical_json(batch.digest_payload())),
                    _json(batch.schema),
                    _json(batch.metadata),
                ),
            )

    def _insert_expressions(
        self,
        dataset: Dataset,
        manager: PlanManager,
        node_accounts: list[dict[str, Any]],
    ) -> None:
        eval_counts: dict[str, dict[str, int]] = {}
        for row in node_accounts:
            counts = eval_counts.setdefault(
                row["expression_id"],
                {"folded": 0, "unfolded": 0},
            )
            counts[row["plan_kind"]] += row["eval_count"]
        for spec in dataset.expressions:
            state = manager.states[spec.expression_id]
            assert state.current is not None
            plan = state.current
            summary = _plan_summary(plan)
            self.connection.execute(
                """
                INSERT INTO expression_ledger (
                    snapshot_id, expression_id, category, expression_text,
                    original_node_count, folded_node_count, saved_evals_per_batch,
                    saved_evals_total, benefit_status, benefit_reason,
                    unfolded_variables_json, fold_count, reuse_count,
                    reuse_reasons_json, fold_reasons_json, node_records_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset.snapshot_id,
                    spec.expression_id,
                    spec.category,
                    spec.text,
                    summary["original_node_count"],
                    summary["folded_node_count"],
                    summary["saved_evals_per_batch"],
                    eval_counts[spec.expression_id]["unfolded"]
                    - eval_counts[spec.expression_id]["folded"],
                    summary["benefit_status"],
                    summary["benefit_reason"],
                    _json(summary["unfolded_variables"]),
                    state.fold_count,
                    state.reuse_count,
                    _json(state.reuse_reasons),
                    _json(state.fold_reasons),
                    _json(plan.fold_result.node_records),
                ),
            )
            for plan_seq, compiled in state.plans:
                for plan_kind, tree, node_count in (
                    (
                        "unfolded",
                        compiled.original_root,
                        compiled.fold_result.original_node_count,
                    ),
                    (
                        "folded",
                        compiled.folded_root,
                        compiled.fold_result.folded_node_count,
                    ),
                ):
                    self.connection.execute(
                        """
                        INSERT INTO plans (
                            snapshot_id, expression_id, plan_seq, plan_kind,
                            expression_text, variable_types_json, node_count, tree_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            dataset.snapshot_id,
                            spec.expression_id,
                            plan_seq,
                            plan_kind,
                            spec.text,
                            _json(compiled.referenced_variables),
                            node_count,
                            _json(serialize_node(tree)),
                        ),
                    )
                for record in compiled.fold_result.fold_records:
                    span = record["span"]
                    self.connection.execute(
                        """
                        INSERT INTO fold_records (
                            snapshot_id, expression_id, plan_seq, record_index,
                            node_id, start_pos, end_pos, replaced_node_count,
                            folded_value_json, folded_dtype, variables_not_folded_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            dataset.snapshot_id,
                            spec.expression_id,
                            plan_seq,
                            record["record_index"],
                            record["node_id"],
                            span[0],
                            span[1],
                            record["replaced_node_count"],
                            _json(record["folded_value"]),
                            record["folded_dtype"],
                            _json(record["variables_not_folded"]),
                        ),
                    )
            for event in state.events:
                self.connection.execute(
                    """
                    INSERT INTO plan_events (
                        snapshot_id, expression_id, event_seq, event_type,
                        batch_id, reason, variable_types_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        dataset.snapshot_id,
                        spec.expression_id,
                        event.event_seq,
                        event.event_type,
                        event.batch_id,
                        event.reason,
                        _json(event.variable_types),
                    ),
                )

    def _insert_results(
        self,
        dataset: Dataset,
        result_rows: list[dict[str, Any]],
    ) -> None:
        for row in result_rows:
            self.connection.execute(
                """
                INSERT INTO batch_results (
                    snapshot_id, expression_id, batch_id, plan_kind, dtype,
                    values_json, mask_json, null_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset.snapshot_id,
                    row["expression_id"],
                    row["batch_id"],
                    row["plan_kind"],
                    row["dtype"],
                    _json(row["values"]),
                    _json(row["mask"]),
                    row["null_count"],
                ),
            )

    def _insert_comparisons(
        self,
        dataset: Dataset,
        comparison_rows: list[dict[str, Any]],
    ) -> None:
        for row in comparison_rows:
            self.connection.execute(
                """
                INSERT INTO comparisons (
                    snapshot_id, expression_id, batch_id, consistent,
                    divergence_index, divergence_node, folded_node,
                    folded_eval_count, unfolded_eval_count,
                    folded_elapsed_ns, unfolded_elapsed_ns, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset.snapshot_id,
                    row["expression_id"],
                    row["batch_id"],
                    int(bool(row["consistent"])),
                    row["divergence_index"],
                    row["divergence_node"],
                    row["folded_node"],
                    row["folded_eval_count"],
                    row["unfolded_eval_count"],
                    row["folded_elapsed_ns"],
                    row["unfolded_elapsed_ns"],
                    _json(row["detail"]),
                ),
            )

    def _insert_execution_nodes(
        self,
        dataset: Dataset,
        node_accounts: list[dict[str, Any]],
    ) -> None:
        for row in node_accounts:
            self.connection.execute(
                """
                INSERT INTO execution_nodes (
                    snapshot_id, expression_id, plan_kind, node_id,
                    source_node_id, label, eval_count, elapsed_ns
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dataset.snapshot_id,
                    row["expression_id"],
                    row["plan_kind"],
                    row["node_id"],
                    row["source_node_id"],
                    row["label"],
                    row["eval_count"],
                    row["elapsed_ns"],
                ),
            )

    def _latest_snapshot_id(self) -> str | None:
        row = self.connection.execute(
            "SELECT snapshot_id FROM snapshots ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        return None if row is None else str(row["snapshot_id"])

    def _rows(
        self,
        table: str,
        snapshot_id: str,
        expression_id: str | None,
        batch_id: str | None,
    ) -> list[sqlite3.Row]:
        clauses = ["snapshot_id = ?"]
        params: list[Any] = [snapshot_id]
        if expression_id is not None and table not in {"batches"}:
            clauses.append("expression_id = ?")
            params.append(expression_id)
        if batch_id is not None and table in {
            "batches",
            "batch_results",
            "comparisons",
        }:
            clauses.append("batch_id = ?")
            params.append(batch_id)
        query = f"SELECT * FROM {table} WHERE {' AND '.join(clauses)}"
        order_columns = {
            "batches": "batch_id",
            "expression_ledger": "expression_id",
            "plans": "expression_id, plan_seq, plan_kind",
            "fold_records": "expression_id, plan_seq, record_index",
            "plan_events": "expression_id, event_seq",
            "execution_nodes": "expression_id, plan_kind, node_id",
            "batch_results": "expression_id, batch_id, plan_kind",
            "comparisons": "expression_id, batch_id",
        }
        if table in order_columns:
            query += f" ORDER BY {order_columns[table]}"
        return list(self.connection.execute(query, params).fetchall())

    def query(
        self,
        *,
        snapshot_id: str | None = None,
        expression_id: str | None = None,
        batch_id: str | None = None,
        include_values: bool = True,
    ) -> dict[str, Any]:
        selected_snapshot = snapshot_id or self._latest_snapshot_id()
        if selected_snapshot is None:
            raise QueryError("database contains no snapshots")
        snapshot_row = self.connection.execute(
            "SELECT * FROM snapshots WHERE snapshot_id = ?",
            (selected_snapshot,),
        ).fetchone()
        if snapshot_row is None:
            raise QueryError(f"snapshot {selected_snapshot!r} was not found")
        if expression_id is not None:
            exists = self.connection.execute(
                """
                SELECT 1 FROM expression_ledger
                WHERE snapshot_id = ? AND expression_id = ?
                """,
                (selected_snapshot, expression_id),
            ).fetchone()
            if exists is None:
                raise QueryError(
                    f"expression {expression_id!r} was not found in snapshot {selected_snapshot}"
                )
        if batch_id is not None:
            exists = self.connection.execute(
                "SELECT 1 FROM batches WHERE snapshot_id = ? AND batch_id = ?",
                (selected_snapshot, batch_id),
            ).fetchone()
            if exists is None:
                raise QueryError(
                    f"batch {batch_id!r} was not found in snapshot {selected_snapshot}"
                )
        snapshot = dict(snapshot_row)
        batches = []
        for row in self._rows("batches", selected_snapshot, expression_id, batch_id):
            batch = dict(row)
            batch["schema"] = json.loads(batch.pop("schema_json"))
            batch["metadata"] = json.loads(batch.pop("metadata_json"))
            batches.append(batch)
        plans: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows("plans", selected_snapshot, expression_id, batch_id):
            plan = dict(row)
            plan["variable_types"] = json.loads(plan.pop("variable_types_json"))
            plan["tree"] = json.loads(plan.pop("tree_json"))
            plans.setdefault(plan["expression_id"], []).append(plan)
        fold_records: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows("fold_records", selected_snapshot, expression_id, batch_id):
            record = dict(row)
            record["folded_value"] = json.loads(record.pop("folded_value_json"))
            record["variables_not_folded"] = json.loads(
                record.pop("variables_not_folded_json")
            )
            fold_records.setdefault(record["expression_id"], []).append(record)
        events: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows("plan_events", selected_snapshot, expression_id, batch_id):
            event = dict(row)
            event["variable_types"] = json.loads(event.pop("variable_types_json"))
            events.setdefault(event["expression_id"], []).append(event)
        expressions: list[dict[str, Any]] = []
        ledger_rows = self._rows(
            "expression_ledger", selected_snapshot, expression_id, None
        )
        for row in ledger_rows:
            ledger = dict(row)
            expression_key = ledger["expression_id"]
            ledger["unfolded_variables"] = json.loads(
                ledger.pop("unfolded_variables_json")
            )
            ledger["reuse_reasons"] = json.loads(ledger.pop("reuse_reasons_json"))
            ledger["fold_reasons"] = json.loads(ledger.pop("fold_reasons_json"))
            ledger["node_records"] = json.loads(ledger.pop("node_records_json"))
            expressions.append(
                {
                    "expression_id": expression_key,
                    "ledger": ledger,
                    "plans": plans.get(expression_key, []),
                    "fold_records": fold_records.get(expression_key, []),
                    "plan_events": events.get(expression_key, []),
                }
            )
        execution_nodes: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows(
            "execution_nodes", selected_snapshot, expression_id, batch_id
        ):
            execution_nodes.setdefault(row["expression_id"], []).append(dict(row))
        for expression in expressions:
            expression["execution_nodes"] = execution_nodes.get(
                expression["expression_id"], []
            )
        results: dict[str, list[dict[str, Any]]] = {}
        for row in self._rows(
            "batch_results", selected_snapshot, expression_id, batch_id
        ):
            result = dict(row)
            result["values"] = json.loads(result.pop("values_json"))
            result["mask"] = json.loads(result.pop("mask_json"))
            if not include_values:
                result["values"] = {"omitted": True, "length": len(result["values"])}
                result["mask"] = {"omitted": True, "length": len(result["mask"])}
            results.setdefault(result["expression_id"], []).append(result)
        for expression in expressions:
            expression["results"] = results.get(expression["expression_id"], [])
        comparisons = []
        for row in self._rows(
            "comparisons", selected_snapshot, expression_id, batch_id
        ):
            comparison = dict(row)
            comparison["consistent"] = bool(comparison["consistent"])
            comparison["detail"] = json.loads(comparison.pop("detail_json"))
            comparisons.append(comparison)
        return {
            "ok": True,
            "snapshot": snapshot,
            "batches": batches,
            "expressions": expressions,
            "comparisons": comparisons,
        }
