from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .jsonutils import canonical_json

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    batch_id TEXT,
    scenario_fingerprint TEXT,
    analysis_seq INTEGER,
    event_count INTEGER,
    read_request_count INTEGER,
    decision_count INTEGER,
    acceptance_passed INTEGER,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    run_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    begin_rank INTEGER,
    begin_seq INTEGER,
    begin_snapshot_version INTEGER,
    isolation TEXT,
    priority TEXT,
    priority_rank INTEGER,
    outcome TEXT,
    commit_seq INTEGER,
    commit_order INTEGER,
    commit_snapshot_version INTEGER,
    rollback_seq INTEGER,
    operation_count INTEGER,
    lock_wait_count INTEGER,
    PRIMARY KEY (run_id, txn_id)
);

CREATE TABLE IF NOT EXISTS snapshot_versions (
    run_id TEXT NOT NULL,
    snapshot_version INTEGER NOT NULL,
    logical_seq INTEGER,
    commit_order INTEGER,
    txn_id TEXT,
    label TEXT,
    PRIMARY KEY (run_id, snapshot_version)
);

CREATE TABLE IF NOT EXISTS read_requests (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    seq INTEGER,
    session_id TEXT,
    batch_id TEXT,
    isolation TEXT,
    declared_snapshot_version INTEGER,
    bound_snapshot_seq INTEGER,
    current_commit_watermark INTEGER,
    snapshot_binding_ok INTEGER,
    metric TEXT,
    summary_json TEXT,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS visible_rows (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    barcode TEXT NOT NULL,
    position INTEGER,
    row_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id, barcode)
);

CREATE TABLE IF NOT EXISTS visibility_details (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    barcode TEXT NOT NULL,
    candidate_version_id TEXT,
    candidate_op_id TEXT,
    candidate_txn_id TEXT,
    candidate_write_seq INTEGER,
    candidate_change_type TEXT,
    candidate_handover_status TEXT,
    candidate_state_at_read TEXT,
    reason_code TEXT NOT NULL,
    reason_label TEXT NOT NULL,
    visible INTEGER NOT NULL,
    explanation TEXT,
    detail_json TEXT,
    PRIMARY KEY (run_id, request_id, barcode)
);

CREATE TABLE IF NOT EXISTS lock_nodes (
    run_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    priority TEXT,
    priority_rank INTEGER,
    outcome TEXT,
    begin_seq INTEGER,
    is_blocked INTEGER,
    active_held_barcodes_json TEXT,
    max_hold_duration INTEGER,
    PRIMARY KEY (run_id, txn_id)
);

CREATE TABLE IF NOT EXISTS lock_edges (
    run_id TEXT NOT NULL,
    conflict_id TEXT NOT NULL,
    seq INTEGER,
    waiting_txn_id TEXT,
    holder_txn_id TEXT,
    barcode TEXT,
    op_id TEXT,
    requested_change TEXT,
    wait_start_seq INTEGER,
    granted_seq INTEGER,
    wait_end_seq INTEGER,
    wait_duration INTEGER,
    status TEXT,
    holder_acquired_seq INTEGER,
    holder_released_seq INTEGER,
    holder_hold_duration INTEGER,
    PRIMARY KEY (run_id, conflict_id)
);

CREATE TABLE IF NOT EXISTS lock_cycles (
    run_id TEXT NOT NULL,
    cycle_id TEXT NOT NULL,
    member_ids_json TEXT,
    path_json TEXT,
    edge_ids_json TEXT,
    barcodes_json TEXT,
    victim_txn_id TEXT,
    victim_score REAL,
    victim_score_breakdown_json TEXT,
    PRIMARY KEY (run_id, cycle_id)
);

CREATE TABLE IF NOT EXISTS wait_chains (
    run_id TEXT NOT NULL,
    chain_id TEXT NOT NULL,
    blocked_txn_id TEXT,
    path_json TEXT,
    edge_ids_json TEXT,
    barcodes_json TEXT,
    holders_json TEXT,
    first_holder_id TEXT,
    first_holder_barcode TEXT,
    root_holder_id TEXT,
    cycle_id TEXT,
    blocked_wait_duration INTEGER,
    chain_text TEXT,
    PRIMARY KEY (run_id, chain_id)
);

CREATE TABLE IF NOT EXISTS lock_decisions (
    run_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    txn_id TEXT,
    action TEXT,
    action_label TEXT,
    reason TEXT,
    basis_json TEXT,
    affected_barcodes_json TEXT,
    locked_barcodes_json TEXT,
    waiting_barcodes_json TEXT,
    PRIMARY KEY (run_id, decision_id)
);

CREATE TABLE IF NOT EXISTS reconciliations (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    snapshot_version INTEGER,
    snapshot_replay_match INTEGER,
    snapshot_mismatch_count INTEGER,
    snapshot_first_diff_position INTEGER,
    final_commit_order_baseline_match INTEGER,
    final_mismatch_count INTEGER,
    first_diff_position INTEGER,
    mismatches_json TEXT,
    PRIMARY KEY (run_id, request_id)
);

CREATE TABLE IF NOT EXISTS acceptance_checks (
    run_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    name TEXT,
    passed INTEGER NOT NULL,
    detail TEXT,
    PRIMARY KEY (run_id, check_id)
);
"""


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback) -> None:
        super().__exit__(exc_type, exc_value, traceback)
        self.close()


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA_SQL)
    return conn


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def save_diagnosis(db_path: str | Path, result: dict[str, Any]) -> str:
    run_id = result["meta"]["run_id"]
    checks = result.get("acceptance_checks", [])
    acceptance_passed = all(bool(check["passed"]) for check in checks)

    with connect(db_path) as conn:
        for table in (
            "acceptance_checks", "reconciliations", "lock_decisions", "wait_chains",
            "lock_cycles", "lock_edges", "lock_nodes", "visibility_details",
            "visible_rows", "read_requests", "snapshot_versions", "transactions",
            "runs",
        ):
            conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))

        conn.execute(
            """INSERT INTO runs
               (run_id, seed, batch_id, scenario_fingerprint, analysis_seq,
                event_count, read_request_count, decision_count, acceptance_passed, result_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, result["meta"]["seed"], result["meta"]["batch_id"],
                result["meta"]["scenario_fingerprint"], result["meta"]["analysis_seq"],
                result["meta"]["event_count"], result["meta"]["read_request_count"],
                result["lock_graph"]["decision_count"], int(acceptance_passed),
                json.dumps(result, ensure_ascii=False, sort_keys=False),
            ),
        )

        for txn in result["transaction_snapshot_table"]:
            conn.execute(
                """INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    run_id, txn["txn_id"], txn["begin_rank"], txn["begin_seq"],
                    txn["begin_snapshot_version"], txn["isolation"], txn["priority"],
                    txn["priority_rank"], txn["outcome"], txn["commit_seq"],
                    txn["commit_order"], txn["commit_snapshot_version"], txn["rollback_seq"],
                    txn["operation_count"], txn["lock_wait_count"],
                ),
            )

        for snapshot in result["snapshot_versions"]:
            conn.execute(
                "INSERT INTO snapshot_versions VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, snapshot["snapshot_version"], snapshot["logical_seq"],
                 snapshot["commit_order"], snapshot.get("txn_id"), snapshot["label"]),
            )

        for read in result["read_results"]:
            conn.execute(
                "INSERT INTO read_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, read["request_id"], read["seq"], read.get("session_id"),
                    read["batch_id"], read["isolation"], read["declared_snapshot_version"],
                    read["bound_snapshot_seq"], read["current_commit_watermark_at_request"],
                    int(read["snapshot_binding_ok"]), read["metric"], _dumps(read["summary"]),
                ),
            )
            for position, row in enumerate(read["visible_rows"], start=1):
                conn.execute(
                    "INSERT INTO visible_rows VALUES (?, ?, ?, ?, ?)",
                    (run_id, read["request_id"], row["barcode"], position, _dumps(row)),
                )
            for check in read["row_checks"]:
                conn.execute(
                """INSERT INTO visibility_details VALUES
                       (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        run_id, check["request_id"], check["barcode"],
                        check["candidate_version_id"], check.get("candidate_op_id"),
                        check["candidate_txn_id"], check["candidate_write_seq"],
                        check["candidate_change_type"], check.get("candidate_handover_status"),
                        check["candidate_state_at_read"], check["reason_code"],
                        check["reason_label"], int(check["visible"]), check["explanation"],
                        _dumps(check),
                    ),
                )

        lock = result["lock_graph"]
        for node in lock["nodes"]:
            conn.execute(
                "INSERT INTO lock_nodes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, node["txn_id"], node["priority"], node["priority_rank"],
                    node["outcome"], node["begin_seq"], int(node["is_blocked"]),
                    _dumps(node["active_held_barcodes"]), node["max_hold_duration"],
                ),
            )
        for edge in lock["edges"]:
            conn.execute(
                "INSERT INTO lock_edges VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, edge["conflict_id"], edge["seq"], edge["waiting_txn_id"],
                    edge["holder_txn_id"], edge["barcode"], edge.get("op_id"),
                    edge.get("requested_change"), edge["wait_start_seq"], edge.get("granted_seq"),
                    edge["wait_end_seq"], edge["wait_duration"], edge["status"],
                    edge.get("holder_acquired_seq"), edge.get("holder_released_seq"),
                    edge.get("holder_hold_duration"),
                ),
            )
        for cycle in lock["cycles"]:
            conn.execute(
                "INSERT INTO lock_cycles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, cycle["cycle_id"], _dumps(cycle["member_ids"]), _dumps(cycle["path"]),
                    _dumps(cycle["edge_ids"]), _dumps(cycle["barcodes"]),
                    cycle.get("victim_txn_id"), cycle.get("victim_score"),
                    _dumps(cycle.get("victim_score_breakdown")),
                ),
            )
        for chain in lock["wait_chains"]:
            conn.execute(
                "INSERT INTO wait_chains VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, chain["chain_id"], chain["blocked_txn_id"], _dumps(chain["path"]),
                    _dumps(chain["edge_ids"]), _dumps(chain["barcodes"]), _dumps(chain["holders"]),
                    chain.get("first_holder_id"), chain.get("first_holder_barcode"),
                    chain.get("root_holder_id"), chain.get("cycle_id"),
                    chain["blocked_wait_duration"], chain["chain_text"],
                ),
            )
        for decision in lock["decisions"]:
            conn.execute(
                "INSERT INTO lock_decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, decision["decision_id"], decision["txn_id"], decision["action"],
                    decision["action_label"], decision["reason"], _dumps(decision["basis"]),
                    _dumps(decision["affected_barcodes"]), _dumps(decision["locked_barcodes"]),
                    _dumps(decision["waiting_barcodes"]),
                ),
            )

        for item in result["reconciliations"]:
            conn.execute(
                "INSERT INTO reconciliations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, item["request_id"], item["snapshot_version"],
                    int(item["snapshot_replay_match"]), item["snapshot_mismatch_count"],
                    item["snapshot_first_diff_position"],
                    int(item["final_commit_order_baseline_match"]),
                    item["final_mismatch_count"], item["first_diff_position"],
                    _dumps(item["mismatches"]),
                ),
            )

        for check in checks:
            conn.execute(
                "INSERT INTO acceptance_checks VALUES (?, ?, ?, ?, ?)",
                (run_id, check["id"], check["name"], int(check["passed"]), check["detail"]),
            )

    return run_id


def list_runs(db_path: str | Path) -> list[dict[str, Any]]:
    path = Path(db_path)
    if not path.exists():
        return []
    with connect(path) as conn:
        rows = conn.execute(
            """SELECT run_id, seed, batch_id, analysis_seq, event_count,
                      read_request_count, decision_count, acceptance_passed, rowid AS insert_rowid
               FROM runs ORDER BY rowid DESC"""
        ).fetchall()
    return [dict(row) for row in rows]


def load_run(db_path: str | Path, run_id: str | None = None) -> dict[str, Any] | None:
    path = Path(db_path)
    if not path.exists():
        return None
    with connect(path) as conn:
        if run_id is None:
            row = conn.execute("SELECT result_json FROM runs ORDER BY rowid DESC LIMIT 1").fetchone()
        else:
            row = conn.execute("SELECT result_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    return json.loads(row["result_json"])


def load_latest_run(db_path: str | Path) -> dict[str, Any] | None:
    return load_run(db_path)


def verify_relational_roundtrip(db_path: str | Path, result: dict[str, Any]) -> dict[str, Any]:
    run_id = result["meta"]["run_id"]
    mismatches: list[dict[str, Any]] = []
    path = Path(db_path)
    if not path.exists():
        return {"ok": False, "mismatches": [{"table": "database", "detail": "database missing"}]}

    with connect(path) as conn:
        decision_rows = conn.execute(
            "SELECT decision_id, txn_id, action, action_label, reason, basis_json, "
            "affected_barcodes_json, locked_barcodes_json, waiting_barcodes_json "
            "FROM lock_decisions WHERE run_id=? ORDER BY decision_id",
            (run_id,),
        ).fetchall()
        detail_count = conn.execute(
            "SELECT COUNT(*) AS count FROM visibility_details WHERE run_id=?", (run_id,)
        ).fetchone()["count"]
        chain_count = conn.execute(
            "SELECT COUNT(*) AS count FROM wait_chains WHERE run_id=?", (run_id,)
        ).fetchone()["count"]
        check_rows = conn.execute(
            "SELECT check_id, passed FROM acceptance_checks WHERE run_id=? ORDER BY check_id",
            (run_id,),
        ).fetchall()

    expected_decisions = sorted(result["lock_graph"]["decisions"], key=lambda item: item["decision_id"])
    if len(decision_rows) != len(expected_decisions):
        mismatches.append({"table": "lock_decisions", "detail": "row count differs"})
    for stored, expected in zip(decision_rows, expected_decisions):
        comparisons = {
            "decision_id": stored["decision_id"] == expected["decision_id"],
            "txn_id": stored["txn_id"] == expected["txn_id"],
            "action": stored["action"] == expected["action"],
            "action_label": stored["action_label"] == expected["action_label"],
            "reason": stored["reason"] == expected["reason"],
            "basis": json.loads(stored["basis_json"]) == expected["basis"],
            "affected": json.loads(stored["affected_barcodes_json"]) == expected["affected_barcodes"],
            "locked": json.loads(stored["locked_barcodes_json"]) == expected["locked_barcodes"],
            "waiting": json.loads(stored["waiting_barcodes_json"]) == expected["waiting_barcodes"],
        }
        failed = [key for key, ok in comparisons.items() if not ok]
        if failed:
            mismatches.append({"table": "lock_decisions", "decision_id": expected["decision_id"], "fields": failed})

    expected_detail_count = sum(len(read["row_checks"]) for read in result["read_results"])
    if detail_count != expected_detail_count:
        mismatches.append({"table": "visibility_details", "detail": f"{detail_count}!={expected_detail_count}"})
    expected_chain_count = len(result["lock_graph"]["wait_chains"])
    if chain_count != expected_chain_count:
        mismatches.append({"table": "wait_chains", "detail": f"{chain_count}!={expected_chain_count}"})
    if [dict(row) for row in check_rows] != [
        {"check_id": check["id"], "passed": int(check["passed"])}
        for check in sorted(result["acceptance_checks"], key=lambda item: item["id"])
    ]:
        mismatches.append({"table": "acceptance_checks", "detail": "check status differs"})

    reloaded = load_run(path, run_id)
    if reloaded is None or canonical_json(reloaded) != canonical_json(result):
        mismatches.append({"table": "runs.result_json", "detail": "full result JSON round-trip differs"})

    return {
        "ok": not mismatches,
        "run_id": run_id,
        "decision_count": len(decision_rows),
        "visibility_detail_count": detail_count,
        "chain_count": chain_count,
        "acceptance_check_count": len(check_rows),
        "mismatches": mismatches,
    }
