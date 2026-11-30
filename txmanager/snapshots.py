"""Stable SQLite snapshots, summaries and column-level diffs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from copy import deepcopy
from typing import Any, Iterable


def quote_identifier(name: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("identifier must be a non-empty string")
    return '"' + name.replace('"', '""') + '"'


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return {"__bytes_hex__": value.hex()}
    if isinstance(value, tuple):
        return [json_safe(item) for item in value]
    return value


def pk_key(values: Iterable[Any]) -> str:
    return canonical_json([json_safe(value) for value in values])


def _table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        """
        SELECT name
          FROM sqlite_master
         WHERE type = 'table'
           AND name NOT LIKE 'sqlite_%'
         ORDER BY name
        """
    ).fetchall()
    return [row[0] for row in rows]


def _table_metadata(conn: sqlite3.Connection, table: str) -> dict[str, Any]:
    info = conn.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()
    columns = [row[1] for row in info]
    primary_key = [
        row[1]
        for row in sorted(
            (item for item in info if int(item[5]) > 0),
            key=lambda item: int(item[5]),
        )
    ]
    return {"columns": columns, "primary_key": primary_key}


def capture_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    """Capture all user tables plus AUTOINCREMENT counters in stable order."""

    tables: dict[str, Any] = {}
    for table in _table_names(conn):
        metadata = _table_metadata(conn, table)
        pk_columns = metadata["primary_key"]
        columns = metadata["columns"]
        if not pk_columns:
            # SQLite rowid is the only always-available identity for tables
            # without an explicit primary key.
            pk_columns = ["rowid"]
            select_columns = f"rowid AS {quote_identifier('rowid')}, *"
        else:
            select_columns = ", ".join(quote_identifier(name) for name in columns)

        rows: dict[str, dict[str, Any]] = {}
        sql = f"SELECT {select_columns} FROM {quote_identifier(table)}"
        for row in conn.execute(sql):
            row_dict = {key: json_safe(row[key]) for key in row.keys()}
            key = pk_key(row_dict[column] for column in pk_columns)
            rows[key] = row_dict

        tables[table] = {
            "primary_key": pk_columns,
            "columns": columns if pk_columns != ["rowid"] else ["rowid", *columns],
            "rows": dict(sorted(rows.items())),
        }

    sequences: dict[str, int] = {}
    has_sequence = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'"
    ).fetchone()
    if has_sequence:
        for row in conn.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name"):
            sequences[str(row[0])] = int(row[1])

    core = {"tables": tables, "sequences": sequences}
    return {**core, "digest": snapshot_digest(core)}


def snapshot_core(snapshot: dict[str, Any]) -> dict[str, Any]:
    return {
        "tables": deepcopy(snapshot.get("tables", {})),
        "sequences": deepcopy(snapshot.get("sequences", {})),
    }


def snapshot_digest(snapshot_or_core: dict[str, Any]) -> str:
    if "digest" in snapshot_or_core and "tables" in snapshot_or_core:
        core = {
            "tables": snapshot_or_core["tables"],
            "sequences": snapshot_or_core.get("sequences", {}),
        }
    else:
        core = snapshot_or_core
    return hashlib.sha256(canonical_json(core).encode("utf-8")).hexdigest()


def snapshot_summary(snapshot: dict[str, Any]) -> dict[str, Any]:
    tables = snapshot.get("tables", {})
    return {
        "digest": snapshot.get("digest") or snapshot_digest(snapshot),
        "row_counts": {
            table: len(payload.get("rows", {}))
            for table, payload in sorted(tables.items())
        },
        "sequences": dict(sorted(snapshot.get("sequences", {}).items())),
    }


def snapshot_row_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    return {
        table: len(payload.get("rows", {}))
        for table, payload in sorted(snapshot.get("tables", {}).items())
    }


def _entry(
    table: str,
    table_payload: dict[str, Any],
    row_key: str,
    row: dict[str, Any] | None,
    column: str,
    before: Any,
    after: Any,
    action: str,
    source_savepoint: str | None,
    source_step: str | None,
) -> dict[str, Any]:
    pk_columns = table_payload["primary_key"]
    pk = {column_name: row[column_name] for column_name in pk_columns} if row else {}
    if not pk:
        # Deleted rows are represented by their snapshot key. For explicit
        # primary keys the key itself is a JSON array, so recover values from
        # the sibling row supplied by the caller when possible.
        pk = {"__snapshot_key__": row_key}
    return {
        "table": table,
        "pk": pk,
        "pk_columns": list(pk_columns),
        "column": column,
        "action": action,
        "before": json_safe(before),
        "after": json_safe(after),
        "source_savepoint": source_savepoint,
        "source_step": source_step,
    }


def diff_entry_pk_key(change: dict[str, Any]) -> str:
    columns = change.get("pk_columns") or list(change["pk"])
    return pk_key(change["pk"][column] for column in columns)


def diff_snapshots(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    mode: str = "apply",
    source_savepoint: str | None = None,
    source_step: str | None = None,
) -> list[dict[str, Any]]:
    """Return deterministic table/PK/column changes.

    ``mode='apply'`` describes before -> after. ``mode='undo'`` describes the
    inverse operations performed by a rollback (undo_insert, undo_update and
    undo_delete).
    """

    if mode not in {"apply", "undo"}:
        raise ValueError("mode must be 'apply' or 'undo'")
    changes: list[dict[str, Any]] = []
    before_tables = before.get("tables", {})
    after_tables = after.get("tables", {})
    for table in sorted(set(before_tables) | set(after_tables)):
        before_payload = before_tables.get(table, {"primary_key": [], "rows": {}})
        after_payload = after_tables.get(table, before_payload)
        table_payload = (
            after_payload if after_payload.get("rows") is not None else before_payload
        )
        before_rows = before_payload.get("rows", {})
        after_rows = after_payload.get("rows", {})
        for row_key in sorted(set(before_rows) | set(after_rows)):
            before_row = before_rows.get(row_key)
            after_row = after_rows.get(row_key)
            if before_row is None and after_row is not None:
                action = "insert" if mode == "apply" else "undo_delete"
                for column in sorted(after_payload.get("columns", after_row.keys())):
                    changes.append(
                        _entry(
                            table,
                            table_payload,
                            row_key,
                            after_row,
                            column,
                            None,
                            after_row.get(column),
                            action,
                            source_savepoint,
                            source_step,
                        )
                    )
                continue
            if before_row is not None and after_row is None:
                action = "delete" if mode == "apply" else "undo_insert"
                for column in sorted(before_payload.get("columns", before_row.keys())):
                    changes.append(
                        _entry(
                            table,
                            table_payload,
                            row_key,
                            before_row,
                            column,
                            before_row.get(column),
                            None,
                            action,
                            source_savepoint,
                            source_step,
                        )
                    )
                continue
            if before_row is None or after_row is None:
                continue
            for column in sorted(set(before_row) | set(after_row)):
                if before_row.get(column) == after_row.get(column):
                    continue
                action = "update" if mode == "apply" else "undo_update"
                changes.append(
                    _entry(
                        table,
                        table_payload,
                        row_key,
                        after_row,
                        column,
                        before_row.get(column),
                        after_row.get(column),
                        action,
                        source_savepoint,
                        source_step,
                    )
                )
    return changes


def enrich_diff_sources(
    changes: list[dict[str, Any]],
    provenance: dict[tuple[str, str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    """Attach the last writer savepoint/step to each final-diff entry."""

    enriched: list[dict[str, Any]] = []
    for change in changes:
        item = deepcopy(change)
        row_key = diff_entry_pk_key(item)
        source = provenance.get((item["table"], row_key, item["column"]))
        if source:
            item["source_savepoint"] = source.get("source_savepoint")
            item["source_step"] = source.get("source_step")
        enriched.append(item)
    return enriched


def apply_changes(
    snapshot: dict[str, Any],
    changes: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replay column-level diff entries onto a snapshot."""

    state = deepcopy(snapshot)
    tables = state.setdefault("tables", {})
    for change in changes:
        table = change["table"]
        payload = tables.setdefault(
            table, {"primary_key": [], "columns": [], "rows": {}}
        )
        row_key = diff_entry_pk_key(change)
        action = change["action"]
        if action in {"insert", "undo_delete"}:
            row = payload["rows"].setdefault(row_key, {})
            row[change["column"]] = change["after"]
            if not payload.get("columns"):
                payload["columns"] = sorted(row.keys())
            if not payload.get("primary_key") and "__snapshot_key__" not in change["pk"]:
                payload["primary_key"] = list(change["pk"].keys())
        elif action in {"delete", "undo_insert"}:
            payload["rows"].pop(row_key, None)
        elif action in {"update", "undo_update"}:
            row = payload["rows"].setdefault(row_key, {})
            row[change["column"]] = change["after"]
        else:
            raise ValueError(f"unknown diff action: {change['action']}")
    return state


def upsert_provenance(
    provenance: dict[tuple[str, str, str], dict[str, Any]],
    changes: list[dict[str, Any]],
    *,
    source_savepoint: str | None,
    source_step: str | None,
) -> None:
    for change in changes:
        row_key = diff_entry_pk_key(change)
        provenance[(change["table"], row_key, change["column"])] = {
            "source_savepoint": source_savepoint,
            "source_step": source_step,
            "action": change["action"],
        }


def diff_sequences(
    before: dict[str, Any], after: dict[str, Any]
) -> list[dict[str, Any]]:
    before_sequences = before.get("sequences", {})
    after_sequences = after.get("sequences", {})
    return [
        {
            "sequence": name,
            "before": before_sequences.get(name),
            "after": after_sequences.get(name),
        }
        for name in sorted(set(before_sequences) | set(after_sequences))
        if before_sequences.get(name) != after_sequences.get(name)
    ]
