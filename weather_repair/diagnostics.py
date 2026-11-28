"""在线副本读取状态聚合、互斥清单与读取会话留痕。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .constants import (
    STATUS_CONCURRENT,
    STATUS_LAGGING,
    STATUS_LATEST,
    STATUS_UNREADABLE,
)
from .db import Database
from .util import digest, stable_json, utc_now
from .vector import VersionVector, compare_versions


@dataclass(frozen=True)
class ReplicaStateView:
    replica_id: str
    record_key: str
    station_id: str
    observed_at: str
    version_id: str | None
    vector: VersionVector
    value: dict[str, Any]
    available: bool
    availability_reason: str
    writer_replica: str | None = None


@dataclass(frozen=True)
class ReplicaInfo:
    replica_id: str
    priority: int


def load_replicas(db: Database) -> dict[str, ReplicaInfo]:
    rows = db.query("SELECT replica_id, priority FROM replicas ORDER BY replica_id")
    return {
        str(row["replica_id"]): ReplicaInfo(str(row["replica_id"]), int(row["priority"]))
        for row in rows
    }


def load_states(
    db: Database, record_filter: set[str] | None = None
) -> tuple[dict[str, list[ReplicaStateView]], dict[tuple[str, str], dict[str, Any]]]:
    sql = (
        "SELECT s.*, v.writer_replica AS writer_replica "
        "FROM replica_record_state s LEFT JOIN versions v ON v.version_id=s.version_id"
    )
    parameters: tuple[Any, ...] = ()
    if record_filter is not None:
        if not record_filter:
            return {}, {}
        placeholders = ",".join("?" for _ in record_filter)
        sql += f" WHERE s.record_key IN ({placeholders})"
        parameters = tuple(sorted(record_filter))
    rows = db.query(sql, parameters)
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
            availability_reason=str(row["availability_reason"]),
            writer_replica=(
                None if row["writer_replica"] is None else str(row["writer_replica"])
            ),
        )
        grouped.setdefault(view.record_key, []).append(view)

    logs = db.query(
        "SELECT replica_id, record_key, log_seq, log_id, version_id, action, vector_json, "
        "value_json, availability FROM replica_log_entries "
        "ORDER BY replica_id, record_key, log_seq DESC"
    )
    tails: dict[tuple[str, str], dict[str, Any]] = {}
    for row in logs:
        key = (str(row["replica_id"]), str(row["record_key"]))
        if key not in tails:
            tails[key] = {
                "log_id": row["log_id"],
                "log_seq": int(row["log_seq"]),
                "version_id": row["version_id"],
                "action": row["action"],
                "vector": json.loads(row["vector_json"]),
                "value": json.loads(row["value_json"]),
                "availability": bool(row["availability"]),
            }
    return grouped, tails


def operational_record_keys(db: Database) -> set[str]:
    rows = db.query(
        "SELECT o.record_key FROM observation_events o "
        "WHERE o.operational=1 AND EXISTS("
        "SELECT 1 FROM versions v WHERE v.record_key=o.record_key)"
    )
    return {str(row["record_key"]) for row in rows}


def diagnose_group(
    record_key: str,
    station_id: str,
    observed_at: str,
    states: list[ReplicaStateView],
    replicas: dict[str, ReplicaInfo],
    tails: dict[tuple[str, str], dict[str, Any]],
) -> dict[str, Any]:
    by_replica = {state.replica_id: state for state in states}
    online = [
        state
        for state in states
        if state.available and state.version_id is not None and state.replica_id in replicas
    ]
    unreadable: list[dict[str, Any]] = []
    for replica_id in sorted(replicas):
        state = by_replica.get(replica_id)
        if state is None:
            unreadable.append(
                {
                    "replica_id": replica_id,
                    "status": STATUS_UNREADABLE,
                    "reason": "no-record-state",
                    "log_tail": None,
                }
            )
        elif not state.available or state.version_id is None:
            tail = tails.get((replica_id, record_key))
            unreadable.append(
                {
                    "replica_id": replica_id,
                    "status": STATUS_UNREADABLE,
                    "reason": state.availability_reason,
                    "log_tail": tail,
                }
            )

    statuses: dict[str, dict[str, Any]] = {}
    lagging: list[dict[str, Any]] = []
    concurrent: list[dict[str, Any]] = []
    latest: list[dict[str, Any]] = []
    for state in sorted(online, key=lambda item: item.replica_id):
        peer_relations: dict[str, Any] = {}
        has_concurrent = False
        has_dominator = False
        for peer in online:
            if peer.replica_id == state.replica_id:
                continue
            relation = compare_versions(state.vector, peer.vector)
            peer_relations[peer.replica_id] = {
                "relation": relation.relation,
                "support": relation.support(),
            }
            if relation.relation == "concurrent":
                has_concurrent = True
            elif relation.relation == "dominated_by":
                has_dominator = True
        if has_concurrent:
            status = STATUS_CONCURRENT
        elif has_dominator:
            status = STATUS_LAGGING
        else:
            status = STATUS_LATEST
        tail = tails.get((state.replica_id, record_key))
        item = {
            "replica_id": state.replica_id,
            "status": status,
            "version_id": state.version_id,
            "vector": state.vector.as_dict(),
            "value": state.value,
            "writer_replica": state.writer_replica,
            "priority": replicas[state.replica_id].priority,
            "log_tail": tail,
            "relations": peer_relations,
        }
        statuses[state.replica_id] = item
        if status == STATUS_LAGGING:
            lagging.append(item)
        elif status == STATUS_CONCURRENT:
            concurrent.append(item)
        else:
            latest.append(item)

    online_ids = sorted(statuses)
    covered = sorted(
        [item["replica_id"] for item in lagging]
        + [item["replica_id"] for item in concurrent]
        + [item["replica_id"] for item in latest]
    )
    return {
        "record_key": record_key,
        "station_id": station_id,
        "observed_at": observed_at,
        "online_replicas": online_ids,
        "lagging": lagging,
        "concurrent": concurrent,
        "latest": latest,
        "unreadable": unreadable,
        "statuses": statuses,
        "coverage_ok": covered == online_ids,
        "lists_mutually_exclusive": (
            len(set(covered)) == len(covered)
            and not (set(item["replica_id"] for item in lagging) & set(
                item["replica_id"] for item in concurrent
            ))
        ),
    }


def diagnose_records(
    db: Database,
    phase: str,
    record_filter: set[str] | None = None,
    session_reason: str = "read-before-repair",
) -> list[dict[str, Any]]:
    replicas = load_replicas(db)
    states, tails = load_states(db, record_filter)
    operational = operational_record_keys(db)
    if record_filter is not None:
        operational &= record_filter
    groups: list[dict[str, Any]] = []
    for record_key in sorted(operational):
        record_states = states.get(record_key, [])
        if not record_states:
            continue
        station_id, observed_at = record_key.split("@", 1)
        group = diagnose_group(
            record_key, station_id, observed_at, record_states, replicas, tails
        )
        groups.append(group)
        persist_diagnosis(db, phase, group, session_reason)
    return groups


def persist_diagnosis(
    db: Database, phase: str, group: dict[str, Any], session_reason: str
) -> str:
    now = utc_now()
    diagnostic_id = f"DIAG-{digest([phase, group['record_key']], 20)}"
    session_id = f"RS-{digest([phase, group['record_key']], 20)}"
    all_items = (
        group["lagging"] + group["concurrent"] + group["latest"] + group["unreadable"]
    )
    with db.transaction() as connection:
        connection.execute(
            "INSERT OR IGNORE INTO read_sessions("
            "session_id, phase, record_key, station_id, observed_at, reason, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                session_id,
                phase,
                group["record_key"],
                group["station_id"],
                group["observed_at"],
                session_reason,
                now,
            ),
        )
        for item in all_items:
            replica_id = item["replica_id"]
            readable = item["status"] != STATUS_UNREADABLE
            connection.execute(
                "INSERT OR IGNORE INTO read_observations("
                "session_id, replica_id, read_phase, readable, version_id, vector_json, "
                "value_json, details_json, recorded_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    replica_id,
                    "before",
                    int(readable),
                    item.get("version_id"),
                    stable_json(item.get("vector", {})),
                    stable_json(item.get("value", {})),
                    stable_json(item),
                    now,
                ),
            )
        for item in all_items:
            replica_id = item["replica_id"]
            status = item["status"]
            connection.execute(
                "INSERT OR IGNORE INTO diagnostic_results("
                "diagnostic_id, phase, record_key, station_id, observed_at, replica_id, "
                "status, version_id, vector_json, value_json, relations_json, log_tail_json, "
                "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"{diagnostic_id}-{replica_id}",
                    phase,
                    group["record_key"],
                    group["station_id"],
                    group["observed_at"],
                    replica_id,
                    status,
                    item.get("version_id"),
                    stable_json(item.get("vector", {})),
                    stable_json(item.get("value", {})),
                    stable_json(item.get("relations", {})),
                    stable_json(item.get("log_tail")),
                    now,
                ),
            )
        connection.execute(
            "INSERT OR IGNORE INTO diagnostic_lists("
            "diagnostic_id, phase, record_key, station_id, observed_at, lagging_json, "
            "conflict_json, latest_json, unreadable_json, online_json, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                diagnostic_id,
                phase,
                group["record_key"],
                group["station_id"],
                group["observed_at"],
                stable_json(group["lagging"]),
                stable_json(group["concurrent"]),
                stable_json(group["latest"]),
                stable_json(group["unreadable"]),
                stable_json(group["online_replicas"]),
                now,
            ),
        )
    return session_id


def record_after_read(
    db: Database, phase: str, session_id: str, group: dict[str, Any]
) -> None:
    now = utc_now()
    replicas = load_replicas(db)
    states, tails = load_states(db, {group["record_key"]})
    refreshed = diagnose_group(
        group["record_key"],
        group["station_id"],
        group["observed_at"],
        states.get(group["record_key"], []),
        replicas,
        tails,
    )
    items = (
        refreshed["lagging"]
        + refreshed["concurrent"]
        + refreshed["latest"]
        + refreshed["unreadable"]
    )
    with db.transaction() as connection:
        for item in items:
            readable = item["status"] != STATUS_UNREADABLE
            connection.execute(
                "INSERT OR REPLACE INTO read_observations("
                "session_id, replica_id, read_phase, readable, version_id, vector_json, "
                "value_json, details_json, recorded_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    item["replica_id"],
                    "after",
                    int(readable),
                    item.get("version_id"),
                    stable_json(item.get("vector", {})),
                    stable_json(item.get("value", {})),
                    stable_json(item),
                    now,
                ),
            )


def diagnostics_report(db: Database, phase: str | None = None) -> dict[str, Any]:
    if phase is None:
        phases = [
            str(row["phase"])
            for row in db.query("SELECT DISTINCT phase FROM diagnostic_lists ORDER BY phase")
        ]
        return {
            "phases": {
                item: diagnostics_report(db, item) for item in phases
            }
        }
    lists = lists_report(db, phase)
    rows = db.query(
        "SELECT * FROM diagnostic_results WHERE phase=? "
        "ORDER BY station_id, observed_at, replica_id",
        (phase,),
    )
    records: dict[str, dict[str, Any]] = {}
    for row in rows:
        record = records.setdefault(
            str(row["record_key"]),
            {
                "record_key": row["record_key"],
                "station_id": row["station_id"],
                "observed_at": row["observed_at"],
                "replicas": {},
            },
        )
        record["replicas"][str(row["replica_id"])] = {
            "status": row["status"],
            "version_id": row["version_id"],
            "vector": json.loads(row["vector_json"]),
            "value": json.loads(row["value_json"]),
            "relations": json.loads(row["relations_json"]),
            "log_tail": json.loads(row["log_tail_json"]),
        }
    lagging_count = sum(len(item["lagging"]) for item in lists)
    concurrent_count = sum(len(item["concurrent"]) for item in lists)
    latest_count = sum(len(item["latest"]) for item in lists)
    unreadable_count = sum(len(item["unreadable"]) for item in lists)
    return {
        "phase": phase,
        "record_count": len(lists),
        "lagging_count": lagging_count,
        "concurrent_count": concurrent_count,
        "latest_count": latest_count,
        "unreadable_count": unreadable_count,
        "coverage_ok": all(
            sorted(
                [entry["replica_id"] for entry in item["lagging"]]
                + [entry["replica_id"] for entry in item["concurrent"]]
                + [entry["replica_id"] for entry in item["latest"]]
            )
            == sorted(item["online_replicas"])
            for item in lists
        ),
        "mutually_exclusive": all(
            not (
                {entry["replica_id"] for entry in item["lagging"]}
                & {entry["replica_id"] for entry in item["concurrent"]}
            )
            for item in lists
        ),
        "lists": lists,
        "records": sorted(records.values(), key=lambda item: item["record_key"]),
    }


def lists_report(db: Database, phase: str) -> list[dict[str, Any]]:
    rows = db.query(
        "SELECT * FROM diagnostic_lists WHERE phase=? "
        "ORDER BY station_id, observed_at",
        (phase,),
    )
    return [
        {
            "record_key": row["record_key"],
            "station_id": row["station_id"],
            "observed_at": row["observed_at"],
            "lagging": json.loads(row["lagging_json"]),
            "concurrent": json.loads(row["conflict_json"]),
            "latest": json.loads(row["latest_json"]),
            "unreadable": json.loads(row["unreadable_json"]),
            "online_replicas": json.loads(row["online_json"]),
        }
        for row in rows
    ]
