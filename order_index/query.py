from __future__ import annotations

import sqlite3
from typing import Any

from .config import Configuration, QueryDefinition, quote_identifier
from .db import connect


class QueryRunner:
    def __init__(self, path: str, configuration: Configuration) -> None:
        self.path = path
        self.configuration = configuration

    def _index_ready(self, connection: sqlite3.Connection, index_id: str) -> bool:
        row = connection.execute(
            "SELECT state FROM _index_state WHERE index_id = ?", (index_id,)
        ).fetchone()
        return row is not None and row["state"] == "READY"

    def _base_sql(self, query: QueryDefinition) -> tuple[str, list[Any]]:
        where: list[str] = []
        parameters: list[Any] = []
        for predicate in query.predicates:
            where.append(f"{quote_identifier(predicate.column)} = ?")
            parameters.append(predicate.value)
        sql = (
            f"SELECT * FROM {quote_identifier(query.table)} "
            f"WHERE {' AND '.join(where)} "
            f"ORDER BY {quote_identifier(query.row_id_column)}"
        )
        return sql, parameters

    def _online_sql(self, query: QueryDefinition) -> tuple[str, list[Any]]:
        definition = self.configuration.index_by_id(query.index_id)
        predicate_values = {
            predicate.column: predicate.value for predicate in query.predicates
        }
        if set(predicate_values) != set(definition.key_names):
            raise ValueError(
                f"query {query.id!r} must cover all key columns of {definition.id!r}"
            )
        where: list[str] = []
        parameters: list[Any] = []
        for position, key in enumerate(definition.key_columns):
            where.append(f"x.{quote_identifier(f'k{position}')} = ? COLLATE {key.collation}")
            parameters.append(predicate_values[key.name])
        columns = ", ".join(
            f"x.{quote_identifier(f'k{position}')} AS {quote_identifier(key.name)}"
            for position, key in enumerate(definition.key_columns)
        )
        sql = (
            f"SELECT b.*, {columns} FROM {quote_identifier(definition.index_table)} AS x "
            f"JOIN {quote_identifier(query.table)} AS b "
            f"ON b.{quote_identifier(query.row_id_column)} = x.row_id "
            f"WHERE {' AND '.join(where)} "
            f"ORDER BY b.{quote_identifier(query.row_id_column)}"
        )
        return sql, parameters

    @staticmethod
    def _plan(connection: sqlite3.Connection, sql: str, parameters: list[Any]) -> list[str]:
        rows = connection.execute("EXPLAIN QUERY PLAN " + sql, parameters).fetchall()
        return [str(row[-1]) for row in rows]

    def run(self, query_id: str, phase: str) -> dict[str, Any]:
        query = next((item for item in self.configuration.queries if item.id == query_id), None)
        if query is None:
            raise ValueError(f"unknown query: {query_id!r}")
        connection = connect(self.path, readonly=True)
        try:
            connection.execute("BEGIN")
            ready = self._index_ready(connection, query.index_id)
            definition = self.configuration.index_by_id(query.index_id)
            if ready:
                sql, parameters = self._online_sql(query)
                scan_path = "online_index"
                lookup = definition.unique_index if definition.unique else definition.lookup_index
            else:
                sql, parameters = self._base_sql(query)
                scan_path = "base_table"
                lookup = None
            plan = self._plan(connection, sql, parameters)
            result_rows = connection.execute(sql, parameters).fetchall()
            result_ids = [int(row[query.row_id_column]) for row in result_rows]
            base_count = int(
                connection.execute(
                    f"SELECT COUNT(*) FROM {quote_identifier(query.table)}"
                ).fetchone()[0]
            )
            hit_index = bool(ready and lookup and any(lookup in item for item in plan))
            connection.execute("COMMIT")
            return {
                "query_id": query.id,
                "phase": phase,
                "index_id": query.index_id,
                "index_state": "READY" if ready else "NOT_READY",
                "path": scan_path,
                "hit_index": hit_index,
                "lookup_index": lookup,
                "plan": plan,
                "result_count": len(result_rows),
                "result_row_ids": result_ids,
                "rows_scanned": len(result_rows) if ready else base_count,
                "base_table_rows": base_count,
            }
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.OperationalError:
                pass
            raise
        finally:
            connection.close()

    def run_stage(self, phase: str) -> list[dict[str, Any]]:
        return [
            self.run(query.id, phase)
            for query in self.configuration.queries
        ]
