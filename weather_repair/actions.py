"""修复动作的持久化应用、日志尾追加与中断预算。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .db import Database
from .util import utc_now


class ActionPaused(Exception):
    """达到本次运行的动作提交预算，保留 running 阶段供下次续算。"""


@dataclass
class ActionBudget:
    remaining: int | None = None

    def consume(self) -> None:
        if self.remaining is None:
            return
        if self.remaining <= 0:
            raise ActionPaused("动作提交预算已耗尽")
        self.remaining -= 1


def action_count(db: Database, phase: str, status: str | None = None) -> int:
    if status is None:
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM repair_actions WHERE phase=?", (phase,)
        )
    else:
        row = db.query_one(
            "SELECT COUNT(*) AS c FROM repair_actions WHERE phase=? AND status=?",
            (phase, status),
        )
    return int(row["c"]) if row else 0


def apply_pending_actions(
    db: Database, phase: str, budget: ActionBudget
) -> dict[str, int]:
    applied_now = 0
    already_applied = 0
    while True:
        row = db.query_one(
            "SELECT * FROM repair_actions WHERE phase=? AND status='planned' "
            "ORDER BY action_id LIMIT 1",
            (phase,),
        )
        if row is None:
            break
        if budget.remaining is not None and budget.remaining <= 0:
            raise ActionPaused(f"阶段 {phase} 仍有未提交动作")
        action = dict(row)
        now = utc_now()
        with db.transaction() as connection:
            current = connection.execute(
                "SELECT * FROM repair_actions WHERE action_id=? AND status='planned'",
                (action["action_id"],),
            ).fetchone()
            if current is None:
                already_applied += 1
                continue
            target_state = connection.execute(
                "SELECT * FROM replica_record_state WHERE replica_id=? AND record_key=?",
                (action["target_replica"], action["record_key"]),
            ).fetchone()
            if target_state is None:
                raise RuntimeError(
                    f"动作目标状态不存在：{action['target_replica']} {action['record_key']}"
                )
            max_order = connection.execute(
                "SELECT COALESCE(MAX(source_order), 0) AS m FROM replica_log_entries"
            ).fetchone()
            source_order = int(max_order["m"]) + 1
            max_seq = connection.execute(
                "SELECT COALESCE(MAX(log_seq), 0) AS m FROM replica_log_entries "
                "WHERE replica_id=? AND record_key=?",
                (action["target_replica"], action["record_key"]),
            ).fetchone()
            log_seq = int(max_seq["m"]) + 1
            log_id = f"RL-{action['action_id']}"
            connection.execute(
                "INSERT INTO replica_log_entries("
                "log_id, replica_id, station_id, observed_at, record_key, log_seq, "
                "action, version_id, vector_json, value_json, availability, source_order, "
                "phase, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    log_id,
                    action["target_replica"],
                    action["station_id"],
                    action["observed_at"],
                    action["record_key"],
                    log_seq,
                    action["action_type"],
                    action["source_version_id"],
                    action["after_vector_json"],
                    action["after_value_json"],
                    1,
                    source_order,
                    phase,
                    now,
                ),
            )
            connection.execute(
                "UPDATE replica_record_state SET version_id=?, vector_json=?, value_json=?, "
                "available=1, availability_reason='online', updated_phase=?, updated_at=? "
                "WHERE replica_id=? AND record_key=?",
                (
                    action["source_version_id"],
                    action["after_vector_json"],
                    action["after_value_json"],
                    phase,
                    now,
                    action["target_replica"],
                    action["record_key"],
                ),
            )
            connection.execute(
                "UPDATE repair_actions SET status='applied', attempts=attempts+1, "
                "applied_at=?, applied_tx_id=? WHERE action_id=?",
                (now, f"TX-{action['action_id']}", action["action_id"]),
            )
        budget.consume()
        applied_now += 1
    return {"applied_now": applied_now, "already_applied": already_applied}


def action_details(db: Database, phase: str) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT * FROM repair_actions WHERE phase=? ORDER BY station_id, observed_at, "
        "action_type, target_replica, action_id",
        (phase,),
    )
    return [
        {
            "action_id": row["action_id"],
            "action_type": row["action_type"],
            "record_key": row["record_key"],
            "station_id": row["station_id"],
            "observed_at": row["observed_at"],
            "target_replica": row["target_replica"],
            "source_version_id": row["source_version_id"],
            "before_version_id": row["before_version_id"],
            "before_vector": json.loads(row["before_vector_json"]),
            "after_vector": json.loads(row["after_vector_json"]),
            "before_value": json.loads(row["before_value_json"]),
            "after_value": json.loads(row["after_value_json"]),
            "session_id": row["session_id"],
            "status": row["status"],
            "detail": json.loads(row["detail_json"]),
            "attempts": int(row["attempts"]),
            "applied_at": row["applied_at"],
            "applied_tx_id": row["applied_tx_id"],
        }
        for row in rows
    ]


def planning_insert_action(
    connection: Any,
    *,
    phase: str,
    action_type: str,
    record_key: str,
    station_id: str,
    observed_at: str,
    target_replica: str,
    source_version_id: str | None,
    before_version_id: str | None,
    before_vector: dict[str, int],
    after_vector: dict[str, int],
    before_value: dict[str, Any],
    after_value: dict[str, Any],
    session_id: str | None,
    detail: dict[str, Any],
    now: str,
) -> str:
    from .util import digest

    action_key = digest(
        [
            phase,
            action_type,
            record_key,
            target_replica,
            source_version_id,
            after_vector,
            after_value,
        ],
        24,
    )
    action_id = f"ACT-{action_key}"
    connection.execute(
        "INSERT OR IGNORE INTO repair_actions("
        "action_id, action_key, phase, action_type, record_key, station_id, observed_at, "
        "target_replica, source_version_id, before_version_id, before_vector_json, "
        "after_vector_json, before_value_json, after_value_json, session_id, status, "
        "detail_json, attempts, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
        (
            action_id,
            action_key,
            phase,
            action_type,
            record_key,
            station_id,
            observed_at,
            target_replica,
            source_version_id,
            before_version_id,
            json.dumps(before_vector, ensure_ascii=False, sort_keys=True),
            json.dumps(after_vector, ensure_ascii=False, sort_keys=True),
            json.dumps(before_value, ensure_ascii=False, sort_keys=True),
            json.dumps(after_value, ensure_ascii=False, sort_keys=True),
            session_id,
            "planned",
            json.dumps(detail, ensure_ascii=False, sort_keys=True),
            now,
        ),
    )
    return action_id
