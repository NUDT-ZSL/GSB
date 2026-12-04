"""从事务日志重放恢复：部分提交检出、逐项修复与未完成动作续跑。"""

from __future__ import annotations

import json

from .audit import audit_publish_sequences, renumber_published
from .kernel import utc_now
from .models import (
    PARTIAL_EVENT_ONLY,
    PARTIAL_STAGING_RESIDUAL,
    PARTIAL_STATE_ONLY,
    REPAIR_CLEAR_STAGING,
    REPAIR_RENUMBER,
    REPAIR_REPUBLISH_EVENT,
    REPAIR_ROLLBACK_STATE,
    STAGE_RECOVER,
    VERDICT_COMMITTED,
    VERDICT_ROLLED_BACK,
)


def _record_partial(conn, action_id: str, kind: str, evidence: dict,
                    repair_action: str, detail: dict) -> None:
    conn.execute(
        "INSERT INTO partial_findings(action_id, kind, evidence,"
        " repair_action, detail, detected_at) VALUES (?, ?, ?, ?, ?, ?)",
        (action_id, kind,
         json.dumps(evidence, ensure_ascii=False, sort_keys=True),
         repair_action,
         json.dumps(detail, ensure_ascii=False, sort_keys=True),
         utc_now()))


def repair_state_only(conn, action_id: str, evidence: dict) -> dict:
    """状态已提交而事件未发布：依据状态提交记录补发交接事件。"""
    state_rows = conn.execute(
        "SELECT * FROM state_commits WHERE action_id=? ORDER BY event_index",
        (action_id,)).fetchall()
    with conn:
        for row in state_rows:
            conn.execute(
                "INSERT INTO events(action_id, publish_seq, event_index,"
                " event_type, barcode, from_container, to_container,"
                " target_state, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (action_id, None, row["event_index"],
                 "SAMPLE_TRANSFER" if row["barcode"]
                 else "CONTAINER_STATE_CHANGE",
                 row["barcode"], row["from_container"], row["to_container"],
                 row["target_state"], "PUBLISHED"))
        conn.execute("DELETE FROM staging WHERE action_id=?", (action_id,))
        sequences = renumber_published(conn, action_id)
        conn.execute(
            "INSERT INTO txn_log(action_id, phase, outcome, detail,"
            " created_at) VALUES (?, ?, ?, ?, ?)",
            (action_id, STAGE_RECOVER, "REPAIR_REPUBLISH",
             json.dumps({"republished_events": len(state_rows),
                         "renumbered_sequences": sequences},
                        ensure_ascii=False, sort_keys=True), utc_now()))
        conn.execute(
            "INSERT INTO action_status(action_id, verdict, reason,"
            " finalized, updated_at) VALUES (?, ?, ?, 1, ?)"
            " ON CONFLICT(action_id) DO UPDATE SET verdict=excluded.verdict,"
            " reason=excluded.reason, finalized=1,"
            " updated_at=excluded.updated_at",
            (action_id, VERDICT_COMMITTED,
             "恢复：补发缺失交接事件后状态与事件一致", utc_now()))
    _record_partial(conn, action_id, PARTIAL_STATE_ONLY, evidence,
                    REPAIR_REPUBLISH_EVENT,
                    {"republished_events": len(state_rows),
                     "final_verdict": VERDICT_COMMITTED})
    return {"action_id": action_id, "repair": REPAIR_REPUBLISH_EVENT,
            "events": len(state_rows), "sequences": sequences}


def repair_event_only(conn, action_id: str, evidence: dict) -> dict:
    """事件已发布而状态未提交：回退该提交，悬空事件作废并清理暂存。"""
    events = conn.execute(
        "SELECT * FROM events WHERE action_id=? AND status='PUBLISHED'"
        " ORDER BY event_index", (action_id,)).fetchall()
    with conn:
        for row in events:
            conn.execute(
                "UPDATE events SET status='VOIDED', publish_seq=NULL"
                " WHERE id=?", (row["id"],))
        conn.execute("DELETE FROM staging WHERE action_id=?", (action_id,))
        conn.execute(
            "INSERT INTO txn_log(action_id, phase, outcome, detail,"
            " created_at) VALUES (?, ?, ?, ?, ?)",
            (action_id, STAGE_RECOVER, "REPAIR_ROLLBACK",
             json.dumps({"voided_events": len(events)},
                        ensure_ascii=False, sort_keys=True), utc_now()))
        conn.execute(
            "INSERT INTO action_status(action_id, verdict, reason,"
            " finalized, updated_at) VALUES (?, ?, ?, 1, ?)"
            " ON CONFLICT(action_id) DO UPDATE SET verdict=excluded.verdict,"
            " reason=excluded.reason, finalized=1,"
            " updated_at=excluded.updated_at",
            (action_id, VERDICT_ROLLED_BACK,
             "恢复：状态未提交，回退悬空交接事件", utc_now()))
    _record_partial(conn, action_id, PARTIAL_EVENT_ONLY, evidence,
                    REPAIR_ROLLBACK_STATE,
                    {"voided_events": len(events),
                     "final_verdict": VERDICT_ROLLED_BACK})
    return {"action_id": action_id, "repair": REPAIR_ROLLBACK_STATE,
            "voided_events": len(events)}


def clear_staging_residual(conn, action_id: str, evidence: dict) -> dict:
    """暂存阶段中断：清理半成品暂存，动作回滚后由主流程重新暂存。"""
    with conn:
        conn.execute("DELETE FROM staging WHERE action_id=?", (action_id,))
        conn.execute(
            "INSERT INTO txn_log(action_id, phase, outcome, detail,"
            " created_at) VALUES (?, ?, ?, ?, ?)",
            (action_id, STAGE_RECOVER, "CLEAR_STAGING",
             json.dumps(evidence, ensure_ascii=False, sort_keys=True),
             utc_now()))
    _record_partial(conn, action_id, PARTIAL_STAGING_RESIDUAL, evidence,
                    REPAIR_CLEAR_STAGING,
                    {"cleared_rows": evidence.get("staging_rows", 0)})
    return {"action_id": action_id, "repair": REPAIR_CLEAR_STAGING}


def recover(conn) -> dict:
    """启动恢复：先记录修复前检出，再逐项修复并重算裁决。"""
    from .audit import scan_partial

    before = scan_partial(conn)
    repairs: list[dict] = []
    resume_actions: list[str] = []
    for item in before:
        action_id = item["action_id"]
        evidence = {k: v for k, v in item.items() if k != "kind"}
        if item["kind"] == PARTIAL_STATE_ONLY:
            repairs.append(repair_state_only(conn, action_id, evidence))
        elif item["kind"] == PARTIAL_EVENT_ONLY:
            repairs.append(repair_event_only(conn, action_id, evidence))
        elif item["kind"] == PARTIAL_STAGING_RESIDUAL:
            repairs.append(clear_staging_residual(conn, action_id, evidence))
            resume_actions.append(action_id)

    # 先审计当前事件流，再对所有 OPEN 的跳号/重号动作统一重排
    audit_publish_sequences(conn)
    open_seq = conn.execute(
        "SELECT DISTINCT action_id FROM audit_findings WHERE status='OPEN'"
        " AND kind IN ('GAP','DUP') ORDER BY action_id").fetchall()
    renumbered: dict[str, list[int]] = {}
    for row in open_seq:
        action_id = row["action_id"]
        sequences = renumber_published(conn, action_id)
        renumbered[action_id] = sequences
        with conn:
            conn.execute(
                "INSERT INTO txn_log(action_id, phase, outcome, detail,"
                " created_at) VALUES (?, ?, ?, ?, ?)",
                (action_id, STAGE_RECOVER, REPAIR_RENUMBER,
                 json.dumps({"sequences": sequences},
                            ensure_ascii=False, sort_keys=True), utc_now()))

    audit_publish_sequences(conn)
    remaining = scan_partial(conn)
    return {
        "partial_before_repair": before,
        "repairs": repairs,
        "resume_actions": resume_actions,
        "renumbered": renumbered,
        "partial_after_repair": remaining,
    }

