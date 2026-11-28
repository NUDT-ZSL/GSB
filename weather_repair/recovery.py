"""分区解除的局部恢复、增量结果与全量重算核验。"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any

from .db import Database
from .diagnostics import (
    ReplicaInfo,
    ReplicaStateView,
    diagnose_group,
    load_replicas,
    operational_record_keys,
)
from .util import digest, stable_json, utc_now
from .vector import VersionVector, compare_versions, vector_max


@dataclass
class SimulatedPlan:
    record_key: str
    affected: bool
    status_before: dict[str, Any]
    read_repairs: list[dict[str, Any]]
    conflict: dict[str, Any] | None
    final_states: dict[str, Any]

    def signature(self) -> dict[str, Any]:
        return {
            "status_before": self.status_before,
            "read_repairs": self.read_repairs,
            "conflict": self.conflict,
            "final_states": self.final_states,
        }


def _snapshot_states(db: Database, stage: str = "pre_recovery") -> dict[str, list[ReplicaStateView]]:
    rows = db.query(
        "SELECT s.*, v.writer_replica AS writer_replica FROM state_snapshots s "
        "LEFT JOIN versions v ON v.version_id=s.version_id "
        "WHERE s.stage=? ORDER BY s.record_key, s.replica_id",
        (stage,),
    )
    grouped: dict[str, list[ReplicaStateView]] = {}
    for row in rows:
        view = ReplicaStateView(
            replica_id=str(row["replica_id"]),
            record_key=str(row["record_key"]),
            station_id=str(row["station_id"]),
            observed_at=str(row["observed_at"]),
            version_id=None if row["version_id"] is None else str(row["version_id"]),
            vector=VersionVector.from_raw(json.loads(row["vector_json"])),
            value=json.loads(row["value_json"]),
            available=bool(row["available"]),
            availability_reason="snapshot",
            writer_replica=(
                None if row["writer_replica"] is None else str(row["writer_replica"])
            ),
        )
        grouped.setdefault(view.record_key, []).append(view)
    return grouped


def recovery_scope(
    db: Database, statuses: tuple[str, ...] = ("pending",)
) -> tuple[set[str], dict[str, str]]:
    events = [
        row
        for row in db.query(
            "SELECT * FROM recovery_events ORDER BY source_order, event_id"
        )
        if str(row["status"]) in statuses
    ]
    keys: set[str] = set()
    target_by_key: dict[str, str] = {}
    operational = operational_record_keys(db)
    for event in events:
        target = str(event["recovered_replica"])
        candidates = db.query(
            "SELECT record_key FROM replica_record_state "
            "WHERE replica_id=? AND station_id=? AND observed_at>=? AND observed_at<=?",
            (target, event["station_id"], event["from_time"], event["to_time"]),
        )
        for row in candidates:
            record_key = str(row["record_key"])
            if record_key in operational:
                keys.add(record_key)
                target_by_key[record_key] = target
    return keys, target_by_key


def affected_recovery_keys(db: Database) -> tuple[set[str], dict[str, str]]:
    return recovery_scope(db, ("pending",))


def applied_recovery_scope(db: Database) -> tuple[set[str], dict[str, str]]:
    return recovery_scope(db, ("applied",))


def prepare_recovery(db: Database) -> dict[str, Any]:
    affected, target_by_key = affected_recovery_keys(db)
    now = utc_now()
    with db.transaction() as connection:
        existing = connection.execute(
            "SELECT COUNT(*) AS c FROM state_snapshots WHERE stage='pre_recovery'"
        ).fetchone()
        if int(existing["c"]) == 0:
            states = connection.execute(
                "SELECT * FROM replica_record_state ORDER BY record_key, replica_id"
            ).fetchall()
            snapshots = 0
            for row in states:
                row_hash = digest(
                    [
                        row["replica_id"],
                        row["record_key"],
                        row["available"],
                        row["version_id"],
                        json.loads(row["vector_json"]),
                        json.loads(row["value_json"]),
                    ],
                    32,
                )
                connection.execute(
                    "INSERT INTO state_snapshots("
                    "snapshot_id, stage, replica_id, record_key, station_id, observed_at, "
                    "available, version_id, vector_json, value_json, row_hash) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"SNAP-{digest(['pre_recovery', row['replica_id'], row['record_key']], 24)}",
                        "pre_recovery",
                        row["replica_id"],
                        row["record_key"],
                        row["station_id"],
                        row["observed_at"],
                        row["available"],
                        row["version_id"],
                        row["vector_json"],
                        row["value_json"],
                        row_hash,
                    ),
                )
                snapshots += 1
        else:
            snapshots = 0

        history_existing = connection.execute(
            "SELECT COUNT(*) AS c FROM history_snapshots WHERE stage='pre_recovery'"
        ).fetchone()
        if int(history_existing["c"]) == 0:
            version_rows = connection.execute(
                "SELECT * FROM versions ORDER BY record_key, version_id"
            ).fetchall()
            by_record: dict[str, list[dict[str, Any]]] = {}
            for row in version_rows:
                by_record.setdefault(str(row["record_key"]), []).append(
                    {
                        "version_id": row["version_id"],
                        "parent_version_id": row["parent_version_id"],
                        "vector": json.loads(row["vector_json"]),
                        "value": json.loads(row["value_json"]),
                        "origin": row["origin"],
                    }
                )
            for record_key, rows in by_record.items():
                history_hash = digest(rows, 32)
                connection.execute(
                    "INSERT OR IGNORE INTO history_snapshots("
                    "history_id, stage, record_key, version_count, history_hash, created_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (
                        f"HS-{digest(['pre_recovery', record_key], 24)}",
                        "pre_recovery",
                        record_key,
                        len(rows),
                        history_hash,
                        now,
                    ),
                )

        events = connection.execute(
            "SELECT * FROM recovery_events WHERE status='pending' ORDER BY source_order"
        ).fetchall()
        target_by_key = {}
        affected = set()
        operational_rows = connection.execute(
            "SELECT record_key FROM observation_events WHERE operational=1"
        ).fetchall()
        operational = {str(row["record_key"]) for row in operational_rows}
        for event in events:
            target = str(event["recovered_replica"])
            candidates = connection.execute(
                "SELECT record_key FROM replica_record_state "
                "WHERE replica_id=? AND station_id=? AND observed_at>=? AND observed_at<=?",
                (target, event["station_id"], event["from_time"], event["to_time"]),
            ).fetchall()
            for row in candidates:
                record_key = str(row["record_key"])
                if record_key not in operational:
                    continue
                affected.add(record_key)
                target_by_key[record_key] = target
                connection.execute(
                    "UPDATE replica_record_state SET available=1, "
                    "availability_reason='online-recovered', updated_phase='partition_recovery', "
                    "updated_at=? WHERE replica_id=? AND record_key=?",
                    (now, target, record_key),
                )
            connection.execute(
                "UPDATE recovery_events SET status='applied', processed_at=? WHERE event_id=?",
                (now, event["event_id"]),
            )
    return {
        "affected_keys": sorted(affected),
        "target_by_key": target_by_key,
        "snapshots_created": snapshots,
    }


def _choose_repair_source(
    current: dict[str, Any], online: list[dict[str, Any]]
) -> dict[str, Any]:
    current_vector = VersionVector.from_raw(current["vector"])
    dominators = []
    for candidate in online:
        if candidate["replica_id"] == current["replica_id"]:
            continue
        relation = compare_versions(
            VersionVector.from_raw(candidate["vector"]), current_vector
        )
        if relation.relation == "dominates":
            dominators.append(candidate)
    if not dominators:
        raise RuntimeError(f"没有支配版本可修复 {current['replica_id']}")
    return sorted(
        dominators,
        key=lambda item: (
            -VersionVector.from_raw(item["vector"]).total(),
            -int(item["priority"]),
            str(item["version_id"]),
        ),
    )[0]


def _plan_for_states(
    record_key: str,
    station_id: str,
    observed_at: str,
    states: list[ReplicaStateView],
    replicas: dict[str, ReplicaInfo],
    affected: bool,
) -> SimulatedPlan:
    working = list(states)
    group = diagnose_group(record_key, station_id, observed_at, working, replicas, {})
    status_before = {
        "online": group["online_replicas"],
        "statuses": {
            replica_id: item["status"]
            for replica_id, item in group["statuses"].items()
        },
        "unreadable": [item["replica_id"] for item in group["unreadable"]],
    }
    repairs: list[dict[str, Any]] = []
    by_replica = {state.replica_id: state for state in working}
    online_items = [group["statuses"][item] for item in group["online_replicas"]]
    for lagging in group["lagging"]:
        source = _choose_repair_source(lagging, online_items)
        current = by_replica[lagging["replica_id"]]
        by_replica[lagging["replica_id"]] = replace(
            current,
            version_id=source["version_id"],
            vector=VersionVector.from_raw(source["vector"]),
            value=source["value"],
            available=True,
            availability_reason="online",
        )
        repairs.append(
            {
                "target_replica": lagging["replica_id"],
                "source_version_id": source["version_id"],
                "after_vector": source["vector"],
                "after_value": source["value"],
            }
        )
    working = list(by_replica.values())
    group = diagnose_group(record_key, station_id, observed_at, working, replicas, {})
    online_items = [group["statuses"][item] for item in group["online_replicas"]]
    conflict_plan: dict[str, Any] | None = None
    if group["concurrent"]:
        unique: dict[tuple[tuple[str, int], ...], dict[str, Any]] = {}
        for item in online_items:
            key = tuple(sorted(VersionVector.from_raw(item["vector"]).components.items()))
            previous = unique.get(key)
            if previous is None or int(item["priority"]) > int(previous["priority"]):
                unique[key] = item
        candidates = list(unique.values())
        frontier = []
        for item in candidates:
            dominated = False
            for other in candidates:
                if item is other:
                    continue
                relation = compare_versions(
                    VersionVector.from_raw(other["vector"]),
                    VersionVector.from_raw(item["vector"]),
                )
                if relation.relation == "dominates":
                    dominated = True
                    break
            if dominated:
                continue
            frontier.append(item)
        if len(frontier) > 1:
            def writer_priority(item: dict[str, Any]) -> int:
                writer = str(item.get("writer_replica") or item["replica_id"])
                info = replicas.get(writer)
                return info.priority if info is not None else 0

            winner = sorted(
                frontier,
                key=lambda item: (
                    observed_at,
                    writer_priority(item),
                    VersionVector.from_raw(item["vector"]).total(),
                    str(item["version_id"]),
                ),
                reverse=True,
            )[0]
            merged = vector_max(
                [VersionVector.from_raw(item["vector"]) for item in frontier]
            )
            conflict_plan = {
                "candidates": sorted([
                    {
                        "version_id": item["version_id"],
                        "replica_id": item.get("writer_replica") or item["replica_id"],
                        "vector": item["vector"],
                        "value": item["value"],
                        "winner": item["version_id"] == winner["version_id"],
                    }
                    for item in frontier
                ], key=lambda item: item["version_id"]),
                "winner_version_id": winner["version_id"],
                "winner_replica": winner["replica_id"],
                "merged_vector": merged.as_dict(),
            }
            for replica_id in group["online_replicas"]:
                current = by_replica[replica_id]
                by_replica[replica_id] = replace(
                    current,
                    version_id=winner["version_id"],
                    vector=merged,
                    value=winner["value"],
                    available=True,
                    availability_reason="online",
                )
            working = list(by_replica.values())
    final_group = diagnose_group(
        record_key, station_id, observed_at, working, replicas, {}
    )
    final_states = {
        replica_id: {
            "vector": item["vector"],
            "value": item["value"],
        }
        for replica_id, item in final_group["statuses"].items()
    }
    return SimulatedPlan(
        record_key=record_key,
        affected=affected,
        status_before=status_before,
        read_repairs=sorted(
            repairs, key=lambda item: (item["target_replica"], item["source_version_id"])
        ),
        conflict=conflict_plan,
        final_states=final_states,
    )


def simulate_full_recompute(
    db: Database, affected: set[str], target_by_key: dict[str, str]
) -> dict[str, SimulatedPlan]:
    snapshot = _snapshot_states(db)
    replicas = load_replicas(db)
    operational = operational_record_keys(db)
    plans: dict[str, SimulatedPlan] = {}
    for record_key in sorted(operational):
        states = snapshot.get(record_key, [])
        if record_key in affected and target_by_key.get(record_key):
            target = target_by_key[record_key]
            states = [
                replace(
                    state,
                    available=True,
                    availability_reason="online-recovered",
                )
                if state.replica_id == target
                else state
                for state in states
            ]
        station_id, observed_at = record_key.split("@", 1)
        plans[record_key] = _plan_for_states(
            record_key,
            station_id,
            observed_at,
            states,
            replicas,
            record_key in affected,
        )
    return plans


def _actual_states(db: Database, record_key: str) -> dict[str, Any]:
    rows = db.query(
        "SELECT * FROM replica_record_state WHERE record_key=? AND available=1 "
        "ORDER BY replica_id",
        (record_key,),
    )
    return {
        str(row["replica_id"]): {
            "vector": json.loads(row["vector_json"]),
            "value": json.loads(row["value_json"]),
        }
        for row in rows
    }


def verify_incremental(
    db: Database,
    affected: set[str],
    target_by_key: dict[str, str],
    include_partial_diagnostic_phases: tuple[str, str] = (
        "recovery_diagnose",
        "recovery_post_repair",
    ),
) -> dict[str, Any]:
    full = simulate_full_recompute(db, affected, target_by_key)
    now = utc_now()
    verifications = []
    with db.transaction() as connection:
        for record_key, full_plan in sorted(full.items()):
            if record_key in affected:
                diag = connection.execute(
                    "SELECT replica_id, status FROM diagnostic_results "
                    "WHERE phase=? AND record_key=? ORDER BY replica_id",
                    (include_partial_diagnostic_phases[0], record_key),
                ).fetchall()
                unreadable = connection.execute(
                    "SELECT replica_id FROM diagnostic_results "
                    "WHERE phase=? AND record_key=? AND status='unreadable' "
                    "ORDER BY replica_id",
                    (include_partial_diagnostic_phases[0], record_key),
                ).fetchall()
                online = connection.execute(
                    "SELECT replica_id FROM diagnostic_results "
                    "WHERE phase=? AND record_key=? AND status!='unreadable' "
                    "ORDER BY replica_id",
                    (include_partial_diagnostic_phases[0], record_key),
                ).fetchall()
                status_before = {
                    "online": [str(row["replica_id"]) for row in online],
                    "statuses": {
                        str(row["replica_id"]): str(row["status"]) for row in diag
                    },
                    "unreadable": [str(row["replica_id"]) for row in unreadable],
                }
                repair_rows = connection.execute(
                    "SELECT * FROM repair_actions WHERE phase='recovery_read_repair' "
                    "AND record_key=? ORDER BY target_replica, source_version_id",
                    (record_key,),
                ).fetchall()
                repairs = [
                    {
                        "target_replica": row["target_replica"],
                        "source_version_id": row["source_version_id"],
                        "after_vector": json.loads(row["after_vector_json"]),
                        "after_value": json.loads(row["after_value_json"]),
                    }
                    for row in repair_rows
                ]
                conflict_row = connection.execute(
                    "SELECT * FROM conflict_traces WHERE phase='recovery_conflict' "
                    "AND record_key=?",
                    (record_key,),
                ).fetchone()
                conflict = None
                if conflict_row is not None:
                    raw_candidates = json.loads(conflict_row["candidates_json"])
                    conflict = {
                        "candidates": sorted([
                            {
                                "version_id": candidate["version_id"],
                                "replica_id": candidate["replica_id"],
                                "vector": candidate["vector"],
                                "value": candidate["value"],
                                "winner": bool(candidate["winner"]),
                            }
                            for candidate in raw_candidates
                        ], key=lambda item: item["version_id"]),
                        "winner_version_id": conflict_row["winner_version_id"],
                        "winner_replica": conflict_row["winner_replica"],
                        "merged_vector": json.loads(conflict_row["merged_vector_json"]),
                    }
                incremental_signature = {
                    "status_before": status_before,
                    "read_repairs": repairs,
                    "conflict": conflict,
                    "final_states": _actual_states(db, record_key),
                }
            else:
                incremental_signature = {
                    "status_before": full_plan.status_before,
                    "read_repairs": [],
                    "conflict": None,
                    "final_states": _actual_states(db, record_key),
                }
            full_signature = full_plan.signature()
            signature_equal = stable_json(incremental_signature) == stable_json(
                full_signature
            )
            final_equal = stable_json(incremental_signature["final_states"]) == stable_json(
                full_signature["final_states"]
            )
            verification_id = f"IV-{digest(['incremental', record_key], 24)}"
            detail = {
                "incremental": incremental_signature,
                "full": full_signature,
                "signature_equal": signature_equal,
                "final_equal": final_equal,
            }
            connection.execute(
                "INSERT OR REPLACE INTO incremental_verifications("
                "verification_id, record_key, station_id, observed_at, affected, "
                "incremental_signature, full_signature, signature_equal, "
                "incremental_final_json, full_final_json, final_equal, detail_json, "
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    verification_id,
                    record_key,
                    record_key.split("@", 1)[0],
                    record_key.split("@", 1)[1],
                    int(record_key in affected),
                    digest(incremental_signature, 32),
                    digest(full_signature, 32),
                    int(signature_equal),
                    stable_json(incremental_signature["final_states"]),
                    stable_json(full_signature["final_states"]),
                    int(final_equal),
                    stable_json(detail),
                    now,
                ),
            )
            verifications.append(
                {
                    "record_key": record_key,
                    "affected": record_key in affected,
                    "signature_equal": signature_equal,
                    "final_equal": final_equal,
                    "incremental": incremental_signature,
                    "full": full_signature,
                }
            )
    return {
        "affected_record_count": len(affected),
        "record_count": len(verifications),
        "signature_equal_count": sum(
            1 for item in verifications if item["signature_equal"]
        ),
        "final_equal_count": sum(1 for item in verifications if item["final_equal"]),
        "all_equal": all(
            item["signature_equal"] and item["final_equal"] for item in verifications
        ),
        "records": verifications,
    }


def unaffected_state_check(
    db: Database, affected: set[str]
) -> dict[str, Any]:
    if affected:
        snapshots = db.query(
            "SELECT * FROM state_snapshots WHERE stage='pre_recovery' "
            "AND record_key NOT IN ({}) ORDER BY record_key, replica_id".format(
                ",".join("?" for _ in affected)
            ),
            tuple(sorted(affected)),
        )
    else:
        snapshots = db.query(
            "SELECT * FROM state_snapshots WHERE stage='pre_recovery' "
            "ORDER BY record_key, replica_id"
        )
    current = {
        (str(row["replica_id"]), str(row["record_key"])): row
        for row in db.query("SELECT * FROM replica_record_state")
    }
    changed = []
    checked = 0
    for snapshot in snapshots:
        key = (str(snapshot["replica_id"]), str(snapshot["record_key"]))
        row = current.get(key)
        if row is None:
            changed.append({"replica_id": key[0], "record_key": key[1], "reason": "missing"})
            continue
        current_hash = digest(
            [
                row["replica_id"],
                row["record_key"],
                row["available"],
                row["version_id"],
                json.loads(row["vector_json"]),
                json.loads(row["value_json"]),
            ],
            32,
        )
        checked += 1
        if current_hash != snapshot["row_hash"]:
            changed.append(
                {
                    "replica_id": key[0],
                    "record_key": key[1],
                    "reason": "state-changed",
                }
            )
    history_snapshots = db.query(
        "SELECT * FROM history_snapshots WHERE stage='pre_recovery' "
        "ORDER BY record_key"
    )
    history_changed = []
    history_checked = 0
    for snapshot in history_snapshots:
        record_key = str(snapshot["record_key"])
        if record_key in affected:
            continue
        versions = db.query(
            "SELECT * FROM versions WHERE record_key=? ORDER BY version_id",
            (record_key,),
        )
        payload = [
            {
                "version_id": row["version_id"],
                "parent_version_id": row["parent_version_id"],
                "vector": json.loads(row["vector_json"]),
                "value": json.loads(row["value_json"]),
                "origin": row["origin"],
            }
            for row in versions
        ]
        current_hash = digest(payload, 32)
        history_checked += 1
        if current_hash != snapshot["history_hash"]:
            history_changed.append(record_key)
    return {
        "checked_state_rows": checked,
        "changed_rows": changed,
        "unchanged": len(changed) == 0,
        "checked_history_records": history_checked,
        "changed_history_records": history_changed,
        "history_unchanged": len(history_changed) == 0,
    }


def recovery_report(db: Database) -> dict[str, Any]:
    events = db.query(
        "SELECT * FROM recovery_events ORDER BY source_order, event_id"
    )
    verifications = db.query(
        "SELECT * FROM incremental_verifications ORDER BY station_id, observed_at"
    )
    return {
        "events": [
            {
                "event_id": row["event_id"],
                "station_id": row["station_id"],
                "from_time": row["from_time"],
                "to_time": row["to_time"],
                "recovered_replica": row["recovered_replica"],
                "status": row["status"],
                "processed_at": row["processed_at"],
            }
            for row in events
        ],
        "incremental_verification": {
            "record_count": len(verifications),
            "affected_record_count": sum(int(row["affected"]) for row in verifications),
            "signature_equal_count": sum(int(row["signature_equal"]) for row in verifications),
            "final_equal_count": sum(int(row["final_equal"]) for row in verifications),
            "all_equal": all(
                bool(row["signature_equal"]) and bool(row["final_equal"])
                for row in verifications
            ),
            "records": [
                {
                    "record_key": row["record_key"],
                    "affected": bool(row["affected"]),
                    "signature_equal": bool(row["signature_equal"]),
                    "final_equal": bool(row["final_equal"]),
                    "incremental_conflict": json.loads(row["detail_json"])[
                        "incremental"
                    ]["conflict"],
                    "full_conflict": json.loads(row["detail_json"])["full"]["conflict"],
                    "incremental_read_repairs": json.loads(row["detail_json"])[
                        "incremental"
                    ]["read_repairs"],
                    "full_read_repairs": json.loads(row["detail_json"])["full"][
                        "read_repairs"
                    ],
                }
                for row in verifications
            ],
        },
    }
