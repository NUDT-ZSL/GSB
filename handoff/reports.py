"""逐动作裁决账目、部分提交清单、序号审计与恢复后交接总账。"""

from __future__ import annotations

import json
import os

from .audit import audit_publish_sequences, renumber_published, scan_partial
from .kernel import utc_now
from .models import BuiltAction


def action_ledger(conn, actions: list[BuiltAction]) -> list[dict]:
    """逐动作裁决账目，可逐条核对声明、去重、依据与裁决。"""
    result: list[dict] = []
    for action in actions:
        status = conn.execute(
            "SELECT * FROM action_status WHERE action_id=?",
            (action.action_id,)).fetchone()
        staged = conn.execute(
            "SELECT * FROM staging WHERE action_id=? ORDER BY event_index",
            (action.action_id,)).fetchall()
        state_commits = conn.execute(
            "SELECT * FROM state_commits WHERE action_id=?"
            " ORDER BY event_index", (action.action_id,)).fetchall()
        events = conn.execute(
            "SELECT * FROM events WHERE action_id=? ORDER BY event_index, id",
            (action.action_id,)).fetchall()
        logs = conn.execute(
            "SELECT phase, outcome, detail, created_at FROM txn_log"
            " WHERE action_id=? ORDER BY id",
            (action.action_id,)).fetchall()
        result.append({
            "action_id": action.action_id,
            "valid": action.valid,
            "invalid_reason": action.invalid_reason,
            "participant_containers": action.participant_containers,
            "declarations": [
                {
                    "seq": d.seq,
                    "container_id": d.container_id,
                    "target_state": d.target_state,
                    "barcode": d.barcode,
                    "from_container": d.from_container,
                    "to_container": d.to_container,
                    "event_type": d.event_type,
                    "dropped": d.dropped,
                    "drop_reason": d.drop_reason,
                }
                for d in action.declarations
            ],
            "verdict": status["verdict"] if status else "UNFINISHED",
            "reason": status["reason"] if status else None,
            "staging_residual": len(staged),
            "state_commit_count": len(state_commits),
            "published_event_count": sum(
                1 for e in events if e["status"] == "PUBLISHED"),
            "voided_event_count": sum(
                1 for e in events if e["status"] == "VOIDED"),
            "events": [dict(e) for e in events],
            "txn_trace": [dict(row) for row in logs],
        })
    return result


def sample_positions(conn) -> list[dict]:
    """重算每个样本的当前位置与来源动作编号。"""
    rows = conn.execute(
        "SELECT s.barcode, s.container_id, s.initial_container_id,"
        " sc.action_id AS source_action"
        " FROM samples s LEFT JOIN ("
        "  SELECT barcode, action_id FROM state_commits"
        "  WHERE barcode IS NOT NULL"
        "  GROUP BY barcode HAVING MAX(id)"
        " ) sc ON sc.barcode = s.barcode"
        " ORDER BY s.barcode").fetchall()
    positions = []
    for row in rows:
        positions.append({
            "barcode": row["barcode"],
            "current_container": row["container_id"],
            "initial_container": row["initial_container_id"],
            "source_action": row["source_action"],
            "position_basis": (
                f"由提交动作 {row['source_action']} 确定"
                if row["source_action"]
                else "样本从未发生有效交接，位置为初始容器"),
        })
    return positions


def sample_history(conn, barcode: str) -> dict:
    """单个样本途经的交接动作序列，供交接争议核对。"""
    current = conn.execute(
        "SELECT * FROM samples WHERE barcode=?", (barcode,)).fetchone()
    if current is None:
        raise KeyError(f"样本条码 {barcode} 不存在")
    path = [dict(row) for row in conn.execute(
        "SELECT action_id, from_container, to_container, target_state"
        " FROM state_commits WHERE barcode=? ORDER BY id", (barcode,))]
    return {
        "barcode": barcode,
        "current_container": current["container_id"],
        "initial_container": current["initial_container_id"],
        "source_action": path[-1]["action_id"] if path else None,
        "handoff_path": path,
    }


def master_ledger(conn, actions: list[BuiltAction]) -> dict:
    """恢复后交接总账，并与逐动作账目做加总一致性核对。"""
    containers = [dict(row) for row in conn.execute(
        "SELECT container_id, state, initial_state FROM containers"
        " ORDER BY container_id")]
    samples = [dict(row) for row in conn.execute(
        "SELECT barcode, container_id, initial_container_id FROM samples"
        " ORDER BY barcode")]
    verdicts = [dict(row) for row in conn.execute(
        "SELECT verdict, COUNT(*) AS n FROM action_status"
        " GROUP BY verdict ORDER BY verdict")]
    verdict_counts = {row["verdict"]: row["n"] for row in verdicts}
    state_total = conn.execute(
        "SELECT COUNT(*) AS n FROM state_commits").fetchone()["n"]
    event_total = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE status='PUBLISHED'"
    ).fetchone()["n"]
    partial_open = scan_partial(conn)
    positions = sample_positions(conn)
    checks = {
        "state_commit_event_pairing": state_total == event_total,
        "no_open_partial_commit": len(partial_open) == 0,
        "action_total_matches": (
            sum(verdict_counts.values()) == len(actions)),
        "sample_total_conserved": len(samples) == len(positions),
        "all_samples_in_known_container": all(
            any(c["container_id"] == p["current_container"]
                for c in containers) for p in positions),
    }
    return {
        "generated_at": utc_now(),
        "containers": containers,
        "sample_positions": positions,
        "verdict_summary": verdict_counts,
        "state_commit_total": state_total,
        "published_event_total": event_total,
        "partial_commit_open": partial_open,
        "consistency_checks": checks,
        "consistent": all(checks.values()),
    }


def build_all_reports(conn, actions: list[BuiltAction],
                      recovery_summary: dict) -> dict[str, dict]:
    # 兜底：任何入口结束前，所有跳号/重号都必须重排闭环
    open_seq = [row["action_id"] for row in conn.execute(
        "SELECT DISTINCT action_id FROM audit_findings WHERE status='OPEN'"
        " AND kind IN ('GAP','DUP') ORDER BY action_id")]
    for action_id in open_seq:
        renumber_published(conn, action_id)
    conn.commit()
    audit_publish_sequences(conn)
    historical_repairs = [dict(row) for row in conn.execute(
        "SELECT * FROM partial_findings ORDER BY id")]
    historical_renumber = [dict(row) for row in conn.execute(
        "SELECT action_id, detail FROM txn_log"
        " WHERE outcome='RENUMBER_SEQUENCE' ORDER BY id")]
    partial = [dict(row) for row in conn.execute(
        "SELECT * FROM partial_findings ORDER BY id")]
    audits = [dict(row) for row in conn.execute(
        "SELECT * FROM audit_findings ORDER BY id")]
    reports = {
        "action_ledger": {
            "generated_at": utc_now(),
            "actions": action_ledger(conn, actions),
        },
        "partial_commits": {
            "generated_at": utc_now(),
            "findings": partial,
            "open_after_repair": scan_partial(conn),
        },
        "sequence_audit": {
            "generated_at": utc_now(),
            "findings": audits,
        },
        "recovery": {
            "generated_at": utc_now(),
            "historical_repairs": historical_repairs,
            "historical_renumber": historical_renumber,
            **recovery_summary,
        },
        "master_ledger": master_ledger(conn, actions),
    }
    return reports


def write_reports(report_dir: str, reports: dict[str, dict]) -> dict[str, str]:
    os.makedirs(report_dir, exist_ok=True)
    paths = {}
    for name, doc in reports.items():
        path = os.path.join(report_dir, f"{name}.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(doc, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        paths[name] = path
    return paths

