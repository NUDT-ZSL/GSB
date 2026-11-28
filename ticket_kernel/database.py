"""SQLite-backed row store with deterministic snapshots and row versions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any, Iterable

from .schema import Schema, SchemaError, canonical_json


def quote_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _json_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


class Database:
    def __init__(self, schema: Schema):
        self.schema = schema
        self.connection = sqlite3.connect(":memory:", isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA defer_foreign_keys = ON")
        self.connection.execute("PRAGMA temp_store = MEMORY")
        self._create_tables()

    def close(self) -> None:
        self.connection.close()

    def _create_tables(self) -> None:
        statements: list[str] = []
        for table in self.schema.tables.values():
            definitions: list[str] = []
            for column in table.columns:
                constraints: list[str] = []
                if column.not_null or column.primary_key:
                    constraints.append("NOT NULL")
                definitions.append(
                    f"{quote_identifier(column.name)} {column.type}"
                    + (" " + " ".join(constraints) if constraints else "")
                )
            if len(table.primary_key) == 1:
                definitions.append(
                    f"PRIMARY KEY ({quote_identifier(table.primary_key[0])})"
                )
            else:
                definitions.append(
                    "PRIMARY KEY ("
                    + ", ".join(quote_identifier(name) for name in table.primary_key)
                    + ")"
                )
            # The custom kernel implements declared FK actions/timings. SQLite is
            # kept as a deferred safety net with NO ACTION, so it cannot apply a
            # second cascade after the kernel's explicit writes.
            for fk in self.schema.foreign_keys:
                if fk.from_table != table.name:
                    continue
                definitions.append(
                    "FOREIGN KEY ("
                    + ", ".join(quote_identifier(name) for name in fk.from_columns)
                    + ") REFERENCES "
                    + quote_identifier(fk.to_table)
                    + " ("
                    + ", ".join(quote_identifier(name) for name in fk.to_columns)
                    + ") ON DELETE NO ACTION ON UPDATE NO ACTION "
                    "DEFERRABLE INITIALLY DEFERRED"
                )
            statements.append(
                f"CREATE TABLE {quote_identifier(table.name)} ("
                + ", ".join(definitions)
                + ")"
            )
        with self.connection:
            for statement in statements:
                self.connection.execute(statement)

    def begin(self) -> None:
        self.connection.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        self.connection.execute("COMMIT")

    def rollback(self) -> None:
        if self.connection.in_transaction:
            self.connection.execute("ROLLBACK")

    def _ordered_rows(self, table: str, rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
        table_def = self.schema.table(table)
        result = [dict(row) for row in rows]
        result.sort(
            key=lambda row: tuple(
                (row[column] is None, row[column])
                for column in table_def.primary_key
            )
        )
        return result

    def rows(self, table: str, where: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        table_def = self.schema.table(table)
        sql = f"SELECT * FROM {quote_identifier(table)}"
        parameters: list[Any] = []
        if where:
            unknown = set(where) - set(table_def.column_names)
            if unknown:
                raise SchemaError(f"{table}: unknown filter columns {sorted(unknown)}")
            clauses: list[str] = []
            for column, value in where.items():
                if value is None:
                    clauses.append(f"{quote_identifier(column)} IS NULL")
                else:
                    clauses.append(f"{quote_identifier(column)} = ?")
                    parameters.append(value)
            sql += " WHERE " + " AND ".join(clauses)
        cursor = self.connection.execute(sql, parameters)
        return self._ordered_rows(table, cursor.fetchall())

    def get(self, table: str, key: dict[str, Any] | tuple[Any, ...]) -> dict[str, Any] | None:
        key_dict = (
            self.schema.key_dict(table, key)
            if isinstance(key, tuple)
            else dict(key)
        )
        expected = self.schema.key_tuple(table, key_dict)
        rows = self.rows(table, key_dict)
        for row in rows:
            if self.schema.key_from_row(table, row) == expected:
                return row
        return None

    def insert(self, table: str, row: dict[str, Any]) -> None:
        table_def = self.schema.table(table)
        unknown = set(row) - set(table_def.column_names)
        if unknown:
            raise SchemaError(f"{table}: unknown insert columns {sorted(unknown)}")
        normalized: dict[str, Any] = {}
        for column in table_def.columns:
            if column.name in row:
                normalized[column.name] = row[column.name]
            elif column.not_null or column.primary_key:
                raise SchemaError(f"{table}.{column.name}: required value is missing")
            else:
                normalized[column.name] = None
        columns = [column.name for column in table_def.columns]
        placeholders = ", ".join("?" for _ in columns)
        sql = (
            f"INSERT INTO {quote_identifier(table)} ("
            + ", ".join(quote_identifier(column) for column in columns)
            + f") VALUES ({placeholders})"
        )
        self.connection.execute(sql, [normalized[column] for column in columns])

    def update(self, table: str, key: dict[str, Any] | tuple[Any, ...], values: dict[str, Any]) -> None:
        table_def = self.schema.table(table)
        key_dict = (
            self.schema.key_dict(table, key)
            if isinstance(key, tuple)
            else dict(key)
        )
        unknown = set(values) - set(table_def.column_names)
        if unknown:
            raise SchemaError(f"{table}: unknown update columns {sorted(unknown)}")
        set_sql = ", ".join(
            f"{quote_identifier(column)} = ?" for column in values
        )
        where_sql = " AND ".join(
            f"{quote_identifier(column)} = ?" for column in table_def.primary_key
        )
        parameters = list(values.values()) + [
            key_dict[column] for column in table_def.primary_key
        ]
        self.connection.execute(
            f"UPDATE {quote_identifier(table)} SET {set_sql} WHERE {where_sql}",
            parameters,
        )

    def delete(self, table: str, key: dict[str, Any] | tuple[Any, ...]) -> None:
        table_def = self.schema.table(table)
        key_dict = (
            self.schema.key_dict(table, key)
            if isinstance(key, tuple)
            else dict(key)
        )
        where_sql = " AND ".join(
            f"{quote_identifier(column)} = ?" for column in table_def.primary_key
        )
        self.connection.execute(
            f"DELETE FROM {quote_identifier(table)} WHERE {where_sql}",
            [key_dict[column] for column in table_def.primary_key],
        )

    def table_snapshot(self, table: str, versions: dict[str, Any]) -> dict[str, Any]:
        rows = self.rows(table)
        versioned_rows: list[dict[str, Any]] = []
        for row in rows:
            key = self.schema.key_from_row(table, row)
            versioned_rows.append({**row, "_version": int(versions.get(key, 0))})
        content_hash = _json_hash(rows)
        versioned_hash = _json_hash(versioned_rows)
        return {
            "row_count": len(rows),
            "content_hash": content_hash,
            "versioned_hash": versioned_hash,
            "rows": versioned_rows,
        }

    def snapshot(self, versions: dict[str, dict[tuple[Any, ...], int]]) -> dict[str, Any]:
        tables = {
            table: self.table_snapshot(table, versions.get(table, {}))
            for table in self.schema.table_names
        }
        state_payload = {
            table: {
                "content_hash": payload["content_hash"],
                "versioned_hash": payload["versioned_hash"],
            }
            for table, payload in tables.items()
        }
        return {
            "tables": tables,
            "state_hash": _json_hash(state_payload),
        }

    def state_hash(self, versions: dict[str, dict[tuple[Any, ...], int]]) -> str:
        return self.snapshot(versions)["state_hash"]

    def sqlite_foreign_key_check(self) -> list[dict[str, Any]]:
        cursor = self.connection.execute("PRAGMA foreign_key_check")
        return [
            {
                "table": row[0],
                "rowid": row[1],
                "parent_table": row[2],
                "fk_index": row[3],
            }
            for row in cursor.fetchall()
        ]
