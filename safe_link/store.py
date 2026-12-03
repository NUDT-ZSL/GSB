"""SQLite persistence for audit-grade analysis records."""

import json
import sqlite3


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS change_plan (
    plan_id TEXT PRIMARY KEY,
    change_type TEXT NOT NULL,
    seed INTEGER NOT NULL,
    device_count INTEGER NOT NULL,
    chain_depth INTEGER NOT NULL,
    event_horizon INTEGER NOT NULL,
    change_time INTEGER NOT NULL,
    approval_decision TEXT NOT NULL,
    approval_label TEXT NOT NULL,
    approval_reason TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS check_item (
    check_id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL,
    subsystem TEXT NOT NULL,
    detection_node TEXT NOT NULL,
    description TEXT NOT NULL,
    report_period INTEGER NOT NULL,
    detection_period INTEGER NOT NULL,
    detection_offset INTEGER NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS risk_grade (
    risk_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    risk_level TEXT NOT NULL,
    risk_score REAL NOT NULL,
    impact_score REAL NOT NULL,
    severity_score REAL NOT NULL,
    direct_flag INTEGER NOT NULL,
    impact_type TEXT NOT NULL,
    propagation_path_json TEXT NOT NULL,
    anomaly_types_json TEXT NOT NULL,
    history_occurrences INTEGER NOT NULL,
    rationale_json TEXT NOT NULL,
    UNIQUE(plan_id, check_id),
    FOREIGN KEY(plan_id) REFERENCES change_plan(plan_id) ON DELETE CASCADE,
    FOREIGN KEY(check_id) REFERENCES check_item(check_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS rollback_step (
    rollback_step_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    step_id TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    targets_json TEXT NOT NULL,
    depends_on_json TEXT NOT NULL,
    expected_state_json TEXT NOT NULL,
    conflict_adjusted INTEGER NOT NULL,
    history_source TEXT,
    UNIQUE(plan_id, seq),
    FOREIGN KEY(plan_id) REFERENCES change_plan(plan_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS diff_item (
    diff_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    diff_type TEXT NOT NULL,
    tolerable INTEGER NOT NULL,
    baseline_json TEXT,
    rollback_json TEXT,
    path_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    logical_slot INTEGER,
    delta_ticks INTEGER,
    FOREIGN KEY(plan_id) REFERENCES change_plan(plan_id) ON DELETE CASCADE,
    FOREIGN KEY(check_id) REFERENCES check_item(check_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS plan_affected_check (
    plan_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    impact_type TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    path_json TEXT NOT NULL,
    PRIMARY KEY(plan_id, check_id),
    FOREIGN KEY(plan_id) REFERENCES change_plan(plan_id) ON DELETE CASCADE,
    FOREIGN KEY(check_id) REFERENCES check_item(check_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_risk_plan_check ON risk_grade(plan_id, check_id);
CREATE INDEX IF NOT EXISTS idx_rollback_plan_seq ON rollback_step(plan_id, seq);
CREATE INDEX IF NOT EXISTS idx_diff_plan_check ON diff_item(plan_id, check_id);
CREATE INDEX IF NOT EXISTS idx_affected_plan_check ON plan_affected_check(plan_id, check_id);
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads(value, fallback=None):
    if value is None:
        return fallback
    return json.loads(value)


def init_db(path):
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA_SQL)
        connection.commit()
    finally:
        connection.close()


def persist_report(path, report):
    init_db(path)
    plan = report["sample"]["change_plan"]
    params = report["meta"]["parameters"]
    plan_id = plan["plan_id"]
    approval = report["risk"]["approval"]
    devices = {
        item["device_id"]: item for item in report["sample"]["devices"]
    }
    checks = {
        item["check_id"]: item for item in report["sample"]["check_items"]
    }
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        with connection:
            connection.execute(
                "DELETE FROM diff_item WHERE plan_id = ?", (plan_id,)
            )
            connection.execute(
                "DELETE FROM rollback_step WHERE plan_id = ?", (plan_id,)
            )
            connection.execute(
                "DELETE FROM risk_grade WHERE plan_id = ?", (plan_id,)
            )
            connection.execute(
                "DELETE FROM plan_affected_check WHERE plan_id = ?", (plan_id,)
            )
            connection.execute(
                "DELETE FROM change_plan WHERE plan_id = ?", (plan_id,)
            )

            for check_id in sorted(checks):
                check = checks[check_id]
                device = devices.get(check["device_id"], {})
                payload = {"check": check, "device": device}
                connection.execute(
                    """
                    INSERT INTO check_item (
                        check_id, device_id, subsystem, detection_node, description,
                        report_period, detection_period, detection_offset, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(check_id) DO UPDATE SET
                        device_id = excluded.device_id,
                        subsystem = excluded.subsystem,
                        detection_node = excluded.detection_node,
                        description = excluded.description,
                        report_period = excluded.report_period,
                        detection_period = excluded.detection_period,
                        detection_offset = excluded.detection_offset,
                        payload_json = excluded.payload_json
                    """,
                    (
                        check_id,
                        check["device_id"],
                        check["subsystem"],
                        check["detection_node"],
                        check["description"],
                        int(device.get("report_period", 0)),
                        int(check.get("detection_period", params["detection_interval"])),
                        int(check.get("detection_offset", params["detection_offset"])),
                        _json(payload),
                    ),
                )

            connection.execute(
                """
                INSERT INTO change_plan (
                    plan_id, change_type, seed, device_count, chain_depth,
                    event_horizon, change_time, approval_decision, approval_label,
                    approval_reason, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    plan_id,
                    plan["change_type"],
                    int(params["seed"]),
                    int(params["device_count"]),
                    int(params["chain_depth"]),
                    int(params["event_horizon"]),
                    int(params["change_time"]),
                    approval["decision"],
                    approval["label"],
                    approval["reason"],
                    _json(plan),
                ),
            )

            for affected in report["affected"]["checks"]:
                connection.execute(
                    """
                    INSERT INTO plan_affected_check (
                        plan_id, check_id, impact_type, source_kind, source_id, path_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        plan_id,
                        affected["check_id"],
                        affected["impact_type"],
                        affected["source_kind"],
                        affected["source_id"],
                        _json(affected["path"]),
                    ),
                )

            for risk in report["risk"]["items"]:
                risk_id = "%s:%s" % (plan_id, risk["check_id"])
                connection.execute(
                    """
                    INSERT INTO risk_grade (
                        risk_id, plan_id, check_id, risk_level, risk_score,
                        impact_score, severity_score, direct_flag, impact_type,
                        propagation_path_json, anomaly_types_json, history_occurrences,
                        rationale_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        risk_id,
                        plan_id,
                        risk["check_id"],
                        risk["risk_grade"],
                        float(risk["risk_score"]),
                        float(risk["impact_score"]),
                        float(risk["severity_score"]),
                        1 if risk["impact_type"] == "DIRECT" else 0,
                        risk["impact_type"],
                        _json(risk["path"]),
                        _json(risk["anomaly_types"]),
                        int(risk["history_occurrences"]),
                        _json(risk["rationale"]),
                    ),
                )

            history_source = None
            if report["rollback"].get("history_evidence"):
                history_source = report["rollback"]["history_evidence"].get("rollback_id")
            for step in report["rollback"]["steps"]:
                connection.execute(
                    """
                    INSERT INTO rollback_step (
                        rollback_step_id, plan_id, seq, step_id, action, target,
                        targets_json, depends_on_json, expected_state_json,
                        conflict_adjusted, history_source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "%s:%s" % (plan_id, step["seq"]),
                        plan_id,
                        int(step["seq"]),
                        step["step_id"],
                        step["action"],
                        step["target"],
                        _json(step.get("targets", [])),
                        _json(step.get("depends_on", [])),
                        _json(step["expected_state"]),
                        1 if report["rollback"]["sequence_changed"] else 0,
                        history_source,
                    ),
                )

            for difference in report["diff_check"]["differences"]:
                connection.execute(
                    """
                    INSERT INTO diff_item (
                        diff_id, plan_id, check_id, scope, diff_type, tolerable,
                        baseline_json, rollback_json, path_json, reason,
                        logical_slot, delta_ticks
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "%s:%s" % (plan_id, difference["diff_id"]),
                        plan_id,
                        difference["check_id"],
                        difference["scope"],
                        difference["diff_type"],
                        1 if difference["tolerable"] else 0,
                        _json(difference.get("baseline")),
                        _json(difference.get("rollback")),
                        _json(difference.get("path", [])),
                        difference["reason"],
                        difference.get("logical_slot"),
                        difference.get("delta_ticks"),
                    ),
                )
        counts = {}
        for table in (
            "change_plan",
            "check_item",
            "risk_grade",
            "rollback_step",
            "diff_item",
            "plan_affected_check",
        ):
            counts[table] = connection.execute(
                "SELECT COUNT(*) FROM %s" % table
            ).fetchone()[0]
    finally:
        connection.close()
    return counts


def _empty_summary_with_error(code, message):
    return {
        "ok": False,
        "error": {"code": code, "message": message},
    }


def audit_query(path, plan_id=None, check_id=None):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        conditions = []
        parameters = []
        if plan_id:
            conditions.append("r.plan_id = ?")
            parameters.append(plan_id)
        if check_id:
            conditions.append("r.check_id = ?")
            parameters.append(check_id)
        where_sql = ""
        if conditions:
            where_sql = "WHERE " + " AND ".join(conditions)
        rows = connection.execute(
            """
            SELECT r.*, c.device_id, c.subsystem, c.detection_node, c.description,
                   c.report_period, p.change_type, p.approval_decision,
                   p.approval_label, p.seed, p.payload_json AS plan_payload
            FROM risk_grade r
            JOIN check_item c ON c.check_id = r.check_id
            JOIN change_plan p ON p.plan_id = r.plan_id
            %s
            ORDER BY r.plan_id, r.check_id
            """ % where_sql,
            parameters,
        ).fetchall()
        records = []
        for row in rows:
            plan_record = connection.execute(
                "SELECT * FROM change_plan WHERE plan_id = ?", (row["plan_id"],)
            ).fetchone()
            affected_record = connection.execute(
                """
                SELECT * FROM plan_affected_check
                WHERE plan_id = ? AND check_id = ?
                """,
                (row["plan_id"], row["check_id"]),
            ).fetchone()
            rollback_rows = connection.execute(
                """
                SELECT * FROM rollback_step
                WHERE plan_id = ?
                ORDER BY seq
                """,
                (row["plan_id"],),
            ).fetchall()
            diff_rows = connection.execute(
                """
                SELECT * FROM diff_item
                WHERE plan_id = ? AND check_id = ?
                ORDER BY logical_slot, diff_type, diff_id
                """,
                (row["plan_id"], row["check_id"]),
            ).fetchall()
            records.append(
                {
                    "plan": {
                        "plan_id": plan_record["plan_id"],
                        "change_type": plan_record["change_type"],
                        "seed": plan_record["seed"],
                        "approval_decision": plan_record["approval_decision"],
                        "approval_label": plan_record["approval_label"],
                        "approval_reason": plan_record["approval_reason"],
                    },
                    "check": {
                        "check_id": row["check_id"],
                        "device_id": row["device_id"],
                        "subsystem": row["subsystem"],
                        "detection_node": row["detection_node"],
                        "description": row["description"],
                        "report_period": row["report_period"],
                    },
                    "risk": {
                        "risk_level": row["risk_level"],
                        "risk_score": row["risk_score"],
                        "impact_score": row["impact_score"],
                        "severity_score": row["severity_score"],
                        "impact_type": row["impact_type"],
                        "direct": bool(row["direct_flag"]),
                        "propagation_path": _loads(row["propagation_path_json"], []),
                        "anomaly_types": _loads(row["anomaly_types_json"], []),
                        "history_occurrences": row["history_occurrences"],
                        "rationale": _loads(row["rationale_json"], {}),
                    },
                    "affected": {
                        "impact_type": affected_record["impact_type"] if affected_record else None,
                        "source_kind": affected_record["source_kind"] if affected_record else None,
                        "source_id": affected_record["source_id"] if affected_record else None,
                        "path": _loads(affected_record["path_json"], []) if affected_record else [],
                    },
                    "rollback_trajectory": [
                        {
                            "seq": item["seq"],
                            "step_id": item["step_id"],
                            "action": item["action"],
                            "target": item["target"],
                            "targets": _loads(item["targets_json"], []),
                            "expected_state": _loads(item["expected_state_json"], {}),
                            "conflict_adjusted": bool(item["conflict_adjusted"]),
                            "history_source": item["history_source"],
                        }
                        for item in rollback_rows
                    ],
                    "differences": [
                        {
                            "diff_id": item["diff_id"],
                            "scope": item["scope"],
                            "diff_type": item["diff_type"],
                            "tolerable": bool(item["tolerable"]),
                            "baseline": _loads(item["baseline_json"]),
                            "rollback": _loads(item["rollback_json"]),
                            "path": _loads(item["path_json"], []),
                            "reason": item["reason"],
                            "logical_slot": item["logical_slot"],
                            "delta_ticks": item["delta_ticks"],
                        }
                        for item in diff_rows
                    ],
                }
            )
        return {
            "ok": True,
            "plan_id": plan_id,
            "check_id": check_id,
            "record_count": len(records),
            "records": records,
        }
    except sqlite3.Error as error:
        return _empty_summary_with_error("E_DB_UNAVAILABLE", str(error))
    finally:
        connection.close()


def lookup_check(path, check_id, plan_id=None):
    result = audit_query(path, plan_id=plan_id, check_id=check_id)
    return result

