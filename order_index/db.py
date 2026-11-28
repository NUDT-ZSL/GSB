from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import IndexDefinition, quote_identifier


META_TABLES = """
CREATE TABLE IF NOT EXISTS _build_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    stage TEXT NOT NULL,
    snapshot_txn_seq INTEGER NOT NULL DEFAULT 0,
    snapshot_change_id INTEGER NOT NULL DEFAULT 0,
    scan_end_txn_seq INTEGER NOT NULL DEFAULT 0,
    published_txn_seq INTEGER NOT NULL DEFAULT 0,
    replay_batches INTEGER NOT NULL DEFAULT 0,
    report_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS _index_state (
    index_id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    scan_cutoff INTEGER,
    scan_last_row_id INTEGER NOT NULL DEFAULT 0,
    scan_chunks_done INTEGER NOT NULL DEFAULT 0,
    scan_rows INTEGER NOT NULL DEFAULT 0,
    scan_initial_entries INTEGER NOT NULL DEFAULT 0,
    replay_last_change_id INTEGER NOT NULL DEFAULT 0,
    last_switch_change_id INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS _event_cursor (
    phase TEXT PRIMARY KEY,
    last_event_id INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS _event_outcomes (
    event_id INTEGER PRIMARY KEY,
    phase TEXT NOT NULL,
    status TEXT NOT NULL,
    txn_seq INTEGER NOT NULL,
    detail_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS _write_rejections (
    rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    txn_seq INTEGER NOT NULL,
    index_id TEXT NOT NULL,
    key_json TEXT NOT NULL,
    winner_row_id INTEGER,
    rejected_row_id INTEGER,
    reason TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS _cdc_txn (
    txn_id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    label TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS _cdc_log (
    change_id INTEGER PRIMARY KEY AUTOINCREMENT,
    txn_id INTEGER NOT NULL,
    table_name TEXT NOT NULL,
    op TEXT NOT NULL,
    row_id INTEGER NOT NULL,
    old_values TEXT,
    new_values TEXT
);

CREATE INDEX IF NOT EXISTS _cdc_log_txn ON _cdc_log(txn_id, change_id);
CREATE INDEX IF NOT EXISTS _cdc_log_table ON _cdc_log(table_name, change_id);

CREATE TABLE IF NOT EXISTS _index_conflicts (
    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
    index_id TEXT NOT NULL,
    key_json TEXT NOT NULL,
    winner_row_id INTEGER,
    loser_row_id INTEGER NOT NULL,
    winner_txn_seq INTEGER NOT NULL,
    loser_txn_seq INTEGER NOT NULL,
    reason TEXT NOT NULL,
    phase TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS _replay_audit (
    audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
    index_id TEXT NOT NULL,
    row_id INTEGER NOT NULL,
    change_ids TEXT NOT NULL,
    action TEXT NOT NULL,
    from_key TEXT,
    to_key TEXT,
    commit_seq INTEGER NOT NULL,
    reason TEXT NOT NULL
);
"""


BASE_SCHEMA = """
PRAGMA foreign_keys = OFF;

CREATE TABLE order_headers (
    order_id INTEGER PRIMARY KEY,
    store_id TEXT NOT NULL,
    business_date TEXT NOT NULL,
    table_no TEXT NOT NULL,
    status TEXT NOT NULL,
    channel TEXT NOT NULL,
    updated_tick INTEGER NOT NULL
);

CREATE TABLE order_items (
    item_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    dish_code TEXT NOT NULL,
    dish_name TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    kitchen_state TEXT NOT NULL,
    updated_tick INTEGER NOT NULL
);
"""


def connect(path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    uri = f"file:{Path(path).resolve()}?mode=ro" if readonly else str(Path(path).resolve())
    connection = sqlite3.connect(
        uri,
        uri=readonly,
        timeout=30.0,
        isolation_level=None,
        check_same_thread=False,
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout = 30000")
    connection.execute("PRAGMA foreign_keys = OFF")
    return connection


def initialize_meta(path: str | Path) -> None:
    connection = connect(path)
    try:
        connection.executescript(META_TABLES)
        connection.execute(
            """
            INSERT OR IGNORE INTO _build_state
                (singleton, stage, report_json)
            VALUES
                (1, 'NEW', '{}')
            """
        )
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA wal_autocheckpoint = 1000")
    finally:
        connection.close()


def initialize_base_schema(path: str | Path) -> None:
    connection = connect(path)
    try:
        connection.executescript(BASE_SCHEMA)
    finally:
        connection.close()


@contextmanager
def transaction(
    connection: sqlite3.Connection | None = None,
    *,
    path: str | Path | None = None,
    immediate: bool = True,
) -> Iterator[sqlite3.Connection]:
    owns_connection = connection is None
    if connection is None:
        if path is None:
            raise ValueError("connection or path is required")
        connection = connect(path)
    try:
        connection.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        if owns_connection:
            connection.close()


def begin_logical_transaction(
    connection: sqlite3.Connection,
    *,
    kind: str,
    label: str,
) -> int:
    cursor = connection.execute(
        "INSERT INTO _cdc_txn(kind, label) VALUES (?, ?)",
        (kind, label),
    )
    return int(cursor.lastrowid)


def current_txn_seq(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT COALESCE(MAX(txn_id), 0) AS seq FROM _cdc_txn").fetchone()
    return int(row["seq"])


def current_change_id(connection: sqlite3.Connection) -> int:
    row = connection.execute("SELECT COALESCE(MAX(change_id), 0) AS seq FROM _cdc_log").fetchone()
    return int(row["seq"])


def create_index_tables(connection: sqlite3.Connection, definition: IndexDefinition, *, baseline: bool = False) -> None:
    table = quote_identifier(definition.baseline_table if baseline else definition.index_table)
    key_columns_sql: list[str] = []
    for position, key in enumerate(definition.key_columns):
        key_columns_sql.append(
            f"{quote_identifier(f'k{position}')} COLLATE {key.collation} NOT NULL"
        )
    connection.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {table} (
            row_id INTEGER PRIMARY KEY,
            {", ".join(key_columns_sql)},
            key_json TEXT NOT NULL,
            partition_id INTEGER NOT NULL,
            commit_seq INTEGER NOT NULL,
            origin TEXT NOT NULL
        )
        """
    )
    if baseline:
        return
    lookup_columns = ", ".join(
        f"{quote_identifier(f'k{position}')} COLLATE {key.collation} {key.order}"
        for position, key in enumerate(definition.key_columns)
    )
    connection.execute(
        f"CREATE INDEX IF NOT EXISTS {quote_identifier(definition.lookup_index)} "
        f"ON {table} ({lookup_columns})"
    )
    if definition.unique:
        unique_columns = ", ".join(
            f"{quote_identifier(f'k{position}')} COLLATE {key.collation} {key.order}"
            for position, key in enumerate(definition.key_columns)
        )
        connection.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {quote_identifier(definition.unique_index)} "
            f"ON {table} ({unique_columns})"
        )


def index_tables_exist(connection: sqlite3.Connection, definition: IndexDefinition) -> bool:
    rows = connection.execute(
        """
        SELECT name FROM sqlite_master
        WHERE type = 'table' AND name IN (?, ?)
        """,
        (definition.index_table, definition.baseline_table),
    ).fetchall()
    return len(rows) == 2
