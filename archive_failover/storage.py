from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from .common import file_sha256
from .planning import conclusion_signature, event_key_for_result

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    session_id TEXT,
    created_at TEXT NOT NULL,
    event_key TEXT NOT NULL,
    scenario_id TEXT,
    scenario_path TEXT,
    source_sha256 TEXT,
    run_status TEXT NOT NULL,
    event_valid INTEGER NOT NULL,
    safe_water_ratio REAL,
    policy_override_json TEXT,
    rejection_reasons_json TEXT,
    warnings_json TEXT,
    event_summary_json TEXT NOT NULL,
    policy_json TEXT NOT NULL,
    analysis_json TEXT NOT NULL,
    recommendation_code TEXT,
    recommendation_name TEXT,
    conclusion_signature TEXT NOT NULL,
    comparison_json TEXT NOT NULL,
    interaction_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_event_key ON runs(event_key);
CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at);

CREATE TABLE IF NOT EXISTS plan_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    plan_code TEXT NOT NULL,
    plan_name TEXT NOT NULL,
    scan_mode TEXT NOT NULL,
    rate_control INTEGER NOT NULL,
    feasible INTEGER NOT NULL,
    residual_gap_qps REAL NOT NULL,
    over_safe_region_count INTEGER NOT NULL,
    selected INTEGER NOT NULL,
    totals_json TEXT NOT NULL,
    regions_json TEXT NOT NULL,
    parameters_json TEXT NOT NULL,
    expansion_json TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_plan_records_run ON plan_records(run_id);

CREATE TABLE IF NOT EXISTS checklist_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    step_order INTEGER NOT NULL,
    step_id TEXT NOT NULL,
    code TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    action TEXT NOT NULL,
    migrated_qps REAL NOT NULL,
    cumulative_migrated_qps REAL NOT NULL,
    controls_json TEXT NOT NULL,
    before_regions_json TEXT NOT NULL,
    after_regions_json TEXT NOT NULL,
    category_breakdown_json TEXT NOT NULL,
    account_check TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_checklist_run ON checklist_steps(run_id, step_order);

CREATE TABLE IF NOT EXISTS interactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    prompt TEXT NOT NULL,
    answer TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES runs(run_id)
);
"""


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA_SQL)
    connection.commit()
    return connection


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _compare_with_previous(result: dict[str, Any], previous_row: sqlite3.Row | None) -> dict[str, Any]:
    if previous_row is None:
        return {"status": "first_record", "previous_run_id": None, "same_conclusion": None, "differences": []}

    current_signature = conclusion_signature(result)
    same_signature = previous_row["conclusion_signature"] == current_signature
    differences: list[dict[str, Any]] = []

    try:
        previous_result = json.loads(previous_row["analysis_json"])
    except (TypeError, json.JSONDecodeError):
        previous_result = {}

    current_rec = result.get("recommendation") or {}
    previous_rec = previous_result.get("recommendation") or {}
    if previous_rec.get("selected_plan_code") != current_rec.get("selected_plan_code"):
        differences.append(
            {
                "field": "recommendation",
                "previous": previous_rec.get("selected_plan_code"),
                "current": current_rec.get("selected_plan_code"),
            }
        )

    previous_policy = previous_result.get("policy", {})
    current_policy = result.get("policy", {})
    if previous_policy.get("safe_load_ratio") != current_policy.get("safe_load_ratio"):
        differences.append(
            {
                "field": "safe_load_ratio",
                "previous": previous_policy.get("safe_load_ratio"),
                "current": current_policy.get("safe_load_ratio"),
            }
        )

    previous_regions = previous_rec.get("final_regions", {})
    current_regions = current_rec.get("final_regions", {})
    for region_id, current_state in current_regions.items():
        previous_state = previous_regions.get(region_id, {})
        for field_name in ("load_ratio", "safe_gap_qps", "post_qps"):
            old_value = previous_state.get(field_name)
            new_value = current_state.get(field_name)
            if old_value is not None and new_value is not None and abs(float(old_value) - float(new_value)) > 1e-9:
                differences.append(
                    {
                        "field": f"{region_id}.{field_name}",
                        "previous": old_value,
                        "current": new_value,
                    }
                )

    return {
        "status": "same_conclusion" if same_signature else "changed_conclusion",
        "previous_run_id": previous_row["run_id"],
        "same_conclusion": same_signature,
        "differences": differences,
        "note": "新记录已追加保存，历史记录未覆盖" if not same_signature else "与上次结论一致，仍按运行标识追加记录",
    }


def save_run(
    db_path: str | Path,
    result: dict[str, Any],
    session_id: str | None = None,
    interaction: dict[str, Any] | None = None,
) -> dict[str, Any]:
    connection = connect_db(db_path)
    try:
        event_key = event_key_for_result(result)
        previous = connection.execute(
            "SELECT * FROM runs WHERE event_key = ? ORDER BY rowid DESC LIMIT 1",
            (event_key,),
        ).fetchone()
        comparison = _compare_with_previous(result, previous)

        run_id = f"RUN-{uuid.uuid4().hex[:16]}"
        summary = result.get("input_summary", {})
        scenario_path = summary.get("scenario_path")
        source_sha = None
        if scenario_path and Path(scenario_path).exists():
            source_sha = file_sha256(scenario_path)

        policy = result.get("policy", {})
        recommendation = result.get("recommendation")
        override = policy.get("_safe_water_override")
        interaction_payload = interaction or {}

        connection.execute(
            """
            INSERT INTO runs (
                run_id, session_id, created_at, event_key, scenario_id, scenario_path,
                source_sha256, run_status, event_valid, safe_water_ratio,
                policy_override_json, rejection_reasons_json, warnings_json,
                event_summary_json, policy_json, analysis_json, recommendation_code,
                recommendation_name, conclusion_signature, comparison_json, interaction_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                session_id,
                result.get("generated_at"),
                event_key,
                summary.get("scenario_id"),
                scenario_path,
                source_sha,
                result.get("status"),
                1 if result.get("status") == "ok" else 0,
                policy.get("safe_load_ratio"),
                _dumps(override) if override is not None else None,
                _dumps(result.get("rejection_reasons") or []),
                _dumps(result.get("warnings") or []),
                _dumps(summary),
                _dumps(policy),
                _dumps(result),
                recommendation.get("selected_plan_code") if recommendation else None,
                recommendation.get("selected_plan_name") if recommendation else None,
                conclusion_signature(result),
                _dumps(comparison),
                _dumps(interaction_payload) if interaction_payload else None,
            ),
        )

        selected_code = recommendation.get("selected_plan_code") if recommendation else None
        for plan in result.get("plans", {}).values():
            connection.execute(
                """
                INSERT INTO plan_records (
                    run_id, plan_code, plan_name, scan_mode, rate_control, feasible,
                    residual_gap_qps, over_safe_region_count, selected, totals_json,
                    regions_json, parameters_json, expansion_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    plan["plan_code"],
                    plan["plan_name"],
                    plan["scan_mode"],
                    1 if plan["rate_control"] else 0,
                    1 if plan["feasible"] else 0,
                    plan["totals"]["residual_gap_qps"],
                    plan["totals"]["over_safe_region_count"],
                    1 if plan["plan_code"] == selected_code else 0,
                    _dumps(plan["totals"]),
                    _dumps(plan["regions"]),
                    _dumps(plan["parameters"]),
                    _dumps(plan["expansion_assessment"]),
                ),
            )

        checklist = result.get("checklist")
        if checklist:
            for step in checklist["steps"]:
                connection.execute(
                    """
                    INSERT INTO checklist_steps (
                        run_id, step_order, step_id, code, title, kind, action,
                        migrated_qps, cumulative_migrated_qps, controls_json,
                        before_regions_json, after_regions_json,
                        category_breakdown_json, account_check
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        step["order"],
                        step["step_id"],
                        step["code"],
                        step["title"],
                        step["kind"],
                        step["action"],
                        step["migrated_qps"],
                        step["cumulative_migrated_qps"],
                        _dumps(step["controls"]),
                        _dumps(step["before_regions"]),
                        _dumps(step["after_regions"]),
                        _dumps(step["category_breakdown"]),
                        step["account_check"],
                    ),
                )

        if interaction_payload:
            connection.execute(
                "INSERT INTO interactions (run_id, created_at, prompt, answer) VALUES (?, ?, ?, ?)",
                (
                    run_id,
                    result.get("generated_at"),
                    interaction_payload.get("prompt", "cli"),
                    interaction_payload.get("answer", ""),
                ),
            )

        connection.commit()
        return {"run_id": run_id, "event_key": event_key, "comparison": comparison}
    finally:
        connection.close()


def record_interaction(db_path: str | Path, run_id: str, prompt: str, answer: str) -> None:
    connection = connect_db(db_path)
    try:
        connection.execute(
            "INSERT INTO interactions (run_id, created_at, prompt, answer) VALUES (?, CURRENT_TIMESTAMP, ?, ?)",
            (run_id, prompt, answer),
        )
        connection.commit()
    finally:
        connection.close()


def list_runs(db_path: str | Path, event_key: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    connection = connect_db(db_path)
    try:
        if event_key:
            rows = connection.execute(
                """
                SELECT run_id, session_id, created_at, event_key, scenario_id, scenario_path,
                       run_status, event_valid, safe_water_ratio, recommendation_code,
                       recommendation_name, comparison_json
                FROM runs WHERE event_key = ? ORDER BY rowid DESC LIMIT ?
                """,
                (event_key, limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT run_id, session_id, created_at, event_key, scenario_id, scenario_path,
                       run_status, event_valid, safe_water_ratio, recommendation_code,
                       recommendation_name, comparison_json
                FROM runs ORDER BY rowid DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["comparison"] = json.loads(item.pop("comparison_json") or "{}")
            result.append(item)
        return result
    finally:
        connection.close()


def get_run(db_path: str | Path, run_id: str) -> dict[str, Any] | None:
    connection = connect_db(db_path)
    try:
        row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        run = dict(row)
        for key in (
            "rejection_reasons_json",
            "warnings_json",
            "event_summary_json",
            "policy_json",
            "analysis_json",
            "comparison_json",
            "policy_override_json",
        ):
            raw = run.pop(key, None)
            target = key.removesuffix("_json")
            if key == "comparison_json":
                target = "comparison"
            if key == "policy_override_json":
                target = "policy_override"
            run[target] = json.loads(raw) if raw else None

        plans = [
            dict(plan_row)
            for plan_row in connection.execute(
                "SELECT * FROM plan_records WHERE run_id = ? ORDER BY id", (run_id,)
            ).fetchall()
        ]
        for plan in plans:
            for key in ("totals_json", "regions_json", "parameters_json", "expansion_json"):
                raw = plan.pop(key)
                plan[key.removesuffix("_json")] = json.loads(raw)
        run["plans"] = plans

        steps = [
            dict(step_row)
            for step_row in connection.execute(
                "SELECT * FROM checklist_steps WHERE run_id = ? ORDER BY step_order", (run_id,)
            ).fetchall()
        ]
        for step in steps:
            for key in (
                "controls_json",
                "before_regions_json",
                "after_regions_json",
                "category_breakdown_json",
            ):
                raw = step.pop(key)
                step[key.removesuffix("_json")] = json.loads(raw)
        run["checklist_steps"] = steps
        return run
    finally:
        connection.close()
