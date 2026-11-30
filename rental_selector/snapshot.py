from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Mapping


class SnapshotStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._session() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    graph_sha256 TEXT NOT NULL,
                    diff_sha256 TEXT NOT NULL,
                    pipeline_sha256 TEXT NOT NULL,
                    graph_json TEXT NOT NULL,
                    diff_json TEXT NOT NULL,
                    pipeline_json TEXT NOT NULL,
                    history_json TEXT NOT NULL,
                    selection_state_json TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    conclusion TEXT NOT NULL,
                    incremental INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS snapshot_modules (
                    snapshot_id INTEGER NOT NULL,
                    module_id TEXT NOT NULL,
                    definition_json TEXT NOT NULL,
                    dependencies_json TEXT NOT NULL,
                    PRIMARY KEY (snapshot_id, module_id),
                    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS snapshot_tests (
                    snapshot_id INTEGER NOT NULL,
                    test_id TEXT NOT NULL,
                    definition_json TEXT NOT NULL,
                    module_dependencies_json TEXT NOT NULL,
                    PRIMARY KEY (snapshot_id, test_id),
                    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS admission_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    snapshot_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    conclusion TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
                );
                """
            )

    def save(
        self,
        report: Mapping[str, Any],
        selection_state: Mapping[str, Any],
        *,
        pipeline: Mapping[str, Any],
        history: Mapping[str, Any],
        incremental: bool,
    ) -> int:
        self.initialize()
        graph = selection_state.get("graph", {})
        diff = selection_state.get("diff", {})
        created_at = datetime.now(timezone.utc).isoformat()
        graph_json = _json_dumps(graph)
        diff_json = _json_dumps(diff)
        pipeline_json = _json_dumps(pipeline)
        history_json = _json_dumps(history)
        state_json = _json_dumps(selection_state)
        report_json = _json_dumps(report)
        conclusion = str(report.get("conclusion", "blocked"))

        with self._session() as connection:
            cursor = connection.execute(
                """
                INSERT INTO snapshots (
                    created_at, graph_sha256, diff_sha256, pipeline_sha256,
                    graph_json, diff_json, pipeline_json, history_json,
                    selection_state_json, report_json, conclusion, incremental
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    report.get("inputs", {}).get("graph_sha256", ""),
                    report.get("inputs", {}).get("diff_sha256", ""),
                    report.get("inputs", {}).get("pipeline_sha256", ""),
                    graph_json,
                    diff_json,
                    pipeline_json,
                    history_json,
                    state_json,
                    report_json,
                    conclusion,
                    1 if incremental else 0,
                ),
            )
            snapshot_id = int(cursor.lastrowid)

            modules = graph.get("modules", [])
            if isinstance(modules, list):
                for module in modules:
                    if not isinstance(module, dict) or not isinstance(module.get("id"), str):
                        continue
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO snapshot_modules (
                            snapshot_id, module_id, definition_json, dependencies_json
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            snapshot_id,
                            module["id"],
                            _json_dumps(module),
                            _json_dumps(module.get("dependencies", [])),
                        ),
                    )

            tests = graph.get("tests", [])
            if isinstance(tests, list):
                for test in tests:
                    if not isinstance(test, dict) or not isinstance(test.get("id"), str):
                        continue
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO snapshot_tests (
                            snapshot_id, test_id, definition_json, module_dependencies_json
                        ) VALUES (?, ?, ?, ?)
                        """,
                        (
                            snapshot_id,
                            test["id"],
                            _json_dumps(test),
                            _json_dumps(test.get("modules", [])),
                        ),
                    )

            connection.execute(
                """
                INSERT INTO admission_reports (
                    snapshot_id, created_at, conclusion, report_json
                ) VALUES (?, ?, ?, ?)
                """,
                (snapshot_id, created_at, conclusion, report_json),
            )
            return snapshot_id

    def latest(self) -> dict[str, Any] | None:
        self.initialize()
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return _snapshot_row(row) if row is not None else None

    def get(self, snapshot_id: int) -> dict[str, Any] | None:
        self.initialize()
        with self._session() as connection:
            row = connection.execute(
                "SELECT * FROM snapshots WHERE id = ?",
                (snapshot_id,),
            ).fetchone()
        return _snapshot_row(row) if row is not None else None

    def latest_report(self) -> dict[str, Any] | None:
        snapshot = self.latest()
        return snapshot.get("report") if snapshot is not None else None

    def list_reports(self) -> list[dict[str, Any]]:
        self.initialize()
        with self._session() as connection:
            rows = connection.execute(
                """
                SELECT id, snapshot_id, created_at, conclusion
                FROM admission_reports
                ORDER BY id DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def module_count(self, snapshot_id: int) -> int:
        self.initialize()
        with self._session() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM snapshot_modules WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        return int(row["count"])

    def test_count(self, snapshot_id: int) -> int:
        self.initialize()
        with self._session() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM snapshot_tests WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        return int(row["count"])


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _json_loads(value: str) -> Any:
    return json.loads(value)


def _snapshot_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "snapshot_id": int(row["id"]),
        "created_at": row["created_at"],
        "graph_sha256": row["graph_sha256"],
        "diff_sha256": row["diff_sha256"],
        "pipeline_sha256": row["pipeline_sha256"],
        "graph": _json_loads(row["graph_json"]),
        "diff": _json_loads(row["diff_json"]),
        "pipeline": _json_loads(row["pipeline_json"]),
        "history": _json_loads(row["history_json"]),
        "selection_state": _json_loads(row["selection_state_json"]),
        "report": _json_loads(row["report_json"]),
        "conclusion": row["conclusion"],
        "incremental": bool(row["incremental"]),
    }
