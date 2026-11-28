"""SQLite snapshot storage for scenario runs and history metadata."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class PersistenceError(RuntimeError):
    """Raised when a requested snapshot does not exist."""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ScenarioStore:
    """One current snapshot per scenario; replaced atomically on fingerprint change."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self._initialize()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "ScenarioStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS scenarios (
                scenario_id TEXT PRIMARY KEY,
                current_fingerprint TEXT NOT NULL,
                current_run_id TEXT NOT NULL,
                current_version INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                scenario_id TEXT NOT NULL UNIQUE,
                input_fingerprint TEXT NOT NULL,
                version INTEGER NOT NULL,
                generated_at TEXT NOT NULL,
                summary_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                FOREIGN KEY (scenario_id) REFERENCES scenarios(scenario_id)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS event_results (
                run_id TEXT NOT NULL,
                ordinal INTEGER NOT NULL,
                event_id TEXT NOT NULL,
                logical_time TEXT NOT NULL,
                kind TEXT NOT NULL,
                target_json TEXT NOT NULL,
                affected_count INTEGER NOT NULL,
                affected_json TEXT NOT NULL,
                first_failure_paths_json TEXT NOT NULL,
                direct_faults_json TEXT NOT NULL,
                stage_summary_json TEXT NOT NULL,
                station_summary_json TEXT NOT NULL,
                recovery_json TEXT NOT NULL,
                PRIMARY KEY (run_id, ordinal),
                FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS plan_results (
                run_id TEXT NOT NULL,
                service_id TEXT NOT NULL,
                plan_type TEXT NOT NULL,
                comparison_json TEXT NOT NULL,
                PRIMARY KEY (run_id, service_id, plan_type),
                FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS repair_actions (
                run_id TEXT NOT NULL,
                rank INTEGER NOT NULL,
                service_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                action_label TEXT NOT NULL,
                score REAL NOT NULL,
                business_level INTEGER NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (run_id, service_id),
                UNIQUE (run_id, rank),
                FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS scenario_history (
                history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                scenario_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                run_id TEXT NOT NULL,
                input_fingerprint TEXT NOT NULL,
                generated_at TEXT NOT NULL,
                replaced_at TEXT NOT NULL,
                UNIQUE (scenario_id, version)
            );
            """
        )
        self.connection.commit()

    def save_run(
        self,
        scenario_id: str,
        input_fingerprint: str,
        run_id: str,
        result: dict[str, Any],
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        """Atomically replace the scenario snapshot.

        A changed input fingerprint increments the version and moves the old
        snapshot metadata into ``scenario_history``. Detailed old rows are
        removed with the old run; only version metadata remains.
        """

        now = _utc_now()
        with self.connection:
            row = self.connection.execute(
                "SELECT * FROM scenarios WHERE scenario_id = ?", (scenario_id,)
            ).fetchone()
            if row is None:
                version = 1
                self.connection.execute(
                    """
                    INSERT INTO scenarios
                        (scenario_id, current_fingerprint, current_run_id,
                         current_version, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (scenario_id, input_fingerprint, run_id, version, now),
                )
            else:
                version = int(row["current_version"])
                if row["current_fingerprint"] != input_fingerprint:
                    old_run = self.connection.execute(
                        "SELECT generated_at FROM runs WHERE scenario_id = ?",
                        (scenario_id,),
                    ).fetchone()
                    old_generated_at = (
                        old_run["generated_at"] if old_run is not None else now
                    )
                    self.connection.execute(
                        """
                        INSERT OR REPLACE INTO scenario_history
                            (scenario_id, version, run_id, input_fingerprint,
                             generated_at, replaced_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            scenario_id,
                            int(row["current_version"]),
                            row["current_run_id"],
                            row["current_fingerprint"],
                            old_generated_at,
                            now,
                        ),
                    )
                    version += 1
                self.connection.execute(
                    "DELETE FROM runs WHERE scenario_id = ?", (scenario_id,)
                )
                self.connection.execute(
                    """
                    UPDATE scenarios
                    SET current_fingerprint = ?, current_run_id = ?,
                        current_version = ?, updated_at = ?
                    WHERE scenario_id = ?
                    """,
                    (input_fingerprint, run_id, version, now, scenario_id),
                )

            self.connection.execute(
                """
                INSERT INTO runs
                    (run_id, scenario_id, input_fingerprint, version,
                     generated_at, summary_json, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    scenario_id,
                    input_fingerprint,
                    version,
                    now,
                    _json(summary),
                    _json(result),
                ),
            )

            for event in result.get("trace", []):
                self.connection.execute(
                    """
                    INSERT INTO event_results
                        (run_id, ordinal, event_id, logical_time, kind,
                         target_json, affected_count, affected_json,
                         first_failure_paths_json, direct_faults_json,
                         stage_summary_json, station_summary_json, recovery_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(event["ordinal"]),
                        event["event_id"],
                        _json(event["logical_time"]),
                        event["kind"],
                        _json(event["target"]),
                        int(event["affected_count"]),
                        _json(event["affected_services"]),
                        _json(event["first_failure_paths"]),
                        _json(event["direct_fault_services"]),
                        _json(event["stage_summary"]),
                        _json(event["station_summary"]),
                        _json(
                            {
                                "recovered_services": event["recovered_services"],
                                "still_failed_services": event[
                                    "still_failed_services"
                                ],
                                "unreachable_due_to_upstream": event[
                                    "unreachable_due_to_upstream"
                                ],
                            }
                        ),
                    ),
                )

            analysis = result.get("analysis", {})
            for service_id, plan_pair in analysis.get("plans", {}).items():
                for plan_type in ("rate_limit", "isolation"):
                    self.connection.execute(
                        """
                        INSERT INTO plan_results
                            (run_id, service_id, plan_type, comparison_json)
                        VALUES (?, ?, ?, ?)
                        """,
                        (run_id, service_id, plan_type, _json(plan_pair[plan_type])),
                    )

            for action in analysis.get("repair_actions", []):
                self.connection.execute(
                    """
                    INSERT INTO repair_actions
                        (run_id, rank, service_id, action_type, action_label,
                         score, business_level, details_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(action["rank"]),
                        action["service_id"],
                        action["action_type"],
                        action["action_label"],
                        float(action["score"]),
                        int(action["business_level"]),
                        _json(action),
                    ),
                )

        return {
            "scenario_id": scenario_id,
            "run_id": run_id,
            "input_fingerprint": input_fingerprint,
            "version": version,
            "db_path": str(self.db_path),
        }

    def _history(self, scenario_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT version, run_id, input_fingerprint, generated_at, replaced_at
            FROM scenario_history
            WHERE scenario_id = ?
            ORDER BY version DESC
            """,
            (scenario_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def history_versions(self, scenario_id: str) -> dict[str, Any]:
        scenario = self.connection.execute(
            "SELECT * FROM scenarios WHERE scenario_id = ?", (scenario_id,)
        ).fetchone()
        if scenario is None:
            raise PersistenceError(f"scenario not found: {scenario_id}")
        previous = self._history(scenario_id)
        current = {
            "version": int(scenario["current_version"]),
            "run_id": scenario["current_run_id"],
            "input_fingerprint": scenario["current_fingerprint"],
            "current": True,
        }
        return {
            "scenario_id": scenario_id,
            "current_version": int(scenario["current_version"]),
            "history_versions": previous,
            "all_versions": [current] + previous,
        }

    def export_latest(self, scenario_id: str) -> dict[str, Any]:
        row = self.connection.execute(
            """
            SELECT r.*, s.current_fingerprint, s.current_version
            FROM runs r
            JOIN scenarios s ON s.scenario_id = r.scenario_id
            WHERE r.scenario_id = ?
            """,
            (scenario_id,),
        ).fetchone()
        if row is None:
            raise PersistenceError(f"no snapshot for scenario: {scenario_id}")
        result = json.loads(row["result_json"])
        versions = self.history_versions(scenario_id)
        result["persistence"] = {
            "db_path": str(self.db_path),
            "scenario_id": scenario_id,
            "run_id": row["run_id"],
            "input_fingerprint": row["input_fingerprint"],
            "version": int(row["version"]),
            "generated_at": row["generated_at"],
            "current_fingerprint": row["current_fingerprint"],
            "current_version": int(row["current_version"]),
            "history_versions": versions["history_versions"],
            "all_versions": versions["all_versions"],
        }
        return result
