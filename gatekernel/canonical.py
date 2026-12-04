"""Deterministic JSON canonicalization and SQLite snapshot helpers."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        # Deterministic formatting for any numeric values that may appear.
        return round(value, 6)
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return str(value)


def canonical_json(value: Any) -> str:
    return json.dumps(
        json_safe(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def write_json(path: str, payload: Any) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(json_safe(payload), handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    return [row[0] for row in rows]


def primary_key_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    # PRAGMA table_info columns: cid, name, type, notnull, dflt_value, pk
    pk = [(row[5], row[1]) for row in info if row[5] > 0]
    pk.sort()
    if pk:
        return [name for _, name in pk]
    return []


def dump_table(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
    records = [dict(row) for row in rows]
    pk_cols = primary_key_columns(conn, table)

    def sort_key(record: dict[str, Any]) -> tuple[str, ...]:
        if pk_cols:
            return tuple(canonical_json(record.get(col)) for col in pk_cols)
        return tuple(canonical_json(value) for value in record.values())

    return sorted(records, key=sort_key)


def dump_all_tables(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {table: dump_table(conn, table) for table in table_names(conn)}


def dump_view(conn: sqlite3.Connection, view: str) -> list[dict[str, Any]]:
    conn.row_factory = sqlite3.Row
    rows = conn.execute(f'SELECT * FROM "{view}"').fetchall()
    records = [dict(row) for row in rows]
    if not records:
        return []
    key_cols = [col for col in ("appointment_id", "check_id", "move_id") if col in records[0]]
    if "appointment_id" in key_cols:
        key_cols = ["appointment_id"] + [c for c in key_cols if c != "appointment_id"]

    def sort_key(record: dict[str, Any]) -> tuple[str, ...]:
        if key_cols:
            return tuple(canonical_json(record.get(col)) for col in key_cols)
        return tuple(canonical_json(item) for item in record.values())

    return sorted(records, key=sort_key)


def dump_all_views(conn: sqlite3.Connection, views: list[str]) -> dict[str, list[dict[str, Any]]]:
    return {view: dump_view(conn, view) for view in views}
