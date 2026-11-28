"""版本向量并发分支裁决、合并版本与冲突痕迹。"""

from __future__ import annotations

import json
from typing import Any

from .actions import planning_insert_action
from .db import Database
from .util import digest, stable_json, utc_now
from .vector import VersionVector, compare_versions, vector_max


def _frontier(group: dict[str, Any]) -> list[dict[str, Any]]:
    online = [group["statuses"][replica_id] for replica_id in group["online_replicas"]]
    unique_by_vector: dict[tuple[tuple[str, int], ...], dict[str, Any]] = {}
    for item in online:
        vector = VersionVector.from_raw(item["vector"])
        key = tuple(sorted(vector.components.items()))
        previous = unique_by_vector.get(key)
        if previous is None or (
            int(item["priority"]) > int(previous["priority"])
            or (
                int(item["priority"]) == int(previous["priority"])
                and str(item["version_id"]) <= str(previous["version_id"])
            )
        ):
            unique_by_vector[key] = item
    candidates = list(unique_by_vector.values())
    frontier = []
    for left in candidates:
        dominated = False
        for right in candidates:
            if left is right:
                continue
            relation = compare_versions(
                VersionVector.from_raw(right["vector"]),
                VersionVector.from_raw(left["vector"]),
            )
            if relation.relation in {"dominates", "equal"}:
                if relation.relation == "dominates":
                    dominated = True
                    break
                if str(right["version_id"]) < str(left["version_id"]):
                    dominated = True
                    break
        if not dominated:
            frontier.append(left)
    return frontier


def winner_rule_key(
    item: dict[str, Any], versions: dict[str, dict[str, Any]]
) -> tuple[Any, ...]:
    version = versions.get(str(item["version_id"]), {})
    return (
        str(version.get("observed_at", "")),
        int(item.get("writer_priority", item["priority"])),
        VersionVector.from_raw(item["vector"]).total(),
        str(item["version_id"]),
    )


def _load_version_rows(
    connection: Any, version_ids: list[str]
) -> dict[str, dict[str, Any]]:
    placeholders = ",".join("?" for _ in version_ids)
    rows = connection.execute(
        f"SELECT * FROM versions WHERE version_id IN ({placeholders})", version_ids
    ).fetchall()
    return {str(row["version_id"]): dict(row) for row in rows}


def plan_conflicts(
    db: Database, diagnostic_phase: str, action_phase: str, groups: list[dict[str, Any]]
) -> int:
    existing = db.query_one(
        "SELECT COUNT(*) AS c FROM conflict_traces WHERE phase=?", (action_phase,)
    )
    if existing and int(existing["c"]) > 0:
        return int(existing["c"])
    now = utc_now()
    conflicts = 0
    with db.transaction() as connection:
        sessions = {
            str(row["record_key"]): str(row["session_id"])
            for row in connection.execute(
                "SELECT record_key, session_id FROM read_sessions WHERE phase=?",
                (diagnostic_phase,),
            ).fetchall()
        }
        replica_priorities = {
            str(row["replica_id"]): int(row["priority"])
            for row in connection.execute(
                "SELECT replica_id, priority FROM replicas"
            ).fetchall()
        }
        for group in groups:
            if not group["concurrent"]:
                continue
            frontier = _frontier(group)
            if len(frontier) < 2:
                continue
            online = [group["statuses"][replica_id] for replica_id in group["online_replicas"]]
            version_ids = [str(item["version_id"]) for item in frontier]
            versions = _load_version_rows(connection, version_ids)
            enriched = [
                {
                    **item,
                    "stored_on_replica": item["replica_id"],
                    "writer_replica": versions[str(item["version_id"])][
                        "writer_replica"
                    ],
                    "writer_priority": replica_priorities.get(
                        str(versions[str(item["version_id"])]["writer_replica"]), 0
                    ),
                }
                for item in frontier
            ]
            winner = sorted(
                enriched, key=lambda item: winner_rule_key(item, versions), reverse=True
            )[0]
            winner_version = versions[str(winner["version_id"])]
            merged_vector = vector_max(
                [VersionVector.from_raw(item["vector"]) for item in frontier]
            )
            conflict_id = f"CF-{digest([action_phase, group['record_key']], 24)}"
            merged_version_id = f"VM-{digest([group['record_key'], version_ids, merged_vector.as_dict()], 24)}"
            parent_depth_row = connection.execute(
                "SELECT dag_depth FROM versions WHERE version_id=?",
                (winner["version_id"],),
            ).fetchone()
            parent_depth = int(parent_depth_row["dag_depth"]) if parent_depth_row else 0
            connection.execute(
                "INSERT OR IGNORE INTO versions("
                "version_id, record_key, station_id, observed_at, writer_replica, seq, "
                "parent_version_id, parent_vector_json, vector_json, value_json, origin, "
                "source_order, dag_depth, imported_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    merged_version_id,
                    group["record_key"],
                    group["station_id"],
                    group["observed_at"],
                    winner_version["writer_replica"],
                    merged_vector.get(str(winner_version["writer_replica"]))
                    or int(winner_version["seq"]),
                    winner["version_id"],
                    winner_version["vector_json"],
                    stable_json(merged_vector.as_dict()),
                    winner_version["value_json"],
                    "merge",
                    None,
                    parent_depth + 1,
                    now,
                ),
            )
            for component, counter in merged_vector.components.items():
                connection.execute(
                    "INSERT OR IGNORE INTO version_components("
                    "version_id, replica_id, counter) VALUES(?,?,?)",
                    (merged_version_id, component, counter),
                )
            winner_parent_vector = json.loads(winner_version["parent_vector_json"])
            for component, counter in winner_parent_vector.items():
                connection.execute(
                    "INSERT OR IGNORE INTO parent_components("
                    "version_id, replica_id, counter) VALUES(?,?,?)",
                    (merged_version_id, component, counter),
                )
            connection.execute(
                "INSERT OR IGNORE INTO version_edges(version_id, parent_version_id) VALUES(?,?)",
                (merged_version_id, winner["version_id"]),
            )
            candidates_json = [
                {
                    "version_id": item["version_id"],
                    "replica_id": item["writer_replica"],
                    "stored_on_replica": item["stored_on_replica"],
                    "observed_at": versions[str(item["version_id"])]["observed_at"],
                    "priority": item["writer_priority"],
                    "vector": item["vector"],
                    "value": item["value"],
                    "winner": item["version_id"] == winner["version_id"],
                }
                for item in enriched
            ]
            connection.execute(
                "INSERT OR IGNORE INTO conflict_traces("
                "conflict_id, phase, record_key, station_id, observed_at, session_id, "
                "winner_version_id, winner_replica, winner_observed_at, winner_value_json, "
                "merged_vector_json, candidates_json, status, created_at, applied_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    conflict_id,
                    action_phase,
                    group["record_key"],
                    group["station_id"],
                    group["observed_at"],
                    sessions.get(group["record_key"]),
                    winner["version_id"],
                    winner["writer_replica"],
                    versions[str(winner["version_id"])]["observed_at"],
                    stable_json(winner["value"]),
                    stable_json(merged_vector.as_dict()),
                    stable_json(candidates_json),
                    "planned",
                    now,
                ),
            )
            for branch in enriched:
                if branch["version_id"] == winner["version_id"]:
                    continue
                branch_version = versions[str(branch["version_id"])]
                if str(branch_version["observed_at"]) < str(
                    versions[str(winner["version_id"])]["observed_at"]
                ):
                    reason = "lower-observation-time"
                elif int(branch["writer_priority"]) < int(winner["writer_priority"]):
                    reason = "lower-replica-priority"
                else:
                    reason = "stable-version-tiebreak"
                connection.execute(
                    "INSERT OR IGNORE INTO conflict_branches("
                    "conflict_id, branch_version_id, replica_id, observed_at, value_json, "
                    "parent_vector_json, vector_json, suppression_reason) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (
                        conflict_id,
                        branch["version_id"],
                        branch["writer_replica"],
                        branch_version["observed_at"],
                        stable_json(branch["value"]),
                        branch_version["parent_vector_json"],
                        stable_json(branch["vector"]),
                        reason,
                    ),
                )
            for target in online:
                planning_insert_action(
                    connection,
                    phase=action_phase,
                    action_type="merge_writeback",
                    record_key=group["record_key"],
                    station_id=group["station_id"],
                    observed_at=group["observed_at"],
                    target_replica=target["replica_id"],
                    source_version_id=merged_version_id,
                    before_version_id=target["version_id"],
                    before_vector=target["vector"],
                    after_vector=merged_vector.as_dict(),
                    before_value=target["value"],
                    after_value=winner["value"],
                    session_id=sessions.get(group["record_key"]),
                    detail={
                        "conflict_id": conflict_id,
                        "winner_version_id": winner["version_id"],
                        "winner_replica": winner["writer_replica"],
                        "merged_version_id": merged_version_id,
                        "winner_rule": "observation-time-desc,replica-priority-desc,version-id-asc",
                    },
                    now=now,
                )
            conflicts += 1
    return conflicts


def finalize_conflict_status(db: Database, action_phase: str) -> None:
    now = utc_now()
    with db.transaction() as connection:
        rows = connection.execute(
            "SELECT conflict_id FROM conflict_traces WHERE phase=? AND status='planned'",
            (action_phase,),
        ).fetchall()
        for row in rows:
            conflict_id = str(row["conflict_id"])
            pending = connection.execute(
                "SELECT COUNT(*) AS c FROM repair_actions WHERE phase=? "
                "AND detail_json LIKE ? AND status='planned'",
                (action_phase, f'%"conflict_id":"{conflict_id}"%'),
            ).fetchone()
            if pending and int(pending["c"]) == 0:
                connection.execute(
                    "UPDATE conflict_traces SET status='applied', applied_at=? "
                    "WHERE conflict_id=?",
                    (now, conflict_id),
                )


def conflict_report(db: Database, phase: str) -> dict[str, Any]:
    traces = db.query(
        "SELECT * FROM conflict_traces WHERE phase=? "
        "ORDER BY station_id, observed_at, conflict_id",
        (phase,),
    )
    branches = db.query(
        "SELECT b.* FROM conflict_branches b "
        "JOIN conflict_traces t ON t.conflict_id=b.conflict_id "
        "WHERE t.phase=? ORDER BY b.conflict_id, b.branch_version_id",
        (phase,),
    )
    branch_map: dict[str, list[dict[str, Any]]] = {}
    for row in branches:
        branch_map.setdefault(str(row["conflict_id"]), []).append(
            {
                "branch_version_id": row["branch_version_id"],
                "replica_id": row["replica_id"],
                "observed_at": row["observed_at"],
                "value": json.loads(row["value_json"]),
                "parent_vector": json.loads(row["parent_vector_json"]),
                "vector": json.loads(row["vector_json"]),
                "suppression_reason": row["suppression_reason"],
            }
        )
    entries = [
        {
            "conflict_id": row["conflict_id"],
            "record_key": row["record_key"],
            "station_id": row["station_id"],
            "observed_at": row["observed_at"],
            "session_id": row["session_id"],
            "winner_version_id": row["winner_version_id"],
            "winner_replica": row["winner_replica"],
            "winner_observed_at": row["winner_observed_at"],
            "winner_value": json.loads(row["winner_value_json"]),
            "merged_vector": json.loads(row["merged_vector_json"]),
            "candidates": json.loads(row["candidates_json"]),
            "suppressed_branches": branch_map.get(str(row["conflict_id"]), []),
            "status": row["status"],
        }
        for row in traces
    ]
    return {
        "phase": phase,
        "conflict_count": len(entries),
        "applied_count": sum(1 for item in entries if item["status"] == "applied"),
        "entries": entries,
    }
