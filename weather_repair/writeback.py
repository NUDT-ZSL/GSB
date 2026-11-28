"""最终写回与逐副本一致性核对。"""

from __future__ import annotations

import json
from typing import Any

from .actions import planning_insert_action
from .db import Database
from .diagnostics import load_replicas, load_states
from .util import stable_json, utc_now
from .vector import VersionVector, compare_versions, vector_max


def _canonical_state(
    online: list[dict[str, Any]], allow_concurrent: bool
) -> tuple[dict[str, Any] | None, VersionVector, str]:
    if not online:
        return None, VersionVector(), "empty"
    vectors = [VersionVector.from_raw(item["vector"]) for item in online]
    max_vector = vector_max(vectors)
    if all(vector == max_vector for vector in vectors):
        representatives = sorted(
            online,
            key=lambda item: (
                -int(item["priority"]),
                str(item["version_id"]),
            ),
        )
        values = {stable_json(item["value"]) for item in representatives}
        if len(values) == 1:
            return representatives[0], max_vector, "equal"
        return None, max_vector, "same-vector-content-divergence"
    dominators = [
        item
        for item in online
        if compare_versions(VersionVector.from_raw(item["vector"]), max_vector).relation
        == "equal"
    ]
    if dominators and len({stable_json(item["value"]) for item in dominators}) == 1:
        representative = sorted(
            dominators,
            key=lambda item: (-int(item["priority"]), str(item["version_id"])),
        )[0]
        return representative, max_vector, "dominator"
    if allow_concurrent:
        return None, max_vector, "concurrent"
    return None, max_vector, "unresolved"


def plan_writebacks(
    db: Database,
    diagnostic_phase: str,
    action_phase: str,
    groups: list[dict[str, Any]],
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
            online = [group["statuses"][replica_id] for replica_id in group["online_replicas"]]
            canonical, _, reason = _canonical_state(online, allow_concurrent=False)
            if reason == "unresolved" or canonical is None:
                raise RuntimeError(
                    f"写回阶段仍有未解决并发或内容分歧：{group['record_key']} ({reason})"
                )
            for target in online:
                if (
                    target["version_id"] == canonical["version_id"]
                    and target["vector"] == canonical["vector"]
                    and stable_json(target["value"]) == stable_json(canonical["value"])
                ):
                    continue
                planning_insert_action(
                    connection,
                    phase=action_phase,
                    action_type="writeback",
                    record_key=group["record_key"],
                    station_id=group["station_id"],
                    observed_at=group["observed_at"],
                    target_replica=target["replica_id"],
                    source_version_id=canonical["version_id"],
                    before_version_id=target["version_id"],
                    before_vector=target["vector"],
                    after_vector=canonical["vector"],
                    before_value=target["value"],
                    after_value=canonical["value"],
                    session_id=sessions.get(group["record_key"]),
                    detail={"reason": reason, "canonical_version": canonical["version_id"]},
                    now=now,
                )
                planned += 1
    return planned


def _component_diff(
    expected: VersionVector, actual: VersionVector
) -> list[dict[str, Any]]:
    names = sorted(set(expected.components) | set(actual.components))
    diffs = []
    for name in names:
        expected_value = expected.get(name)
        actual_value = actual.get(name)
        if expected_value != actual_value:
            diffs.append(
                {
                    "component": name,
                    "expected": expected_value,
                    "actual": actual_value,
                    "delta": actual_value - expected_value,
                }
            )
    return diffs


def _value_diff(
    expected: dict[str, Any], actual: dict[str, Any]
) -> list[dict[str, Any]]:
    diffs = []
    for key in sorted(set(expected) | set(actual)):
        expected_value = expected.get(key)
        actual_value = actual.get(key)
        if expected_value != actual_value:
            diffs.append(
                {
                    "field": key,
                    "expected": expected_value,
                    "actual": actual_value,
                }
            )
    return diffs


def check_consistency(
    db: Database, phase: str, record_filter: set[str] | None = None
) -> dict[str, Any]:
    replicas = load_replicas(db)
    states, _ = load_states(db, record_filter)
    rows = db.query(
        "SELECT record_key, station_id, observed_at FROM observation_events "
        "WHERE operational=1 ORDER BY station_id, observed_at"
    )
    now = utc_now()
    entries: list[dict[str, Any]] = []
    with db.transaction() as connection:
        for row in rows:
            record_key = str(row["record_key"])
            if record_filter is not None and record_key not in record_filter:
                continue
            record_states = [
                state for state in states.get(record_key, []) if state.available
            ]
            if not record_states:
                continue
            vectors = [state.vector for state in record_states]
            expected_vector = vector_max(vectors)
            exact = all(vector == expected_vector for vector in vectors)
            representative = sorted(
                record_states,
                key=lambda state: (
                    -int(replicas[state.replica_id].priority)
                    if state.replica_id in replicas
                    else 0,
                    str(state.version_id),
                ),
            )[0]
            expected_value = representative.value
            group_ok = exact and len(
                {stable_json(state.value) for state in record_states}
            ) == 1
            for state in sorted(record_states, key=lambda item: item.replica_id):
                component_diffs = _component_diff(expected_vector, state.vector)
                value_diffs = _value_diff(expected_value, state.value)
                ok = not component_diffs and not value_diffs
                diff = {
                    "component_diffs": component_diffs,
                    "value_diffs": value_diffs,
                    "group_exact_vector": exact,
                    "group_consistent_value": group_ok,
                }
                check_id = f"CHK-{phase}-{state.replica_id}-{record_key}"
                connection.execute(
                    "INSERT OR REPLACE INTO consistency_checks("
                    "check_id, phase, record_key, station_id, observed_at, replica_id, "
                    "expected_version_id, expected_vector_json, expected_value_json, "
                    "actual_version_id, actual_vector_json, actual_value_json, ok, diff_json, "
                    "checked_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        check_id,
                        phase,
                        record_key,
                        state.station_id,
                        state.observed_at,
                        state.replica_id,
                        representative.version_id if exact else None,
                        stable_json(expected_vector.as_dict()),
                        stable_json(expected_value),
                        state.version_id,
                        stable_json(state.vector.as_dict()),
                        stable_json(state.value),
                        int(ok),
                        stable_json(diff),
                        now,
                    ),
                )
                entries.append(
                    {
                        "check_id": check_id,
                        "record_key": record_key,
                        "station_id": state.station_id,
                        "observed_at": state.observed_at,
                        "replica_id": state.replica_id,
                        "expected_vector": expected_vector.as_dict(),
                        "actual_vector": state.vector.as_dict(),
                        "expected_value": expected_value,
                        "actual_value": state.value,
                        "ok": ok,
                        "diff": diff,
                    }
                )
    return {
        "phase": phase,
        "check_count": len(entries),
        "ok_count": sum(1 for item in entries if item["ok"]),
        "failure_count": sum(1 for item in entries if not item["ok"]),
        "all_consistent": all(item["ok"] for item in entries),
        "records": entries,
    }


def consistency_report(db: Database, phase: str) -> dict[str, Any]:
    rows = db.query(
        "SELECT * FROM consistency_checks WHERE phase=? "
        "ORDER BY station_id, observed_at, replica_id",
        (phase,),
    )
    by_record: dict[str, dict[str, Any]] = {}
    for row in rows:
        record = by_record.setdefault(
            str(row["record_key"]),
            {
                "record_key": row["record_key"],
                "station_id": row["station_id"],
                "observed_at": row["observed_at"],
                "checks": [],
            },
        )
        diff = json.loads(row["diff_json"])
        record["checks"].append(
            {
                "replica_id": row["replica_id"],
                "expected_version_id": row["expected_version_id"],
                "expected_vector": json.loads(row["expected_vector_json"]),
                "expected_value": json.loads(row["expected_value_json"]),
                "actual_version_id": row["actual_version_id"],
                "actual_vector": json.loads(row["actual_vector_json"]),
                "actual_value": json.loads(row["actual_value_json"]),
                "ok": bool(row["ok"]),
                "diff": diff,
            }
        )
    return {
        "phase": phase,
        "check_count": len(rows),
        "failure_count": sum(1 for row in rows if not bool(row["ok"])),
        "all_consistent": all(bool(row["ok"]) for row in rows),
        "records": sorted(by_record.values(), key=lambda item: item["record_key"]),
    }
