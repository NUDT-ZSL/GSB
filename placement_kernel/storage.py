from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .errors import VerificationError
from .utils import stable_json


SCHEMA_SQL = """
CREATE TABLE pod_decisions (
    pod_id TEXT PRIMARY KEY,
    declaration_key TEXT NOT NULL,
    status TEXT NOT NULL,
    decision TEXT NOT NULL,
    node_id TEXT,
    pool_id TEXT,
    topology_domain TEXT,
    attribution_category TEXT,
    decision_json TEXT NOT NULL
);

CREATE TABLE declaration_results (
    declaration_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    satisfiable INTEGER NOT NULL,
    hard_constraints_satisfiable INTEGER NOT NULL,
    pod_count INTEGER NOT NULL,
    placed_count INTEGER NOT NULL,
    unplaced_count INTEGER NOT NULL,
    hard_violation_count INTEGER NOT NULL,
    soft_max_skew INTEGER NOT NULL,
    hard_max_skew INTEGER NOT NULL,
    degradation_count INTEGER NOT NULL,
    conflicts_json TEXT NOT NULL,
    topology_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);

CREATE TABLE attributions (
    attribution_id TEXT PRIMARY KEY,
    pod_id TEXT NOT NULL,
    declaration_key TEXT NOT NULL,
    category TEXT NOT NULL,
    category_label TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    attribution_json TEXT NOT NULL
);

CREATE INDEX idx_pod_decisions_declaration ON pod_decisions(declaration_key);
CREATE INDEX idx_pod_decisions_status ON pod_decisions(status);
CREATE INDEX idx_attributions_pod ON attributions(pod_id);
CREATE INDEX idx_attributions_category ON attributions(category);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def _metric_integers(result: dict[str, Any]) -> tuple[int, int]:
    metrics = result.get("metrics") or {}
    elapsed_seconds = float(metrics.get("elapsed_seconds", 0.0) or 0.0)
    peak_rss_mib = float(metrics.get("peak_rss_mib", 0.0) or 0.0)
    elapsed_ms = int(round(elapsed_seconds * 1000.0))
    peak_rss_kib = int(round(peak_rss_mib * 1024.0))
    return max(0, min(2_147_483_647, elapsed_ms)), max(0, min(2_147_483_647, peak_rss_kib))


def write_result(db_path: str | Path, result: dict[str, Any]) -> dict[str, int]:
    db_path = Path(db_path)
    connection = connect(db_path)
    try:
        connection.execute("DROP VIEW IF EXISTS run_metrics")
        connection.execute("DROP TABLE IF EXISTS attributions")
        connection.execute("DROP TABLE IF EXISTS declaration_results")
        connection.execute("DROP TABLE IF EXISTS pod_decisions")
        connection.executescript(SCHEMA_SQL)

        pod_rows = []
        for pod in result.get("pods", []):
            pod_rows.append((
                pod["pod_id"], pod["declaration_key"], pod["status"], pod["decision"],
                pod.get("node_id"), pod.get("pool_id"), pod.get("topology_domain"),
                pod.get("attribution_category"), stable_json(pod),
            ))
        connection.executemany(
            """INSERT INTO pod_decisions
               (pod_id, declaration_key, status, decision, node_id, pool_id, topology_domain,
                attribution_category, decision_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            pod_rows,
        )

        declaration_rows = []
        for declaration in result.get("declarations", []):
            declaration_rows.append((
                declaration["declaration_key"], declaration["status"],
                1 if declaration.get("satisfiable") else 0,
                1 if declaration.get("hard_constraints_satisfiable") else 0,
                int(declaration.get("pod_count", 0)), int(declaration.get("placed_count", 0)),
                int(declaration.get("unplaced_count", 0)), int(declaration.get("hard_violation_count", 0)),
                int(declaration.get("soft_max_skew", 0)), int(declaration.get("hard_max_skew", 0)),
                int(declaration.get("degradation_count", 0)),
                stable_json(declaration.get("conflicts", [])),
                stable_json(declaration.get("topology_metrics", [])),
                stable_json(declaration),
            ))
        connection.executemany(
            """INSERT INTO declaration_results
               (declaration_key, status, satisfiable, hard_constraints_satisfiable, pod_count,
                placed_count, unplaced_count, hard_violation_count, soft_max_skew, hard_max_skew,
                degradation_count, conflicts_json, topology_json, result_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            declaration_rows,
        )

        attribution_rows = []
        for attribution in result.get("attributions", []):
            attribution_rows.append((
                attribution["attribution_id"], attribution["pod_id"], attribution["declaration_key"],
                attribution["category"], attribution["category_label"], attribution["reason"],
                stable_json(attribution.get("evidence", {})), stable_json(attribution),
            ))
        connection.executemany(
            """INSERT INTO attributions
               (attribution_id, pod_id, declaration_key, category, category_label, reason,
                evidence_json, attribution_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            attribution_rows,
        )

        elapsed_ms, peak_rss_kib = _metric_integers(result)
        connection.execute(f"PRAGMA user_version = {elapsed_ms}")
        connection.execute(f"PRAGMA application_id = {peak_rss_kib}")
        connection.execute(
            """CREATE VIEW run_metrics AS
               SELECT (SELECT user_version FROM pragma_user_version) / 1000.0 AS elapsed_seconds,
                      (SELECT application_id FROM pragma_application_id) / 1024.0 AS peak_rss_mib"""
        )
        connection.commit()
        counts = table_row_counts(connection)
        counts["business_record_total"] = counts["pod_decisions"] + counts["declaration_results"] + counts["attributions"]
        return counts
    finally:
        connection.close()


def table_row_counts(connection: sqlite3.Connection) -> dict[str, int]:
    counts = {}
    for table in ("pod_decisions", "declaration_results", "attributions"):
        counts[table] = int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    return counts


def read_result(db_path: str | Path) -> dict[str, Any]:
    connection = connect(db_path)
    try:
        metrics: dict[str, float] = {}
        try:
            row = connection.execute("SELECT elapsed_seconds, peak_rss_mib FROM run_metrics").fetchone()
            if row is not None:
                metrics = {"elapsed_seconds": float(row[0]), "peak_rss_mib": float(row[1])}
        except sqlite3.Error:
            metrics = {}

        pods = [json.loads(row["decision_json"]) for row in connection.execute(
            "SELECT decision_json FROM pod_decisions ORDER BY pod_id"
        )]
        declarations = [json.loads(row["result_json"]) for row in connection.execute(
            "SELECT result_json FROM declaration_results ORDER BY declaration_key"
        )]
        attributions = [json.loads(row["attribution_json"]) for row in connection.execute(
            "SELECT attribution_json FROM attributions ORDER BY attribution_id"
        )]
        counts = {
            "placed_node_count": len({pod.get("node_id") for pod in pods if pod.get("node_id")}),
            "declarations": len(declarations),
            "pods": len(pods),
            "placed": sum(1 for pod in pods if pod.get("status") == "placed"),
            "queued": sum(1 for pod in pods if pod.get("status") == "queued"),
            "unplaceable": sum(1 for pod in pods if pod.get("status") == "unplaceable"),
            "attributions": len(attributions),
            "hard_violations": sum(int(item.get("hard_violation_count", 0)) for item in declarations),
            "degradation_entries": sum(int(item.get("degradation_count", 0)) for item in declarations),
        }
        return {
            "schema_version": "1.0",
            "metrics": metrics,
            "counts": counts,
            "declarations": declarations,
            "pods": pods,
            "attributions": attributions,
        }
    finally:
        connection.close()


def assert_readback_matches(db_path: str | Path, result: dict[str, Any]) -> dict[str, Any]:
    reread = read_result(db_path)
    for key in ("pods", "declarations", "attributions"):
        if stable_json(reread.get(key)) != stable_json(result.get(key, [])):
            raise VerificationError(f"SQLite 回读的 {key} 与写入内容不一致")
    stored_metrics = reread.get("metrics") or {}
    expected_metrics = result.get("metrics") or {}
    if "elapsed_seconds" in expected_metrics and abs(float(stored_metrics.get("elapsed_seconds", -1)) - float(expected_metrics["elapsed_seconds"])) > 0.0005:
        raise VerificationError("SQLite 回读的端到端耗时与写入值不一致")
    if "peak_rss_mib" in expected_metrics and abs(float(stored_metrics.get("peak_rss_mib", -1)) - float(expected_metrics["peak_rss_mib"])) > 0.001:
        raise VerificationError("SQLite 回读的峰值内存与写入值不一致")
    return reread
