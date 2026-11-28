from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Sequence

from .config import Configuration, quote_identifier
from .db import begin_logical_transaction, connect
from .gate import FairWriteGate, Ticket
from .index_store import IndexStore, row_key
from .keys import canonical_key, display_key


@dataclass
class Mutation:
    table: str
    row_id: int
    old_row: dict[str, Any] | None
    new_row: dict[str, Any] | None


@dataclass
class WriteResult:
    event_id: int
    phase: str
    status: str
    txn_seq: int
    detail: dict[str, Any]
    ticket: Ticket


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {key: row[key] for key in row.keys()}


def _apply_virtual(
    current: dict[str, Any] | None,
    action: dict[str, Any],
    table: str,
) -> dict[str, Any] | None:
    op = str(action["op"])
    if op == "insert":
        if current is not None:
            raise ValueError(f"insert for existing row in {table}")
        return dict(action["row"])
    if op == "update":
        if current is None:
            raise ValueError(f"update for missing row in {table}")
        updated = dict(current)
        for column, value in dict(action.get("changes", {})).items():
            if column not in updated:
                raise ValueError(f"unknown column {column!r} for {table}")
            updated[column] = value
        return updated
    if op == "delete":
        if current is None:
            raise ValueError(f"delete for missing row in {table}")
        return None
    raise ValueError(f"unsupported operation: {op!r}")


class EventWriter:
    def __init__(self, path: str, configuration: Configuration) -> None:
        self.path = path
        self.configuration = configuration

    def _row_id_column(self, table: str) -> str:
        definitions = self.configuration.indexes_for_table(table)
        if not definitions:
            raise ValueError(f"no index definition for table {table!r}")
        return definitions[0].row_id_column

    def _row_id(self, table: str, action: dict[str, Any]) -> int:
        if action["op"] == "insert":
            return int(action["row"][self._row_id_column(table)])
        return int(action["row_id"])

    def _load_before(
        self,
        connection: sqlite3.Connection,
        table: str,
        row_ids: Sequence[int],
    ) -> dict[int, dict[str, Any] | None]:
        result: dict[int, dict[str, Any] | None] = {}
        row_id_column = quote_identifier(self._row_id_column(table))
        for row_id in row_ids:
            row = connection.execute(
                f"SELECT * FROM {quote_identifier(table)} WHERE {row_id_column} = ?",
                (row_id,),
            ).fetchone()
            result[row_id] = _row_dict(row)
        return result

    def _prepare_mutations(
        self,
        connection: sqlite3.Connection,
        actions: Sequence[dict[str, Any]],
    ) -> list[Mutation]:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for action in actions:
            grouped.setdefault(str(action["table"]), []).append(action)

        mutations: list[Mutation] = []
        for table, table_actions in grouped.items():
            row_ids = [self._row_id(table, action) for action in table_actions]
            current = self._load_before(connection, table, row_ids)
            virtual = {row_id: current[row_id] for row_id in current}
            for action in table_actions:
                row_id = self._row_id(table, action)
                before = virtual.get(row_id)
                after = _apply_virtual(before, action, table)
                virtual[row_id] = after
                mutations.append(
                    Mutation(
                        table=table,
                        row_id=row_id,
                        old_row=before,
                        new_row=after,
                    )
                )
        return mutations

    def _unique_conflict(
        self,
        connection: sqlite3.Connection,
        mutations: Sequence[Mutation],
    ) -> dict[str, Any] | None:
        for definition in self.configuration.indexes:
            if not definition.unique:
                continue
            candidates = [
                mutation
                for mutation in mutations
                if mutation.table == definition.table and mutation.new_row is not None
            ]
            claimed: dict[str, Mutation] = {}
            for mutation in candidates:
                key = row_key(mutation.new_row, definition)
                if any(value is None for value in key):
                    continue
                canonical = canonical_key(key, definition)
                if canonical in claimed:
                    winner = claimed[canonical]
                    return {
                        "index_id": definition.id,
                        "key_json": canonical,
                        "key": display_key(key),
                        "winner_row_id": winner.row_id,
                        "rejected_row_id": mutation.row_id,
                        "reason": "same transaction produced a duplicate unique key",
                    }
                claimed[canonical] = mutation
                conditions: list[str] = []
                parameters: list[Any] = []
                for column in definition.key_columns:
                    conditions.append(
                        f"{quote_identifier(column.name)} = ? COLLATE {column.collation}"
                    )
                    parameters.append(mutation.new_row[column.name])
                parameters.append(mutation.row_id)
                existing = connection.execute(
                    f"SELECT {quote_identifier(definition.row_id_column)} AS row_id "
                    f"FROM {quote_identifier(definition.table)} "
                    f"WHERE {' AND '.join(conditions)} "
                    f"AND {quote_identifier(definition.row_id_column)} <> ? LIMIT 1",
                    parameters,
                ).fetchone()
                if existing is not None:
                    return {
                        "index_id": definition.id,
                        "key_json": canonical,
                        "key": display_key(key),
                        "winner_row_id": int(existing["row_id"]),
                        "rejected_row_id": mutation.row_id,
                        "reason": "base unique-key admission conflict",
                    }
        return None

    def _ready_indexes(self, connection: sqlite3.Connection) -> set[str]:
        rows = connection.execute(
            "SELECT index_id, state FROM _index_state ORDER BY index_id"
        ).fetchall()
        return {str(row["index_id"]) for row in rows if row["state"] == "READY"}

    def _maintain_indexes(
        self,
        connection: sqlite3.Connection,
        mutations: Sequence[Mutation],
        txn_seq: int,
    ) -> list[dict[str, Any]]:
        ready = self._ready_indexes(connection)
        actions: list[dict[str, Any]] = []
        for definition in self.configuration.indexes:
            if definition.id not in ready:
                continue
            store = IndexStore(self.path, definition)
            for mutation in mutations:
                if mutation.table != definition.table:
                    continue
                old_key_changed = False
                if mutation.old_row is not None:
                    old_key = row_key(mutation.old_row, definition)
                    if mutation.new_row is None:
                        old_key_changed = True
                    else:
                        old_key_changed = canonical_key(
                            old_key, definition
                        ) != canonical_key(row_key(mutation.new_row, definition), definition)
                    if old_key_changed and store.remove(connection, mutation.row_id):
                        actions.append(
                            {
                                "index_id": definition.id,
                                "action": "removed",
                                "row_id": mutation.row_id,
                                "key": display_key(old_key),
                            }
                        )
                if mutation.new_row is not None:
                    new_key = row_key(mutation.new_row, definition)
                    new_key_changed = mutation.old_row is None or old_key_changed
                    if new_key_changed:
                        put_result = store.put(
                            connection,
                            row_id=mutation.row_id,
                            key=new_key,
                            commit_seq=txn_seq,
                            origin="live_write",
                            phase="post_publish",
                        )
                        put_result["index_id"] = definition.id
                        actions.append(put_result)
                        if put_result["action"] == "rejected_unique":
                            raise sqlite3.IntegrityError(
                                f"unique index maintenance rejected row {mutation.row_id}"
                            )
        return actions

    def _apply_base_actions(
        self,
        connection: sqlite3.Connection,
        actions: Sequence[dict[str, Any]],
    ) -> None:
        for action in actions:
            table = str(action["table"])
            op = str(action["op"])
            row_id_column = quote_identifier(self._row_id_column(table))
            if op == "insert":
                row = dict(action["row"])
                columns = list(row)
                placeholders = ", ".join("?" for _ in columns)
                connection.execute(
                    f"INSERT INTO {quote_identifier(table)} "
                    f"({', '.join(quote_identifier(column) for column in columns)}) "
                    f"VALUES ({placeholders})",
                    [row[column] for column in columns],
                )
            elif op == "update":
                changes = dict(action.get("changes", {}))
                if not changes:
                    continue
                assignments = ", ".join(
                    f"{quote_identifier(column)} = ?" for column in changes
                )
                connection.execute(
                    f"UPDATE {quote_identifier(table)} SET {assignments} "
                    f"WHERE {row_id_column} = ?",
                    [*changes.values(), int(action["row_id"])],
                )
            elif op == "delete":
                connection.execute(
                    f"DELETE FROM {quote_identifier(table)} WHERE {row_id_column} = ?",
                    (int(action["row_id"]),),
                )
            else:
                raise ValueError(f"unsupported operation: {op!r}")

    def _update_cursor(
        self,
        connection: sqlite3.Connection,
        phase: str,
        event_id: int,
    ) -> None:
        connection.execute(
            """
            INSERT INTO _event_cursor(phase, last_event_id)
            VALUES (?, ?)
            ON CONFLICT(phase) DO UPDATE
                SET last_event_id = MAX(_event_cursor.last_event_id, excluded.last_event_id)
            """,
            (phase, event_id),
        )

    def _store_outcome(
        self,
        connection: sqlite3.Connection,
        *,
        event: dict[str, Any],
        phase: str,
        status: str,
        txn_seq: int,
        detail: dict[str, Any],
    ) -> None:
        connection.execute(
            """
            INSERT OR REPLACE INTO _event_outcomes
                (event_id, phase, status, txn_seq, detail_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                int(event["event_id"]),
                phase,
                status,
                txn_seq,
                json.dumps(detail, ensure_ascii=False, sort_keys=True),
            ),
        )
        self._update_cursor(connection, phase, int(event["event_id"]))

    def execute(
        self,
        event: dict[str, Any],
        phase: str,
        gate: FairWriteGate,
        *,
        ticket: Ticket | None = None,
    ) -> WriteResult:
        event_id = int(event["event_id"])
        if ticket is None:
            ticket = gate.register(f"event:{event_id}", event_id)
        gate.acquire(ticket)
        try:
            connection = connect(self.path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                txn_seq = begin_logical_transaction(
                    connection,
                    kind=phase,
                    label=str(event.get("label", event_id)),
                )
                actions = list(event["actions"])
                mutations = self._prepare_mutations(connection, actions)
                conflict = self._unique_conflict(connection, mutations)
                if conflict is not None:
                    connection.execute(
                        """
                        INSERT INTO _write_rejections
                            (event_id, txn_seq, index_id, key_json, winner_row_id,
                             rejected_row_id, reason)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event_id,
                            txn_seq,
                            conflict["index_id"],
                            conflict["key_json"],
                            conflict["winner_row_id"],
                            conflict["rejected_row_id"],
                            conflict["reason"],
                        ),
                    )
                    detail = {
                        "label": event.get("label"),
                        "status": "rejected",
                        **conflict,
                    }
                    self._store_outcome(
                        connection,
                        event=event,
                        phase=phase,
                        status="rejected",
                        txn_seq=txn_seq,
                        detail=detail,
                    )
                    connection.execute("COMMIT")
                    return WriteResult(
                        event_id=event_id,
                        phase=phase,
                        status="rejected",
                        txn_seq=txn_seq,
                        detail=detail,
                        ticket=ticket,
                    )

                self._apply_base_actions(connection, actions)
                index_actions: list[dict[str, Any]] = []
                maintenance = str(event.get("maintenance", "online"))
                if maintenance != "bypass":
                    index_actions = self._maintain_indexes(
                        connection, mutations, txn_seq
                    )
                detail = {
                    "label": event.get("label"),
                    "status": "accepted",
                    "maintenance": maintenance,
                    "mutations": [
                        {
                            "table": mutation.table,
                            "row_id": mutation.row_id,
                            "before": mutation.old_row,
                            "after": mutation.new_row,
                        }
                        for mutation in mutations
                    ],
                    "index_actions": index_actions,
                }
                self._store_outcome(
                    connection,
                    event=event,
                    phase=phase,
                    status="accepted",
                    txn_seq=txn_seq,
                    detail=detail,
                )
                connection.execute("COMMIT")
                return WriteResult(
                    event_id=event_id,
                    phase=phase,
                    status="accepted",
                    txn_seq=txn_seq,
                    detail=detail,
                    ticket=ticket,
                )
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            finally:
                connection.close()
        finally:
            gate.release(ticket)
