from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .config import IndexDefinition, quote_identifier
from .db import connect, create_index_tables
from .keys import canonical_key, display_key, partition_for_key, parse_key_json


@dataclass(frozen=True)
class Entry:
    row_id: int
    key: tuple[Any, ...]
    key_json: str
    partition_id: int
    commit_seq: int
    origin: str


def _entry_from_row(row: sqlite3.Row, definition: IndexDefinition) -> Entry:
    key = tuple(row[f"k{position}"] for position in range(len(definition.key_columns)))
    return Entry(
        row_id=int(row["row_id"]),
        key=key,
        key_json=str(row["key_json"]),
        partition_id=int(row["partition_id"]),
        commit_seq=int(row["commit_seq"]),
        origin=str(row["origin"]),
    )


def table_columns(definition: IndexDefinition) -> str:
    return ", ".join(
        [
            "row_id",
            *(f"k{position}" for position in range(len(definition.key_columns))),
            "key_json",
            "partition_id",
            "commit_seq",
            "origin",
        ]
    )


def entry_values(
    definition: IndexDefinition,
    row_id: int,
    key: Sequence[Any],
    commit_seq: int,
    origin: str,
) -> tuple[Any, ...]:
    return (
        row_id,
        *key,
        canonical_key(key, definition),
        partition_for_key(key, definition),
        commit_seq,
        origin,
    )


class IndexStore:
    def __init__(self, path: str, definition: IndexDefinition, *, baseline: bool = False) -> None:
        self.path = path
        self.definition = definition
        self.baseline = baseline
        self.table_name = definition.baseline_table if baseline else definition.index_table
        self.table = quote_identifier(self.table_name)

    def ensure_tables(self, connection: sqlite3.Connection) -> None:
        create_index_tables(connection, self.definition, baseline=self.baseline)
        if not self.baseline:
            create_index_tables(connection, self.definition, baseline=True)

    def get(self, connection: sqlite3.Connection, row_id: int) -> Entry | None:
        row = connection.execute(
            f"SELECT {table_columns(self.definition)} FROM {self.table} WHERE row_id = ?",
            (row_id,),
        ).fetchone()
        return _entry_from_row(row, self.definition) if row is not None else None

    def all_entries(self, connection: sqlite3.Connection) -> list[Entry]:
        rows = connection.execute(
            f"SELECT {table_columns(self.definition)} FROM {self.table} ORDER BY row_id"
        ).fetchall()
        return [_entry_from_row(row, self.definition) for row in rows]

    def entries_in_partition(self, connection: sqlite3.Connection, partition_id: int) -> list[Entry]:
        rows = connection.execute(
            f"SELECT {table_columns(self.definition)} FROM {self.table} "
            "WHERE partition_id = ? ORDER BY row_id",
            (partition_id,),
        ).fetchall()
        return [_entry_from_row(row, self.definition) for row in rows]

    def count(self, connection: sqlite3.Connection) -> int:
        return int(connection.execute(f"SELECT COUNT(*) FROM {self.table}").fetchone()[0])

    def remove(self, connection: sqlite3.Connection, row_id: int) -> bool:
        cursor = connection.execute(f"DELETE FROM {self.table} WHERE row_id = ?", (row_id,))
        return cursor.rowcount > 0

    def clear(self, connection: sqlite3.Connection) -> None:
        connection.execute(f"DELETE FROM {self.table}")

    def _holders(
        self,
        connection: sqlite3.Connection,
        key: Sequence[Any],
        excluding_row_id: int,
    ) -> list[Entry]:
        conditions: list[str] = []
        parameters: list[Any] = []
        for position, (value, column) in enumerate(zip(key, self.definition.key_columns)):
            conditions.append(f"k{position} = ? COLLATE {column.collation}")
            parameters.append(value)
        parameters.append(excluding_row_id)
        rows = connection.execute(
            f"SELECT {table_columns(self.definition)} FROM {self.table} "
            f"WHERE {' AND '.join(conditions)} AND row_id <> ? LIMIT 20",
            parameters,
        ).fetchall()
        return [_entry_from_row(row, self.definition) for row in rows]

    def put(
        self,
        connection: sqlite3.Connection,
        *,
        row_id: int,
        key: Sequence[Any],
        commit_seq: int,
        origin: str,
        phase: str = "scan",
    ) -> dict[str, Any]:
        if len(key) != len(self.definition.key_columns):
            raise ValueError("key arity does not match index definition")
        existing = self.get(connection, row_id)
        if existing is not None and canonical_key(existing.key, self.definition) == canonical_key(
            key, self.definition
        ):
            return {
                "action": "skipped_redundant",
                "row_id": row_id,
                "key": display_key(key),
                "reason": "entry already has the same key",
            }

        conflict: dict[str, Any] | None = None
        if self.definition.unique:
            holders = self._holders(connection, key, row_id)
            if holders:
                holder = min(holders, key=lambda item: (item.commit_seq, item.row_id))
                new_rank = (commit_seq, row_id)
                holder_rank = (holder.commit_seq, holder.row_id)
                if new_rank >= holder_rank:
                    conflict = {
                        "index_id": self.definition.id,
                        "key_json": canonical_key(key, self.definition),
                        "key": display_key(key),
                        "winner_row_id": holder.row_id,
                        "loser_row_id": row_id,
                        "winner_txn_seq": holder.commit_seq,
                        "loser_txn_seq": commit_seq,
                        "reason": "later commit lost unique-key arbitration",
                        "phase": phase,
                    }
                    connection.execute(
                        """
                        INSERT INTO _index_conflicts
                            (index_id, key_json, winner_row_id, loser_row_id,
                             winner_txn_seq, loser_txn_seq, reason, phase)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            conflict["index_id"],
                            conflict["key_json"],
                            conflict["winner_row_id"],
                            conflict["loser_row_id"],
                            conflict["winner_txn_seq"],
                            conflict["loser_txn_seq"],
                            conflict["reason"],
                            conflict["phase"],
                        ),
                    )
                    return {
                        "action": "rejected_unique",
                        "row_id": row_id,
                        "key": display_key(key),
                        "winner_row_id": holder.row_id,
                        "reason": "later commit lost unique-key arbitration",
                    }
                self.remove(connection, holder.row_id)
                connection.execute(
                    """
                    INSERT INTO _index_conflicts
                        (index_id, key_json, winner_row_id, loser_row_id,
                         winner_txn_seq, loser_txn_seq, reason, phase)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        self.definition.id,
                        canonical_key(key, self.definition),
                        row_id,
                        holder.row_id,
                        commit_seq,
                        holder.commit_seq,
                        "earlier commit displaced later unique holder",
                        phase,
                    ),
                )

        values = entry_values(self.definition, row_id, key, commit_seq, origin)
        columns = table_columns(self.definition)
        placeholders = ", ".join("?" for _ in range(len(values)))
        connection.execute(
            f"INSERT OR REPLACE INTO {self.table} ({columns}) VALUES ({placeholders})",
            values,
        )
        action = "replaced" if existing is not None else "inserted"
        result = {
            "action": action,
            "row_id": row_id,
            "key": display_key(key),
        }
        if conflict is not None:
            result["displaced_row_id"] = conflict["loser_row_id"]
        return result

    def partition_set(self, connection: sqlite3.Connection, partition_id: int) -> set[tuple[int, str]]:
        return {
            (entry.row_id, canonical_key(entry.key, self.definition))
            for entry in self.entries_in_partition(connection, partition_id)
        }

    def full_set(self, connection: sqlite3.Connection) -> set[tuple[int, str]]:
        return {
            (entry.row_id, canonical_key(entry.key, self.definition))
            for entry in self.all_entries(connection)
        }


def row_key(row: dict[str, Any], definition: IndexDefinition) -> tuple[Any, ...]:
    return tuple(row[column.name] for column in definition.key_columns)


def row_payload(row: sqlite3.Row, definition: IndexDefinition) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def fetch_base_row(
    connection: sqlite3.Connection,
    definition: IndexDefinition,
    row_id: int,
) -> sqlite3.Row | None:
    return connection.execute(
        f"SELECT * FROM {quote_identifier(definition.table)} "
        f"WHERE {quote_identifier(definition.row_id_column)} = ?",
        (row_id,),
    ).fetchone()


def iter_base_rows(
    connection: sqlite3.Connection,
    definition: IndexDefinition,
    *,
    after_row_id: int | None = None,
    up_to_row_id: int | None = None,
    limit: int | None = None,
) -> Iterable[sqlite3.Row]:
    conditions: list[str] = []
    parameters: list[Any] = []
    row_id_column = quote_identifier(definition.row_id_column)
    if after_row_id is not None:
        conditions.append(f"{row_id_column} > ?")
        parameters.append(after_row_id)
    if up_to_row_id is not None:
        conditions.append(f"{row_id_column} <= ?")
        parameters.append(up_to_row_id)
    where = f"WHERE {' AND '.join(conditions)} " if conditions else ""
    limit_sql = f"LIMIT {int(limit)} " if limit is not None else ""
    sql = (
        f"SELECT * FROM {quote_identifier(definition.table)} "
        f"{where}ORDER BY {row_id_column} {limit_sql}"
    )
    return connection.execute(sql, parameters)


def rebuild_baseline_tables(path: str, definitions: Sequence[IndexDefinition]) -> dict[str, int]:
    connection = connect(path)
    counts: dict[str, int] = {}
    try:
        connection.execute("BEGIN IMMEDIATE")
        for definition in definitions:
            store = IndexStore(path, definition, baseline=True)
            store.ensure_tables(connection)
            store.clear(connection)
            for base_row in iter_base_rows(connection, definition):
                values = row_payload(base_row, definition)
                key = row_key(values, definition)
                result = store.put(
                    connection,
                    row_id=int(base_row[definition.row_id_column]),
                    key=key,
                    commit_seq=0,
                    origin="baseline_rescan",
                    phase="baseline",
                )
                if result["action"] == "rejected_unique":
                    continue
            counts[definition.id] = store.count(connection)
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
    return counts


def table_key_summary(connection: sqlite3.Connection, definition: IndexDefinition, table_name: str) -> list[dict[str, Any]]:
    table = quote_identifier(table_name)
    rows = connection.execute(
        f"SELECT key_json, COUNT(*) AS entry_count FROM {table} "
        "GROUP BY key_json HAVING COUNT(*) > 1 ORDER BY key_json"
    ).fetchall()
    if not definition.unique:
        return []
    return [
        {
            "key_json": row["key_json"],
            "key": display_key(parse_key_json(row["key_json"])),
            "count": int(row["entry_count"]),
        }
        for row in rows
    ]
