import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audit import audit_from_database
from .reconcile import collect_reconciliation_mismatches
from .tasks import TaskManifest


def _mismatch(
    check_name: str,
    request_id: str | None,
    expected: Any,
    actual: Any,
    detail: str,
) -> dict[str, Any]:
    return {
        "check_name": check_name,
        "request_id": request_id,
        "expected": expected,
        "actual": actual,
        "detail": detail,
    }


def compare_independent_audit(conn: sqlite3.Connection, audit_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    decisions = {
        row["request_id"]: dict(row)
        for row in conn.execute("SELECT * FROM request_decisions").fetchall()
    }
    mismatches: list[dict[str, Any]] = []

    for audit in audit_rows:
        request_id = audit["request_id"]
        decision = decisions.get(request_id)
        if decision is None:
            mismatches.append(
                _mismatch(
                    "independent_idempotency", request_id, audit["expected_idem_result"], None,
                    "SQLite 中缺少内核裁决记录",
                )
            )
            continue

        kernel_result = "duplicate" if int(decision["idem_hit"]) == 1 else "new"
        if kernel_result != audit["expected_idem_result"] or decision["idem_check"] != audit["expected_idem_result"]:
            mismatches.append(
                _mismatch(
                    "independent_idempotency",
                    request_id,
                    audit["expected_idem_result"],
                    {"idem_hit": decision["idem_hit"], "idem_check": decision["idem_check"]},
                    "独立回执集合核算与内核幂等判定不一致",
                )
            )

        if audit["expected_idem_result"] == "duplicate":
            if decision["decision"] != "DUPLICATE_BLOCKED":
                mismatches.append(
                    _mismatch(
                        "duplicate_final_decision",
                        request_id,
                        "DUPLICATE_BLOCKED",
                        decision["decision"],
                        "独立核算判定重复，但内核未输出重复拦截",
                    )
                )
            if decision["first_receipt_no"] != audit["first_receipt_no"]:
                mismatches.append(
                    _mismatch(
                        "duplicate_first_receipt",
                        request_id,
                        audit["first_receipt_no"],
                        decision["first_receipt_no"],
                        "重复拦截附带的首次执行回执编号不一致",
                    )
                )
        elif decision["decision"] == "DUPLICATE_BLOCKED":
            mismatches.append(
                _mismatch(
                    "false_duplicate_block",
                    request_id,
                    "not_duplicate",
                    decision["decision"],
                    "独立核算未发现此前成功回执，但内核判为重复",
                )
            )

    for request_id in decisions:
        if not any(row["request_id"] == request_id for row in audit_rows):
            mismatches.append(
                _mismatch(
                    "audit_coverage", request_id, "audit_row", None,
                    "独立核算器未覆盖该内核请求",
                )
            )

    return mismatches


def _truth_records_from_events(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    truth: dict[str, dict[str, Any]] = {}
    for event in events:
        if event.get("type") == "request" and isinstance(event.get("expected"), dict):
            truth[str(event["request_id"])] = event["expected"]
    return truth


def load_truth_file(path: str | Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    target = Path(path)
    if not target.is_file():
        return {}
    truth: dict[str, dict[str, Any]] = {}
    for line in target.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        request_id = str(row.get("request_id", ""))
        expected = row.get("expected", row)
        if request_id:
            truth[request_id] = expected
    return truth


def compare_generator_truth(
    conn: sqlite3.Connection,
    events: list[dict[str, Any]],
    truth_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    truth = _truth_records_from_events(events)
    truth.update(load_truth_file(truth_path))
    decisions = {
        row["request_id"]: dict(row)
        for row in conn.execute("SELECT * FROM request_decisions").fetchall()
    }
    mismatches: list[dict[str, Any]] = []

    for request_id, expected in sorted(truth.items()):
        decision = decisions.get(request_id)
        if decision is None:
            mismatches.append(
                _mismatch("generator_truth", request_id, expected, None, "真值请求缺少内核裁决")
            )
            continue

        expected_decision = expected.get("expected_decision") or expected.get("decision")
        if expected_decision and decision["decision"] != expected_decision:
            mismatches.append(
                _mismatch(
                    "generator_truth_decision",
                    request_id,
                    expected_decision,
                    decision["decision"],
                    "生成器内嵌真值的最终裁决与内核不一致",
                )
            )

        expected_idem = expected.get("expected_idem_result") or expected.get("idem_result")
        if expected_idem and decision["idem_check"] != expected_idem:
            mismatches.append(
                _mismatch(
                    "generator_truth_idempotency",
                    request_id,
                    expected_idem,
                    decision["idem_check"],
                    "生成器真值幂等判定与内核不一致",
                )
            )

        for column in ("switch_window_start", "switch_window_end", "winner_request_id", "winner_node_id"):
            if column in expected and expected[column] is not None and decision[column] != expected[column]:
                mismatches.append(
                    _mismatch(
                        "generator_truth_switch",
                        request_id,
                        {column: expected[column]},
                        {column: decision[column]},
                        "切换窗口仲裁字段与生成器真值不一致",
                    )
                )

        expected_reason = expected.get("expected_reason_code") or expected.get("reason_code")
        if expected_reason and decision["decision_reason_code"] != expected_reason:
            mismatches.append(
                _mismatch(
                    "generator_truth_reason",
                    request_id,
                    expected_reason,
                    decision["decision_reason_code"],
                    "拒绝原因码与生成器内嵌真值不一致",
                )
            )

        expected_exec_status = expected.get("expected_exec_status")
        if expected_exec_status and decision["exec_status"] != expected_exec_status:
            mismatches.append(
                _mismatch(
                    "generator_truth_exec_status",
                    request_id,
                    expected_exec_status,
                    decision["exec_status"],
                    "请求执行状态与生成器真值不一致",
                )
            )

    return mismatches


def save_verification_report(
    conn: sqlite3.Connection,
    command: str,
    independent_mismatches: list[dict[str, Any]],
    truth_mismatches: list[dict[str, Any]],
    reconciliation_mismatches: list[dict[str, Any]],
) -> dict[str, Any]:
    all_mismatches = independent_mismatches + truth_mismatches + reconciliation_mismatches
    created_at = datetime.now(timezone.utc).isoformat()
    cursor = conn.execute(
        """
        INSERT INTO verification_runs(command, created_at, status, independent_mismatch_count,
                                     truth_mismatch_count, detail_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            command,
            created_at,
            "PASS" if not all_mismatches else "FAIL",
            len(independent_mismatches),
            len(truth_mismatches),
            json.dumps(
                {
                    "independent": independent_mismatches,
                    "generator_truth": truth_mismatches,
                    "reconciliation": reconciliation_mismatches,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
        ),
    )
    run_id = cursor.lastrowid
    conn.executemany(
        """
        INSERT INTO verification_mismatches(run_id, check_name, request_id, expected_json,
                                             actual_json, detail)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                run_id,
                item["check_name"],
                item.get("request_id"),
                json.dumps(item.get("expected"), ensure_ascii=False, sort_keys=True),
                json.dumps(item.get("actual"), ensure_ascii=False, sort_keys=True),
                item["detail"],
            )
            for item in all_mismatches
        ],
    )
    conn.commit()
    return {
        "run_id": run_id,
        "status": "PASS" if not all_mismatches else "FAIL",
        "independent_mismatch_count": len(independent_mismatches),
        "truth_mismatch_count": len(truth_mismatches),
        "reconciliation_mismatch_count": len(reconciliation_mismatches),
        "mismatches": all_mismatches,
    }


def write_mismatch_file(path: str | Path | None, report: dict[str, Any]) -> Path | None:
    if path is None:
        return None
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "\n".join(
            json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            for item in report["mismatches"]
        )
        + ("\n" if report["mismatches"] else ""),
        encoding="utf-8",
    )
    return target


def verify_database(
    conn: sqlite3.Connection,
    events: list[dict[str, Any]],
    manifest: TaskManifest,
    command: str = "verify",
    truth_path: str | Path | None = None,
    mismatch_path: str | Path | None = None,
) -> dict[str, Any]:
    audit_rows = audit_from_database(conn)
    independent_mismatches = compare_independent_audit(conn, audit_rows)
    truth_mismatches = compare_generator_truth(conn, events, truth_path)
    reconciliation_mismatches = collect_reconciliation_mismatches(conn)
    report = save_verification_report(
        conn,
        command,
        independent_mismatches,
        truth_mismatches,
        reconciliation_mismatches,
    )
    report["audit_rows"] = audit_rows
    report["mismatch_file"] = str(write_mismatch_file(mismatch_path, report)) if mismatch_path else None
    return report


def verify_database_from_events_only(
    conn: sqlite3.Connection,
    events: list[dict[str, Any]],
    manifest: TaskManifest,
    truth_path: str | Path | None = None,
    mismatch_path: str | Path | None = None,
) -> dict[str, Any]:
    audit_rows = audit_from_database(conn)
    independent_mismatches = compare_independent_audit(conn, audit_rows)
    truth_mismatches = compare_generator_truth(conn, events, truth_path)
    reconciliation_mismatches = collect_reconciliation_mismatches(conn)
    report = save_verification_report(
        conn,
        "verify-db-audit",
        independent_mismatches,
        truth_mismatches,
        reconciliation_mismatches,
    )
    report["audit_rows"] = audit_rows
    report["mismatch_file"] = str(write_mismatch_file(mismatch_path, report)) if mismatch_path else None
    return report
