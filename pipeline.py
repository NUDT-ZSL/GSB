"""Incremental SQLite storage pipeline for instrument measurement streams.

The module intentionally keeps the ingestion path and the independent full
rebuild implementation in separate files.  This file owns the incremental
path: one SQLite transaction per source batch, append-only arrival and version
history, and recomputation of only the visible version keys touched by a
batch.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence


SCHEMA_VERSION = "1"
UNIT_ALIASES = {
    "c": "C",
    "degc": "C",
    "degreec": "C",
    "celsius": "C",
    "摄氏度": "C",
    "kpa": "kPa",
    "千帕": "kPa",
    "mv": "mV",
    "millivolt": "mV",
    "毫伏": "mV",
    "mm": "mm",
    "millimeter": "mm",
    "毫米": "mm",
}


class PipelineError(RuntimeError):
    """Raised for invalid input or an unsafe incremental continuation."""


@dataclass(frozen=True)
class InstrumentDeclaration:
    instrument_id: str
    canonical_unit: str
    dedup_scheme: str
    late_window_ticks: int


@dataclass(frozen=True)
class ReconnectEvent:
    after_arrival_seq: int
    gap_ticks: int


@dataclass(frozen=True)
class BatchPlan:
    batch_id: str
    records: Sequence[dict[str, Any]]
    fingerprint: str


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS instruments (
    instrument_id TEXT PRIMARY KEY,
    canonical_unit TEXT NOT NULL,
    dedup_scheme TEXT NOT NULL CHECK (dedup_scheme IN ('A', 'B')),
    late_window_ticks INTEGER NOT NULL CHECK (late_window_ticks >= 0)
);

CREATE TABLE IF NOT EXISTS reconnect_events (
    event_index INTEGER PRIMARY KEY,
    gateway_id TEXT,
    after_arrival_seq INTEGER NOT NULL,
    after_base_seq INTEGER,
    gap_ticks INTEGER NOT NULL CHECK (gap_ticks >= 0),
    resent_base_seqs_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    first_arrival_seq INTEGER NOT NULL,
    last_arrival_seq INTEGER NOT NULL,
    record_count INTEGER NOT NULL CHECK (record_count >= 0),
    fingerprint TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'committed')),
    committed_at_utc TEXT
);

CREATE TABLE IF NOT EXISTS arrivals (
    arrival_seq INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    instrument_id TEXT NOT NULL REFERENCES instruments(instrument_id),
    gateway_id TEXT NOT NULL,
    measurement_tick INTEGER NOT NULL,
    measurement_value REAL,
    raw_unit TEXT NOT NULL,
    normalized_unit TEXT NOT NULL,
    original_arrival_seq INTEGER,
    source_type TEXT,
    logical_arrival_tick INTEGER NOT NULL,
    late_ticks INTEGER NOT NULL,
    dedup_scheme TEXT NOT NULL,
    dedup_key_normalized TEXT NOT NULL,
    version_key TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (
        decision IN ('accepted', 'merged_redundant', 'isolated')
    ),
    is_boundary INTEGER NOT NULL DEFAULT 0 CHECK (is_boundary IN (0, 1)),
    over_window_ticks INTEGER NOT NULL DEFAULT 0 CHECK (over_window_ticks >= 0),
    window_basis TEXT NOT NULL,
    version_id INTEGER
);

CREATE TABLE IF NOT EXISTS record_versions (
    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
    arrival_seq INTEGER NOT NULL UNIQUE REFERENCES arrivals(arrival_seq),
    batch_id TEXT NOT NULL REFERENCES batches(batch_id),
    version_key TEXT NOT NULL,
    version_seq INTEGER NOT NULL,
    instrument_id TEXT NOT NULL,
    gateway_id TEXT NOT NULL,
    measurement_tick INTEGER NOT NULL,
    logical_arrival_tick INTEGER NOT NULL,
    late_ticks INTEGER NOT NULL,
    dedup_scheme TEXT NOT NULL,
    dedup_key_normalized TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (
        decision IN ('accepted', 'merged_redundant', 'isolated')
    ),
    is_visible_candidate INTEGER NOT NULL CHECK (is_visible_candidate IN (0, 1)),
    measurement_value REAL,
    raw_unit TEXT NOT NULL,
    unit TEXT NOT NULL,
    original_arrival_seq INTEGER,
    source_type TEXT,
    previous_version_id INTEGER REFERENCES record_versions(version_id),
    previous_visible_version_id INTEGER REFERENCES record_versions(version_id),
    merged_into_version_id INTEGER REFERENCES record_versions(version_id),
    over_window_ticks INTEGER NOT NULL DEFAULT 0,
    basis TEXT NOT NULL,
    UNIQUE (version_key, version_seq)
);

CREATE INDEX IF NOT EXISTS idx_versions_key_arrival
    ON record_versions(version_key, arrival_seq);
CREATE INDEX IF NOT EXISTS idx_versions_dedup
    ON record_versions(dedup_key_normalized, is_visible_candidate, arrival_seq);

CREATE TABLE IF NOT EXISTS visible_measurements (
    version_key TEXT PRIMARY KEY,
    instrument_id TEXT NOT NULL,
    measurement_tick INTEGER NOT NULL,
    gateway_id TEXT NOT NULL,
    measurement_value REAL,
    measurement_unit TEXT,
    batch_id TEXT NOT NULL,
    value_source_version_id INTEGER,
    value_source_batch_id TEXT,
    unit_source_version_id INTEGER,
    unit_source_batch_id TEXT,
    source_version_id INTEGER NOT NULL,
    source_arrival_seq INTEGER NOT NULL,
    source_logical_arrival_tick INTEGER NOT NULL,
    updated_by_batch TEXT NOT NULL,
    UNIQUE (instrument_id, measurement_tick)
);

CREATE TABLE IF NOT EXISTS visible_field_provenance (
    version_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_value TEXT,
    source_version_id INTEGER NOT NULL,
    source_batch_id TEXT NOT NULL,
    source_arrival_seq INTEGER NOT NULL,
    source_logical_arrival_tick INTEGER NOT NULL,
    PRIMARY KEY (version_key, field_name)
);

CREATE TABLE IF NOT EXISTS change_log (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    arrival_seq INTEGER NOT NULL,
    version_key TEXT NOT NULL,
    operation TEXT NOT NULL CHECK (
        operation IN ('DELETE', 'INSERT', 'ISOLATE')
    ),
    source_version_id INTEGER,
    source_batch_id TEXT,
    old_row_json TEXT,
    new_row_json TEXT,
    basis TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_change_batch
    ON change_log(batch_id, change_id);

CREATE TABLE IF NOT EXISTS late_isolations (
    isolation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    version_id INTEGER NOT NULL UNIQUE REFERENCES record_versions(version_id),
    batch_id TEXT NOT NULL,
    arrival_seq INTEGER NOT NULL,
    instrument_id TEXT NOT NULL,
    measurement_tick INTEGER NOT NULL,
    gateway_id TEXT NOT NULL,
    logical_arrival_tick INTEGER NOT NULL,
    late_ticks INTEGER NOT NULL,
    window_ticks INTEGER NOT NULL,
    over_window_ticks INTEGER NOT NULL,
    basis TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS key_metrics (
    instrument_id TEXT NOT NULL,
    measurement_tick INTEGER NOT NULL,
    version_key TEXT NOT NULL,
    observed_count INTEGER NOT NULL,
    accepted_count INTEGER NOT NULL,
    merged_count INTEGER NOT NULL,
    isolated_count INTEGER NOT NULL,
    visible_count INTEGER NOT NULL,
    completeness_ratio REAL NOT NULL,
    retention_ratio REAL NOT NULL,
    duplicate_rate REAL NOT NULL,
    late_isolation_rate REAL NOT NULL,
    PRIMARY KEY (instrument_id, measurement_tick)
);

CREATE TABLE IF NOT EXISTS instrument_metrics (
    instrument_id TEXT PRIMARY KEY,
    observed_key_count INTEGER NOT NULL,
    visible_key_count INTEGER NOT NULL,
    observed_record_count INTEGER NOT NULL,
    accepted_count INTEGER NOT NULL,
    merged_count INTEGER NOT NULL,
    isolated_count INTEGER NOT NULL,
    completeness_rate REAL NOT NULL,
    duplicate_rate REAL NOT NULL,
    late_isolation_rate REAL NOT NULL
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PipelineError(f"无法读取 JSON 文件 {path}: {exc}") from exc


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise PipelineError(
                        f"{path}:{line_number} 不是合法 JSON: {exc}"
                    ) from exc
                if not isinstance(row, dict):
                    raise PipelineError(f"{path}:{line_number} 必须是一个 JSON 对象")
                rows.append(row)
    except OSError as exc:
        raise PipelineError(f"无法读取记录流 {path}: {exc}") from exc
    return rows


def load_declarations(path: Path) -> dict[str, InstrumentDeclaration]:
    raw = load_json(path)
    if not isinstance(raw, list):
        raise PipelineError("instrument_declarations.json 顶层必须是数组")
    declarations: dict[str, InstrumentDeclaration] = {}
    for item in raw:
        try:
            declaration = InstrumentDeclaration(
                instrument_id=str(item["instrument_id"]),
                canonical_unit=str(item["canonical_unit"]),
                dedup_scheme=str(item["dedup_scheme"]).upper(),
                late_window_ticks=int(item["late_window_ticks"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise PipelineError(f"仪器声明字段无效: {item!r}") from exc
        if declaration.instrument_id in declarations:
            raise PipelineError(f"仪器声明重复: {declaration.instrument_id}")
        if declaration.dedup_scheme not in {"A", "B"}:
            raise PipelineError(
                f"不支持的重复判定方案: {declaration.dedup_scheme}"
            )
        if declaration.late_window_ticks < 0:
            raise PipelineError(
                f"{declaration.instrument_id} 的迟到窗口不能为负数"
            )
        declarations[declaration.instrument_id] = declaration
    return declarations


def load_events(path: Path) -> list[ReconnectEvent]:
    raw = load_json(path)
    if not isinstance(raw, list):
        raise PipelineError("reconnect_events.json 顶层必须是数组")
    events: list[ReconnectEvent] = []
    for item in raw:
        try:
            gap_ticks = int(item["gap_ticks"])
            after_arrival_seq = int(item["after_arrival_seq"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PipelineError(f"重连事件字段无效: {item!r}") from exc
        if gap_ticks < 0:
            raise PipelineError("重连事件的 gap_ticks 不能为负数")
        events.append(ReconnectEvent(after_arrival_seq, gap_ticks))
    return sorted(events, key=lambda event: event.after_arrival_seq)


def normalize_unit(raw_unit: str, canonical_unit: str) -> str:
    compact = raw_unit.strip().lower().replace(" ", "").replace("_", "")
    normalized = UNIT_ALIASES.get(compact, raw_unit.strip())
    if normalized.lower() != canonical_unit.lower():
        raise PipelineError(
            f"单位 {raw_unit!r} 无法归一化为仪器声明的 {canonical_unit!r}"
        )
    return canonical_unit


def logical_arrival_tick(
    arrival_seq: int, events: Sequence[ReconnectEvent]
) -> int:
    """Gaps from an event apply to records strictly after its anchor sequence."""
    return arrival_seq + sum(
        event.gap_ticks
        for event in events
        if event.after_arrival_seq < arrival_seq
    )


def make_version_key(instrument_id: str, measurement_tick: int) -> str:
    return canonical_json([instrument_id, measurement_tick])


def make_dedup_key(
    declaration: InstrumentDeclaration,
    gateway_id: str,
    measurement_tick: int,
) -> str:
    # A keeps the gateway in the identity, so the same tick from two gateways
    # is a version-chain event.  B intentionally collapses gateways and treats
    # repeated reports for the same instrument/tick as redundant merges.
    fields: dict[str, Any] = {
        "instrument_id": declaration.instrument_id,
        "measurement_tick": measurement_tick,
        "scheme": declaration.dedup_scheme,
    }
    if declaration.dedup_scheme == "A":
        fields["gateway_id"] = gateway_id
    return canonical_json(fields)


def batch_fingerprint(records: Sequence[dict[str, Any]]) -> str:
    safe_rows = []
    for record in records:
        safe_rows.append(
            {
                key: record.get(key)
                for key in (
                    "arrival_seq",
                    "batch_id",
                    "gateway_id",
                    "instrument_id",
                    "measurement_tick",
                    "measurement_value",
                    "original_arrival_seq",
                    "source_type",
                    "unit",
                )
            }
        )
    return sha256_json(safe_rows)


def make_batch_plans(records: Iterable[dict[str, Any]]) -> list[BatchPlan]:
    ordered = sorted(records, key=lambda row: int(row.get("arrival_seq", -1)))
    seen_arrivals: set[int] = set()
    grouped: "OrderedDict[str, list[dict[str, Any]]]" = OrderedDict()
    closed_batches: set[str] = set()
    current_batch: str | None = None

    for record in ordered:
        try:
            arrival_seq = int(record["arrival_seq"])
            batch_id = str(record["batch_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise PipelineError(f"记录缺少有效 arrival_seq/batch_id: {record!r}") from exc
        if arrival_seq in seen_arrivals:
            raise PipelineError(f"到达序号重复: {arrival_seq}")
        seen_arrivals.add(arrival_seq)
        if current_batch is not None and batch_id != current_batch:
            closed_batches.add(current_batch)
        if batch_id in closed_batches:
            raise PipelineError(
                f"批次 {batch_id} 的记录在输入中不连续，无法按单事务写入"
            )
        current_batch = batch_id
        grouped.setdefault(batch_id, []).append(record)

    plans: list[BatchPlan] = []
    for batch_id, batch_records in grouped.items():
        plans.append(
            BatchPlan(batch_id, batch_records, batch_fingerprint(batch_records))
        )
    return plans


def open_database(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    connection.execute("PRAGMA synchronous = FULL")
    connection.executescript(SCHEMA_SQL)
    return connection


def initialize_reference_data(
    connection: sqlite3.Connection,
    declarations: dict[str, InstrumentDeclaration],
    events: Sequence[ReconnectEvent],
    raw_events: Sequence[dict[str, Any]],
) -> None:
    declarations_fp = sha256_json(
        [
            {
                "instrument_id": item.instrument_id,
                "canonical_unit": item.canonical_unit,
                "dedup_scheme": item.dedup_scheme,
                "late_window_ticks": item.late_window_ticks,
            }
            for item in declarations.values()
        ]
    )
    events_fp = sha256_json(
        [
            {
                "after_arrival_seq": item.after_arrival_seq,
                "gap_ticks": item.gap_ticks,
            }
            for item in events
        ]
    )

    connection.execute("BEGIN IMMEDIATE")
    try:
        existing_declarations = connection.execute(
            "SELECT value FROM meta WHERE key = 'declarations_fingerprint'"
        ).fetchone()
        existing_events = connection.execute(
            "SELECT value FROM meta WHERE key = 'events_fingerprint'"
        ).fetchone()
        has_batches = connection.execute(
            "SELECT 1 FROM batches LIMIT 1"
        ).fetchone()
        if has_batches:
            if existing_declarations and existing_declarations["value"] != declarations_fp:
                raise PipelineError(
                    "数据库已有批次，但仪器声明已变化；请重建数据库后再续算"
                )
            if existing_events and existing_events["value"] != events_fp:
                raise PipelineError(
                    "数据库已有批次，但重连事件已变化；请重建数据库后再续算"
                )

        if not has_batches:
            connection.execute("DELETE FROM instruments")
        connection.executemany(
            """
            INSERT INTO instruments(
                instrument_id, canonical_unit, dedup_scheme, late_window_ticks
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(instrument_id) DO UPDATE SET
                canonical_unit = excluded.canonical_unit,
                dedup_scheme = excluded.dedup_scheme,
                late_window_ticks = excluded.late_window_ticks
            """,
            [
                (
                    item.instrument_id,
                    item.canonical_unit,
                    item.dedup_scheme,
                    item.late_window_ticks,
                )
                for item in declarations.values()
            ],
        )

        connection.execute("DELETE FROM reconnect_events")
        for index, item in enumerate(raw_events):
            connection.execute(
                """
                INSERT INTO reconnect_events(
                    event_index, gateway_id, after_arrival_seq, after_base_seq,
                    gap_ticks, resent_base_seqs_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    index,
                    item.get("gateway_id"),
                    int(item["after_arrival_seq"]),
                    item.get("after_base_seq"),
                    int(item["gap_ticks"]),
                    canonical_json(item.get("resent_base_seqs", [])),
                ),
            )

        for key, value in (
            ("schema_version", SCHEMA_VERSION),
            ("declarations_fingerprint", declarations_fp),
            ("events_fingerprint", events_fp),
        ):
            connection.execute(
                """
                INSERT INTO meta(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def _prior_version(
    connection: sqlite3.Connection, version_key: str
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT version_id, is_visible_candidate
        FROM record_versions
        WHERE version_key = ?
        ORDER BY arrival_seq DESC, version_id DESC
        LIMIT 1
        """,
        (version_key,),
    ).fetchone()


def _prior_visible_version(
    connection: sqlite3.Connection, dedup_key_normalized: str
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT version_id, batch_id, arrival_seq
        FROM record_versions
        WHERE dedup_key_normalized = ?
          AND is_visible_candidate = 1
        ORDER BY arrival_seq DESC, version_id DESC
        LIMIT 1
        """,
        (dedup_key_normalized,),
    ).fetchone()


def _next_version_seq(connection: sqlite3.Connection, version_key: str) -> int:
    row = connection.execute(
        "SELECT COALESCE(MAX(version_seq), 0) + 1 AS next_seq "
        "FROM record_versions WHERE version_key = ?",
        (version_key,),
    ).fetchone()
    return int(row["next_seq"])


def _insert_change(
    connection: sqlite3.Connection,
    *,
    batch_id: str,
    arrival_seq: int,
    version_key: str,
    operation: str,
    source_version_id: int | None,
    source_batch_id: str | None,
    old_row: dict[str, Any] | None,
    new_row: dict[str, Any] | None,
    basis: str,
) -> None:
    connection.execute(
        """
        INSERT INTO change_log(
            batch_id, arrival_seq, version_key, operation,
            source_version_id, source_batch_id,
            old_row_json, new_row_json, basis, created_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            arrival_seq,
            version_key,
            operation,
            source_version_id,
            source_batch_id,
            canonical_json(old_row) if old_row is not None else None,
            canonical_json(new_row) if new_row is not None else None,
            basis,
            utc_now(),
        ),
    )


def _visible_row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def recompute_visible_key(
    connection: sqlite3.Connection,
    *,
    version_key: str,
    batch_id: str,
    arrival_seq: int,
    basis: str,
) -> dict[str, int]:
    """Recompute exactly one version key and emit its visible-state diff."""
    old_row = connection.execute(
        "SELECT * FROM visible_measurements WHERE version_key = ?",
        (version_key,),
    ).fetchone()
    old_dict = _visible_row_dict(old_row)

    candidates = connection.execute(
        """
        SELECT *
        FROM record_versions
        WHERE version_key = ?
          AND is_visible_candidate = 1
        ORDER BY arrival_seq ASC, version_id ASC
        """,
        (version_key,),
    ).fetchall()

    new_dict: dict[str, Any] | None = None
    provenance: list[tuple[Any, ...]] = []
    if candidates:
        first = candidates[0]
        primary = candidates[-1]
        value_source = next(
            (
                candidate
                for candidate in reversed(candidates)
                if candidate["measurement_value"] is not None
            ),
            None,
        )
        unit_source = next(
            (
                candidate
                for candidate in reversed(candidates)
                if candidate["unit"] is not None
            ),
            None,
        )
        value_version = value_source or primary
        unit_version = unit_source or primary
        batch_source = value_version
        new_dict = {
            "version_key": version_key,
            "instrument_id": primary["instrument_id"],
            "measurement_tick": primary["measurement_tick"],
            "gateway_id": batch_source["gateway_id"],
            "measurement_value": (
                value_source["measurement_value"] if value_source else None
            ),
            "measurement_unit": unit_source["unit"] if unit_source else None,
            "batch_id": batch_source["batch_id"],
            "value_source_version_id": (
                value_source["version_id"] if value_source else None
            ),
            "value_source_batch_id": (
                value_source["batch_id"] if value_source else None
            ),
            "unit_source_version_id": (
                unit_source["version_id"] if unit_source else None
            ),
            "unit_source_batch_id": (
                unit_source["batch_id"] if unit_source else None
            ),
            "source_version_id": primary["version_id"],
            "source_arrival_seq": primary["arrival_seq"],
            "source_logical_arrival_tick": primary["logical_arrival_tick"],
            "updated_by_batch": batch_id,
        }

        provenance_specs = [
            (
                "instrument_id",
                str(primary["instrument_id"]),
                first["version_id"],
                first["batch_id"],
                first["arrival_seq"],
                first["logical_arrival_tick"],
            ),
            (
                "measurement_tick",
                str(primary["measurement_tick"]),
                first["version_id"],
                first["batch_id"],
                first["arrival_seq"],
                first["logical_arrival_tick"],
            ),
            (
                "gateway_id",
                str(batch_source["gateway_id"]),
                batch_source["version_id"],
                batch_source["batch_id"],
                batch_source["arrival_seq"],
                batch_source["logical_arrival_tick"],
            ),
            (
                "measurement_value",
                (
                    str(value_source["measurement_value"])
                    if value_source
                    else None
                ),
                value_version["version_id"],
                value_version["batch_id"],
                value_version["arrival_seq"],
                value_version["logical_arrival_tick"],
            ),
            (
                "unit",
                str(unit_source["unit"]) if unit_source else None,
                unit_version["version_id"],
                unit_version["batch_id"],
                unit_version["arrival_seq"],
                unit_version["logical_arrival_tick"],
            ),
            (
                "batch_id",
                str(batch_source["batch_id"]),
                batch_source["version_id"],
                batch_source["batch_id"],
                batch_source["arrival_seq"],
                batch_source["logical_arrival_tick"],
            ),
        ]
        provenance = [
            (version_key, *spec) for spec in provenance_specs
        ]

    changed = old_dict != new_dict
    if not changed:
        return {"deletes": 0, "inserts": 0}

    deletes = 0
    inserts = 0
    if old_dict is not None:
        connection.execute(
            "DELETE FROM visible_measurements WHERE version_key = ?",
            (version_key,),
        )
        connection.execute(
            "DELETE FROM visible_field_provenance WHERE version_key = ?",
            (version_key,),
        )
        _insert_change(
            connection,
            batch_id=batch_id,
            arrival_seq=arrival_seq,
            version_key=version_key,
            operation="DELETE",
            source_version_id=old_dict.get("source_version_id"),
            source_batch_id=old_dict.get("batch_id"),
            old_row=old_dict,
            new_row=None,
            basis=basis,
        )
        deletes = 1

    if new_dict is not None:
        connection.execute(
            """
            INSERT INTO visible_measurements(
                version_key, instrument_id, measurement_tick, gateway_id,
                measurement_value, measurement_unit, batch_id,
                value_source_version_id, value_source_batch_id,
                unit_source_version_id, unit_source_batch_id,
                source_version_id, source_arrival_seq,
                source_logical_arrival_tick, updated_by_batch
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                new_dict["version_key"],
                new_dict["instrument_id"],
                new_dict["measurement_tick"],
                new_dict["gateway_id"],
                new_dict["measurement_value"],
                new_dict["measurement_unit"],
                new_dict["batch_id"],
                new_dict["value_source_version_id"],
                new_dict["value_source_batch_id"],
                new_dict["unit_source_version_id"],
                new_dict["unit_source_batch_id"],
                new_dict["source_version_id"],
                new_dict["source_arrival_seq"],
                new_dict["source_logical_arrival_tick"],
                new_dict["updated_by_batch"],
            ),
        )
        connection.executemany(
            """
            INSERT INTO visible_field_provenance(
                version_key, field_name, field_value, source_version_id,
                source_batch_id, source_arrival_seq,
                source_logical_arrival_tick
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            provenance,
        )
        _insert_change(
            connection,
            batch_id=batch_id,
            arrival_seq=arrival_seq,
            version_key=version_key,
            operation="INSERT",
            source_version_id=new_dict["source_version_id"],
            source_batch_id=new_dict["batch_id"],
            old_row=None,
            new_row=new_dict,
            basis=basis,
        )
        inserts = 1

    return {"deletes": deletes, "inserts": inserts}


def _process_record(
    connection: sqlite3.Connection,
    record: dict[str, Any],
    *,
    declarations: dict[str, InstrumentDeclaration],
    events: Sequence[ReconnectEvent],
) -> dict[str, int]:
    try:
        arrival_seq = int(record["arrival_seq"])
        batch_id = str(record["batch_id"])
        instrument_id = str(record["instrument_id"])
        gateway_id = str(record["gateway_id"])
        measurement_tick = int(record["measurement_tick"])
        raw_unit = str(record["unit"])
        source_type = record.get("source_type")
        original_arrival_seq = record.get("original_arrival_seq")
        measurement_value = record.get("measurement_value")
        if measurement_value is not None:
            measurement_value = float(measurement_value)
    except (KeyError, TypeError, ValueError) as exc:
        raise PipelineError(f"测量记录字段无效: {record!r}") from exc

    declaration = declarations.get(instrument_id)
    if declaration is None:
        raise PipelineError(f"记录 {arrival_seq} 引用了未声明的仪器 {instrument_id}")

    normalized_unit = normalize_unit(raw_unit, declaration.canonical_unit)
    logical_tick = logical_arrival_tick(arrival_seq, events)
    late_ticks = logical_tick - measurement_tick
    is_boundary = int(late_ticks == declaration.late_window_ticks)
    version_key = make_version_key(instrument_id, measurement_tick)
    dedup_key = make_dedup_key(declaration, gateway_id, measurement_tick)

    prior_version = _prior_version(connection, version_key)
    previous_version_id = prior_version["version_id"] if prior_version else None
    previous_visible_version_id = (
        prior_version["version_id"]
        if prior_version and prior_version["is_visible_candidate"]
        else None
    )
    if previous_visible_version_id is None:
        previous_visible = connection.execute(
            """
            SELECT version_id FROM record_versions
            WHERE version_key = ? AND is_visible_candidate = 1
            ORDER BY arrival_seq DESC LIMIT 1
            """,
            (version_key,),
        ).fetchone()
        if previous_visible:
            previous_visible_version_id = previous_visible["version_id"]

    if late_ticks > declaration.late_window_ticks:
        decision = "isolated"
        over_window_ticks = late_ticks - declaration.late_window_ticks
        is_visible_candidate = 0
        merged_into_version_id = None
        basis = (
            f"late_ticks={late_ticks} > late_window_ticks="
            f"{declaration.late_window_ticks}; right endpoint exclusive; "
            f"over_window_ticks={over_window_ticks}; batch_id={batch_id}"
        )
    else:
        prior_dedup = _prior_visible_version(connection, dedup_key)
        if prior_dedup is None:
            decision = "accepted"
            merged_into_version_id = None
            basis = (
                f"late_ticks={late_ticks} <= late_window_ticks="
                f"{declaration.late_window_ticks}; "
                + (
                    "right endpoint inclusive; "
                    if is_boundary
                    else ""
                )
                + f"dedup_key={dedup_key}"
            )
        else:
            decision = "merged_redundant"
            merged_into_version_id = prior_dedup["version_id"]
            basis = (
                f"late_ticks={late_ticks} <= late_window_ticks="
                f"{declaration.late_window_ticks}; "
                + (
                    "right endpoint inclusive; "
                    if is_boundary
                    else ""
                )
                + f"merged_into_version_id={merged_into_version_id}; "
                f"dedup_key={dedup_key}"
            )
        over_window_ticks = 0
        is_visible_candidate = 1

    version_seq = _next_version_seq(connection, version_key)
    connection.execute(
        """
        INSERT INTO arrivals(
            arrival_seq, batch_id, instrument_id, gateway_id, measurement_tick,
            measurement_value, raw_unit, normalized_unit, original_arrival_seq,
            source_type, logical_arrival_tick, late_ticks, dedup_scheme,
            dedup_key_normalized, version_key, decision, is_boundary,
            over_window_ticks, window_basis, version_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            arrival_seq,
            batch_id,
            instrument_id,
            gateway_id,
            measurement_tick,
            measurement_value,
            raw_unit,
            normalized_unit,
            original_arrival_seq,
            source_type,
            logical_tick,
            late_ticks,
            declaration.dedup_scheme,
            dedup_key,
            version_key,
            decision,
            is_boundary,
            over_window_ticks,
            basis,
            None,
        ),
    )
    cursor = connection.execute(
        """
        INSERT INTO record_versions(
            arrival_seq, batch_id, version_key, version_seq, instrument_id,
            gateway_id, measurement_tick, logical_arrival_tick, late_ticks,
            dedup_scheme, dedup_key_normalized, decision,
            is_visible_candidate, measurement_value, raw_unit, unit,
            original_arrival_seq, source_type, previous_version_id,
            previous_visible_version_id, merged_into_version_id,
            over_window_ticks, basis
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            arrival_seq,
            batch_id,
            version_key,
            version_seq,
            instrument_id,
            gateway_id,
            measurement_tick,
            logical_tick,
            late_ticks,
            declaration.dedup_scheme,
            dedup_key,
            decision,
            is_visible_candidate,
            measurement_value,
            raw_unit,
            normalized_unit,
            original_arrival_seq,
            source_type,
            previous_version_id,
            previous_visible_version_id,
            merged_into_version_id,
            over_window_ticks,
            basis,
        ),
    )
    version_id = int(cursor.lastrowid)
    connection.execute(
        "UPDATE arrivals SET version_id = ? WHERE arrival_seq = ?",
        (version_id, arrival_seq),
    )

    if decision == "isolated":
        connection.execute(
            """
            INSERT INTO late_isolations(
                version_id, batch_id, arrival_seq, instrument_id,
                measurement_tick, gateway_id, logical_arrival_tick,
                late_ticks, window_ticks, over_window_ticks, basis
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                batch_id,
                arrival_seq,
                instrument_id,
                measurement_tick,
                gateway_id,
                logical_tick,
                late_ticks,
                declaration.late_window_ticks,
                over_window_ticks,
                basis,
            ),
        )
        _insert_change(
            connection,
            batch_id=batch_id,
            arrival_seq=arrival_seq,
            version_key=version_key,
            operation="ISOLATE",
            source_version_id=version_id,
            source_batch_id=batch_id,
            old_row=None,
            new_row={
                "arrival_seq": arrival_seq,
                "decision": decision,
                "late_ticks": late_ticks,
                "window_ticks": declaration.late_window_ticks,
                "over_window_ticks": over_window_ticks,
            },
            basis=basis,
        )
        return {"deletes": 0, "inserts": 0, "isolated": 1, "accepted": 0}

    diff = recompute_visible_key(
        connection,
        version_key=version_key,
        batch_id=batch_id,
        arrival_seq=arrival_seq,
        basis=basis,
    )
    return {
        "deletes": diff["deletes"],
        "inserts": diff["inserts"],
        "isolated": 0,
        "accepted": 1,
    }


def ingest_records(
    *,
    db_path: Path,
    records_path: Path,
    declarations_path: Path,
    events_path: Path,
    limit_batches: int | None = None,
    fail_after_records: int | None = None,
) -> dict[str, Any]:
    declarations = load_declarations(declarations_path)
    raw_events = load_json(events_path)
    events = load_events(events_path)
    records = load_jsonl(records_path)
    plans = make_batch_plans(records)

    connection = open_database(db_path)
    stats: dict[str, Any] = {
        "batches_seen": len(plans),
        "batches_committed": 0,
        "batches_skipped": 0,
        "records_written": 0,
        "isolated_records": 0,
        "visible_deletes": 0,
        "visible_inserts": 0,
        "boundary_accepts": 0,
        "boundary_isolations": 0,
    }
    try:
        initialize_reference_data(connection, declarations, events, raw_events)
        processed_this_run = 0
        for plan in plans:
            existing = connection.execute(
                """
                SELECT fingerprint, status
                FROM batches
                WHERE batch_id = ?
                """,
                (plan.batch_id,),
            ).fetchone()
            if existing is not None:
                if existing["status"] != "committed":
                    raise PipelineError(
                        f"批次 {plan.batch_id} 处于非提交状态，拒绝续算"
                    )
                if existing["fingerprint"] != plan.fingerprint:
                    raise PipelineError(
                        f"批次 {plan.batch_id} 已提交但输入内容发生变化"
                    )
                stats["batches_skipped"] += 1
                continue

            if limit_batches is not None and processed_this_run >= limit_batches:
                break

            connection.execute("BEGIN IMMEDIATE")
            batch_stats = {
                "deletes": 0,
                "inserts": 0,
                "isolated": 0,
                "accepted": 0,
            }
            try:
                connection.execute(
                    """
                    INSERT INTO batches(
                        batch_id, first_arrival_seq, last_arrival_seq,
                        record_count, fingerprint, status, committed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, 'pending', NULL)
                    """,
                    (
                        plan.batch_id,
                        int(plan.records[0]["arrival_seq"]),
                        int(plan.records[-1]["arrival_seq"]),
                        len(plan.records),
                        plan.fingerprint,
                    ),
                )
                records_processed_in_batch = 0
                for record in plan.records:
                    record_stats = _process_record(
                        connection,
                        record,
                        declarations=declarations,
                        events=events,
                    )
                    for key in batch_stats:
                        batch_stats[key] += record_stats.get(key, 0)
                    records_processed_in_batch += 1
                    if (
                        fail_after_records is not None
                        and records_processed_in_batch >= fail_after_records
                    ):
                        raise PipelineError("测试注入失败：批次事务回滚")

                connection.execute(
                    """
                    UPDATE batches
                    SET status = 'committed', committed_at_utc = ?
                    WHERE batch_id = ?
                    """,
                    (utc_now(), plan.batch_id),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

            processed_this_run += 1
            stats["batches_committed"] += 1
            stats["records_written"] += len(plan.records)
            stats["isolated_records"] += batch_stats["isolated"]
            stats["visible_deletes"] += batch_stats["deletes"]
            stats["visible_inserts"] += batch_stats["inserts"]

        boundary_rows = connection.execute(
            """
            SELECT decision, COUNT(*) AS count
            FROM arrivals
            WHERE is_boundary = 1 OR decision = 'isolated'
            GROUP BY decision
            """
        ).fetchall()
        for row in boundary_rows:
            if row["decision"] == "isolated":
                stats["boundary_isolations"] += int(row["count"])
            else:
                stats["boundary_accepts"] += int(row["count"])

        return stats
    finally:
        connection.close()


def refresh_metrics(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute("DELETE FROM key_metrics")
        connection.execute("DELETE FROM instrument_metrics")
        connection.execute(
            """
            INSERT INTO key_metrics(
                instrument_id, measurement_tick, version_key,
                observed_count, accepted_count, merged_count, isolated_count,
                visible_count, completeness_ratio, retention_ratio,
                duplicate_rate, late_isolation_rate
            )
            SELECT
                a.instrument_id,
                a.measurement_tick,
                a.version_key,
                COUNT(*) AS observed_count,
                SUM(CASE WHEN a.decision = 'accepted' THEN 1 ELSE 0 END),
                SUM(CASE WHEN a.decision = 'merged_redundant' THEN 1 ELSE 0 END),
                SUM(CASE WHEN a.decision = 'isolated' THEN 1 ELSE 0 END),
                CASE WHEN v.version_key IS NULL THEN 0 ELSE 1 END,
                CASE WHEN v.version_key IS NULL THEN 0.0 ELSE 1.0 END,
                (
                    (
                        SUM(CASE WHEN a.decision = 'accepted' THEN 1 ELSE 0 END)
                        + SUM(CASE WHEN a.decision = 'merged_redundant' THEN 1 ELSE 0 END)
                    )
                    * 1.0 / COUNT(*)
                ),
                (
                    SUM(CASE WHEN a.decision = 'merged_redundant' THEN 1 ELSE 0 END)
                    * 1.0 / COUNT(*)
                ),
                (
                    SUM(CASE WHEN a.decision = 'isolated' THEN 1 ELSE 0 END)
                    * 1.0 / COUNT(*)
                )
            FROM arrivals AS a
            LEFT JOIN visible_measurements AS v
              ON v.version_key = a.version_key
            GROUP BY a.instrument_id, a.measurement_tick, a.version_key
            """,
        )
        connection.execute(
            """
            INSERT INTO instrument_metrics(
                instrument_id, observed_key_count, visible_key_count,
                observed_record_count, accepted_count, merged_count,
                isolated_count, completeness_rate, duplicate_rate,
                late_isolation_rate
            )
            SELECT
                instrument_id,
                COUNT(*) AS observed_key_count,
                SUM(visible_count) AS visible_key_count,
                SUM(observed_count) AS observed_record_count,
                SUM(accepted_count) AS accepted_count,
                SUM(merged_count) AS merged_count,
                SUM(isolated_count) AS isolated_count,
                SUM(visible_count) * 1.0 / COUNT(*),
                SUM(merged_count) * 1.0 / SUM(observed_count),
                SUM(isolated_count) * 1.0 / SUM(observed_count)
            FROM key_metrics
            GROUP BY instrument_id
            """
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def _write_json(path: Path, value: Any) -> None:
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
            )


def _query_dicts(
    connection: sqlite3.Connection, sql: str, parameters: Sequence[Any] = ()
) -> list[dict[str, Any]]:
    return [
        {key: row[key] for key in row.keys()}
        for row in connection.execute(sql, parameters).fetchall()
    ]


def export_artifacts(db_path: Path, output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    connection = open_database(db_path)
    try:
        refresh_metrics(connection)
        normalized_rows = _query_dicts(
            connection,
            """
            SELECT
                a.arrival_seq, a.batch_id, a.instrument_id, a.gateway_id,
                a.measurement_tick, a.logical_arrival_tick, a.late_ticks,
                a.dedup_scheme, a.dedup_key_normalized, a.version_key,
                a.decision, a.is_boundary, a.over_window_ticks,
                a.window_basis, a.version_id, a.original_arrival_seq,
                a.source_type
            FROM arrivals AS a
            ORDER BY a.arrival_seq
            """,
        )
        _write_jsonl(output_dir / "normalized_keys.jsonl", normalized_rows)
        _write_jsonl(
            output_dir / "decisions.jsonl",
            _query_dicts(
                connection,
                """
                SELECT
                    a.arrival_seq, a.batch_id, a.instrument_id, a.gateway_id,
                    a.measurement_tick, a.logical_arrival_tick, a.late_ticks,
                    a.dedup_key_normalized, a.version_key, a.decision,
                    a.over_window_ticks, a.window_basis,
                    v.version_id, v.version_seq, v.previous_version_id,
                    v.previous_visible_version_id, v.merged_into_version_id
                FROM arrivals AS a
                JOIN record_versions AS v ON v.arrival_seq = a.arrival_seq
                ORDER BY a.arrival_seq
                """,
            ),
        )
        _write_jsonl(
            output_dir / "version_chain.jsonl",
            _query_dicts(
                connection,
                """
                SELECT *
                FROM record_versions
                ORDER BY version_key, version_seq
                """,
            ),
        )
        _write_jsonl(
            output_dir / "visible_measurements.jsonl",
            _query_dicts(
                connection,
                """
                SELECT *
                FROM visible_measurements
                ORDER BY instrument_id, measurement_tick
                """,
            ),
        )
        provenance_rows = _query_dicts(
            connection,
            """
            SELECT *
            FROM visible_field_provenance
            ORDER BY version_key, field_name
            """,
        )
        provenance_by_key: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        for row in provenance_rows:
            key = row["version_key"]
            entry = provenance_by_key.setdefault(key, {"version_key": key, "fields": {}})
            entry["fields"][row["field_name"]] = {
                "field_value": row["field_value"],
                "source_version_id": row["source_version_id"],
                "source_batch_id": row["source_batch_id"],
                "source_arrival_seq": row["source_arrival_seq"],
                "source_logical_arrival_tick": row[
                    "source_logical_arrival_tick"
                ],
            }
        _write_jsonl(
            output_dir / "visible_provenance.jsonl",
            provenance_by_key.values(),
        )
        _write_jsonl(
            output_dir / "change_diff.jsonl",
            _query_dicts(
                connection,
                "SELECT * FROM change_log ORDER BY change_id",
            ),
        )
        _write_jsonl(
            output_dir / "late_isolations.jsonl",
            _query_dicts(
                connection,
                "SELECT * FROM late_isolations ORDER BY isolation_id",
            ),
        )

        key_metrics = _query_dicts(
            connection,
            """
            SELECT *
            FROM key_metrics
            ORDER BY instrument_id, measurement_tick
            """,
        )
        instrument_metrics = _query_dicts(
            connection,
            "SELECT * FROM instrument_metrics ORDER BY instrument_id",
        )
        if key_metrics:
            with (output_dir / "key_metrics.csv").open(
                "w", encoding="utf-8", newline=""
            ) as handle:
                writer = csv.DictWriter(handle, fieldnames=list(key_metrics[0]))
                writer.writeheader()
                writer.writerows(key_metrics)
        if instrument_metrics:
            with (output_dir / "instrument_metrics.csv").open(
                "w", encoding="utf-8", newline=""
            ) as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=list(instrument_metrics[0])
                )
                writer.writeheader()
                writer.writerows(instrument_metrics)

        batch_rows = _query_dicts(
            connection,
            "SELECT * FROM batches ORDER BY first_arrival_seq",
        )
        isolation_rows = _query_dicts(
            connection,
            "SELECT * FROM late_isolations ORDER BY isolation_id",
        )
        boundary_rows = _query_dicts(
            connection,
            """
            SELECT
                a.arrival_seq, a.batch_id, a.instrument_id, a.measurement_tick,
                a.logical_arrival_tick, a.late_ticks, a.decision,
                a.is_boundary, i.late_window_ticks,
                a.over_window_ticks, a.window_basis
            FROM arrivals AS a
            JOIN instruments AS i
              ON i.instrument_id = a.instrument_id
            WHERE a.is_boundary = 1 OR a.decision = 'isolated'
            ORDER BY a.arrival_seq
            """,
        )
        summary = {
            "schema_version": SCHEMA_VERSION,
            "database": str(db_path),
            "batch_count": len(batch_rows),
            "arrival_count": int(
                connection.execute("SELECT COUNT(*) FROM arrivals").fetchone()[0]
            ),
            "version_count": int(
                connection.execute(
                    "SELECT COUNT(*) FROM record_versions"
                ).fetchone()[0]
            ),
            "visible_key_count": len(
                _query_dicts(connection, "SELECT version_key FROM visible_measurements")
            ),
            "isolated_count": len(isolation_rows),
            "change_count": int(
                connection.execute("SELECT COUNT(*) FROM change_log").fetchone()[0]
            ),
            "batches": batch_rows,
            "boundary_cases": boundary_rows,
            "boundary_accept_count": sum(
                1 for row in boundary_rows if row["decision"] != "isolated"
            ),
            "boundary_isolation_count": sum(
                1 for row in boundary_rows if row["decision"] == "isolated"
            ),
            "boundary_exact_accept_count": sum(
                1 for row in boundary_rows if row["is_boundary"] == 1
            ),
            "boundary_over_window_count": sum(
                1 for row in boundary_rows if row["decision"] == "isolated"
            ),
            "key_metric_count": len(key_metrics),
            "instrument_metric_count": len(instrument_metrics),
        }
        _write_json(output_dir / "summary.json", summary)
        return summary
    finally:
        connection.close()


def run_incremental(
    *,
    db_path: Path,
    records_path: Path,
    declarations_path: Path,
    events_path: Path,
    output_dir: Path,
    limit_batches: int | None = None,
    fail_after_records: int | None = None,
) -> dict[str, Any]:
    ingest_stats = ingest_records(
        db_path=db_path,
        records_path=records_path,
        declarations_path=declarations_path,
        events_path=events_path,
        limit_batches=limit_batches,
        fail_after_records=fail_after_records,
    )
    summary = export_artifacts(db_path, output_dir)
    return {"ingest": ingest_stats, "summary": summary}

