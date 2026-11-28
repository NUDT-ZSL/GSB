"""输入解析、业务校验与版本 DAG 构建。"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

from .constants import (
    ERROR_COMPONENT_REGRESSION,
    ERROR_DUPLICATE_OBSERVATION_ID,
    ERROR_DUPLICATE_STATION_ID,
    ERROR_DUPLICATE_VERSION_ID,
    ERROR_MALFORMED_VERSION,
    ERROR_PARENT_VECTOR_MISMATCH,
    ERROR_PARENT_VERSION_NOT_FOUND,
    ERROR_SEQUENCE_MISMATCH,
    ERROR_UNKNOWN_OBSERVATION,
    ERROR_UNKNOWN_REPLICA,
    ERROR_UNKNOWN_STATION,
    ERROR_VERSION_CYCLE,
    PHASE_INGEST,
)
from .db import Database
from .models import (
    IngestReport,
    LogEntry,
    ObservationEvent,
    RecoveryEvent,
    Replica,
    Station,
    VersionEntry,
    make_record_key,
)
from .util import stable_json, utc_now
from .vector import VectorFormatError, VersionVector, normalize_vector


FIXTURE_FILES = {
    "stations": "stations.json",
    "replicas": "replicas.json",
    "observations": "observations.json",
    "replica_logs": "replica_logs.json",
    "recovery_events": "recovery_events.json",
}


class FixtureFormatError(ValueError):
    pass


@dataclass
class CandidateVersion:
    entry: VersionEntry
    payload: dict[str, Any]
    source_order: int
    key: str


Rejection = tuple[
    str,
    int,
    dict[str, Any],
    str,
    str,
    str | None,
    str | None,
    str | None,
]


def _read_json_array(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FixtureFormatError(f"无法读取 {path}: {exc}") from exc
    if not isinstance(data, list):
        raise FixtureFormatError(f"{path} 顶层必须是数组")
    if not all(isinstance(item, dict) for item in data):
        raise FixtureFormatError(f"{path} 数组元素必须是对象")
    return data


def _require_string(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise FixtureFormatError(f"字段 {key} 必须是非空字符串")
    return value


def _optional_string(raw: Mapping[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise FixtureFormatError(f"字段 {key} 必须是非空字符串或 null")
    return value


def _require_int(raw: Mapping[str, Any], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise FixtureFormatError(f"字段 {key} 必须是整数")
    return value


def _record_rejection(
    connection: Any,
    report: IngestReport,
    source_kind: str,
    source_order: int,
    raw: dict[str, Any],
    code: str,
    detail: str,
    station_id: str | None,
    observed_at: str | None,
    version_id: str | None,
    now: str,
) -> None:
    rejection_id = f"REJ-{source_kind}-{source_order}-{code}"
    rejection = {
        "rejection_id": rejection_id,
        "source_kind": source_kind,
        "source_order": source_order,
        "station_id": station_id,
        "observed_at": observed_at,
        "version_id": version_id,
        "error_code": code,
        "detail": detail,
    }
    report.rejections.append(rejection)
    connection.execute(
        "INSERT INTO rejected_versions("
        "rejection_id, source_kind, source_order, station_id, observed_at, version_id, "
        "error_code, detail, raw_json, recorded_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            rejection_id,
            source_kind,
            source_order,
            station_id,
            observed_at,
            version_id,
            code,
            detail,
            stable_json(raw),
            now,
        ),
    )


def _parse_version(raw: Mapping[str, Any], source_order: int) -> VersionEntry:
    parent_id = _optional_string(raw, "parent_version_id")
    station_id = _require_string(raw, "station_id")
    observed_at = _require_string(raw, "observed_at")
    writer = _require_string(raw, "writer_replica")
    seq = _require_int(raw, "seq")
    value = raw.get("value")
    if not isinstance(value, dict):
        raise FixtureFormatError("version.value 必须是对象")
    parent_vector = normalize_vector(raw.get("parent_vector") or {})
    vector = normalize_vector(raw.get("vector") or {})
    return VersionEntry(
        version_id=_require_string(raw, "version_id"),
        station_id=station_id,
        observed_at=observed_at,
        writer_replica=writer,
        seq=seq,
        parent_version_id=parent_id,
        parent_vector=parent_vector,
        vector=vector,
        value=dict(value),
        source_order=source_order,
    )


def _payload(entry: VersionEntry) -> dict[str, Any]:
    return {
        "version_id": entry.version_id,
        "station_id": entry.station_id,
        "observed_at": entry.observed_at,
        "writer_replica": entry.writer_replica,
        "seq": entry.seq,
        "parent_version_id": entry.parent_version_id,
        "parent_vector": entry.parent_vector,
        "vector": entry.vector,
        "value": entry.value,
    }


def _validate_candidate(
    entry: VersionEntry,
    accepted: dict[str, VersionEntry],
    candidates: dict[str, CandidateVersion],
    stations: set[str],
    replicas: set[str],
    event_keys: set[tuple[str, str]],
) -> tuple[str, str] | None:
    if entry.station_id not in stations:
        return ERROR_UNKNOWN_STATION, "版本引用未知测站"
    if entry.writer_replica not in replicas:
        return ERROR_UNKNOWN_REPLICA, "版本写入副本不在副本清单中"
    if (entry.station_id, entry.observed_at) not in event_keys:
        return ERROR_UNKNOWN_OBSERVATION, "版本没有对应的观测事件"
    if entry.seq < 1:
        return ERROR_MALFORMED_VERSION, "修改序号必须为正整数"
    vector = VersionVector.from_raw(entry.vector)
    if vector.get(entry.writer_replica) != entry.seq:
        return (
            ERROR_SEQUENCE_MISMATCH,
            f"seq={entry.seq} 与副本分量 {vector.get(entry.writer_replica)} 不一致",
        )
    for component in vector.components:
        if component not in replicas:
            return ERROR_UNKNOWN_REPLICA, f"版本向量含未知副本分量 {component}"
    if entry.parent_version_id is None:
        if entry.parent_vector:
            return (
                ERROR_PARENT_VERSION_NOT_FOUND,
                "根版本不得声明非空父版本向量",
            )
        return None
    if entry.parent_version_id not in candidates:
        return ERROR_PARENT_VERSION_NOT_FOUND, "声明的父版本不存在"
    parent = accepted.get(entry.parent_version_id)
    if parent is None:
        return ERROR_PARENT_VERSION_NOT_FOUND, "父版本未通过业务校验或被拒绝"
    if entry.parent_vector != parent.vector:
        return (
            ERROR_PARENT_VECTOR_MISMATCH,
            "声明父版本向量与父版本实际向量不一致",
        )
    if parent.station_id != entry.station_id or parent.observed_at != entry.observed_at:
        return ERROR_PARENT_VERSION_NOT_FOUND, "父版本不属于同一测站观测记录"
    parent_vector = VersionVector.from_raw(parent.vector)
    own_before = parent_vector.get(entry.writer_replica)
    own_after = vector.get(entry.writer_replica)
    if own_after != own_before + 1:
        return (
            ERROR_COMPONENT_REGRESSION,
            f"写入副本 {entry.writer_replica} 分量未按一次修改推进："
            f"{own_before}->{own_after}",
        )
    for replica_id, counter in parent_vector.components.items():
        child_counter = vector.get(replica_id)
        if child_counter < counter:
            return (
                ERROR_COMPONENT_REGRESSION,
                f"副本 {replica_id} 分量相对父版本回退：{counter}->{child_counter}",
            )
    return None


def _dag_depth(
    version_id: str,
    entries: dict[str, VersionEntry],
    cache: dict[str, int],
    visiting: set[str],
) -> int:
    if version_id in cache:
        return cache[version_id]
    if version_id in visiting:
        raise FixtureFormatError("版本 DAG 存在环")
    entry = entries[version_id]
    if entry.parent_version_id is None:
        depth = 0
    else:
        visiting.add(version_id)
        depth = _dag_depth(entry.parent_version_id, entries, cache, visiting) + 1
        visiting.remove(version_id)
    cache[version_id] = depth
    return depth


def ingest_fixtures(db: Database, fixture_dir: str | Path) -> IngestReport:
    directory = Path(fixture_dir)
    raw_arrays: dict[str, list[dict[str, Any]]] = {}
    for key, filename in FIXTURE_FILES.items():
        raw_arrays[key] = _read_json_array(directory / filename)

    report = IngestReport()
    now = utc_now()
    rejections: list[Rejection] = []

    def reject(
        source_kind: str,
        source_order: int,
        raw: dict[str, Any],
        code: str,
        detail: str,
        station_id: str | None = None,
        observed_at: str | None = None,
        version_id: str | None = None,
    ) -> None:
        rejections.append(
            (source_kind, source_order, raw, code, detail, station_id, observed_at, version_id)
        )

    stations: dict[str, Station] = {}
    station_orders: dict[str, int] = {}
    station_row_accepted: dict[int, bool] = {}
    for source_order, raw in enumerate(raw_arrays["stations"]):
        station_row_accepted[source_order] = False
        try:
            station = Station(
                station_id=_require_string(raw, "station_id"),
                name=_require_string(raw, "name"),
                region=_require_string(raw, "region"),
            )
        except FixtureFormatError as exc:
            reject("station", source_order, raw, ERROR_MALFORMED_VERSION, str(exc))
            continue
        if station.station_id in stations:
            reject(
                "station",
                source_order,
                raw,
                ERROR_DUPLICATE_STATION_ID,
                f"测站编号 {station.station_id} 重复，保留首次定义且不接纳重复行",
                station.station_id,
            )
            continue
        stations[station.station_id] = station
        station_orders[station.station_id] = source_order
        station_row_accepted[source_order] = True
        report.stations_accepted += 1

    replicas: dict[str, Replica] = {}
    for source_order, raw in enumerate(raw_arrays["replicas"]):
        try:
            replica = Replica(
                replica_id=_require_string(raw, "replica_id"),
                priority=_require_int(raw, "priority"),
                region=_require_string(raw, "region"),
                initial_status=str(raw.get("initial_status", "online")),
            )
            if replica.initial_status not in {"online", "offline", "faulted"}:
                raise FixtureFormatError("initial_status 非法")
            if replica.replica_id in replicas:
                raise FixtureFormatError(f"副本编号 {replica.replica_id} 重复")
        except FixtureFormatError as exc:
            reject("replica", source_order, raw, ERROR_MALFORMED_VERSION, str(exc))
            continue
        replicas[replica.replica_id] = replica
        report.replicas_accepted += 1

    observations: dict[str, ObservationEvent] = {}
    observation_orders: dict[str, int] = {}
    event_keys: set[tuple[str, str]] = set()
    observation_row_accepted: dict[int, bool] = {}
    for source_order, raw in enumerate(raw_arrays["observations"]):
        observation_row_accepted[source_order] = False
        try:
            event_id = _require_string(raw, "event_id")
            station_id = _require_string(raw, "station_id")
            observed_at = _require_string(raw, "observed_at")
            value = raw.get("value")
            if not isinstance(value, dict):
                raise FixtureFormatError("observation.value 必须是对象")
            source_replica = raw.get("source_replica")
            if source_replica is not None and not isinstance(source_replica, str):
                raise FixtureFormatError("source_replica 必须是字符串或 null")
        except FixtureFormatError as exc:
            reject("observation", source_order, raw, ERROR_MALFORMED_VERSION, str(exc))
            continue
        if event_id in observations:
            reject(
                "observation",
                source_order,
                raw,
                ERROR_DUPLICATE_OBSERVATION_ID,
                f"观测事件编号 {event_id} 重复",
                station_id,
                observed_at,
            )
            continue
        if station_id not in stations:
            reject(
                "observation",
                source_order,
                raw,
                ERROR_UNKNOWN_STATION,
                f"观测事件引用未知测站 {station_id}",
                station_id,
                observed_at,
            )
            continue
        if (station_id, observed_at) in event_keys:
            reject(
                "observation",
                source_order,
                raw,
                ERROR_DUPLICATE_OBSERVATION_ID,
                "同一测站与观测时刻存在重复观测事件",
                station_id,
                observed_at,
            )
            continue
        event = ObservationEvent(
            event_id=event_id,
            station_id=station_id,
            observed_at=observed_at,
            value=dict(value),
            source_replica=source_replica,
            operational=bool(raw.get("operational", True)),
        )
        observations[event_id] = event
        observation_orders[event_id] = source_order
        event_keys.add((station_id, observed_at))
        observation_row_accepted[source_order] = True
        report.observations_accepted += 1

    candidates: dict[str, list[CandidateVersion]] = {}
    log_candidates: list[tuple[int, dict[str, Any], LogEntry | None, str | None]] = []
    for source_order, raw in enumerate(raw_arrays["replica_logs"]):
        report.log_entries_parsed += 1
        failure: str | None = None
        entry: LogEntry | None = None
        try:
            version_raw = raw.get("version")
            if not isinstance(version_raw, dict):
                raise FixtureFormatError("log.version 必须是对象")
            version_entry = _parse_version(version_raw, source_order)
            replica_id = _require_string(raw, "replica_id")
            station_id = _require_string(raw, "station_id")
            observed_at = _require_string(raw, "observed_at")
            log_seq = _require_int(raw, "log_seq")
            action = _require_string(raw, "action")
            entry_id = _require_string(raw, "entry_id")
            if station_id != version_entry.station_id or observed_at != version_entry.observed_at:
                raise FixtureFormatError("日志记录键与内嵌版本记录键不一致")
            if log_seq < 1:
                raise FixtureFormatError("日志序号必须为正整数")
            entry = LogEntry(
                entry_id=entry_id,
                replica_id=replica_id,
                station_id=station_id,
                observed_at=observed_at,
                log_seq=log_seq,
                action=action,
                version=version_entry,
                availability=bool(raw.get("availability", True)),
                source_order=source_order,
            )
            candidate = CandidateVersion(
                entry=version_entry,
                payload=_payload(version_entry),
                source_order=source_order,
                key=make_record_key(station_id, observed_at),
            )
            candidates.setdefault(version_entry.version_id, []).append(candidate)
        except (FixtureFormatError, VectorFormatError) as exc:
            failure = str(exc)
        log_candidates.append((source_order, raw, entry, failure))

    conflicting_version_ids: set[str] = set()
    canonical_candidates: dict[str, CandidateVersion] = {}
    for version_id, items in candidates.items():
        if len({stable_json(item.payload) for item in items}) > 1:
            conflicting_version_ids.add(version_id)
            first = min(items, key=lambda item: item.source_order)
            reject(
                "version",
                first.source_order,
                first.payload,
                ERROR_DUPLICATE_VERSION_ID,
                f"版本 {version_id} 存在互相矛盾的日志定义",
                first.entry.station_id,
                first.entry.observed_at,
                version_id,
            )
            continue
        canonical_candidates[version_id] = min(items, key=lambda item: item.source_order)

    by_record_vector: dict[tuple[str, str], list[str]] = {}
    for version_id, item in canonical_candidates.items():
        vector_key = (item.entry.record_key, stable_json(item.entry.vector))
        by_record_vector.setdefault(vector_key, []).append(version_id)
    resolved_candidates = dict(canonical_candidates)
    for version_id, item in canonical_candidates.items():
        if item.entry.parent_version_id is not None or not item.entry.parent_vector:
            continue
        matches = [
            candidate_id
            for candidate_id in by_record_vector.get(
                (item.entry.record_key, stable_json(item.entry.parent_vector)), []
            )
            if candidate_id != version_id
        ]
        if len(matches) == 1:
            resolved_candidates[version_id] = CandidateVersion(
                entry=replace(item.entry, parent_version_id=matches[0]),
                payload=item.payload,
                source_order=item.source_order,
                key=item.key,
            )

    accepted_entries: dict[str, VersionEntry] = {}
    pending_ids = set(resolved_candidates)
    progress = True
    while pending_ids and progress:
        progress = False
        for version_id in sorted(pending_ids):
            item = resolved_candidates[version_id]
            failure = _validate_candidate(
                item.entry,
                accepted_entries,
                resolved_candidates,
                set(stations),
                set(replicas),
                event_keys,
            )
            if failure is not None:
                continue
            accepted_entries[version_id] = item.entry
            pending_ids.remove(version_id)
            progress = True

    for version_id in sorted(pending_ids):
        item = resolved_candidates[version_id]
        failure = _validate_candidate(
            item.entry,
            accepted_entries,
            resolved_candidates,
            set(stations),
            set(replicas),
            event_keys,
        )
        if failure is not None:
            code, detail = failure
        elif item.entry.parent_version_id is not None:
            chain: set[str] = set()
            cursor: str | None = version_id
            while cursor in resolved_candidates:
                if cursor in chain:
                    break
                chain.add(cursor)
                cursor = resolved_candidates[cursor].entry.parent_version_id
            code, detail = ERROR_VERSION_CYCLE, "版本父链形成环"
        else:
            code, detail = ERROR_PARENT_VERSION_NOT_FOUND, "父版本不在已接纳版本集中"
        reject(
            "version",
            item.source_order,
            item.payload,
            code,
            detail,
            item.entry.station_id,
            item.entry.observed_at,
            version_id,
        )

    accepted_logs: list[LogEntry] = []
    seen_entry_ids: dict[str, int] = {}
    seen_log_slots: dict[tuple[str, str, int], int] = {}
    for source_order, raw, entry, failure in log_candidates:
        if failure is not None:
            reject("log", source_order, raw, ERROR_MALFORMED_VERSION, failure)
            continue
        assert entry is not None
        version_id = entry.version.version_id
        if version_id in conflicting_version_ids:
            reject(
                "log",
                source_order,
                raw,
                ERROR_DUPLICATE_VERSION_ID,
                "日志引用了互相矛盾的版本定义",
                entry.station_id,
                entry.observed_at,
                version_id,
            )
            continue
        accepted_version = accepted_entries.get(version_id)
        if accepted_version is None:
            reject(
                "log",
                source_order,
                raw,
                ERROR_PARENT_VERSION_NOT_FOUND,
                "日志关联版本未通过校验，不进入 DAG",
                entry.station_id,
                entry.observed_at,
                version_id,
            )
            continue
        if entry.replica_id not in replicas:
            reject(
                "log",
                source_order,
                raw,
                ERROR_UNKNOWN_REPLICA,
                f"未知副本 {entry.replica_id}",
                entry.station_id,
                entry.observed_at,
                version_id,
            )
            continue
        if entry.entry_id in seen_entry_ids:
            reject(
                "log",
                source_order,
                raw,
                ERROR_MALFORMED_VERSION,
                f"日志标识 {entry.entry_id} 重复",
                entry.station_id,
                entry.observed_at,
                version_id,
            )
            continue
        slot = (entry.replica_id, entry.record_key, entry.log_seq)
        if slot in seen_log_slots:
            reject(
                "log",
                source_order,
                raw,
                ERROR_MALFORMED_VERSION,
                "同一副本同一记录的日志序号重复",
                entry.station_id,
                entry.observed_at,
                version_id,
            )
            continue
        seen_entry_ids[entry.entry_id] = source_order
        seen_log_slots[slot] = source_order
        accepted_logs.append(
            LogEntry(
                entry_id=entry.entry_id,
                replica_id=entry.replica_id,
                station_id=entry.station_id,
                observed_at=entry.observed_at,
                log_seq=entry.log_seq,
                action=entry.action,
                version=accepted_version,
                availability=entry.availability,
                source_order=entry.source_order,
            )
        )
        report.log_entries_accepted += 1

    recovery_events: list[RecoveryEvent] = []
    recovery_row_accepted: dict[int, bool] = {}
    for source_order, raw in enumerate(raw_arrays["recovery_events"]):
        recovery_row_accepted[source_order] = False
        try:
            event = RecoveryEvent(
                event_id=_require_string(raw, "event_id"),
                station_id=_require_string(raw, "station_id"),
                from_time=_require_string(raw, "from_time"),
                to_time=_require_string(raw, "to_time"),
                recovered_replica=_require_string(raw, "recovered_replica"),
                source_order=source_order,
            )
        except FixtureFormatError as exc:
            reject("recovery", source_order, raw, ERROR_MALFORMED_VERSION, str(exc))
            continue
        if event.station_id not in stations:
            reject(
                "recovery",
                source_order,
                raw,
                ERROR_UNKNOWN_STATION,
                "恢复事件引用未知测站",
                event.station_id,
            )
            continue
        if event.recovered_replica not in replicas:
            reject(
                "recovery",
                source_order,
                raw,
                ERROR_UNKNOWN_REPLICA,
                "恢复事件引用未知副本",
                event.station_id,
            )
            continue
        if event.from_time > event.to_time:
            reject(
                "recovery",
                source_order,
                raw,
                ERROR_MALFORMED_VERSION,
                "恢复时间窗起点晚于终点",
                event.station_id,
            )
            continue
        if any(existing.event_id == event.event_id for existing in recovery_events):
            reject(
                "recovery",
                source_order,
                raw,
                ERROR_DUPLICATE_OBSERVATION_ID,
                f"恢复事件编号 {event.event_id} 重复",
                event.station_id,
            )
            continue
        recovery_events.append(event)
        recovery_row_accepted[source_order] = True

    accepted_log_source_orders = {log.source_order for log in accepted_logs}
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    with db.transaction() as connection:
        for source_order, raw in enumerate(raw_arrays["stations"]):
            connection.execute(
                "INSERT INTO source_station_rows(source_order, raw_json, accepted) VALUES(?,?,?)",
                (source_order, stable_json(raw), int(station_row_accepted[source_order])),
            )
        for source_order, raw in enumerate(raw_arrays["observations"]):
            connection.execute(
                "INSERT INTO source_observation_rows(source_order, raw_json, accepted) VALUES(?,?,?)",
                (source_order, stable_json(raw), int(observation_row_accepted[source_order])),
            )
        for source_order, raw in enumerate(raw_arrays["replica_logs"]):
            connection.execute(
                "INSERT INTO source_log_rows(source_order, raw_json, accepted) VALUES(?,?,?)",
                (
                    source_order,
                    stable_json(raw),
                    int(source_order in accepted_log_source_orders),
                ),
            )
        for source_order, raw in enumerate(raw_arrays["recovery_events"]):
            connection.execute(
                "INSERT INTO source_recovery_rows(source_order, raw_json, accepted) VALUES(?,?,?)",
                (source_order, stable_json(raw), int(recovery_row_accepted[source_order])),
            )

        for station in stations.values():
            connection.execute(
                "INSERT INTO stations(station_id, name, region, source_order) VALUES(?,?,?,?)",
                (
                    station.station_id,
                    station.name,
                    station.region,
                    station_orders[station.station_id],
                ),
            )
        for replica in replicas.values():
            connection.execute(
                "INSERT INTO replicas(replica_id, priority, region, initial_status) VALUES(?,?,?,?)",
                (
                    replica.replica_id,
                    replica.priority,
                    replica.region,
                    replica.initial_status,
                ),
            )
        for event_id, event in observations.items():
            connection.execute(
                "INSERT INTO observation_events("
                "event_id, station_id, observed_at, record_key, value_json, source_replica, "
                "operational, source_order) VALUES(?,?,?,?,?,?,?,?)",
                (
                    event.event_id,
                    event.station_id,
                    event.observed_at,
                    event.record_key,
                    stable_json(event.value),
                    event.source_replica,
                    int(event.operational),
                    observation_orders[event_id],
                ),
            )

        depth_cache: dict[str, int] = {}
        ordered_versions = sorted(
            accepted_entries,
            key=lambda version_id: (
                _dag_depth(version_id, accepted_entries, depth_cache, set()),
                version_id,
            ),
        )
        for version_id in ordered_versions:
            entry = accepted_entries[version_id]
            depth = depth_cache[version_id]
            connection.execute(
                "INSERT INTO versions("
                "version_id, record_key, station_id, observed_at, writer_replica, seq, "
                "parent_version_id, parent_vector_json, vector_json, value_json, origin, "
                "source_order, dag_depth, imported_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    entry.version_id,
                    entry.record_key,
                    entry.station_id,
                    entry.observed_at,
                    entry.writer_replica,
                    entry.seq,
                    entry.parent_version_id,
                    stable_json(entry.parent_vector),
                    stable_json(entry.vector),
                    stable_json(entry.value),
                    "write",
                    entry.source_order,
                    depth,
                    now,
                ),
            )
            for component, counter in entry.vector.items():
                connection.execute(
                    "INSERT INTO version_components(version_id, replica_id, counter) VALUES(?,?,?)",
                    (entry.version_id, component, counter),
                )
            for component, counter in entry.parent_vector.items():
                connection.execute(
                    "INSERT INTO parent_components(version_id, replica_id, counter) VALUES(?,?,?)",
                    (entry.version_id, component, counter),
                )
            if entry.parent_version_id is not None:
                connection.execute(
                    "INSERT INTO version_edges(version_id, parent_version_id) VALUES(?,?)",
                    (entry.version_id, entry.parent_version_id),
                )
            report.versions_accepted += 1

        for log in accepted_logs:
            connection.execute(
                "INSERT INTO replica_log_entries("
                "log_id, replica_id, station_id, observed_at, record_key, log_seq, "
                "action, version_id, vector_json, value_json, availability, source_order, "
                "phase, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    log.entry_id,
                    log.replica_id,
                    log.station_id,
                    log.observed_at,
                    log.record_key,
                    log.log_seq,
                    log.action,
                    log.version.version_id,
                    stable_json(log.version.vector),
                    stable_json(log.version.value),
                    int(log.availability),
                    log.source_order,
                    PHASE_INGEST,
                    now,
                ),
            )

        heads: dict[tuple[str, str], tuple[int, LogEntry]] = {}
        for log in accepted_logs:
            key = (log.replica_id, log.record_key)
            existing = heads.get(key)
            if existing is None or log.log_seq > existing[0]:
                heads[key] = (log.log_seq, log)
        for (replica_id, record_key), (_, log) in sorted(heads.items()):
            connection.execute(
                "INSERT INTO replica_record_state("
                "replica_id, record_key, station_id, observed_at, version_id, vector_json, "
                "value_json, available, availability_reason, updated_phase, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    replica_id,
                    record_key,
                    log.station_id,
                    log.observed_at,
                    log.version.version_id,
                    stable_json(log.version.vector),
                    stable_json(log.version.value),
                    int(log.availability),
                    "online" if log.availability else "faulted-not-recovered",
                    PHASE_INGEST,
                    now,
                ),
            )
        for recovery in recovery_events:
            connection.execute(
                "INSERT INTO recovery_events("
                "event_id, station_id, from_time, to_time, recovered_replica, status, "
                "source_order, processed_at) VALUES(?,?,?,?,?,?,?,NULL)",
                (
                    recovery.event_id,
                    recovery.station_id,
                    recovery.from_time,
                    recovery.to_time,
                    recovery.recovered_replica,
                    "pending",
                    recovery.source_order,
                ),
            )

        for rejection in rejections:
            _record_rejection(
                connection,
                report,
                rejection[0],
                rejection[1],
                rejection[2],
                rejection[3],
                rejection[4],
                rejection[5],
                rejection[6],
                rejection[7],
                now,
            )

        seed = manifest.get("seed")
        connection.execute(
            "INSERT INTO meta(key, value) VALUES('seed', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(seed),),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES('fixture_dir', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(directory),),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES('fixture_sha256', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(manifest.get("input_sha256", "")),),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES('ingest_report', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (stable_json(report.as_dict()),),
        )
    return report
