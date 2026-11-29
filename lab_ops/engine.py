"""SQLite materialized-view routing, refresh, and verification engine."""

from __future__ import annotations

import json
import sqlite3
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .samples import load_sample_directory
from .sqlview import ViewDefinition, parse_view_definitions
from .util import (
    canonical_json,
    key_tuple,
    parse_iso_datetime,
    seconds_between,
    sha256_text,
    values_close,
    write_json,
)


BASE_COLUMNS = [
    "session_id",
    "student_id",
    "course_id",
    "lab_id",
    "experiment_type",
    "start_ts",
    "end_ts",
    "status",
    "consumable",
    "grade_mark",
    "event_ts",
    "last_batch_id",
]

BUSINESS_COLUMNS = [
    "student_id",
    "course_id",
    "lab_id",
    "experiment_type",
    "start_ts",
    "end_ts",
    "status",
    "consumable",
    "grade_mark",
]

QUERY_GROUP_EXPRESSIONS = {
    "course_id": "s.course_id",
    "experiment_type": "s.experiment_type",
    "time_bucket": "strftime('%Y-%m-%dT%H:00:00', s.start_ts)",
    "lab_neighbor": "l.neighbor_group",
    "lab_id": "s.lab_id",
    "status": "s.status",
}

NUMERIC_METRICS = {"session_count", "consumable_sum", "consumable_avg"}

STATIC_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  fingerprint TEXT NOT NULL UNIQUE,
  sample_dir TEXT NOT NULL,
  state TEXT NOT NULL,
  created_at TEXT NOT NULL,
  completed_at TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_course (
  course_id TEXT PRIMARY KEY,
  course_name TEXT NOT NULL,
  department TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS dim_lab (
  lab_id TEXT PRIMARY KEY,
  room TEXT NOT NULL,
  lab_kind TEXT NOT NULL,
  neighbor_group TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS lab_sessions (
  session_id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL,
  course_id TEXT NOT NULL,
  lab_id TEXT NOT NULL,
  experiment_type TEXT NOT NULL,
  start_ts TEXT NOT NULL,
  end_ts TEXT,
  status TEXT NOT NULL,
  consumable REAL NOT NULL,
  grade_mark TEXT,
  event_ts TEXT NOT NULL,
  last_batch_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS view_definitions (
  view_name TEXT PRIMARY KEY,
  sql_text TEXT NOT NULL,
  definition_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mv_state (
  run_id TEXT NOT NULL,
  view_name TEXT NOT NULL,
  refresh_count INTEGER NOT NULL DEFAULT 0,
  total_cost REAL NOT NULL DEFAULT 0,
  last_refresh_at TEXT,
  last_batch_id TEXT,
  PRIMARY KEY (run_id, view_name)
);

CREATE TABLE IF NOT EXISTS ingest_batches (
  run_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  logical_ts TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  status TEXT NOT NULL,
  applied_at TEXT NOT NULL,
  completed_at TEXT,
  PRIMARY KEY (run_id, batch_id)
);

CREATE TABLE IF NOT EXISTS dedupe_log (
  run_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  op_seq INTEGER NOT NULL,
  reason TEXT NOT NULL,
  kept_op_seq INTEGER,
  event_ts TEXT,
  payload_json TEXT NOT NULL,
  PRIMARY KEY (run_id, batch_id, session_id, op_seq, reason)
);

CREATE TABLE IF NOT EXISTS dirty_groups (
  run_id TEXT NOT NULL,
  view_name TEXT NOT NULL,
  group_key_json TEXT NOT NULL,
  dirty_at TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  source_keys_json TEXT NOT NULL,
  PRIMARY KEY (run_id, view_name, group_key_json)
);

CREATE TABLE IF NOT EXISTS refresh_ledger (
  ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  view_name TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  trigger_name TEXT NOT NULL,
  group_key_json TEXT NOT NULL,
  old_values_json TEXT NOT NULL,
  new_values_json TEXT NOT NULL,
  source_keys_json TEXT NOT NULL,
  cost REAL NOT NULL,
  changed INTEGER NOT NULL,
  refreshed_at TEXT NOT NULL,
  UNIQUE (run_id, view_name, batch_id, trigger_name, group_key_json)
);

CREATE TABLE IF NOT EXISTS batch_view_state (
  run_id TEXT NOT NULL,
  batch_id TEXT NOT NULL,
  view_name TEXT NOT NULL,
  affected_group_count INTEGER NOT NULL,
  refreshed_group_count INTEGER NOT NULL,
  refresh_cost REAL NOT NULL,
  completed_at TEXT NOT NULL,
  PRIMARY KEY (run_id, batch_id, view_name)
);

CREATE TABLE IF NOT EXISTS query_runs (
  run_id TEXT NOT NULL,
  query_id TEXT NOT NULL,
  at_batch TEXT NOT NULL,
  at_ts TEXT NOT NULL,
  selected_view TEXT,
  final_mode TEXT NOT NULL,
  reason_code TEXT NOT NULL,
  coverage_json TEXT NOT NULL,
  decisions_json TEXT NOT NULL,
  base_result_json TEXT NOT NULL,
  view_result_json TEXT NOT NULL,
  comparison_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (run_id, query_id)
);

CREATE TABLE IF NOT EXISTS view_verification (
  run_id TEXT NOT NULL,
  view_name TEXT NOT NULL,
  consistent INTEGER NOT NULL,
  checked_groups INTEGER NOT NULL,
  baseline_groups INTEGER NOT NULL,
  incremental_groups INTEGER NOT NULL,
  first_mismatch_json TEXT,
  diffs_json TEXT NOT NULL,
  verified_at TEXT NOT NULL,
  PRIMARY KEY (run_id, view_name)
);

CREATE TABLE IF NOT EXISTS boundary_runs (
  run_id TEXT NOT NULL,
  case_id TEXT NOT NULL,
  passed INTEGER NOT NULL,
  result_json TEXT NOT NULL,
  checked_at TEXT NOT NULL,
  PRIMARY KEY (run_id, case_id)
);
"""


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _json_loads(text: str | None, default: Any = None) -> Any:
    if text is None:
        return default
    return json.loads(text)


def _batch_payload_hash(batch: Mapping[str, Any]) -> str:
    return sha256_text(canonical_json(batch))


def _normalize_batch_operation(operation: Mapping[str, Any]) -> dict[str, Any]:
    if operation.get("op", "upsert") != "upsert":
        raise ValueError(f"unsupported batch operation: {operation.get('op')!r}")
    session = deepcopy(operation["session"])
    session_id = str(operation.get("session_id", session.get("session_id", "")))
    if not session_id:
        raise ValueError("operation is missing session_id")
    session["session_id"] = session_id
    for column in BASE_COLUMNS:
        if column == "last_batch_id":
            session.setdefault(column, "")
        elif column not in session:
            session[column] = None
    session["consumable"] = round(float(session["consumable"]), 6)
    return {
        "op_seq": int(operation.get("op_seq", 0)),
        "session_id": session_id,
        "session": session,
    }


def _business_payload(row: Mapping[str, Any] | None) -> str:
    if row is None:
        return ""
    payload = {column: row.get(column) for column in BUSINESS_COLUMNS}
    payload["consumable"] = round(float(payload["consumable"]), 6)
    return canonical_json(payload)


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _ensure_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(STATIC_SCHEMA)


def _ensure_candidate_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TEMP TABLE IF NOT EXISTS candidate_session "
        "AS SELECT * FROM lab_sessions WHERE 0"
    )


def fetch_session(connection: sqlite3.Connection, session_id: str) -> dict[str, Any] | None:
    return _row_to_dict(
        connection.execute(
            "SELECT * FROM lab_sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
    )


def upsert_session(
    connection: sqlite3.Connection, session: Mapping[str, Any], batch_id: str
) -> dict[str, Any]:
    row = {column: session.get(column) for column in BASE_COLUMNS}
    row["session_id"] = str(row["session_id"])
    row["consumable"] = round(float(row["consumable"]), 6)
    row["last_batch_id"] = batch_id
    placeholders = ",".join("?" for _ in BASE_COLUMNS)
    columns = ",".join(BASE_COLUMNS)
    updates = ",".join(
        f"{column}=excluded.{column}" for column in BASE_COLUMNS if column != "session_id"
    )
    connection.execute(
        f"INSERT INTO lab_sessions ({columns}) VALUES ({placeholders}) "
        f"ON CONFLICT(session_id) DO UPDATE SET {updates}",
        [row[column] for column in BASE_COLUMNS],
    )
    return row


def derive_group_memberships(
    connection: sqlite3.Connection,
    view: ViewDefinition,
    session: Mapping[str, Any],
) -> list[dict[str, Any]]:
    _ensure_candidate_table(connection)
    connection.execute("DELETE FROM candidate_session")
    placeholders = ",".join("?" for _ in BASE_COLUMNS)
    connection.execute(
        f"INSERT INTO candidate_session ({','.join(BASE_COLUMNS)}) "
        f"VALUES ({placeholders})",
        [session.get(column) for column in BASE_COLUMNS],
    )
    rows = connection.execute(view.row_membership_sql()).fetchall()
    memberships: list[dict[str, Any]] = []
    for row in rows:
        memberships.append({name: row[name] for name in view.key_names})
    return memberships


def _log_dedupe(
    connection: sqlite3.Connection,
    run_id: str,
    batch_id: str,
    session_id: str,
    op_seq: int,
    reason: str,
    kept_op_seq: int | None,
    event_ts: str | None,
    session: Mapping[str, Any],
) -> None:
    connection.execute(
        "INSERT OR IGNORE INTO dedupe_log "
        "(run_id,batch_id,session_id,op_seq,reason,kept_op_seq,event_ts,payload_json) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            run_id,
            batch_id,
            session_id,
            op_seq,
            reason,
            kept_op_seq,
            event_ts,
            canonical_json(session),
        ),
    )


def _register_dirty_group(
    connection: sqlite3.Connection,
    run_id: str,
    view: ViewDefinition,
    key_values: Mapping[str, Any],
    dirty_at: str,
    batch_id: str,
    source_session_id: str,
) -> None:
    key_json = canonical_json(dict(key_values))
    existing = connection.execute(
        "SELECT dirty_at, source_keys_json FROM dirty_groups "
        "WHERE run_id=? AND view_name=? AND group_key_json=?",
        (run_id, view.name, key_json),
    ).fetchone()
    if existing is None:
        sources = [source_session_id]
        earliest = dirty_at
        connection.execute(
            "INSERT INTO dirty_groups "
            "(run_id,view_name,group_key_json,dirty_at,batch_id,source_keys_json) "
            "VALUES (?,?,?,?,?,?)",
            (
                run_id,
                view.name,
                key_json,
                earliest,
                batch_id,
                canonical_json(sources),
            ),
        )
        return
    sources = set(_json_loads(existing["source_keys_json"], []))
    sources.add(source_session_id)
    earliest = min(existing["dirty_at"], dirty_at)
    connection.execute(
        "UPDATE dirty_groups SET dirty_at=?, source_keys_json=? "
        "WHERE run_id=? AND view_name=? AND group_key_json=?",
        (
            earliest,
            canonical_json(sorted(sources)),
            run_id,
            view.name,
            key_json,
        ),
    )


def apply_and_derive_batch(
    connection: sqlite3.Connection,
    views: Sequence[ViewDefinition],
    batch: Mapping[str, Any],
    run_id: str,
) -> dict[str, Any]:
    """Apply one logical batch and derive affected groups without refreshing."""

    batch_id = str(batch["batch_id"])
    logical_ts = str(batch["logical_ts"])
    normalized = [
        _normalize_batch_operation(operation)
        for operation in batch.get("operations", [])
    ]
    by_session: dict[str, list[dict[str, Any]]] = {}
    for operation in normalized:
        by_session.setdefault(operation["session_id"], []).append(operation)

    changes: list[dict[str, Any]] = []
    deduped: list[dict[str, Any]] = []
    for session_id in sorted(by_session):
        operations = sorted(
            by_session[session_id],
            key=lambda value: (
                value["op_seq"],
                str(value["session"].get("event_ts") or ""),
                canonical_json(value["session"]),
            ),
        )
        winner = operations[-1]
        for loser in operations[:-1]:
            reason = "DUPLICATE_IN_BATCH"
            _log_dedupe(
                connection,
                run_id,
                batch_id,
                session_id,
                loser["op_seq"],
                reason,
                winner["op_seq"],
                loser["session"].get("event_ts"),
                loser["session"],
            )
            deduped.append(
                {
                    "session_id": session_id,
                    "op_seq": loser["op_seq"],
                    "kept_op_seq": winner["op_seq"],
                    "reason": reason,
                }
            )

        old = fetch_session(connection, session_id)
        incoming = winner["session"]
        incoming_event = str(incoming.get("event_ts") or logical_ts)
        if old is not None and _business_payload(old) == _business_payload(incoming):
            reason = "IDENTICAL_REPLAY"
            _log_dedupe(
                connection,
                run_id,
                batch_id,
                session_id,
                winner["op_seq"],
                reason,
                None,
                incoming_event,
                incoming,
            )
            deduped.append(
                {
                    "session_id": session_id,
                    "op_seq": winner["op_seq"],
                    "kept_op_seq": None,
                    "reason": reason,
                }
            )
            continue
        if old is not None and str(old["event_ts"]) > incoming_event:
            reason = "STALE_OUT_OF_ORDER"
            _log_dedupe(
                connection,
                run_id,
                batch_id,
                session_id,
                winner["op_seq"],
                reason,
                None,
                incoming_event,
                incoming,
            )
            deduped.append(
                {
                    "session_id": session_id,
                    "op_seq": winner["op_seq"],
                    "kept_op_seq": None,
                    "reason": reason,
                }
            )
            continue

        new = upsert_session(connection, incoming, batch_id)
        changes.append(
            {
                "session_id": session_id,
                "old": old,
                "new": new,
                "event_ts": incoming_event,
            }
        )

    for change in changes:
        for view in views:
            memberships: list[dict[str, Any]] = []
            if change["old"] is not None:
                memberships.extend(
                    derive_group_memberships(connection, view, change["old"])
                )
            if change["new"] is not None:
                memberships.extend(
                    derive_group_memberships(connection, view, change["new"])
                )
            seen: set[str] = set()
            for membership in memberships:
                key_json = canonical_json(membership)
                if key_json in seen:
                    continue
                seen.add(key_json)
                _register_dirty_group(
                    connection,
                    run_id,
                    view,
                    membership,
                    change["event_ts"],
                    batch_id,
                    change["session_id"],
                )

    return {"changes": changes, "deduped": deduped}


def _metric_definition(metric: str) -> tuple[str, str]:
    if metric == "session_count":
        return "COUNT(*)", "INTEGER"
    if metric == "consumable_sum":
        return "SUM(s.consumable)", "REAL"
    if metric == "consumable_avg":
        return "AVG(s.consumable)", "REAL"
    raise ValueError(f"unsupported query metric: {metric}")


def _view_table_name(view: ViewDefinition) -> str:
    return view.name


def _create_view_table(connection: sqlite3.Connection, view: ViewDefinition) -> None:
    key_columns = ",\n  ".join(f'"{name}" TEXT NOT NULL' for name in view.key_names)
    aggregate_columns = []
    for aggregate in view.aggregates:
        if aggregate.aggregate == "COUNT":
            sql_type = "INTEGER"
        elif aggregate.aggregate in {"SUM", "AVG"}:
            sql_type = "REAL"
        else:
            sql_type = ""
        aggregate_columns.append(f'"{aggregate.alias}" {sql_type}'.rstrip())
    aggregate_sql = ",\n  ".join(aggregate_columns)
    primary_key = ",".join(f'"{name}"' for name in view.key_names)
    connection.execute(
        f'CREATE TABLE IF NOT EXISTS "{_view_table_name(view)}" (\n'
        f"  {key_columns},\n"
        f"  {aggregate_sql},\n"
        "  refreshed_at TEXT NOT NULL,\n"
        "  refresh_batch_id TEXT NOT NULL,\n"
        "  source_row_count INTEGER NOT NULL DEFAULT 0,\n"
        f"  PRIMARY KEY ({primary_key})\n"
        ")"
    )


def _aggregate_select_sql(view: ViewDefinition) -> str:
    return ", ".join(
        f"{aggregate.expression} AS {aggregate.alias}"
        for aggregate in view.aggregates
    )


def full_baseline_rows(
    connection: sqlite3.Connection, view: ViewDefinition
) -> list[dict[str, Any]]:
    cursor = connection.execute(view.sql)
    return [dict(row) for row in cursor.fetchall()]


def compute_group_values(
    connection: sqlite3.Connection,
    view: ViewDefinition,
    key_values: Mapping[str, Any],
) -> dict[str, Any] | None:
    conditions = [f"({view.where_sql})"]
    parameters: list[Any] = []
    group_select = ", ".join(
        f"{expression} AS {name}"
        for name, expression in zip(view.key_names, view.key_expressions)
    )
    for name, expression in zip(view.key_names, view.key_expressions):
        conditions.append(f"({expression}) IS ?")
        parameters.append(key_values.get(name))
    sql = (
        f"SELECT {group_select}, {_aggregate_select_sql(view)} "
        f"FROM {view.from_sql} "
        f"WHERE {' AND '.join(conditions)} "
        f"GROUP BY {', '.join(view.group_expressions)}"
    )
    row = connection.execute(sql, parameters).fetchone()
    return dict(row) if row is not None else None


class LabEngine:
    """Run one resumable sample through ingestion, routing, and verification."""

    def __init__(
        self,
        sample_dir: str | Path,
        db_path: str | Path,
        *,
        reset: bool = False,
        stop_after_batch: str | None = None,
    ) -> None:
        self.sample_dir = Path(sample_dir)
        self.db_path = Path(db_path)
        self.stop_after_batch = stop_after_batch
        self.sample = load_sample_directory(self.sample_dir)
        self.views = parse_view_definitions(self.sample["views"])
        self.view_by_name = {view.name: view for view in self.views}
        self.fingerprint = str(self.sample["fingerprint"])
        self.run_id = f"run_{self.fingerprint[:16]}"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if reset:
            for suffix in ("", "-wal", "-shm"):
                path = Path(str(self.db_path) + suffix)
                if path.exists():
                    path.unlink()
        self.connection = sqlite3.connect(self.db_path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA foreign_keys=ON")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "LabEngine":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def _sync_view_definitions(self) -> None:
        for raw_definition, view in zip(self.sample["views"], self.views):
            self.connection.execute(
                "INSERT INTO view_definitions (view_name, sql_text, definition_json) "
                "VALUES (?,?,?) "
                "ON CONFLICT(view_name) DO UPDATE SET "
                "sql_text=excluded.sql_text, definition_json=excluded.definition_json",
                (view.name, view.sql, canonical_json(raw_definition)),
            )

    def _create_view_tables(self) -> None:
        for view in self.views:
            _create_view_table(self.connection, view)

    def _initialize_database(self) -> None:
        base_as_of = str(self.sample["base_as_of"])
        created_at = _utc_now()
        with self.connection:
            for course in self.sample["courses"]:
                self.connection.execute(
                    "INSERT INTO dim_course "
                    "(course_id,course_name,department,enabled) VALUES (?,?,?,?)",
                    (
                        course["course_id"],
                        course["course_name"],
                        course["department"],
                        int(course.get("enabled", 1)),
                    ),
                )
            for lab in self.sample["labs"]:
                self.connection.execute(
                    "INSERT INTO dim_lab "
                    "(lab_id,room,lab_kind,neighbor_group,enabled) VALUES (?,?,?,?,?)",
                    (
                        lab["lab_id"],
                        lab["room"],
                        lab["lab_kind"],
                        lab["neighbor_group"],
                        int(lab.get("enabled", 1)),
                    ),
                )
            for session in self.sample["sessions"]:
                row = deepcopy(session)
                row["last_batch_id"] = "INITIAL"
                upsert_session(self.connection, row, "INITIAL")
            self._create_view_tables()
            for view in self.views:
                self.connection.execute(
                    "INSERT OR REPLACE INTO mv_state "
                    "(run_id,view_name,refresh_count,total_cost,last_refresh_at,last_batch_id) "
                    "VALUES (?,?,0,0,?,?)",
                    (self.run_id, view.name, base_as_of, "INITIAL"),
                )
                baseline = full_baseline_rows(self.connection, view)
                for row in baseline:
                    self._insert_view_row(view, row, base_as_of, "INITIAL")
                    self.connection.execute(
                        "INSERT OR REPLACE INTO refresh_ledger "
                        "(run_id,view_name,batch_id,trigger_name,group_key_json,"
                        "old_values_json,new_values_json,source_keys_json,cost,changed,refreshed_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            self.run_id,
                            view.name,
                            "INITIAL",
                            "INITIAL",
                            canonical_json(
                                {name: row.get(name) for name in view.key_names}
                            ),
                            "null",
                            canonical_json(row),
                            "[]",
                            0.0,
                            1,
                            base_as_of,
                        ),
                    )
            self.connection.execute(
                "INSERT OR REPLACE INTO runs "
                "(run_id,fingerprint,sample_dir,state,created_at,completed_at) "
                "VALUES (?,?,?,?,?,NULL)",
                (
                    self.run_id,
                    self.fingerprint,
                    str(self.sample_dir.resolve()),
                    "RUNNING",
                    created_at,
                ),
            )
            self._set_meta("base_as_of", base_as_of, commit=False)
            self._set_meta("current_batch", "", commit=False)

    def _set_meta(self, key: str, value: str, *, commit: bool = True) -> None:
        if commit:
            with self.connection:
                self.connection.execute(
                    "INSERT INTO meta (key,value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
        else:
            self.connection.execute(
                "INSERT INTO meta (key,value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def _prepare(self) -> bool:
        """Return True when this is a fresh database initialization."""

        _ensure_schema(self.connection)
        self._sync_view_definitions()
        existing = self.connection.execute("SELECT * FROM runs LIMIT 1").fetchone()
        if existing is None:
            self._initialize_database()
            return True
        if existing["fingerprint"] != self.fingerprint:
            raise RuntimeError(
                "database belongs to a different sample fingerprint; "
                "use --reset or choose another --db path"
            )
        if existing["run_id"] != self.run_id:
            raise RuntimeError("run_id/fingerprint mismatch in local database")
        self._create_view_tables()
        self.connection.execute(
            "UPDATE runs SET sample_dir=? WHERE run_id=?",
            (str(self.sample_dir.resolve()), self.run_id),
        )
        self.connection.commit()
        return False

    def _insert_view_row(
        self,
        view: ViewDefinition,
        values: Mapping[str, Any],
        refreshed_at: str,
        batch_id: str,
    ) -> None:
        columns = list(view.output_names) + [
            "refreshed_at",
            "refresh_batch_id",
            "source_row_count",
        ]
        placeholders = ",".join("?" for _ in columns)
        self.connection.execute(
            f'INSERT INTO "{view.name}" ({",".join(columns)}) VALUES ({placeholders})',
            [
                *[values.get(name) for name in view.output_names],
                refreshed_at,
                batch_id,
                int(values.get("session_count") or 0),
            ],
        )

    def _update_view_row(
        self,
        view: ViewDefinition,
        old_values: Mapping[str, Any],
        new_values: Mapping[str, Any],
        refreshed_at: str,
        batch_id: str,
    ) -> None:
        assignments = [f'"{name}"=?' for name in view.metric_names]
        assignments.extend(
            [
                "refreshed_at=?",
                "refresh_batch_id=?",
                "source_row_count=?",
            ]
        )
        parameters = [new_values.get(name) for name in view.metric_names]
        parameters.extend(
            [
                refreshed_at,
                batch_id,
                int(new_values.get("session_count") or 0),
            ]
        )
        where = " AND ".join(f'"{name}"=?' for name in view.key_names)
        parameters.extend(old_values.get(name) for name in view.key_names)
        self.connection.execute(
            f'UPDATE "{view.name}" SET {",".join(assignments)} WHERE {where}',
            parameters,
        )

    def _delete_view_row(
        self, view: ViewDefinition, key_values: Mapping[str, Any]
    ) -> None:
        where = " AND ".join(f'"{name}"=?' for name in view.key_names)
        self.connection.execute(
            f'DELETE FROM "{view.name}" WHERE {where}',
            [key_values.get(name) for name in view.key_names],
        )

    def _fetch_view_row(
        self, view: ViewDefinition, key_values: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        names = list(view.output_names) + [
            "refreshed_at",
            "refresh_batch_id",
            "source_row_count",
        ]
        where = " AND ".join(f'"{name}"=?' for name in view.key_names)
        row = self.connection.execute(
            f'SELECT {",".join(names)} FROM "{view.name}" WHERE {where}',
            [key_values.get(name) for name in view.key_names],
        ).fetchone()
        return _row_to_dict(row)

    def _load_view_rows(self, view: ViewDefinition) -> list[dict[str, Any]]:
        names = list(view.output_names) + [
            "refreshed_at",
            "refresh_batch_id",
            "source_row_count",
        ]
        order = ",".join(f'"{name}"' for name in view.key_names)
        cursor = self.connection.execute(
            f'SELECT {",".join(names)} FROM "{view.name}" ORDER BY {order}'
        )
        return [dict(row) for row in cursor.fetchall()]

    def _load_dirty_groups(self, view: ViewDefinition) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM dirty_groups WHERE run_id=? AND view_name=? "
            "ORDER BY group_key_json",
            (self.run_id, view.name),
        ).fetchall()
        result = []
        for row in rows:
            result.append(
                {
                    "key_values": _json_loads(row["group_key_json"], {}),
                    "dirty_at": row["dirty_at"],
                    "batch_id": row["batch_id"],
                    "source_keys": _json_loads(row["source_keys_json"], []),
                }
            )
        return result

    def _refresh_groups(
        self,
        view: ViewDefinition,
        dirty_entries: Iterable[Mapping[str, Any]],
        batch_id: str,
        trigger_name: str,
        refreshed_at: str,
    ) -> dict[str, Any]:
        refreshed = 0
        deleted = 0
        inserted = 0
        changed = 0
        total_cost = 0.0
        for entry in dirty_entries:
            key_values = dict(entry["key_values"])
            key_json = canonical_json(key_values)
            old = self._fetch_view_row(view, key_values)
            new = compute_group_values(self.connection, view, key_values)
            is_changed = (
                old is None
                or new is None
                or any(
                    not values_close(old.get(metric), new.get(metric))
                    for metric in view.metric_names
                )
            )
            if new is None and old is not None:
                self._delete_view_row(view, key_values)
                deleted += 1
            elif new is not None and old is None:
                self._insert_view_row(view, new, refreshed_at, batch_id)
                inserted += 1
            elif new is not None and old is not None:
                self._update_view_row(view, old, new, refreshed_at, batch_id)
            cost = float(view.cost_weight)
            total_cost += cost
            refreshed += 1
            if is_changed:
                changed += 1
            self.connection.execute(
                "INSERT OR REPLACE INTO refresh_ledger "
                "(run_id,view_name,batch_id,trigger_name,group_key_json,"
                "old_values_json,new_values_json,source_keys_json,cost,changed,refreshed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.run_id,
                    view.name,
                    batch_id,
                    trigger_name,
                    key_json,
                    canonical_json(old) if old is not None else "null",
                    canonical_json(new) if new is not None else "null",
                    canonical_json(sorted(entry.get("source_keys", []))),
                    cost,
                    1 if is_changed else 0,
                    refreshed_at,
                ),
            )
            self.connection.execute(
                "DELETE FROM dirty_groups "
                "WHERE run_id=? AND view_name=? AND group_key_json=?",
                (self.run_id, view.name, key_json),
            )
        self.connection.execute(
            "UPDATE mv_state SET "
            "refresh_count=refresh_count+?, "
            "total_cost=total_cost+?, "
            "last_refresh_at=?, "
            "last_batch_id=? "
            "WHERE run_id=? AND view_name=?",
            (
                refreshed,
                total_cost,
                refreshed_at,
                batch_id,
                self.run_id,
                view.name,
            ),
        )
        return {
            "view": view.name,
            "trigger": trigger_name,
            "batch_id": batch_id,
            "refreshed_groups": refreshed,
            "inserted_groups": inserted,
            "deleted_groups": deleted,
            "changed_groups": changed,
            "cost": round(total_cost, 6),
        }

    def _auto_refresh_batch(self, batch_id: str, logical_ts: str) -> list[dict[str, Any]]:
        summaries = []
        with self.connection:
            for view in self.views:
                dirty = self._load_dirty_groups(view)
                summary = self._refresh_groups(
                    view,
                    dirty,
                    batch_id,
                    "BATCH",
                    logical_ts,
                )
                ledger = self.connection.execute(
                    "SELECT COUNT(*) AS groups, COALESCE(SUM(cost),0) AS cost "
                    "FROM refresh_ledger WHERE run_id=? AND view_name=? AND batch_id=?",
                    (self.run_id, view.name, batch_id),
                ).fetchone()
                self.connection.execute(
                    "INSERT OR REPLACE INTO batch_view_state "
                    "(run_id,batch_id,view_name,affected_group_count,"
                    "refreshed_group_count,refresh_cost,completed_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (
                        self.run_id,
                        batch_id,
                        view.name,
                        int(ledger["groups"]),
                        int(ledger["groups"]),
                        float(ledger["cost"]),
                        logical_ts,
                    ),
                )
                summaries.append(summary)
            self.connection.execute(
                "UPDATE ingest_batches SET status='COMPLETE', completed_at=? "
                "WHERE run_id=? AND batch_id=?",
                (logical_ts, self.run_id, batch_id),
            )
            self._set_meta("current_batch", batch_id, commit=False)
        return summaries

    def _query_filter_values(self, query: Mapping[str, Any]) -> dict[str, list[Any]]:
        result: dict[str, list[Any]] = {}
        for key, raw_values in (query.get("filters") or {}).items():
            if isinstance(raw_values, (list, tuple, set)):
                values = list(raw_values)
            else:
                values = [raw_values]
            result[str(key)] = values
        return result

    def _implied_filter(self, view: ViewDefinition, key: str, values: Sequence[Any]) -> bool:
        predicates = [
            predicate
            for predicate in view.where_predicates
            if predicate.column == key
        ]
        if not predicates:
            return False
        query_values = {str(value) for value in values}
        for predicate in predicates:
            if predicate.operator in {"=", "IN"}:
                allowed = {str(value) for value in predicate.values}
                if not query_values.issubset(allowed):
                    return False
            elif predicate.operator == "IS NOT NULL":
                if any(value is None for value in values):
                    return False
            elif predicate.operator == "IS NULL":
                if any(value is not None for value in values):
                    return False
        return True

    def _coverage(self, view: ViewDefinition, query: Mapping[str, Any]) -> dict[str, Any]:
        query_groups = [str(value) for value in (query.get("group_by") or [])]
        metrics = [str(value) for value in (query.get("metrics") or [])]
        reason_codes: list[str] = []
        missing_group_keys = [
            name for name in query_groups if name not in view.key_set
        ]
        missing_metrics = [
            name for name in metrics if name not in view.aggregate_by_name
        ]
        unmaterialized_filters: list[str] = []
        implied_filters: list[str] = []
        for key, values in self._query_filter_values(query).items():
            if key in view.key_set:
                continue
            if self._implied_filter(view, key, values):
                implied_filters.append(key)
            else:
                unmaterialized_filters.append(key)

        time_range = query.get("time_range") or {}
        time_range_ok = not time_range or "time_bucket" in view.key_set
        if missing_group_keys:
            reason_codes.append("UNCOVERABLE_MISSING_GROUP_KEY")
        if missing_metrics:
            reason_codes.append("UNCOVERABLE_MISSING_METRIC")
        if unmaterialized_filters:
            reason_codes.append("UNCOVERABLE_UNMATERIALIZED_FILTER")
        if not time_range_ok:
            reason_codes.append("UNCOVERABLE_UNMATERIALIZED_TIME_RANGE")
        if missing_group_keys or missing_metrics or unmaterialized_filters or not time_range_ok:
            conclusion = "UNCOVERABLE"
        elif set(query_groups) == view.key_set:
            conclusion = "DIRECT_HIT"
            reason_codes.append("COVER_EXACT_GROUP")
        else:
            conclusion = "NEEDS_GROUP_RANGE"
            reason_codes.append("COVER_ROLLUP_GROUP")

        if conclusion != "UNCOVERABLE":
            if all(
                key in view.key_set or key in implied_filters
                for key in self._query_filter_values(query)
            ):
                reason_codes.append(
                    "COVER_FILTER_IMPLIED" if implied_filters else "COVER_FILTER_MATERIALIZED"
                )
        return {
            "view": view.name,
            "conclusion": conclusion,
            "reason_codes": reason_codes,
            "query_group_by": query_groups,
            "view_group_by": list(view.key_names),
            "matched_metrics": [name for name in metrics if name in view.aggregate_by_name],
            "missing_group_keys": missing_group_keys,
            "missing_metrics": missing_metrics,
            "implied_filters": implied_filters,
            "unmaterialized_filters": unmaterialized_filters,
            "time_range_materialized": time_range_ok,
        }

    def _group_matches_query(
        self,
        view: ViewDefinition,
        group_values: Mapping[str, Any],
        query: Mapping[str, Any],
    ) -> bool:
        for key, values in self._query_filter_values(query).items():
            if key not in view.key_set:
                continue
            candidate = str(group_values.get(key))
            if candidate not in {str(value) for value in values}:
                return False
        time_range = query.get("time_range") or {}
        if time_range and "time_bucket" in view.key_set:
            bucket = str(group_values.get("time_bucket"))
            if time_range.get("start") is not None and bucket < str(time_range["start"]):
                return False
            if time_range.get("end") is not None and bucket > str(time_range["end"]):
                return False
        return True

    def _decision_for_view(
        self,
        view: ViewDefinition,
        query: Mapping[str, Any],
        coverage: Mapping[str, Any],
        query_at_ts: str,
    ) -> dict[str, Any]:
        if coverage["conclusion"] == "UNCOVERABLE":
            return {
                "view": view.name,
                "conclusion": coverage["conclusion"],
                "verdict": "INELIGIBLE",
                "reason_codes": list(coverage["reason_codes"]),
                "stale_groups": 0,
                "over_limit_groups": 0,
                "estimated_cost": 0.0,
                "refresh_budget": view.refresh_budget,
                "dirty_groups": [],
                "over_limit_group_keys": [],
            }

        dirty: list[dict[str, Any]] = []
        for entry in self._load_dirty_groups(view):
            if self._group_matches_query(view, entry["key_values"], query):
                dirty.append(entry)
        over_limit = [
            entry
            for entry in dirty
            if seconds_between(query_at_ts, entry["dirty_at"])
            > view.freshness_tolerance_sec
        ]
        estimated_cost = round(len(dirty) * float(view.cost_weight), 6)
        reason_codes = list(coverage["reason_codes"])
        if not dirty:
            verdict = "USE_DIRECT"
            reason_codes.append("VIEW_FRESH")
        elif not over_limit:
            verdict = "USE_DIRECT"
            reason_codes.append("DIRTY_WITHIN_FRESHNESS_WINDOW")
        elif estimated_cost <= view.refresh_budget + 1e-9:
            verdict = "REFRESH"
            reason_codes.extend(
                ["STALE_OVER_FRESHNESS_WINDOW", "REFRESH_COST_WITHIN_BUDGET"]
            )
        else:
            verdict = "FALLBACK"
            reason_codes.extend(
                ["STALE_OVER_FRESHNESS_WINDOW", "REFRESH_COST_OVER_BUDGET"]
            )
        return {
            "view": view.name,
            "conclusion": coverage["conclusion"],
            "verdict": verdict,
            "reason_codes": reason_codes,
            "stale_groups": len(dirty),
            "over_limit_groups": len(over_limit),
            "estimated_cost": estimated_cost,
            "refresh_budget": view.refresh_budget,
            "freshness_tolerance_sec": view.freshness_tolerance_sec,
            "dirty_groups": [
                {
                    "key": entry["key_values"],
                    "dirty_at": entry["dirty_at"],
                    "source_sessions": sorted(entry["source_keys"]),
                }
                for entry in dirty
            ],
            "over_limit_group_keys": [
                entry["key_values"] for entry in over_limit
            ],
        }

    def _select_decision(
        self, decisions: Sequence[Mapping[str, Any]]
    ) -> Mapping[str, Any] | None:
        eligible = [
            decision
            for decision in decisions
            if decision["verdict"] in {"USE_DIRECT", "REFRESH", "FALLBACK"}
        ]
        if not eligible:
            return None
        verdict_rank = {"USE_DIRECT": 0, "REFRESH": 1, "FALLBACK": 2}
        conclusion_rank = {"DIRECT_HIT": 0, "NEEDS_GROUP_RANGE": 1}
        return min(
            eligible,
            key=lambda decision: (
                verdict_rank[decision["verdict"]],
                conclusion_rank.get(decision["conclusion"], 2),
                float(decision["estimated_cost"]),
                decision["view"],
            ),
        )

    def _base_result(
        self, view: ViewDefinition, query: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        query_groups = [str(value) for value in (query.get("group_by") or [])]
        metrics = [str(value) for value in (query.get("metrics") or [])]
        select_parts = []
        for name in query_groups:
            if name not in view.key_names:
                raise ValueError(f"query group {name!r} is not in {view.name}")
            select_parts.append(
                f"{view.key_expr_by_name[name]} AS {name}"
            )
        for metric in metrics:
            if metric not in view.aggregate_by_name:
                raise ValueError(f"query metric {metric!r} is not in {view.name}")
            select_parts.append(
                f"{view.aggregate_by_name[metric].expression} AS {metric}"
            )
        if not select_parts:
            raise ValueError("query must select at least one group or metric")

        conditions = [f"({view.where_sql})"]
        parameters: list[Any] = []
        for key, values in self._query_filter_values(query).items():
            if key in view.key_set:
                expression = view.key_expr_by_name[key]
                if not values:
                    conditions.append("1=0")
                    continue
                placeholders = ",".join("?" for _ in values)
                conditions.append(f"({expression}) IN ({placeholders})")
                parameters.extend(values)
            elif not self._implied_filter(view, key, values):
                raise ValueError(
                    f"query filter {key!r} is not materialized by {view.name}"
                )
        time_range = query.get("time_range") or {}
        if time_range:
            if "time_bucket" not in view.key_set:
                raise ValueError(f"query time range is not materialized by {view.name}")
            expression = view.key_expr_by_name["time_bucket"]
            if time_range.get("start") is not None:
                conditions.append(f"({expression}) >= ?")
                parameters.append(time_range["start"])
            if time_range.get("end") is not None:
                conditions.append(f"({expression}) <= ?")
                parameters.append(time_range["end"])
        sql = (
            f"SELECT {', '.join(select_parts)} "
            f"FROM {view.from_sql} "
            f"WHERE {' AND '.join(conditions)}"
        )
        if query_groups:
            group_expressions = [
                view.key_expr_by_name[name] for name in query_groups
            ]
            sql += f" GROUP BY {', '.join(group_expressions)}"
            sql += f" ORDER BY {', '.join(query_groups)}"
        rows = self.connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]

    def _canonical_base_result(self, query: Mapping[str, Any]) -> list[dict[str, Any]]:
        query_groups = [str(value) for value in (query.get("group_by") or [])]
        metrics = [str(value) for value in (query.get("metrics") or [])]
        unknown_groups = [
            name for name in query_groups if name not in QUERY_GROUP_EXPRESSIONS
        ]
        if unknown_groups:
            raise ValueError(f"unknown query group keys: {unknown_groups}")
        select_parts = [
            f"{QUERY_GROUP_EXPRESSIONS[name]} AS {name}" for name in query_groups
        ]
        for metric in metrics:
            expression, _ = _metric_definition(metric)
            select_parts.append(f"{expression} AS {metric}")
        conditions = [
            "c.enabled = 1",
            "l.enabled = 1",
            "s.end_ts IS NOT NULL",
        ]
        parameters: list[Any] = []
        for key, values in self._query_filter_values(query).items():
            if key not in QUERY_GROUP_EXPRESSIONS:
                raise ValueError(f"unknown query filter key: {key}")
            expression = QUERY_GROUP_EXPRESSIONS[key]
            if not values:
                conditions.append("1=0")
                continue
            placeholders = ",".join("?" for _ in values)
            conditions.append(f"({expression}) IN ({placeholders})")
            parameters.extend(values)
        time_range = query.get("time_range") or {}
        if time_range:
            expression = QUERY_GROUP_EXPRESSIONS["time_bucket"]
            if time_range.get("start") is not None:
                conditions.append(f"({expression}) >= ?")
                parameters.append(time_range["start"])
            if time_range.get("end") is not None:
                conditions.append(f"({expression}) <= ?")
                parameters.append(time_range["end"])
        from_sql = (
            "lab_sessions s "
            "JOIN dim_course c ON c.course_id = s.course_id "
            "JOIN dim_lab l ON l.lab_id = s.lab_id"
        )
        sql = (
            f"SELECT {', '.join(select_parts)} FROM {from_sql} "
            f"WHERE {' AND '.join(conditions)}"
        )
        if query_groups:
            group_expressions = [QUERY_GROUP_EXPRESSIONS[name] for name in query_groups]
            sql += f" GROUP BY {', '.join(group_expressions)}"
            sql += f" ORDER BY {', '.join(query_groups)}"
        return [dict(row) for row in self.connection.execute(sql, parameters).fetchall()]

    def _view_result(
        self,
        view: ViewDefinition,
        query: Mapping[str, Any],
        shadow_entries: Sequence[Mapping[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        query_groups = [str(value) for value in (query.get("group_by") or [])]
        metrics = [str(value) for value in (query.get("metrics") or [])]
        rows = self._load_view_rows(view)
        if shadow_entries:
            shadow_keys = {
                key_tuple(view.key_names, entry["key_values"])
                for entry in shadow_entries
            }
            rows = [
                row
                for row in rows
                if key_tuple(view.key_names, row) not in shadow_keys
            ]
            for entry in shadow_entries:
                recomputed = compute_group_values(
                    self.connection, view, entry["key_values"]
                )
                if recomputed is not None:
                    rows.append(recomputed)
        filtered = [
            row
            for row in rows
            if self._group_matches_query(view, row, query)
        ]
        grouped: dict[tuple, dict[str, Any]] = {}
        for row in filtered:
            result_key = tuple(row.get(name) for name in query_groups)
            bucket = grouped.setdefault(
                result_key,
                {
                    **{name: row.get(name) for name in query_groups},
                    "_count": 0,
                    "_sum": 0.0,
                },
            )
            bucket["_count"] += int(row.get("session_count") or 0)
            bucket["_sum"] += float(row.get("consumable_sum") or 0.0)
        results = []
        for key in sorted(grouped, key=lambda value: tuple(str(item) for item in value)):
            bucket = grouped[key]
            count = int(bucket["_count"])
            usage = float(bucket["_sum"])
            row = {name: bucket[name] for name in query_groups}
            if "session_count" in metrics:
                row["session_count"] = count
            if "consumable_sum" in metrics:
                row["consumable_sum"] = usage
            if "consumable_avg" in metrics:
                row["consumable_avg"] = usage / count if count else None
            results.append(row)
        return results

    def _compare_result_rows(
        self,
        key_names: Sequence[str],
        metric_names: Sequence[str],
        base_rows: Sequence[Mapping[str, Any]],
        view_rows: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        base_map = {key_tuple(key_names, row): dict(row) for row in base_rows}
        view_map = {key_tuple(key_names, row): dict(row) for row in view_rows}
        keys = sorted(
            set(base_map) | set(view_map),
            key=lambda value: tuple(str(item) for item in value),
        )
        diffs: list[dict[str, Any]] = []
        missing_groups = 0
        numeric_mismatches = 0
        for key in keys:
            key_payload = dict(zip(key_names, key))
            if key not in view_map:
                missing_groups += 1
                diffs.append(
                    {
                        "kind": "MISSING_GROUP",
                        "missing_side": "VIEW",
                        "key": key_payload,
                        "base_values": base_map[key],
                        "view_values": None,
                    }
                )
                continue
            if key not in base_map:
                missing_groups += 1
                diffs.append(
                    {
                        "kind": "MISSING_GROUP",
                        "missing_side": "BASE",
                        "key": key_payload,
                        "base_values": None,
                        "view_values": view_map[key],
                    }
                )
                continue
            for metric in metric_names:
                base_value = base_map[key].get(metric)
                view_value = view_map[key].get(metric)
                if values_close(base_value, view_value):
                    continue
                numeric_mismatches += 1
                delta = None
                if isinstance(base_value, (int, float)) and isinstance(
                    view_value, (int, float)
                ):
                    delta = float(base_value) - float(view_value)
                diffs.append(
                    {
                        "kind": "VALUE_MISMATCH",
                        "key": key_payload,
                        "field": metric,
                        "base_value": base_value,
                        "view_value": view_value,
                        "base_minus_view": delta,
                    }
                )
        return {
            "consistent": not diffs,
            "compared_records": len(keys),
            "missing_groups": missing_groups,
            "numeric_mismatches": numeric_mismatches,
            "diffs": diffs,
        }

    def _process_query(
        self, query: Mapping[str, Any], batch_logical_ts: str
    ) -> dict[str, Any]:
        query_id = str(query["query_id"])
        existing = self.connection.execute(
            "SELECT * FROM query_runs WHERE run_id=? AND query_id=?",
            (self.run_id, query_id),
        ).fetchone()
        if existing is not None:
            return {
                "query_id": query_id,
                "already_persisted": True,
                "final_mode": existing["final_mode"],
                "reason_code": existing["reason_code"],
            }

        query_at_ts = str(query.get("at_ts") or batch_logical_ts)
        query_groups = [str(value) for value in (query.get("group_by") or [])]
        metrics = [str(value) for value in (query.get("metrics") or [])]
        with self.connection:
            coverage = [self._coverage(view, query) for view in self.views]
            decisions = [
                self._decision_for_view(
                    view,
                    query,
                    coverage[index],
                    query_at_ts,
                )
                for index, view in enumerate(self.views)
            ]
            selected = self._select_decision(decisions)
            refresh_summary = None
            selected_view: ViewDefinition | None = None
            shadow_entries: list[dict[str, Any]] = []
            if selected is None:
                final_mode = "BASE_FALLBACK"
                reason_code = "BASE_FALLBACK_NO_COVERING_VIEW"
                base_rows = self._canonical_base_result(query)
                view_rows: list[dict[str, Any]] = []
                comparison = {
                    "available": False,
                    "reason": "NO_COVERING_VIEW",
                    "consistent": None,
                    "diffs": [],
                }
            else:
                selected_view = self.view_by_name[str(selected["view"])]
                if selected["verdict"] == "USE_DIRECT":
                    final_mode = "VIEW_DIRECT"
                    reason_code = (
                        "VIEW_DIRECT_FRESH"
                        if "VIEW_FRESH" in selected["reason_codes"]
                        else "VIEW_DIRECT_WITHIN_FRESHNESS_WINDOW"
                    )
                elif selected["verdict"] == "REFRESH":
                    final_mode = "VIEW_AFTER_REFRESH"
                    reason_code = "VIEW_AFTER_REFRESH"
                    wanted_keys = {
                        canonical_json(entry["key"])
                        for entry in selected["dirty_groups"]
                    }
                    dirty_entries = [
                        entry
                        for entry in self._load_dirty_groups(selected_view)
                        if canonical_json(entry["key_values"]) in wanted_keys
                    ]
                    refresh_summary = self._refresh_groups(
                        selected_view,
                        dirty_entries,
                        str(query.get("at_batch") or ""),
                        f"QUERY:{query_id}",
                        query_at_ts,
                    )
                    selected["actual_refresh"] = refresh_summary
                else:
                    final_mode = "BASE_FALLBACK"
                    reason_code = "BASE_FALLBACK_COST_OVER_BUDGET"
                    shadow_entries = [
                        {"key_values": entry["key"]}
                        for entry in selected["dirty_groups"]
                    ]

                base_rows = self._base_result(selected_view, query)
                view_rows = self._view_result(
                    selected_view,
                    query,
                    shadow_entries if final_mode == "BASE_FALLBACK" else None,
                )
                comparison = self._compare_result_rows(
                    query_groups,
                    metrics,
                    base_rows,
                    view_rows,
                )
                comparison["available"] = True
                comparison["path"] = (
                    "shadow-refresh-view"
                    if final_mode == "BASE_FALLBACK"
                    else "materialized-view"
                )
                comparison["tolerance_bypassed"] = (
                    reason_code == "VIEW_DIRECT_WITHIN_FRESHNESS_WINDOW"
                )

            self.connection.execute(
                "INSERT INTO query_runs "
                "(run_id,query_id,at_batch,at_ts,selected_view,final_mode,reason_code,"
                "coverage_json,decisions_json,base_result_json,view_result_json,"
                "comparison_json,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.run_id,
                    query_id,
                    str(query.get("at_batch") or ""),
                    query_at_ts,
                    selected_view.name if selected_view is not None else None,
                    final_mode,
                    reason_code,
                    canonical_json(coverage),
                    canonical_json(decisions),
                    canonical_json(base_rows),
                    canonical_json(view_rows),
                    canonical_json(comparison),
                    _utc_now(),
                ),
            )
        return {
            "query_id": query_id,
            "selected_view": selected_view.name if selected_view is not None else None,
            "final_mode": final_mode,
            "reason_code": reason_code,
            "comparison_consistent": comparison.get("consistent"),
            "refresh": refresh_summary,
        }

    def _verify_all_views(self) -> list[dict[str, Any]]:
        results = []
        with self.connection:
            for view in self.views:
                baseline = full_baseline_rows(self.connection, view)
                incremental = self._load_view_rows(view)
                comparison = self._compare_result_rows(
                    view.key_names,
                    view.metric_names,
                    baseline,
                    incremental,
                )
                first_mismatch = (
                    comparison["diffs"][0] if comparison["diffs"] else None
                )
                self.connection.execute(
                    "INSERT OR REPLACE INTO view_verification "
                    "(run_id,view_name,consistent,checked_groups,baseline_groups,"
                    "incremental_groups,first_mismatch_json,diffs_json,verified_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        self.run_id,
                        view.name,
                        1 if comparison["consistent"] else 0,
                        int(comparison["compared_records"]),
                        len(baseline),
                        len(incremental),
                        canonical_json(first_mismatch)
                        if first_mismatch is not None
                        else None,
                        canonical_json(comparison["diffs"]),
                        _utc_now(),
                    ),
                )
                results.append({"view": view.name, **comparison})
        return results

    def check_boundaries(self) -> dict[str, Any]:
        boundary = self.sample["boundary"]
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            _ensure_schema(connection)
            with connection:
                for course in boundary["courses"]:
                    connection.execute(
                        "INSERT INTO dim_course "
                        "(course_id,course_name,department,enabled) VALUES (?,?,?,?)",
                        (
                            course["course_id"],
                            course["course_name"],
                            course["department"],
                            int(course.get("enabled", 1)),
                        ),
                    )
                for lab in boundary["labs"]:
                    connection.execute(
                        "INSERT INTO dim_lab "
                        "(lab_id,room,lab_kind,neighbor_group,enabled) VALUES (?,?,?,?,?)",
                        (
                            lab["lab_id"],
                            lab["room"],
                            lab["lab_kind"],
                            lab["neighbor_group"],
                            int(lab.get("enabled", 1)),
                        ),
                    )
                for session in boundary["initial_sessions"]:
                    row = deepcopy(session)
                    row["last_batch_id"] = "BOUNDARY_INITIAL"
                    upsert_session(connection, row, "BOUNDARY_INITIAL")
                apply_and_derive_batch(
                    connection,
                    self.views,
                    boundary["batch"],
                    "boundary",
                )

            expected_groups = boundary["expected_affected_groups"]
            expected_sources = boundary.get("expected_sources", {})
            view_results: dict[str, Any] = {}
            passed = True
            for view in self.views:
                actual_rows = connection.execute(
                    "SELECT group_key_json,source_keys_json FROM dirty_groups "
                    "WHERE run_id='boundary' AND view_name=?",
                    (view.name,),
                ).fetchall()
                actual_groups = {row["group_key_json"]: row for row in actual_rows}
                expected = {
                    canonical_json(group): group
                    for group in expected_groups.get(view.name, [])
                }
                missing = sorted(set(expected) - set(actual_groups))
                extra = sorted(set(actual_groups) - set(expected))
                source_mismatches = []
                for key_json in sorted(set(expected) & set(actual_groups)):
                    expected_source = sorted(
                        expected_sources.get(view.name, {}).get(key_json, [])
                    )
                    actual_source = sorted(
                        _json_loads(actual_groups[key_json]["source_keys_json"], [])
                    )
                    if expected_source != actual_source:
                        source_mismatches.append(
                            {
                                "key": json.loads(key_json),
                                "expected": expected_source,
                                "actual": actual_source,
                            }
                        )
                view_passed = not missing and not extra and not source_mismatches
                passed = passed and view_passed
                view_results[view.name] = {
                    "passed": view_passed,
                    "expected_count": len(expected),
                    "actual_count": len(actual_groups),
                    "missing_groups": [json.loads(value) for value in missing],
                    "extra_groups": [json.loads(value) for value in extra],
                    "source_mismatches": source_mismatches,
                }

            actual_dedupe = connection.execute(
                "SELECT session_id,op_seq,reason FROM dedupe_log "
                "WHERE run_id='boundary' ORDER BY session_id,op_seq,reason"
            ).fetchall()
            actual_dedupe_set = {
                (
                    row["session_id"],
                    int(row["op_seq"]),
                    row["reason"],
                )
                for row in actual_dedupe
            }
            expected_dedupe_set = {
                (
                    str(row["session_id"]),
                    int(row["op_seq"]),
                    str(row["reason"]),
                )
                for row in boundary.get("expected_deduped", [])
            }
            dedupe_match = actual_dedupe_set == expected_dedupe_set
            passed = passed and dedupe_match
            result = {
                "case_id": boundary["case_id"],
                "passed": passed,
                "views": view_results,
                "dedupe": {
                    "passed": dedupe_match,
                    "expected": sorted(expected_dedupe_set),
                    "actual": sorted(actual_dedupe_set),
                },
            }
            with self.connection:
                self.connection.execute(
                    "INSERT OR REPLACE INTO boundary_runs "
                    "(run_id,case_id,passed,result_json,checked_at) "
                    "VALUES (?,?,?,?,?)",
                    (
                        self.run_id,
                        boundary["case_id"],
                        1 if passed else 0,
                        canonical_json(result),
                        _utc_now(),
                    ),
                )
            return result
        finally:
            connection.close()

    def _build_report(self) -> dict[str, Any]:
        run = dict(
            self.connection.execute(
                "SELECT * FROM runs WHERE run_id=?", (self.run_id,)
            ).fetchone()
        )
        ingest_rows = self.connection.execute(
            "SELECT * FROM ingest_batches WHERE run_id=? ORDER BY logical_ts,batch_id",
            (self.run_id,),
        ).fetchall()
        latest_ts = (
            ingest_rows[-1]["logical_ts"]
            if ingest_rows
            else str(self.sample["base_as_of"])
        )
        view_reports: dict[str, Any] = {}
        for view in self.views:
            state = dict(
                self.connection.execute(
                    "SELECT * FROM mv_state WHERE run_id=? AND view_name=?",
                    (self.run_id, view.name),
                ).fetchone()
            )
            ledger_totals = dict(
                self.connection.execute(
                    "SELECT COUNT(*) AS entries, "
                    "COALESCE(SUM(cost),0) AS total_cost, "
                    "COALESCE(SUM(changed),0) AS changed_entries "
                    "FROM refresh_ledger WHERE run_id=? AND view_name=?",
                    (self.run_id, view.name),
                ).fetchone()
            )
            by_batch = [
                dict(row)
                for row in self.connection.execute(
                    "SELECT batch_id, trigger_name, COUNT(*) AS entries, "
                    "COALESCE(SUM(cost),0) AS cost, "
                    "COALESCE(SUM(changed),0) AS changed_entries "
                    "FROM refresh_ledger WHERE run_id=? AND view_name=? "
                    "GROUP BY batch_id, trigger_name "
                    "ORDER BY batch_id, trigger_name",
                    (self.run_id, view.name),
                ).fetchall()
            ]
            refresh_entries = [
                {
                    "batch_id": row["batch_id"],
                    "trigger": row["trigger_name"],
                    "group": _json_loads(row["group_key_json"], {}),
                    "old_values": _json_loads(row["old_values_json"], None),
                    "new_values": _json_loads(row["new_values_json"], None),
                    "source_session_keys": _json_loads(
                        row["source_keys_json"], []
                    ),
                    "cost": row["cost"],
                    "changed": bool(row["changed"]),
                    "refreshed_at": row["refreshed_at"],
                }
                for row in self.connection.execute(
                    "SELECT * FROM refresh_ledger "
                    "WHERE run_id=? AND view_name=? AND batch_id<>'INITIAL' "
                    "ORDER BY ledger_id",
                    (self.run_id, view.name),
                ).fetchall()
            ]
            dirty_rows = self._load_dirty_groups(view)
            overdue = [
                {
                    "key": entry["key_values"],
                    "dirty_at": entry["dirty_at"],
                    "source_sessions": sorted(entry["source_keys"]),
                }
                for entry in dirty_rows
                if seconds_between(latest_ts, entry["dirty_at"])
                > view.freshness_tolerance_sec
            ]
            verification_row = self.connection.execute(
                "SELECT * FROM view_verification WHERE run_id=? AND view_name=?",
                (self.run_id, view.name),
            ).fetchone()
            verification = None
            if verification_row is not None:
                verification = {
                    "consistent": bool(verification_row["consistent"]),
                    "checked_groups": verification_row["checked_groups"],
                    "baseline_groups": verification_row["baseline_groups"],
                    "incremental_groups": verification_row["incremental_groups"],
                    "first_mismatch": _json_loads(
                        verification_row["first_mismatch_json"], None
                    ),
                    "diffs": _json_loads(verification_row["diffs_json"], []),
                }
            view_reports[view.name] = {
                "definition": {
                    "group_by": list(view.key_names),
                    "metrics": list(view.metric_names),
                    "where": view.where_sql,
                    "freshness_tolerance_sec": view.freshness_tolerance_sec,
                    "cost_weight": view.cost_weight,
                    "refresh_budget": view.refresh_budget,
                },
                "refresh_cost_total": round(float(ledger_totals["total_cost"]), 6),
                "ledger_entries": int(ledger_totals["entries"]),
                "changed_entries": int(ledger_totals["changed_entries"]),
                "refresh_count": int(state["refresh_count"]),
                "last_refresh_at": state["last_refresh_at"],
                "stale_groups": len(dirty_rows),
                "freshness_overdue_groups": overdue,
                "refresh_ledger_by_batch": by_batch,
                "refresh_ledger": refresh_entries,
                "verification": verification,
            }

        query_rows = []
        for row in self.connection.execute(
            "SELECT * FROM query_runs WHERE run_id=? ORDER BY query_id",
            (self.run_id,),
        ).fetchall():
            query_rows.append(
                {
                    "query_id": row["query_id"],
                    "at_batch": row["at_batch"],
                    "at_ts": row["at_ts"],
                    "selected_view": row["selected_view"],
                    "final_mode": row["final_mode"],
                    "reason_code": row["reason_code"],
                    "coverage": _json_loads(row["coverage_json"], []),
                    "decisions": _json_loads(row["decisions_json"], []),
                    "base_result": _json_loads(row["base_result_json"], []),
                    "view_result": _json_loads(row["view_result_json"], []),
                    "comparison": _json_loads(row["comparison_json"], {}),
                }
            )
        dedupe_rows = [
            {
                "batch_id": row["batch_id"],
                "session_id": row["session_id"],
                "op_seq": row["op_seq"],
                "reason": row["reason"],
                "kept_op_seq": row["kept_op_seq"],
                "event_ts": row["event_ts"],
            }
            for row in self.connection.execute(
                "SELECT * FROM dedupe_log WHERE run_id=? "
                "ORDER BY batch_id,session_id,op_seq,reason",
                (self.run_id,),
            ).fetchall()
        ]
        boundary_row = self.connection.execute(
            "SELECT * FROM boundary_runs WHERE run_id=?",
            (self.run_id,),
        ).fetchone()
        boundary = (
            _json_loads(boundary_row["result_json"], {})
            if boundary_row is not None
            else None
        )
        verification_complete = all(
            report.get("verification") is not None
            and report["verification"]["consistent"]
            for report in view_reports.values()
        )
        return {
            "run": {
                "run_id": self.run_id,
                "state": run["state"],
                "fingerprint": self.fingerprint,
                "sample_dir": str(self.sample_dir),
                "db_path": str(self.db_path),
                "seed": self.sample["manifest"]["seed"],
                "base_as_of": self.sample["base_as_of"],
                "latest_logical_ts": latest_ts,
                "ingest_batches": [dict(row) for row in ingest_rows],
            },
            "views": view_reports,
            "queries": query_rows,
            "dedupe": {
                "count": len(dedupe_rows),
                "deduped_session_keys": sorted(
                    {row["session_id"] for row in dedupe_rows}
                ),
                "entries": dedupe_rows,
            },
            "boundary_check": boundary,
            "checks": {
                "all_views_match_full_recompute": verification_complete,
                "boundary_samples_passed": (
                    bool(boundary and boundary.get("passed"))
                ),
            },
        }

    def run(self) -> dict[str, Any]:
        self._prepare()
        run_row = self.connection.execute(
            "SELECT * FROM runs WHERE run_id=?", (self.run_id,)
        ).fetchone()
        if run_row["state"] != "COMPLETE":
            queries_by_batch: dict[str, list[dict[str, Any]]] = {}
            for query in self.sample["queries"]:
                queries_by_batch.setdefault(str(query["at_batch"]), []).append(query)
            batches = sorted(
                self.sample["batches"],
                key=lambda batch: (str(batch["logical_ts"]), str(batch["batch_id"])),
            )
            for batch in batches:
                batch_id = str(batch["batch_id"])
                logical_ts = str(batch["logical_ts"])
                state_row = self.connection.execute(
                    "SELECT * FROM ingest_batches WHERE run_id=? AND batch_id=?",
                    (self.run_id, batch_id),
                ).fetchone()
                if state_row is None:
                    with self.connection:
                        apply_and_derive_batch(
                            self.connection,
                            self.views,
                            batch,
                            self.run_id,
                        )
                        self.connection.execute(
                            "INSERT INTO ingest_batches "
                            "(run_id,batch_id,logical_ts,payload_hash,status,"
                            "applied_at,completed_at) VALUES (?,?,?,?,?,?,NULL)",
                            (
                                self.run_id,
                                batch_id,
                                logical_ts,
                                _batch_payload_hash(batch),
                                "APPLIED",
                                _utc_now(),
                            ),
                        )
                        self._set_meta("current_batch", batch_id, commit=False)
                    state_row = self.connection.execute(
                        "SELECT * FROM ingest_batches "
                        "WHERE run_id=? AND batch_id=?",
                        (self.run_id, batch_id),
                    ).fetchone()
                for query in queries_by_batch.get(batch_id, []):
                    self._process_query(query, logical_ts)
                if self.stop_after_batch == batch_id:
                    with self.connection:
                        self.connection.execute(
                            "UPDATE runs SET state='PAUSED' WHERE run_id=?",
                            (self.run_id,),
                        )
                        self._set_meta("current_batch", batch_id, commit=False)
                    return self._build_report()
                state_row = self.connection.execute(
                    "SELECT * FROM ingest_batches WHERE run_id=? AND batch_id=?",
                    (self.run_id, batch_id),
                ).fetchone()
                if state_row["status"] != "COMPLETE":
                    self._auto_refresh_batch(batch_id, logical_ts)
                    if self.connection.execute(
                        "SELECT 1 FROM ingest_batches WHERE run_id=? AND batch_id=? "
                        "AND status='COMPLETE'",
                        (self.run_id, batch_id),
                    ).fetchone() is None:
                        raise RuntimeError(f"failed to complete batch {batch_id}")
            self._verify_all_views()
            self.check_boundaries()
            with self.connection:
                self.connection.execute(
                    "UPDATE runs SET state='COMPLETE', completed_at=? "
                    "WHERE run_id=?",
                    (_utc_now(), self.run_id),
                )
        else:
            self._verify_all_views()
            self.check_boundaries()
        return self._build_report()

    def check_boundaries_only(self) -> dict[str, Any]:
        self._prepare()
        result = self.check_boundaries()
        return {
            "run_id": self.run_id,
            "sample_fingerprint": self.fingerprint,
            "boundary_check": result,
        }


def generate_report(
    sample_dir: str | Path,
    db_path: str | Path,
    *,
    reset: bool = False,
    stop_after_batch: str | None = None,
) -> dict[str, Any]:
    with LabEngine(
        sample_dir,
        db_path,
        reset=reset,
        stop_after_batch=stop_after_batch,
    ) as engine:
        return engine.run()
