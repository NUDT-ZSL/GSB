"""Deterministic logical cursors whose state is part of savepoints."""

from __future__ import annotations

import sqlite3
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from .errors import CURSOR_EXISTS, CURSOR_NOT_FOUND, CursorError, ScriptError, INVALID_SCRIPT
from .snapshots import pk_key, quote_identifier


@dataclass
class LogicalCursor:
    cursor_id: str
    statement: str
    table: str
    columns: list[str]
    primary_key: list[str]
    where: dict[str, Any]
    order_by: list[str]
    position: int
    rows: list[dict[str, Any]]
    visible_snapshot: str
    open_step: str | None
    open_sequence: int
    closed: bool = False

    def summary(self) -> dict[str, Any]:
        visible_rows = self.rows[self.position :]
        return {
            "cursor_id": self.cursor_id,
            "statement": self.statement,
            "table": self.table,
            "position": self.position,
            "row_count": len(self.rows),
            "visible_snapshot": self.visible_snapshot,
            "visible": not self.closed,
            "visible_row_identities": [
                _row_identity(self.primary_key, row) for row in visible_rows
            ],
            "primary_key": list(self.primary_key),
            "open_step": self.open_step,
        }


def _row_identity(primary_key: list[str], row: dict[str, Any]) -> str:
    return pk_key(row[column] for column in primary_key)


class CursorManager:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._cursors: dict[str, LogicalCursor] = {}
        self._sequence = 0
        self.events: list[dict[str, Any]] = []

    def _query_rows(
        self,
        table: str,
        columns: list[str] | None,
        where: dict[str, Any] | None,
        order_by: list[str] | None,
    ) -> tuple[str, list[str], list[dict[str, Any]], list[str]]:
        table_info = self.conn.execute(
            f"PRAGMA table_info({quote_identifier(table)})"
        ).fetchall()
        if not table_info:
            raise ScriptError(INVALID_SCRIPT, f"cursor table does not exist: {table}")
        available = [row[1] for row in table_info]
        primary_key = [
            row[1]
            for row in sorted(
                (item for item in table_info if int(item[5]) > 0),
                key=lambda item: int(item[5]),
            )
        ]
        if not primary_key:
            primary_key = ["rowid"]
        selected = columns or available
        unknown = [column for column in selected if column not in available]
        if unknown:
            raise ScriptError(
                INVALID_SCRIPT,
                f"cursor column(s) do not exist in {table}: {', '.join(unknown)}",
            )
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (where or {}).items():
            if column not in available:
                raise ScriptError(
                    INVALID_SCRIPT, f"cursor predicate column does not exist: {column}"
                )
            if value is None:
                clauses.append(f"{quote_identifier(column)} IS NULL")
            else:
                clauses.append(f"{quote_identifier(column)} = ?")
                params.append(value)
        select_sql = ", ".join(quote_identifier(column) for column in selected)
        sql = f"SELECT {select_sql} FROM {quote_identifier(table)}"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        if order_by:
            order_parts = []
            for item in order_by:
                parts = item.strip().split()
                column = parts[0]
                direction = parts[1].upper() if len(parts) > 1 else "ASC"
                if column not in available or direction not in {"ASC", "DESC"}:
                    raise ScriptError(
                        INVALID_SCRIPT, f"invalid cursor order term: {item}"
                    )
                order_parts.append(f"{quote_identifier(column)} {direction}")
            sql += " ORDER BY " + ", ".join(order_parts)
        rows = [
            {key: row[key] for key in row.keys()}
            for row in self.conn.execute(sql, params)
        ]
        return sql, selected, rows, primary_key

    def open(
        self,
        cursor_id: str,
        *,
        table: str,
        columns: list[str] | None,
        where: dict[str, Any] | None,
        order_by: list[str] | None,
        step_id: str | None,
        snapshot_digest: str,
    ) -> LogicalCursor:
        if cursor_id in self._cursors and not self._cursors[cursor_id].closed:
            raise CursorError(
                CURSOR_EXISTS, f"cursor already open: {cursor_id}", step_id=step_id
            )
        sql, selected, rows, primary_key = self._query_rows(
            table, columns, where, order_by
        )
        self._sequence += 1
        cursor = LogicalCursor(
            cursor_id=cursor_id,
            statement=sql,
            table=table,
            columns=selected,
            primary_key=primary_key,
            where=deepcopy(where or {}),
            order_by=list(order_by or []),
            position=0,
            rows=rows,
            visible_snapshot=snapshot_digest,
            open_step=step_id,
            open_sequence=self._sequence,
        )
        self._cursors[cursor_id] = cursor
        self.events.append(
            {
                "event": "OPEN",
                "cursor": cursor.summary(),
                "step_id": step_id,
            }
        )
        return cursor

    def get(self, cursor_id: str, step_id: str | None = None) -> LogicalCursor:
        cursor = self._cursors.get(cursor_id)
        if cursor is None or cursor.closed:
            raise CursorError(
                CURSOR_NOT_FOUND, f"cursor is not open: {cursor_id}", step_id=step_id
            )
        return cursor

    def fetch(
        self, cursor_id: str, count: int, *, step_id: str | None
    ) -> list[dict[str, Any]]:
        cursor = self.get(cursor_id, step_id)
        before = cursor.position
        end = min(len(cursor.rows), before + max(0, count))
        result = deepcopy(cursor.rows[before:end])
        cursor.position = end
        self.events.append(
            {
                "event": "FETCH",
                "cursor_id": cursor_id,
                "position_before": before,
                "position_after": cursor.position,
                "rows": result,
                "step_id": step_id,
            }
        )
        return result

    def seek(
        self, cursor_id: str, position: int, *, step_id: str | None
    ) -> LogicalCursor:
        cursor = self.get(cursor_id, step_id)
        if position < 0 or position > len(cursor.rows):
            raise CursorError(
                CURSOR_NOT_FOUND,
                f"cursor position out of range: {position}",
                step_id=step_id,
            )
        before = cursor.position
        cursor.position = position
        self.events.append(
            {
                "event": "SEEK",
                "cursor_id": cursor_id,
                "position_before": before,
                "position_after": cursor.position,
                "step_id": step_id,
            }
        )
        return cursor

    def close(self, cursor_id: str, *, step_id: str | None) -> LogicalCursor:
        cursor = self.get(cursor_id, step_id)
        cursor.closed = True
        self.events.append(
            {
                "event": "CLOSE",
                "cursor_id": cursor_id,
                "position": cursor.position,
                "step_id": step_id,
            }
        )
        return cursor

    def refresh(
        self,
        cursor_id: str,
        *,
        step_id: str | None,
        snapshot_digest: str,
    ) -> LogicalCursor:
        cursor = self.get(cursor_id, step_id)
        (
            cursor.statement,
            cursor.columns,
            cursor.rows,
            cursor.primary_key,
        ) = self._query_rows(
            cursor.table, cursor.columns, cursor.where, cursor.order_by
        )
        cursor.position = min(cursor.position, len(cursor.rows))
        cursor.visible_snapshot = snapshot_digest
        self.events.append(
            {
                "event": "REFRESH",
                "cursor": cursor.summary(),
                "step_id": step_id,
            }
        )
        return cursor

    def snapshot(self) -> dict[str, dict[str, Any]]:
        return {
            cursor_id: deepcopy(cursor.__dict__)
            for cursor_id, cursor in self._cursors.items()
        }

    def summary(self) -> list[dict[str, Any]]:
        return [
            cursor.summary()
            for _, cursor in sorted(
                self._cursors.items(), key=lambda item: item[1].open_sequence
            )
            if not cursor.closed
        ]

    def restore(
        self,
        snapshot: dict[str, dict[str, Any]],
        *,
        step_id: str | None,
    ) -> dict[str, Any]:
        before = {
            cursor_id: cursor.summary()
            for cursor_id, cursor in self._cursors.items()
            if not cursor.closed
        }
        changes: list[dict[str, Any]] = []
        for cursor_id in sorted(set(self._cursors) - set(snapshot)):
            cursor = self._cursors[cursor_id]
            if not cursor.closed:
                changes.append(
                    {
                        "cursor_id": cursor_id,
                        "change": "closed_not_at_savepoint",
                        "position_before": cursor.position,
                        "position_after": None,
                        "snapshot_before": cursor.visible_snapshot,
                        "snapshot_after": None,
                    }
                )
                cursor.closed = True

        for cursor_id, payload in snapshot.items():
            current = self._cursors.get(cursor_id)
            restored = LogicalCursor(**deepcopy(payload))
            self._cursors[cursor_id] = restored
            if current is None:
                changes.append(
                    {
                        "cursor_id": cursor_id,
                        "change": "reopened_from_savepoint",
                        "position_before": None,
                        "position_after": restored.position,
                        "snapshot_before": None,
                        "snapshot_after": restored.visible_snapshot,
                    }
                )
            elif (
                current.position != restored.position
                or current.visible_snapshot != restored.visible_snapshot
                or current.closed != restored.closed
            ):
                changes.append(
                    {
                        "cursor_id": cursor_id,
                        "change": "restored_position_and_visibility",
                        "position_before": current.position,
                        "position_after": restored.position,
                        "snapshot_before": current.visible_snapshot,
                        "snapshot_after": restored.visible_snapshot,
                    }
                )
        if changes:
            self.events.append(
                {
                    "event": "RESTORE",
                    "step_id": step_id,
                    "changes": changes,
                    "cursors_after": self.summary(),
                }
            )
        return {"before": before, "after": self.summary(), "changes": changes}

    def close_all(self, *, step_id: str | None, reason: str) -> list[str]:
        before_close = self.summary()
        closed = []
        for cursor_id, cursor in self._cursors.items():
            if not cursor.closed:
                cursor.closed = True
                closed.append(cursor_id)
        if closed:
            self.events.append(
                {
                    "event": "CLOSE_ALL",
                    "step_id": step_id,
                    "reason": reason,
                    "closed": closed,
                    "cursors_before_close": before_close,
                }
            )
        return closed
