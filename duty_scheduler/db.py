from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Optional


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schedule_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    mode TEXT NOT NULL,
    label TEXT,
    total_coverage_gap INTEGER NOT NULL,
    headcount_gap INTEGER NOT NULL,
    total_assignments INTEGER NOT NULL,
    load_variance REAL NOT NULL,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shifts (
    run_id INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    shift_date TEXT NOT NULL,
    shift_type TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    is_night INTEGER NOT NULL,
    required_people INTEGER NOT NULL,
    required_skills_json TEXT NOT NULL,
    required_levels_json TEXT NOT NULL,
    assigned_count INTEGER NOT NULL,
    PRIMARY KEY (run_id, shift_id),
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS assignments (
    run_id INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    staff_id TEXT NOT NULL,
    staff_name TEXT NOT NULL,
    duty_role TEXT NOT NULL,
    PRIMARY KEY (run_id, shift_id, staff_id),
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS coverage_checks (
    run_id INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    skill TEXT NOT NULL,
    required_count INTEGER NOT NULL,
    covered_count INTEGER NOT NULL,
    gap INTEGER NOT NULL,
    PRIMARY KEY (run_id, shift_id, skill),
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fatigue_risks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    staff_id TEXT NOT NULL,
    staff_name TEXT NOT NULL,
    risk_type TEXT NOT NULL,
    shift_ids_json TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS escalation_contacts (
    run_id INTEGER NOT NULL,
    shift_id TEXT NOT NULL,
    contact_rank INTEGER NOT NULL,
    staff_id TEXT NOT NULL,
    staff_name TEXT NOT NULL,
    match_score INTEGER NOT NULL,
    matched_skills_json TEXT NOT NULL,
    PRIMARY KEY (run_id, shift_id, contact_rank),
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS load_stats (
    run_id INTEGER NOT NULL,
    staff_id TEXT NOT NULL,
    staff_name TEXT NOT NULL,
    shift_count INTEGER NOT NULL,
    deviation_from_mean REAL NOT NULL,
    load_reason TEXT NOT NULL,
    PRIMARY KEY (run_id, staff_id),
    FOREIGN KEY (run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS replan_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    base_run_id INTEGER,
    new_run_id INTEGER NOT NULL,
    label TEXT,
    direct_affected_shift_ids_json TEXT NOT NULL,
    affected_shift_ids_json TEXT NOT NULL,
    changed_entities_json TEXT NOT NULL,
    before_objective_json TEXT NOT NULL,
    after_objective_json TEXT NOT NULL,
    assignment_changes_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (base_run_id) REFERENCES schedule_runs(id) ON DELETE SET NULL,
    FOREIGN KEY (new_run_id) REFERENCES schedule_runs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_runs_created_at ON schedule_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_assignments_staff ON assignments(staff_id);
CREATE INDEX IF NOT EXISTS idx_coverage_shift ON coverage_checks(shift_id);
CREATE INDEX IF NOT EXISTS idx_fatigue_staff ON fatigue_risks(staff_id);
"""


def connect_database(path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(path: str | Path, reset: bool = False) -> None:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if reset and db_path.exists():
        db_path.unlink()
    connection = connect_database(db_path)
    try:
        connection.executescript(SCHEMA)
        connection.commit()
    finally:
        connection.close()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def save_result(
    connection: sqlite3.Connection,
    result: dict[str, Any],
    base_run_id: Optional[int] = None,
    label: Optional[str] = None,
) -> int:
    connection.executescript(SCHEMA)
    created_at = datetime.now().astimezone().isoformat(timespec="seconds")
    objective = result["objective"]
    replan = result.get("replan") or {}
    run_label = label or replan.get("label") or result.get("mode")
    cursor = connection.execute(
        """
        INSERT INTO schedule_runs (
            created_at, mode, label, total_coverage_gap, headcount_gap,
            total_assignments, load_variance, result_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            created_at,
            str(result.get("mode", "solve")),
            str(run_label) if run_label is not None else None,
            int(objective["total_coverage_gap"]),
            int(objective["headcount_gap"]),
            int(objective["total_assignments"]),
            float(objective["load_variance"]),
            _json(result),
        ),
    )
    run_id = int(cursor.lastrowid)

    for shift in result.get("schedule", []):
        connection.execute(
            """
            INSERT INTO shifts (
                run_id, shift_id, shift_date, shift_type, start_time, end_time,
                is_night, required_people, required_skills_json,
                required_levels_json, assigned_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                shift["shift_id"],
                shift["date"],
                shift["type"],
                shift["start"],
                shift["end"],
                1 if shift["is_night"] else 0,
                int(shift["required_people"]),
                _json(shift["required_skills"]),
                _json(shift["required_levels"]),
                int(shift["assigned_count"]),
            ),
        )
        for assigned in shift.get("assigned", []):
            connection.execute(
                """
                INSERT INTO assignments (
                    run_id, shift_id, position, staff_id, staff_name, duty_role
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    shift["shift_id"],
                    int(assigned["position"]),
                    assigned["staff_id"],
                    assigned["name"],
                    assigned["duty_role"],
                ),
            )

    for row in result.get("coverage_check", []):
        for skill, values in row.get("skills", {}).items():
            connection.execute(
                """
                INSERT INTO coverage_checks (
                    run_id, shift_id, skill, required_count, covered_count, gap
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    row["shift_id"],
                    skill,
                    int(values["required"]),
                    int(values["covered"]),
                    int(values["gap"]),
                ),
            )

    for warning in result.get("fatigue", {}).get("violations", []):
        detail = {
            key: value
            for key, value in warning.items()
            if key not in {"staff_id", "staff_name", "type", "shift_ids", "shift_labels"}
        }
        connection.execute(
            """
            INSERT INTO fatigue_risks (
                run_id, staff_id, staff_name, risk_type, shift_ids_json, detail_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                warning["staff_id"],
                warning["staff_name"],
                warning["type"],
                _json(warning["shift_ids"]),
                _json(detail),
            ),
        )

    for shift in result.get("escalation_contacts", []):
        for contact in shift.get("contacts", []):
            connection.execute(
                """
                INSERT INTO escalation_contacts (
                    run_id, shift_id, contact_rank, staff_id, staff_name,
                    match_score, matched_skills_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    shift["shift_id"],
                    int(contact["rank"]),
                    contact["staff_id"],
                    contact["name"],
                    int(contact["match_score"]),
                    _json(contact["matched_skills"]),
                ),
            )

    for staff in result.get("load_distribution", {}).get("staff", []):
        connection.execute(
            """
            INSERT INTO load_stats (
                run_id, staff_id, staff_name, shift_count,
                deviation_from_mean, load_reason
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                staff["staff_id"],
                staff["name"],
                int(staff["shift_count"]),
                float(staff["deviation_from_mean"]),
                staff["load_reason"],
            ),
        )

    if result.get("mode") == "replan" and replan:
        connection.execute(
            """
            INSERT INTO replan_comparisons (
                base_run_id, new_run_id, label, direct_affected_shift_ids_json,
                affected_shift_ids_json, changed_entities_json,
                before_objective_json, after_objective_json,
                assignment_changes_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                base_run_id,
                run_id,
                replan.get("label"),
                _json(replan.get("direct_affected_shift_ids", [])),
                _json(replan.get("affected_shift_ids", [])),
                _json(replan.get("changed_entities", {})),
                _json(replan.get("before", {}).get("objective", {})),
                _json(replan.get("after", {}).get("objective", {})),
                _json(replan.get("assignment_changes", [])),
                created_at,
            ),
        )
    connection.commit()
    return run_id


def list_runs(path: str | Path) -> list[dict[str, Any]]:
    connection = connect_database(path)
    try:
        connection.executescript(SCHEMA)
        rows = connection.execute(
            """
            SELECT id, created_at, mode, label, total_coverage_gap, headcount_gap,
                   total_assignments, load_variance
            FROM schedule_runs
            ORDER BY id DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def _latest_run_id(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT id FROM schedule_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise ValueError("数据库中没有排班运行记录")
    return int(row["id"])


def fetch_result(
    path: str | Path, run_id: Optional[int] = None
) -> dict[str, Any]:
    connection = connect_database(path)
    try:
        connection.executescript(SCHEMA)
        selected_id = _latest_run_id(connection) if run_id is None else int(run_id)
        row = connection.execute(
            "SELECT * FROM schedule_runs WHERE id = ?", (selected_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"数据库中不存在运行记录: {selected_id}")
        result = json.loads(row["result_json"])
        result["database_record"] = {
            "run_id": row["id"],
            "created_at": row["created_at"],
            "mode": row["mode"],
            "label": row["label"],
        }
        comparison_rows = connection.execute(
            """
            SELECT id, base_run_id, new_run_id, label,
                   direct_affected_shift_ids_json, affected_shift_ids_json,
                   changed_entities_json, before_objective_json,
                   after_objective_json, assignment_changes_json, created_at
            FROM replan_comparisons
            WHERE new_run_id = ?
            ORDER BY id DESC
            """,
            (selected_id,),
        ).fetchall()
        result["persisted_replan_comparisons"] = [
            {
                "id": item["id"],
                "base_run_id": item["base_run_id"],
                "new_run_id": item["new_run_id"],
                "label": item["label"],
                "direct_affected_shift_ids": json.loads(
                    item["direct_affected_shift_ids_json"]
                ),
                "affected_shift_ids": json.loads(
                    item["affected_shift_ids_json"]
                ),
                "changed_entities": json.loads(item["changed_entities_json"]),
                "before_objective": json.loads(item["before_objective_json"]),
                "after_objective": json.loads(item["after_objective_json"]),
                "assignment_changes": json.loads(
                    item["assignment_changes_json"]
                ),
                "created_at": item["created_at"],
            }
            for item in comparison_rows
        ]
        return result
    finally:
        connection.close()


def query_view(
    path: str | Path, view: str, run_id: Optional[int] = None
) -> dict[str, Any]:
    result = fetch_result(path, run_id)
    if view == "all":
        return result
    mapping: dict[str, str] = {
        "plan": "schedule",
        "schedule": "schedule",
        "coverage": "coverage_check",
        "gap": "coverage_check",
        "fatigue": "fatigue",
        "contacts": "escalation_contacts",
        "escalation": "escalation_contacts",
        "load": "load_distribution",
        "replans": "persisted_replan_comparisons",
        "replan": "replan",
    }
    key = mapping.get(view)
    if key is None:
        raise ValueError(f"未知查询视图: {view}")
    return {
        "run_id": result["database_record"]["run_id"],
        "view": view,
        "data": result.get(key),
    }


def export_result(
    path: str | Path,
    output_path: str | Path,
    run_id: Optional[int] = None,
) -> dict[str, Any]:
    result = fetch_result(path, run_id)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return {
        "exported": str(output),
        "run_id": result["database_record"]["run_id"],
    }
