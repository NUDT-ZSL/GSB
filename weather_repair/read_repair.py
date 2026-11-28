"""支配版本读修复计划与明细。"""

from __future__ import annotations

import json
from typing import Any

from .actions import planning_insert_action
from .db import Database
from .util import utc_now
from .vector import VersionVector, compare_versions


def plan_read_repairs(
    db: Database, diagnostic_phase: str, action_phase: str, groups: list[dict[str, Any]]
) -> int:
    existing = db.query_one(
        "SELECT COUNT(*) AS c FROM repair_actions WHERE phase=?", (action_phase,)
    )
    if existing and int(existing["c"]) > 0:
        return int(existing["c"])
    now = utc_now()
    planned = 0
    with db.transaction() as connection:
        sessions = {
            str(row["record_key"]): str(row["session_id"])
            for row in connection.execute(
                "SELECT record_key, session_id FROM read_sessions WHERE phase=?",
                (diagnostic_phase,),
            ).fetchall()
        }
        for group in groups:
            session_id = sessions.get(group["record_key"])
            online = [
                group["statuses"][replica_id]
                for replica_id in group["online_replicas"]
            ]
            for lagging in group["lagging"]:
                current = lagging
                current_vector = VersionVector.from_raw(current["vector"])
                dominators: list[dict[str, Any]] = []
                for candidate in online:
                    if candidate["replica_id"] == current["replica_id"]:
                        continue
                    relation = compare_versions(
                        VersionVector.from_raw(candidate["vector"]), current_vector
                    )
                    if relation.relation == "dominates":
                        dominators.append(candidate)
                if not dominators:
                    raise RuntimeError(
                        f"落后副本 {current['replica_id']} 没有支配版本：{group['record_key']}"
                    )
                source = sorted(
                    dominators,
                    key=lambda item: (
                        -VersionVector.from_raw(item["vector"]).total(),
                        -int(item["priority"]),
                        str(item["version_id"]),
                    ),
                )[0]
                detail = {
                    "reason": "dominated-current-version",
                    "session_id": session_id,
                    "dominator_count": len(dominators),
                    "evidence": {
                        "before": current["vector"],
                        "after": source["vector"],
                        "component_diff": compare_versions(
                            VersionVector.from_raw(source["vector"]), current_vector
                        ).support(),
                    },
                }
                planning_insert_action(
                    connection,
                    phase=action_phase,
                    action_type="read_repair",
                    record_key=group["record_key"],
                    station_id=group["station_id"],
                    observed_at=group["observed_at"],
                    target_replica=current["replica_id"],
                    source_version_id=source["version_id"],
                    before_version_id=current["version_id"],
                    before_vector=current["vector"],
                    after_vector=source["vector"],
                    before_value=current["value"],
                    after_value=source["value"],
                    session_id=session_id,
                    detail=detail,
                    now=now,
                )
                planned += 1
    return planned


def read_repair_report(db: Database, action_phase: str) -> dict[str, Any]:
    from .actions import action_details

    actions = action_details(db, action_phase)
    repairs = [item for item in actions if item["action_type"] == "read_repair"]
    after_vectors: dict[str, dict[str, int]] = {}
    for item in repairs:
        row = db.query_one(
            "SELECT vector_json FROM replica_record_state WHERE replica_id=? AND record_key=?",
            (item["target_replica"], item["record_key"]),
        )
        if row is not None:
            after_vectors[f"{item['record_key']}#{item['target_replica']}"] = json.loads(
                row["vector_json"]
            )
    return {
        "phase": action_phase,
        "repair_count": len(repairs),
        "applied_count": sum(1 for item in repairs if item["status"] == "applied"),
        "record_keys_touched": sorted({item["record_key"] for item in repairs}),
        "entries": repairs,
        "after_vectors": after_vectors,
    }
