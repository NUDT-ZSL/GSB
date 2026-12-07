"""SQLite 持久化：工程、推演运行与可筛选的审计登记记录（业务要求 7）。"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    result TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS audit_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    terminal_id TEXT,
    backend_id TEXT,
    request_id TEXT,
    connection_id TEXT,
    logical_time INTEGER,
    verdict TEXT,
    basis TEXT NOT NULL,
    evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_run ON audit_records(run_id);
CREATE INDEX IF NOT EXISTS idx_audit_terminal ON audit_records(terminal_id);
CREATE INDEX IF NOT EXISTS idx_audit_backend ON audit_records(backend_id);
CREATE INDEX IF NOT EXISTS idx_audit_stage ON audit_records(stage);
"""


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


class AuditStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def upsert_project(self, project: dict, fingerprint: str) -> None:
        self._conn.execute(
            "INSERT INTO projects(project_id, fingerprint, payload) VALUES(?, ?, ?) "
            "ON CONFLICT(project_id) DO UPDATE SET fingerprint=excluded.fingerprint, payload=excluded.payload",
            (project["project_id"], fingerprint, _dumps(project)),
        )
        self._conn.commit()

    def save_run(self, run_id: str, result: dict) -> None:
        project_id = result["project_id"]
        fingerprint = result["project_fingerprint"]
        self._conn.execute(
            "INSERT OR REPLACE INTO runs(run_id, project_id, fingerprint, result) VALUES(?, ?, ?, ?)",
            (run_id, project_id, fingerprint, _dumps(result)),
        )
        self._insert_audit(run_id, project_id, result)
        self._conn.commit()

    def _insert_audit(self, run_id: str, project_id: str, result: dict) -> None:
        rows = []
        for item in result["resolution_map"]:
            rows.append(
                (
                    run_id, project_id, "resolution", item["terminal_id"], None, None, None,
                    item["first_new_resolution_time"], item["flag"],
                    _dumps(
                        {
                            "last_resolve_time": item["last_resolve_time"],
                            "effective_time": item["effective_time"],
                            "cached_ttl": item["cached_ttl"],
                            "cache_expire_time": item["cache_expire_time"],
                            "cutover_time": item["cutover_time"],
                            "snapshot_effective_version": item["snapshot_effective_version"],
                            "issues": item["issues"],
                        }
                    ),
                    _dumps(item),
                )
            )
        for item in result["requests_decisions"]:
            rows.append(
                (
                    run_id, project_id, "request_decision", item["terminal_id"],
                    item["target_backend_id"], item["request_id"], item["chosen_connection_id"],
                    item["arrival_time"], item["decision"],
                    _dumps(
                        {
                            "effective_version": item["effective_version"],
                            "version_basis": item["version_basis"],
                            "basis": item["basis"],
                            "active_requests_after": item["active_requests_after"],
                            "max_concurrency": item["max_concurrency"],
                            "idle_timeout": item["idle_timeout"],
                        }
                    ),
                    _dumps(item["pool_snapshot_before_decision"]),
                )
            )
        drain = result["drain_plan"]
        for backend_id, steps in drain["plans"].items():
            for step in steps:
                rows.append(
                    (
                        run_id, project_id, "drain_step", None, backend_id, None, None,
                        step["time"], f"step_{step['step']}",
                        _dumps(
                            {
                                "retained_weight": step["retained_weight"],
                                "active": step["expected_active_connections"],
                                "idle": step["expected_idle_connections"],
                                "total": step["total_connections"],
                                "waiting_queue_requests": step["waiting_queue_requests"],
                                "not_on_new_backend_requests": step["not_on_new_backend_requests"],
                            }
                        ),
                        _dumps({"count_source": step["count_source"]}),
                    )
                )
        for item in drain["stranded"]:
            rows.append(
                (
                    run_id, project_id, "stranded", item["terminal_id"], item["backend_id"],
                    None, item["connection_id"], drain["timeout_time"], item["state"],
                    _dumps(
                        {
                            "unfinished_requests": item["unfinished_requests"],
                            "unfinished_request_count": item["unfinished_request_count"],
                            "forced_disconnect_cost": item["forced_disconnect_cost"],
                            "violates_keepalive_constraint": item["violates_keepalive_constraint"],
                        }
                    ),
                    _dumps(item["evidence"]),
                )
            )
        for entry in drain["rollback"]["per_backend"]:
            rows.append(
                (
                    run_id, project_id, "rollback", None, entry["backend_id"], None, None,
                    None, "rollback" if entry["trigger_rollback"] else "no_rollback",
                    _dumps(entry),
                    _dumps(
                        {
                            "terminals": entry["terminal_evidence"],
                            "connections": entry["connection_evidence"],
                            "recovery_sequence": drain["rollback"]["recovery_sequence"],
                        }
                    ),
                )
            )
        self._conn.executemany(
            "INSERT INTO audit_records(run_id, project_id, stage, terminal_id, backend_id, "
            "request_id, connection_id, logical_time, verdict, basis, evidence) "
            "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )

    def list_runs(self, project_id: str | None = None) -> list[dict]:
        if project_id:
            cursor = self._conn.execute(
                "SELECT run_id, project_id, fingerprint, created_at FROM runs WHERE project_id=? "
                "ORDER BY created_at DESC",
                (project_id,),
            )
        else:
            cursor = self._conn.execute(
                "SELECT run_id, project_id, fingerprint, created_at FROM runs ORDER BY created_at DESC"
            )
        return [dict(row) for row in cursor.fetchall()]

    def get_run(self, run_id: str) -> dict | None:
        row = self._conn.execute("SELECT result FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return json.loads(row["result"]) if row else None

    def get_project(self, project_id: str) -> dict | None:
        row = self._conn.execute("SELECT payload FROM projects WHERE project_id=?", (project_id,)).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_projects(self) -> list[dict]:
        cursor = self._conn.execute(
            "SELECT project_id, fingerprint, created_at FROM projects ORDER BY project_id"
        )
        return [dict(row) for row in cursor.fetchall()]

    def query_audit(self, run_id: str, stage: str | None = None,
                    terminal_id: str | None = None, backend_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM audit_records WHERE run_id=?"
        params: list[Any] = [run_id]
        if stage:
            sql += " AND stage=?"
            params.append(stage)
        if terminal_id:
            sql += " AND terminal_id=?"
            params.append(terminal_id)
        if backend_id:
            sql += " AND backend_id=?"
            params.append(backend_id)
        sql += " ORDER BY id"
        cursor = self._conn.execute(sql, params)
        output = []
        for row in cursor.fetchall():
            item = dict(row)
            item["basis"] = json.loads(item["basis"])
            item["evidence"] = json.loads(item["evidence"])
            output.append(item)
        return output
