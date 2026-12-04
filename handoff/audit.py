"""发布序号审计、重排与部分提交检出。"""

from __future__ import annotations

from .kernel import utc_now
from .models import STAGE_EVENT_PUBLISH


def record_finding(conn, action_id: str, stage: str, kind: str,
                   detail: dict | str, status: str = "OPEN") -> None:
    import json
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, sort_keys=True)
    closed = conn.execute(
        "SELECT 1 FROM audit_findings WHERE action_id=? AND kind=?"
        " AND status='CLOSED' LIMIT 1",
        (action_id, kind)).fetchone()
    if closed and status == "OPEN":
        # 该异常已在恢复阶段修复并关闭，不再重复打开
        return
    exists = conn.execute(
        "SELECT 1 FROM audit_findings WHERE action_id=? AND kind=?"
        " AND detail=? AND status=?",
        (action_id, kind, detail, status)).fetchone()
    if exists:
        return
    conn.execute(
        "INSERT INTO audit_findings(action_id, stage, kind, detail, status,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (action_id, stage, kind, detail, status, utc_now()))


def audit_publish_sequences(conn) -> list[dict]:
    """核对每个动作内发布序号的连续性、重号与事件/状态提交一一对应。"""
    findings: list[dict] = []
    action_ids = [row["action_id"] for row in conn.execute(
        "SELECT DISTINCT action_id FROM events WHERE status='PUBLISHED'"
        " ORDER BY action_id")]
    for action_id in action_ids:
        events = conn.execute(
            "SELECT * FROM events WHERE action_id=? AND status='PUBLISHED'"
            " ORDER BY publish_seq, id", (action_id,)).fetchall()
        sequences = [row["publish_seq"] for row in events]

        # 跳号 / 重号
        if sequences:
            expected = list(range(1, len(sequences) + 1))
            actual_sorted = sorted(sequences)
            if len(set(sequences)) != len(sequences):
                dups = sorted({seq for seq in sequences
                               if sequences.count(seq) > 1})
                detail = {"action_id": action_id,
                          "stage": STAGE_EVENT_PUBLISH,
                          "sequences": sequences, "duplicate": dups}
                record_finding(conn, action_id, STAGE_EVENT_PUBLISH,
                               "DUP", detail)
                findings.append({"kind": "DUP", **detail})
            if actual_sorted != expected:
                detail = {"action_id": action_id,
                          "stage": STAGE_EVENT_PUBLISH,
                          "expected": expected, "actual": sequences}
                record_finding(conn, action_id, STAGE_EVENT_PUBLISH,
                               "GAP", detail)
                findings.append({"kind": "GAP", **detail})

        # 事件 -> 状态提交必须一一对应（按动作 + event_index）
        state_indexes = {
            row["event_index"] for row in conn.execute(
                "SELECT event_index FROM state_commits WHERE action_id=?",
                (action_id,))}
        event_indexes = {row["event_index"] for row in events}
        orphan_events = sorted(event_indexes - state_indexes)
        if orphan_events:
            detail = {"action_id": action_id, "stage": STAGE_EVENT_PUBLISH,
                      "event_indexes_without_state_commit": orphan_events}
            record_finding(conn, action_id, STAGE_EVENT_PUBLISH,
                           "ORPHAN_EVENT", detail)
            findings.append({"kind": "ORPHAN_EVENT", **detail})
        orphan_states = sorted(state_indexes - event_indexes)
        if orphan_states:
            detail = {"action_id": action_id, "stage": STAGE_EVENT_PUBLISH,
                      "state_commit_indexes_without_event": orphan_states}
            record_finding(conn, action_id, STAGE_EVENT_PUBLISH,
                           "ORPHAN_STATE", detail)
            findings.append({"kind": "ORPHAN_STATE", **detail})
    return findings


def renumber_published(conn, action_id: str) -> list[int]:
    """按动作内事件顺序重排连续发布序号，消除跳号与重号。"""
    rows = conn.execute(
        "SELECT id FROM events WHERE action_id=? AND status='PUBLISHED'"
        " ORDER BY event_index, id", (action_id,)).fetchall()
    new_sequences: list[int] = []
    for offset, row in enumerate(rows, start=1):
        conn.execute("UPDATE events SET publish_seq=? WHERE id=?",
                     (offset, row["id"]))
        new_sequences.append(offset)
    conn.execute(
        "UPDATE audit_findings SET status='CLOSED' WHERE action_id=?"
        " AND kind IN ('GAP','DUP')", (action_id,))
    return new_sequences


def scan_partial(conn) -> list[dict]:
    """扫描暂存区残留与已发布事件，检出两类部分提交。"""
    results: list[dict] = []
    action_ids = sorted({
        row["action_id"] for row in conn.execute(
            "SELECT DISTINCT action_id FROM staging"
            " UNION SELECT DISTINCT action_id FROM state_commits"
            " UNION SELECT DISTINCT action_id FROM events")})
    for action_id in action_ids:
        staging_count = conn.execute(
            "SELECT COUNT(*) AS n FROM staging WHERE action_id=?",
            (action_id,)).fetchone()["n"]
        state_count = conn.execute(
            "SELECT COUNT(*) AS n FROM state_commits WHERE action_id=?",
            (action_id,)).fetchone()["n"]
        event_count = conn.execute(
            "SELECT COUNT(*) AS n FROM events WHERE action_id=?"
            " AND status='PUBLISHED'", (action_id,)).fetchone()["n"]
        if state_count and not event_count:
            results.append({
                "action_id": action_id,
                "kind": "STATE_ONLY",
                "state_commits": state_count,
                "events": event_count,
                "staging_rows": staging_count,
            })
        elif event_count and not state_count:
            results.append({
                "action_id": action_id,
                "kind": "EVENT_ONLY",
                "state_commits": state_count,
                "events": event_count,
                "staging_rows": staging_count,
            })
        elif staging_count and not state_count and not event_count:
            results.append({
                "action_id": action_id,
                "kind": "STAGING_RESIDUAL",
                "state_commits": 0,
                "events": 0,
                "staging_rows": staging_count,
            })
    return results

