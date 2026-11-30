"""SQLite-backed task snapshots and result query interface."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .conditions import (
    ConditionBundle,
    condition_blob,
    condition_from_blob,
)
from .errors import E_DB, E_INPUT_BAD_VALUE, E_NOT_FOUND, fail


SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    steps INTEGER NOT NULL,
    engine_version TEXT NOT NULL,
    batch_hash TEXT NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    task_id TEXT PRIMARY KEY,
    condition_summary_json TEXT NOT NULL,
    priority_decisions_json TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS conditions (
    task_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    vector BLOB NOT NULL,
    vector_sha256 TEXT NOT NULL,
    layout_json TEXT NOT NULL,
    molecule_json TEXT NOT NULL,
    property_text TEXT NOT NULL,
    constraints_json TEXT NOT NULL,
    conflict_json TEXT NOT NULL,
    source_hashes_json TEXT NOT NULL,
    PRIMARY KEY (task_id, candidate_id),
    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
CREATE TABLE IF NOT EXISTS results (
    task_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    status TEXT NOT NULL,
    score REAL,
    coordinate_sha256 TEXT,
    result_json TEXT NOT NULL,
    conformer_json TEXT,
    PRIMARY KEY (task_id, candidate_id),
    FOREIGN KEY(task_id) REFERENCES tasks(task_id)
);
"""


def _json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


class SnapshotStore:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.connection = sqlite3.connect(str(self.path))
            self.connection.row_factory = sqlite3.Row
            self.connection.executescript(SCHEMA)
        except sqlite3.Error as exc:
            fail(E_DB, f"打开 SQLite 失败: {exc}", path=str(self.path))

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def save(
        self,
        *,
        task_id: str,
        seed: int,
        steps: int,
        engine_version: str,
        batch_hash: str,
        status: str,
        condition_summary: list[dict[str, Any]],
        priority_decisions: dict[str, Any],
        bundles: list[ConditionBundle],
        result_records: list[dict[str, Any]],
        parameters: dict[str, Any],
    ) -> None:
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with self.connection:
                for table in ("snapshots", "conditions", "results"):
                    self.connection.execute(f"DELETE FROM {table} WHERE task_id = ?", (task_id,))
                self.connection.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))
                self.connection.execute(
                    """
                    INSERT INTO tasks(task_id, created_at, seed, steps, engine_version, batch_hash, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (task_id, created_at, seed, steps, engine_version, batch_hash, status),
                )
                self.connection.execute(
                    """
                    INSERT INTO snapshots(task_id, condition_summary_json, priority_decisions_json, parameters_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        _json(condition_summary),
                        _json(priority_decisions),
                        _json(parameters),
                    ),
                )
                for bundle in bundles:
                    self.connection.execute(
                        """
                        INSERT INTO conditions(
                            task_id, candidate_id, vector, vector_sha256, layout_json,
                            molecule_json, property_text, constraints_json,
                            conflict_json, source_hashes_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            task_id,
                            bundle.candidate_id,
                            condition_blob(bundle),
                            bundle.vector_sha256,
                            _json(bundle.layout),
                            _json(bundle.molecule.to_dict()),
                            bundle.property_text,
                            _json([c.to_dict() for c in bundle.constraints]),
                            _json(bundle.conflict.to_dict()),
                            _json(bundle.source_hashes),
                        ),
                    )
                for record in result_records:
                    score_value = record.get("score")
                    if isinstance(score_value, dict):
                        score_value = score_value.get("score")
                    self.connection.execute(
                        """
                        INSERT INTO results(
                            task_id, candidate_id, status, score, coordinate_sha256,
                            result_json, conformer_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            task_id,
                            record["candidate_id"],
                            record["status"],
                            score_value,
                            record.get("coordinate_sha256"),
                            _json(record),
                            _json(record.get("conformer")),
                        ),
                    )
        except sqlite3.Error as exc:
            fail(E_DB, f"写入 SQLite 快照失败: {exc}", task_id=task_id, path=str(self.path))

    def _task_row(self, task_id: str) -> sqlite3.Row:
        row = self.connection.execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            fail(E_NOT_FOUND, f"任务标识不存在: {task_id}", task_id=task_id)
        return row

    def query(self, task_id: str, what: str = "all", candidate_id: str | None = None) -> dict[str, Any]:
        task = self._task_row(task_id)
        snapshot = self.connection.execute(
            "SELECT * FROM snapshots WHERE task_id = ?", (task_id,)
        ).fetchone()
        if snapshot is None:
            fail(E_DB, f"任务 {task_id} 缺少参数快照", task_id=task_id)
        task_dict = dict(task)
        snapshot_dict = {
            "task_id": snapshot["task_id"],
            "condition_summary": json.loads(snapshot["condition_summary_json"]),
            "priority_decisions": json.loads(snapshot["priority_decisions_json"]),
            "parameters": json.loads(snapshot["parameters_json"]),
        }
        if what == "snapshot":
            return {"ok": True, "snapshot_id": task_id, "snapshot": snapshot_dict}
        result_rows = self.connection.execute(
            "SELECT * FROM results WHERE task_id = ? ORDER BY candidate_id", (task_id,)
        ).fetchall()
        results = [json.loads(row["result_json"]) for row in result_rows]
        if what == "results":
            return {
                "ok": True,
                "snapshot_id": task_id,
                "task": task_dict,
                "results": results,
            }
        condition_rows = self.connection.execute(
            "SELECT candidate_id, vector_sha256, layout_json, molecule_json, property_text, "
            "constraints_json, conflict_json, source_hashes_json "
            "FROM conditions WHERE task_id = ? ORDER BY candidate_id",
            (task_id,),
        ).fetchall()
        conditions = []
        for row in condition_rows:
            if candidate_id is not None and row["candidate_id"] != candidate_id:
                continue
            conditions.append(
                {
                    "candidate_id": row["candidate_id"],
                    "vector_sha256": row["vector_sha256"],
                    "layout": json.loads(row["layout_json"]),
                    "molecule": json.loads(row["molecule_json"]),
                    "property_text": row["property_text"],
                    "constraints": json.loads(row["constraints_json"]),
                    "conflict": json.loads(row["conflict_json"]),
                    "source_hashes": json.loads(row["source_hashes_json"]),
                }
            )
        if candidate_id is not None and not conditions:
            fail(
                E_NOT_FOUND,
                f"任务 {task_id} 中不存在候选 {candidate_id}",
                task_id=task_id,
                candidate_id=candidate_id,
            )
        if what == "conditions":
            return {
                "ok": True,
                "snapshot_id": task_id,
                "conditions": conditions,
            }
        return {
            "ok": True,
            "snapshot_id": task_id,
            "task": task_dict,
            "snapshot": snapshot_dict,
            "conditions": conditions,
            "results": results,
        }

    def load_bundles(self, task_id: str) -> tuple[dict[str, Any], list[ConditionBundle]]:
        task = self._task_row(task_id)
        rows = self.connection.execute(
            "SELECT * FROM conditions WHERE task_id = ? ORDER BY candidate_id", (task_id,)
        ).fetchall()
        if not rows:
            fail(E_NOT_FOUND, f"任务 {task_id} 没有条件快照", task_id=task_id)
        bundles: list[ConditionBundle] = []
        for row in rows:
            bundles.append(
                condition_from_blob(
                    blob=bytes(row["vector"]),
                    layout=json.loads(row["layout_json"]),
                    molecule_raw=json.loads(row["molecule_json"]),
                    property_text=row["property_text"],
                    constraints_raw=json.loads(row["constraints_json"]),
                    conflict_raw=json.loads(row["conflict_json"]),
                    source_hashes=json.loads(row["source_hashes_json"]),
                    vector_sha256=row["vector_sha256"],
                    candidate_id=row["candidate_id"],
                )
            )
        return dict(task), bundles

    def load_results(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM results WHERE task_id = ? ORDER BY candidate_id", (task_id,)
        ).fetchall()
        results = []
        for row in rows:
            record = json.loads(row["result_json"])
            record["conformer"] = json.loads(row["conformer_json"]) if row["conformer_json"] else None
            results.append(record)
        return results


def query_task(db_path: str | Path, task_id: str, what: str = "all", candidate_id: str | None = None) -> dict[str, Any]:
    if what not in {"all", "snapshot", "results", "conditions"}:
        fail(E_INPUT_BAD_VALUE, f"未知查询类型: {what}", supported=["all", "snapshot", "results", "conditions"])
    with SnapshotStore(db_path) as store:
        return store.query(task_id, what=what, candidate_id=candidate_id)
