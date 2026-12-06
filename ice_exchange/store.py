from __future__ import annotations

import sqlite3
from collections import defaultdict
import hashlib
from pathlib import Path
from typing import Any, Iterable, Mapping

from .model import (
    INDEX_FIELDS,
    INDEX_NAME,
    INDEX_UNIQUE_DDL,
    ROW_FIELDS,
    canonical_json,
    index_entry_sort_key,
    normalise_index_entries,
    normalise_rows,
    quote_ident,
    row_uid,
)


def connect(db_path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA synchronous = FULL")
    return connection


def table_columns(connection: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        f"PRAGMA table_info({quote_ident(table_name)})"
    ).fetchall()
    return [
        {
            "cid": row["cid"],
            "name": row["name"],
            "type": row["type"],
            "not_null": int(row["notnull"]),
            "default": row["dflt_value"],
            "primary_key": int(row["pk"]),
        }
        for row in rows
    ]


def table_sql(connection: sqlite3.Connection, table_name: str) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return "" if row is None or row["sql"] is None else str(row["sql"])


def table_indexes(connection: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        f"PRAGMA index_list({quote_ident(table_name)})"
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        columns = connection.execute(
            f"PRAGMA index_info({quote_ident(str(row['name']))})"
        ).fetchall()
        result.append(
            {
                "name": row["name"],
                "unique": int(row["unique"]),
                "origin": row["origin"],
                "partial": int(row["partial"]),
                "columns": [column["name"] for column in columns],
            }
        )
    return sorted(result, key=lambda item: str(item["name"]))


def row_count(connection: sqlite3.Connection, table_name: str) -> int:
    return int(
        connection.execute(
            f"SELECT COUNT(*) AS count FROM {quote_ident(table_name)}"
        ).fetchone()["count"]
    )


def fetch_table_rows(
    connection: sqlite3.Connection,
    table_name: str,
) -> list[dict[str, Any]]:
    selected = ", ".join(quote_ident(field) for field in ROW_FIELDS)
    rows = connection.execute(
        f"SELECT {selected} FROM {quote_ident(table_name)}"
    ).fetchall()
    return normalise_rows([dict(row) for row in rows])


def fetch_active_partitions(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT table_name, partition_date, batch_id, start_date, end_date,
               state, schema_variant, schema_signature, description
        FROM partition_catalog
        WHERE partition_kind = 'partition' AND state = 'active'
        ORDER BY partition_date, table_name
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_all_catalog_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT table_name, partition_date, partition_kind, batch_id, start_date,
               end_date, state, schema_variant, schema_signature, description
        FROM partition_catalog
        ORDER BY table_name
        """
    ).fetchall()
    return [dict(row) for row in rows]


def active_partition_for_date(
    connection: sqlite3.Connection,
    partition_date: str,
) -> dict[str, Any] | None:
    row = connection.execute(
        """
        SELECT table_name, partition_date, batch_id, start_date, end_date,
               state, schema_variant, schema_signature, description
        FROM partition_catalog
        WHERE partition_kind = 'partition' AND state = 'active'
          AND partition_date = ?
        ORDER BY table_name
        LIMIT 1
        """,
        (partition_date,),
    ).fetchone()
    return None if row is None else dict(row)


def fetch_stage_catalog(
    connection: sqlite3.Connection,
    batch_id: str,
) -> dict[str, Any] | None:
    row = connection.execute(
        """
        SELECT table_name, partition_date, partition_kind, batch_id, start_date,
               end_date, state, schema_variant, schema_signature, description
        FROM partition_catalog
        WHERE partition_kind = 'stage' AND batch_id = ?
        ORDER BY table_name
        LIMIT 1
        """,
        (batch_id,),
    ).fetchone()
    return None if row is None else dict(row)


def fetch_active_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for partition in fetch_active_partitions(connection):
        for row in fetch_table_rows(connection, partition["table_name"]):
            enriched = dict(row)
            enriched["partition_date"] = partition["partition_date"]
            enriched["source_batch"] = partition["batch_id"]
            result.append(enriched)
    return sorted(
        result,
        key=lambda item: (
            str(item["part_no"]),
            item["version"] if isinstance(item["version"], int) else 1 << 30,
            str(item["submitted_date"]),
            str(item["partition_date"]),
        ),
    )


def rows_by_key(
    rows: Iterable[Mapping[str, Any]],
) -> dict[tuple[str, Any], list[dict[str, Any]]]:
    grouped: dict[tuple[str, Any], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[(str(row["part_no"]), row["version"])].append(dict(row))
    return dict(grouped)


def fetch_index_entries(
    connection: sqlite3.Connection,
    *,
    key: tuple[str, Any] | None = None,
) -> list[dict[str, Any]]:
    selected = ", ".join(quote_ident(field) for field in INDEX_FIELDS)
    if key is None:
        rows = connection.execute(
            f"SELECT {selected} FROM preview_index"
        ).fetchall()
    else:
        rows = connection.execute(
            f"SELECT {selected} FROM preview_index "
            "WHERE part_no = ? AND version = ?",
            (key[0], key[1]),
        ).fetchall()
    return normalise_index_entries([dict(row) for row in rows])


def fetch_index_entry_count(connection: sqlite3.Connection) -> int:
    return int(
        connection.execute("SELECT COUNT(*) AS count FROM preview_index").fetchone()[
            "count"
        ]
    )


def active_table_by_date(connection: sqlite3.Connection) -> dict[str, str]:
    return {
        partition["partition_date"]: partition["table_name"]
        for partition in fetch_active_partitions(connection)
    }


def query_index_candidates(
    connection: sqlite3.Connection,
    part_no: str,
    version: Any,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT entry_id, part_no, version, partition_date, preview_status,
               geometry_hash, source_batch, row_uid, entry_state
        FROM preview_index
        WHERE part_no = ? AND version = ?
        ORDER BY entry_id
        """,
        (part_no, version),
    ).fetchall()
    return [dict(row) for row in rows]


def query_rows_in_active_partition(
    connection: sqlite3.Connection,
    partition_date: str,
    part_no: str,
    version: Any,
) -> list[dict[str, Any]]:
    table_name = active_table_by_date(connection).get(partition_date)
    if table_name is None:
        return []
    selected = ", ".join(quote_ident(field) for field in ROW_FIELDS)
    rows = connection.execute(
        f"SELECT {selected} FROM {quote_ident(table_name)} "
        "WHERE part_no = ? AND version = ? "
        "ORDER BY submitted_date, preview_status, geometry_hash",
        (part_no, version),
    ).fetchall()
    return [dict(row) for row in rows]


def query_by_key(
    connection: sqlite3.Connection,
    part_no: str,
    version: Any,
) -> dict[str, Any]:
    candidates = query_index_candidates(connection, part_no, version)
    hits: list[dict[str, Any]] = []
    unresolved_entries: list[dict[str, Any]] = []
    for entry in candidates:
        rows = query_rows_in_active_partition(
            connection,
            str(entry["partition_date"]),
            part_no,
            version,
        )
        if not rows:
            unresolved_entries.append(entry)
        for row in rows:
            hit = dict(row)
            hit["partition_date"] = entry["partition_date"]
            hit["source_batch"] = entry["source_batch"]
            hit["index_entry_id"] = entry["entry_id"]
            hits.append(hit)
    return {
        "part_no": part_no,
        "version": version,
        "index_entry_count": len(candidates),
        "row_count": len(hits),
        "rows": normalise_rows(hits),
        "index_entries": candidates,
        "unresolved_index_entries": unresolved_entries,
    }


def create_unique_index(connection: sqlite3.Connection) -> None:
    connection.execute(INDEX_UNIQUE_DDL)


def drop_all_preview_indexes(connection: sqlite3.Connection) -> list[str]:
    dropped: list[str] = []
    for index in table_indexes(connection, "preview_index"):
        if index["origin"] == "c":
            connection.execute(
                f"DROP INDEX {quote_ident(str(index['name']))}"
            )
            dropped.append(str(index["name"]))
    return dropped


def expected_index_entries(
    active_rows: Iterable[Mapping[str, Any]],
    *,
    starting_id: int = 1,
) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    next_id = starting_id
    for row in sorted(
        active_rows,
        key=lambda item: (
            str(item["part_no"]),
            item["version"] if isinstance(item["version"], int) else 1 << 30,
            str(item["partition_date"]),
        ),
    ):
        entries.append(
            {
                "entry_id": next_id,
                "part_no": row["part_no"],
                "version": row["version"],
                "partition_date": row["partition_date"],
                "preview_status": row["preview_status"],
                "geometry_hash": row["geometry_hash"],
                "source_batch": row.get("source_batch", ""),
                "row_uid": row_uid(row),
                "entry_state": "live",
            }
        )
        next_id += 1
    return entries


def insert_index_entries(
    connection: sqlite3.Connection,
    entries: Iterable[Mapping[str, Any]],
) -> None:
    for entry in entries:
        connection.execute(
            """
            INSERT INTO preview_index
              (entry_id, part_no, version, partition_date, preview_status,
               geometry_hash, source_batch, row_uid, entry_state)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            tuple(entry[field] for field in INDEX_FIELDS),
        )


def replace_all_index_entries(
    connection: sqlite3.Connection,
    entries: Iterable[Mapping[str, Any]],
) -> None:
    connection.execute("DELETE FROM preview_index")
    insert_index_entries(connection, entries)


def rebuild_healthy_index(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    active_rows = fetch_active_rows(connection)
    entries = expected_index_entries(active_rows, starting_id=1)
    drop_all_preview_indexes(connection)
    replace_all_index_entries(connection, entries)
    create_unique_index(connection)
    return entries


def next_index_entry_id(connection: sqlite3.Connection) -> int:
    row = connection.execute(
        "SELECT COALESCE(MAX(entry_id), 0) + 1 AS next_id FROM preview_index"
    ).fetchone()
    return int(row["next_id"])


def catalog_snapshot(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    return fetch_all_catalog_rows(connection)


def snapshot_digest_payload(
    *,
    partition_rows: Iterable[Mapping[str, Any]],
    index_entries: Iterable[Mapping[str, Any]],
) -> dict[str, str]:
    rows = normalise_rows(partition_rows)
    entries = normalise_index_entries(index_entries)
    return {
        "partition_rows_sha256": hashlib.sha256(
            canonical_json(rows).encode("utf-8")
        ).hexdigest(),
        "index_entries_sha256": hashlib.sha256(
            canonical_json(entries).encode("utf-8")
        ).hexdigest(),
    }
