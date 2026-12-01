"""本地 SQLite 方案库：持久化运行、输入表、事件、隔离表、计划、
约束违背、处置、复核清单，并支持两次运行的差异比较。

数据库文件无需外部服务；schema 在首次写入时自动创建。
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT,
    created_at TEXT NOT NULL,
    data_dir TEXT,
    window_start TEXT,
    window_end TEXT,
    window_len_min INTEGER,
    budget_sec REAL,
    seed INTEGER,
    solver_status TEXT,
    reached_optimum INTEGER,
    exhaustive_verified INTEGER,
    objective_value REAL,
    wait_component REAL,
    switch_component REAL,
    scheduled_count INTEGER,
    unassigned_count INTEGER,
    violation_count INTEGER,
    quarantine_count INTEGER,
    config_json TEXT
);
CREATE TABLE IF NOT EXISTS defect_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    wheel_id TEXT, record_id TEXT, phase TEXT, date TEXT,
    defect_type TEXT, type_label TEXT, severity INTEGER, mileage_km INTEGER,
    snippet TEXT
);
CREATE TABLE IF NOT EXISTS wheels_input (
    run_id INTEGER NOT NULL,
    wheel_id TEXT NOT NULL,
    record_ids TEXT, primary_type TEXT, type_label TEXT,
    severity INTEGER, severity_coef REAL, defect_types TEXT,
    duration_min INTEGER, duration_source TEXT,
    rim_thickness_mm REAL, tread_wear_mm REAL,
    diameter_diff_mm REAL, flat_depth_mm REAL, profile_alert INTEGER,
    curve_max_mileage_km INTEGER, measure_mileage_km REAL,
    current_event_count INTEGER, history_event_count INTEGER,
    evolution_rate REAL, evolution_weight REAL, confidence TEXT,
    priority_weight REAL, candidate_stations TEXT,
    anomaly_codes TEXT, anomaly_detail TEXT, status TEXT,
    PRIMARY KEY (run_id, wheel_id)
);
CREATE TABLE IF NOT EXISTS quarantine (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    record_id TEXT, wheel_id TEXT, reason_code TEXT,
    reason_detail TEXT, raw_text TEXT, extracted_json TEXT
);
CREATE TABLE IF NOT EXISTS plan_assignments (
    run_id INTEGER NOT NULL,
    wheel_id TEXT NOT NULL,
    station_id TEXT, station_name TEXT, person_id TEXT, person_name TEXT,
    order_index INTEGER, start_min INTEGER, end_min INTEGER,
    start_iso TEXT, end_iso TEXT, wait_min INTEGER, duration_min INTEGER,
    primary_type TEXT, severity INTEGER,
    severity_coef REAL, evolution_rate REAL, evolution_weight REAL,
    priority_weight REAL, risk_score REAL, switch_edge_cost REAL,
    objective_wait_contrib REAL,
    PRIMARY KEY (run_id, wheel_id)
);
CREATE TABLE IF NOT EXISTS violations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    violation_key TEXT NOT NULL,
    category TEXT, severity TEXT, source TEXT,
    wheel_id TEXT, station_id TEXT, person_id TEXT,
    start_iso TEXT, end_iso TEXT, time_range TEXT,
    detail TEXT, suggestion TEXT, status TEXT DEFAULT 'open',
    UNIQUE (run_id, violation_key)
);
CREATE TABLE IF NOT EXISTS dispositions (
    run_id INTEGER NOT NULL,
    wheel_id TEXT NOT NULL,
    action TEXT, reason TEXT, risk_score REAL, wait_min INTEGER,
    PRIMARY KEY (run_id, wheel_id)
);
CREATE TABLE IF NOT EXISTS review_list (
    run_id INTEGER NOT NULL,
    rank INTEGER NOT NULL,
    wheel_id TEXT, primary_type TEXT, severity INTEGER,
    wait_min INTEGER, priority_weight REAL, risk_score REAL,
    risk_check REAL, station_id TEXT, start_iso TEXT,
    priority_review INTEGER,
    PRIMARY KEY (run_id, rank)
);
CREATE TABLE IF NOT EXISTS diff_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    old_run_id INTEGER NOT NULL,
    new_run_id INTEGER NOT NULL,
    report_json TEXT NOT NULL,
    summary TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%dT%H:%M:%S%z")


def connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def persist_run(conn: sqlite3.Connection, result: dict[str, Any]) -> int:
    """把 pipeline 结果字典写入数据库，返回 run_id。"""
    conn.executescript(SCHEMA)
    meta = result["meta"]
    cur = conn.execute(
        """INSERT INTO runs (
        label, created_at, data_dir, window_start, window_end, window_len_min,
        budget_sec, seed, solver_status, reached_optimum, exhaustive_verified,
        objective_value, wait_component, switch_component, scheduled_count,
        unassigned_count, violation_count, quarantine_count, config_json)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            meta.get("label"),
            meta.get("created_at", now_iso()),
            meta.get("data_dir"),
            meta.get("window_start_iso"),
            meta.get("window_end_iso"),
            meta.get("window_len_min"),
            meta.get("budget_sec"),
            meta.get("seed"),
            meta.get("solver_status"),
            int(bool(meta.get("reached_optimum"))),
            int(bool(meta.get("exhaustive_verified"))),
            result["objective"]["total"],
            result["objective"]["wait_component"],
            result["objective"]["switch_component"],
            len(result["plan"]),
            len(result.get("unassigned", [])),
            len(result["violations"]),
            len(result["quarantine"]),
            json.dumps(result.get("config", {}), ensure_ascii=False),
        ),
    )
    run_id = int(cur.lastrowid)

    for event in result.get("events", []):
        conn.execute(
            """INSERT INTO defect_events
            (run_id, wheel_id, record_id, phase, date, defect_type, type_label,
             severity, mileage_km, snippet) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, event.get("wheel_id"), event.get("record_id"),
                event.get("phase"), event.get("date"), event.get("defect_type"),
                event.get("type_label"), event.get("severity"),
                event.get("mileage_km"), event.get("snippet"),
            ),
        )

    for row in result["wheel_inputs"]:
        tendency = result.get("tendencies", {}).get(row["wheel_id"], {})
        candidates = result.get("candidate_summary", {}).get(row["wheel_id"], [])
        conn.execute(
            """INSERT INTO wheels_input (
            run_id, wheel_id, record_ids, primary_type, type_label, severity,
            severity_coef, defect_types, duration_min, duration_source,
            rim_thickness_mm, tread_wear_mm, diameter_diff_mm, flat_depth_mm,
            profile_alert, curve_max_mileage_km, measure_mileage_km,
            current_event_count, history_event_count, evolution_rate,
            evolution_weight, confidence, priority_weight, candidate_stations,
            anomaly_codes, anomaly_detail, status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, row.get("wheel_id"), row.get("record_ids"),
                row.get("primary_defect_type") or None, row.get("primary_defect_label") or None,
                _int_or_none(row.get("severity_level")),
                _float_or_none(row.get("severity_coef")),
                row.get("defect_types"), _int_or_none(row.get("duration_min")),
                row.get("duration_source"),
                _float_or_none(row.get("rim_thickness_mm")),
                _float_or_none(row.get("tread_wear_mm")),
                _float_or_none(row.get("diameter_diff_mm")),
                _float_or_none(row.get("flat_depth_mm")),
                int(row.get("profile_alert") or 0),
                _int_or_none(row.get("curve_max_mileage_km")),
                _float_or_none(row.get("measure_mileage_km")),
                row.get("current_event_count"), row.get("history_event_count"),
                tendency.get("rate_per_10k"), tendency.get("evolution_weight"),
                tendency.get("confidence"),
                result.get("weights", {}).get(row["wheel_id"]),
                ";".join(candidates),
                row.get("anomaly_codes"), row.get("anomaly_detail"), row.get("status"),
            ),
        )

    for q in result["quarantine"]:
        conn.execute(
            """INSERT INTO quarantine
            (run_id, record_id, wheel_id, reason_code, reason_detail, raw_text, extracted_json)
            VALUES (?,?,?,?,?,?,?)""",
            (
                run_id, q.get("record_id"), q.get("wheel_id"), q.get("reason_code"),
                q.get("reason_detail"), q.get("raw_text"), q.get("extracted_json"),
            ),
        )

    weights = result.get("weights", {})
    for plan in result["plan"]:
        wheel_id = plan["wheel_id"]
        job_meta = result.get("jobs_meta", {}).get(wheel_id, {})
        wait_contrib = round(weights.get(wheel_id, 0.0) * plan["wait_min"], 6)
        conn.execute(
            """INSERT INTO plan_assignments (
            run_id, wheel_id, station_id, station_name, person_id, person_name,
            order_index, start_min, end_min, start_iso, end_iso, wait_min,
            duration_min, primary_type, severity, severity_coef, evolution_rate,
            evolution_weight, priority_weight, risk_score, switch_edge_cost,
            objective_wait_contrib)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, wheel_id, plan.get("station_id"), plan.get("station_name"),
                plan.get("person_id"), plan.get("person_name"),
                plan.get("order_index"), plan.get("start_min"), plan.get("end_min"),
                plan.get("start_iso"), plan.get("end_iso"), plan.get("wait_min"),
                plan.get("end_min", 0) - plan.get("start_min", 0),
                plan.get("primary_type"), plan.get("severity"),
                job_meta.get("severity_coef"), job_meta.get("evolution_rate"),
                job_meta.get("evolution_weight"), weights.get(wheel_id),
                plan.get("risk_score"), plan.get("switch_edge_cost"), wait_contrib,
            ),
        )

    for violation in result["violations"]:
        conn.execute(
            """INSERT OR IGNORE INTO violations
            (run_id, violation_key, category, severity, source, wheel_id,
             station_id, person_id, start_iso, end_iso, time_range, detail,
             suggestion, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, violation["violation_key"], violation["category"],
                violation["severity"], violation.get("source", ""),
                violation.get("wheel_id"), violation.get("station_id"),
                violation.get("person_id"), violation.get("start_iso"),
                violation.get("end_iso"), violation.get("time_range"),
                violation.get("detail"), violation.get("suggestion"),
                "open",
            ),
        )

    for disp in result["dispositions"]:
        conn.execute(
            """INSERT OR REPLACE INTO dispositions (run_id, wheel_id, action, reason, risk_score, wait_min)
            VALUES (?,?,?,?,?,?)""",
            (run_id, disp["wheel_id"], disp["action"], disp["reason"],
             disp.get("risk_score"), disp.get("wait_min")),
        )

    for entry in result["review_list"]:
        conn.execute(
            """INSERT OR REPLACE INTO review_list
            (run_id, rank, wheel_id, primary_type, severity, wait_min,
             priority_weight, risk_score, risk_check, station_id, start_iso,
             priority_review) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run_id, entry["rank"], entry["wheel_id"], entry.get("primary_type"),
                entry.get("severity"), entry.get("wait_min"),
                entry.get("priority_weight"), entry.get("risk_score"),
                entry.get("risk_check"), entry.get("station_id"),
                entry.get("start_iso"), int(bool(entry.get("priority_review"))),
            ),
        )

    conn.commit()
    return run_id


def list_runs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT run_id, label, created_at, data_dir, solver_status,
                  reached_optimum, objective_value, wait_component,
                  switch_component, scheduled_count, unassigned_count,
                  violation_count, quarantine_count
           FROM runs ORDER BY run_id"""
    ).fetchall()
    return [dict(row) for row in rows]


def load_run_plan(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if run is None:
        raise KeyError(f"数据库中不存在 run_id={run_id}")
    plan = [dict(r) for r in conn.execute(
        "SELECT * FROM plan_assignments WHERE run_id=? ORDER BY station_id, order_index",
        (run_id,),
    ).fetchall()]
    violations = [dict(r) for r in conn.execute(
        "SELECT * FROM violations WHERE run_id=? ORDER BY category, violation_key",
        (run_id,),
    ).fetchall()]
    review = [dict(r) for r in conn.execute(
        "SELECT * FROM review_list WHERE run_id=? ORDER BY rank", (run_id,)
    ).fetchall()]
    quarantine = [dict(r) for r in conn.execute(
        "SELECT * FROM quarantine WHERE run_id=? ORDER BY wheel_id", (run_id,)
    ).fetchall()]
    return {"run": dict(run), "plan": plan, "violations": violations,
            "review": review, "quarantine": quarantine}


def diff_runs(conn: sqlite3.Connection, old_run_id: int, new_run_id: int) -> dict[str, Any]:
    """比较两次运行：新增/消失违背、轮对等待时分变化与工位变化。"""
    old = load_run_plan(conn, old_run_id)
    new = load_run_plan(conn, new_run_id)

    old_v = {v["violation_key"]: v for v in old["violations"]}
    new_v = {v["violation_key"]: v for v in new["violations"]}
    new_keys = sorted(set(new_v) - set(old_v))
    resolved_keys = sorted(set(old_v) - set(new_v))

    def slim_violation(v: dict[str, Any]) -> dict[str, Any]:
        return {
            "violation_key": v["violation_key"],
            "category": v["category"],
            "severity": v["severity"],
            "wheel_id": v["wheel_id"],
            "station_id": v["station_id"],
            "detail": v["detail"],
            "suggestion": v["suggestion"],
        }

    old_plan = {p["wheel_id"]: p for p in old["plan"]}
    new_plan = {p["wheel_id"]: p for p in new["plan"]}
    wait_changes: list[dict[str, Any]] = []
    for wid in sorted(set(old_plan) | set(new_plan)):
        op = old_plan.get(wid)
        np = new_plan.get(wid)
        old_wait = op["wait_min"] if op else None
        new_wait = np["wait_min"] if np else None
        delta = (new_wait - old_wait) if (old_wait is not None and new_wait is not None) else None
        if delta != 0 or op is None or np is None:
            wait_changes.append(
                {
                    "wheel_id": wid,
                    "old_wait_min": old_wait,
                    "new_wait_min": new_wait,
                    "wait_delta_min": delta,
                    "old_station": op["station_id"] if op else None,
                    "new_station": np["station_id"] if np else None,
                    "station_changed": bool(op and np and op["station_id"] != np["station_id"]),
                }
            )

    old_obj = old["run"]["objective_value"]
    new_obj = new["run"]["objective_value"]
    report = {
        "old_run_id": old_run_id,
        "new_run_id": new_run_id,
        "created_at": now_iso(),
        "objective": {
            "old_total": old_obj,
            "new_total": new_obj,
            "delta": round((new_obj or 0) - (old_obj or 0), 6),
            "old_wait_component": old["run"]["wait_component"],
            "new_wait_component": new["run"]["wait_component"],
            "old_switch_component": old["run"]["switch_component"],
            "new_switch_component": new["run"]["switch_component"],
        },
        "violations": {
            "new": [slim_violation(new_v[k]) for k in new_keys],
            "resolved": [slim_violation(old_v[k]) for k in resolved_keys],
            "persisted_count": len(set(old_v) & set(new_v)),
        },
        "wait_changes": wait_changes,
        "summary": (
            f"新增违背 {len(new_keys)} 条，消失违背 {len(resolved_keys)} 条，"
            f"等待时分变化轮对 {len(wait_changes)} 只；"
            f"目标值 {old_obj:.2f} -> {new_obj:.2f}（Δ {((new_obj or 0)-(old_obj or 0)):+.2f}）"
        ),
    }
    conn.execute(
        """INSERT INTO diff_reports (created_at, old_run_id, new_run_id, report_json, summary)
        VALUES (?,?,?,?,?)""",
        (report["created_at"], old_run_id, new_run_id,
         json.dumps(report, ensure_ascii=False, indent=2), report["summary"]),
    )
    conn.commit()
    return report


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    return int(float(value))


def _float_or_none(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    return float(value)
