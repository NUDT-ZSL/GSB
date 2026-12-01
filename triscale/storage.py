"""SQLite persistence and exact-by-task trajectory replay."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_results (
    task_id TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trajectories (
    task_id TEXT PRIMARY KEY,
    initial_scale REAL NOT NULL,
    final_scale REAL NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trajectory_events (
    task_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    step INTEGER NOT NULL,
    phase TEXT NOT NULL,
    trigger TEXT NOT NULL,
    before_scale REAL NOT NULL,
    after_scale REAL NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (task_id, sequence),
    FOREIGN KEY (task_id) REFERENCES trajectories(task_id)
);
CREATE TABLE IF NOT EXISTS trajectory_steps (
    task_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    phase TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (task_id, step),
    FOREIGN KEY (task_id) REFERENCES trajectories(task_id)
);
"""


def _json(value: Any) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def save_results(results: dict[str, Any], database_path: str | Path) -> Path:
    """Persist every task result, scaling event, and step trajectory."""

    path = Path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA)
        connection.execute("DELETE FROM trajectory_events")
        connection.execute("DELETE FROM trajectory_steps")
        connection.execute("DELETE FROM trajectories")
        connection.execute("DELETE FROM task_results")
        connection.execute("DELETE FROM metadata")

        metadata = {
            "format_version": results["metadata"].get("format_version", "1.0"),
            "generator_config": results["metadata"].get("generator_config", {}),
            "summary": results.get("summary", {}),
        }
        connection.execute(
            "INSERT INTO metadata(key, value_json) VALUES (?, ?)",
            ("run", _json(metadata)),
        )

        for task in results["tasks"]:
            task_id = task["task_id"]
            connection.execute(
                "INSERT INTO task_results(task_id, payload_json) VALUES (?, ?)",
                (task_id, _json(task)),
            )
            scaling = task["scaling"]
            connection.execute(
                """
                INSERT INTO trajectories(
                    task_id, initial_scale, final_scale, payload_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    task_id,
                    float(scaling["initial_scale"]),
                    float(scaling["final_scale"]),
                    _json(scaling),
                ),
            )
            for event in scaling["events"]:
                connection.execute(
                    """
                    INSERT INTO trajectory_events(
                        task_id, sequence, step, phase, trigger,
                        before_scale, after_scale, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        int(event["sequence"]),
                        int(event["step"]),
                        str(event["phase"]),
                        str(event["trigger"]),
                        float(event["before_scale"]),
                        float(event["after_scale"]),
                        _json(event),
                    ),
                )
            for step in scaling["steps"]:
                connection.execute(
                    """
                    INSERT INTO trajectory_steps(
                        task_id, step, phase, payload_json
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        int(step["step"]),
                        str(step["phase"]),
                        _json(step),
                    ),
                )
        connection.commit()
    finally:
        connection.close()
    return path


def trace_task(database_path: str | Path, task_id: str) -> dict[str, Any]:
    """Replay a task's exact in-memory scaling trajectory from SQLite."""

    connection = sqlite3.connect(Path(database_path))
    try:
        row = connection.execute(
            "SELECT payload_json FROM trajectories WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown task_id: {task_id}")
        trajectory = json.loads(row[0])
        event_rows = connection.execute(
            """
            SELECT payload_json FROM trajectory_events
            WHERE task_id = ? ORDER BY sequence
            """,
            (task_id,),
        ).fetchall()
        step_rows = connection.execute(
            """
            SELECT payload_json FROM trajectory_steps
            WHERE task_id = ? ORDER BY step
            """,
            (task_id,),
        ).fetchall()
    finally:
        connection.close()

    stored_events = [json.loads(row[0]) for row in event_rows]
    stored_steps = [json.loads(row[0]) for row in step_rows]
    if stored_events != trajectory["events"]:
        raise ValueError("normalized event table differs from trajectory payload")
    if stored_steps != trajectory["steps"]:
        raise ValueError("normalized step table differs from trajectory payload")
    return trajectory


def verify_trace_consistency(
    results: dict[str, Any] | str | Path,
    database_path: str | Path,
) -> dict[str, Any]:
    """Compare every in-memory trajectory with the persisted replay."""

    if isinstance(results, (str, Path)):
        payload = json.loads(Path(results).read_text(encoding="utf-8"))
    else:
        payload = results
    mismatches: list[dict[str, Any]] = []
    matched = 0
    for task in payload["tasks"]:
        task_id = task["task_id"]
        try:
            replayed = trace_task(database_path, task_id)
        except (KeyError, ValueError, sqlite3.Error) as exc:
            mismatches.append({"task_id": task_id, "reason": str(exc)})
            continue
        if replayed != task["scaling"]:
            mismatches.append(
                {"task_id": task_id, "reason": "trajectory payload mismatch"}
            )
        else:
            matched += 1
    return {
        "ok": not mismatches,
        "tasks_checked": len(payload["tasks"]),
        "matched": matched,
        "mismatches": mismatches,
    }
