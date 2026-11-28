"""Deterministic event executor for the ticket platform."""

from __future__ import annotations

import copy
import hashlib
import sqlite3
from collections import Counter, defaultdict
from typing import Any, Iterable

from .cascades import (
    CascadeCatalog,
    CascadeError,
    resolve_mapping,
)
from .database import Database
from .schema import Schema, SchemaError, canonical_json


KEY_SNAPSHOT_EVENTS = {
    "order_create",
    "order_pay",
    "refund_request",
    "order_close",
    "entry_record",
    "checkin",
    "update",
    "delete",
}


class EventConflict(Exception):
    def __init__(self, payload: dict[str, Any]):
        super().__init__(payload.get("reason", "event conflict"))
        self.payload = payload


def _hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _key_payload(schema: Schema, table: str, key: tuple[Any, ...]) -> dict[str, Any]:
    return schema.key_dict(table, key)


def _sorted_rows(schema: Schema, table: str, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: tuple(
            (row[column] is None, row[column])
            for column in schema.table(table).primary_key
        ),
    )


def _origin_event(event: dict[str, Any], event_id: str) -> dict[str, Any]:
    return {
        "kind": "event",
        "event_id": event_id,
        "operation": event.get("type"),
        "step": None,
    }


def _conflict(
    *,
    kind: str,
    phase: str,
    reason: str,
    **details: Any,
) -> dict[str, Any]:
    return {"kind": kind, "phase": phase, "reason": reason, **details}


class MutationContext:
    def __init__(
        self,
        kernel: "Kernel",
        *,
        event: dict[str, Any],
        event_id: str,
    ):
        self.kernel = kernel
        self.event = event
        self.event_id = event_id
        self.changes: list[dict[str, Any]] = []
        self.noops: list[dict[str, Any]] = []
        self.deduplicated: list[dict[str, Any]] = []
        self.suppress_immediate = 0
        self._change_seq = 0

    @property
    def db(self) -> Database:
        return self.kernel.db

    @property
    def schema(self) -> Schema:
        return self.kernel.schema

    def current_version(self, table: str, key: tuple[Any, ...]) -> int:
        return int(self.kernel.versions.get(table, {}).get(key, 0))

    def _next_change_seq(self) -> int:
        self._change_seq += 1
        return self._change_seq

    def _record_noop(
        self,
        *,
        table: str,
        key: tuple[Any, ...],
        operation: str,
        reason: str,
        origin: dict[str, Any],
    ) -> None:
        self.noops.append(
            {
                "table": table,
                "pk": _key_payload(self.schema, table, key),
                "operation": operation,
                "reason": reason,
                "origin": origin,
            }
        )

    def _record_change(
        self,
        *,
        table: str,
        operation: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        origin: dict[str, Any],
        before_key: tuple[Any, ...] | None,
        after_key: tuple[Any, ...] | None,
        version: int,
    ) -> None:
        key = before_key if before_key is not None else after_key
        assert key is not None
        payload: dict[str, Any] = {
            "change_seq": self._next_change_seq(),
            "table": table,
            "pk": _key_payload(self.schema, table, key),
            "operation": operation,
            "before": before,
            "after": after,
            "row_version": version,
            "origin": origin,
        }
        if before_key is not None and after_key is not None and before_key != after_key:
            payload["after_pk"] = _key_payload(self.schema, table, after_key)
        self.changes.append(payload)

    def insert(
        self,
        table: str,
        row: dict[str, Any],
        *,
        origin: dict[str, Any],
    ) -> bool:
        table_def = self.schema.table(table)
        key = self.schema.key_tuple(table, row)
        if self.db.get(table, key) is not None:
            raise EventConflict(
                _conflict(
                    kind="PRIMARY_KEY",
                    phase="STATEMENT",
                    reason=f"{table} primary key already exists",
                    table=table,
                    pk=_key_payload(self.schema, table, key),
                )
            )
        self.db.insert(table, row)
        version = self.current_version(table, key) + 1
        self.kernel.versions.setdefault(table, {})[key] = version
        after = self.db.get(table, key)
        assert after is not None
        self._record_change(
            table=table,
            operation="INSERT",
            before=None,
            after=after,
            origin=origin,
            before_key=None,
            after_key=key,
            version=version,
        )
        if self.suppress_immediate == 0:
            self.kernel.check_immediate(self)
        return True

    def update(
        self,
        table: str,
        key: dict[str, Any] | tuple[Any, ...],
        values: dict[str, Any],
        *,
        origin: dict[str, Any],
    ) -> bool:
        before = self.db.get(table, key)
        if before is None:
            key_tuple = (
                key
                if isinstance(key, tuple)
                else self.schema.key_tuple(table, key)
            )
            raise EventConflict(
                _conflict(
                    kind="ROW_NOT_FOUND",
                    phase="STATEMENT",
                    reason=f"{table} row does not exist",
                    table=table,
                    pk=_key_payload(self.schema, table, key_tuple),
                )
            )
        before_key = self.schema.key_from_row(table, before)
        after = {**before, **values}
        after_key = self.schema.key_from_row(table, after)
        if after == before:
            self._record_noop(
                table=table,
                key=before_key,
                operation="UPDATE",
                reason="all requested values already match",
                origin=origin,
            )
            return False
        self.db.update(table, before_key, values)
        version = self.current_version(table, before_key) + 1
        self.kernel.versions.setdefault(table, {})[after_key] = version
        self._record_change(
            table=table,
            operation="UPDATE",
            before=before,
            after=after,
            origin=origin,
            before_key=before_key,
            after_key=after_key,
            version=version,
        )
        if self.suppress_immediate == 0:
            self.kernel.check_immediate(self)
        return True

    def delete(
        self,
        table: str,
        key: dict[str, Any] | tuple[Any, ...],
        *,
        origin: dict[str, Any],
    ) -> bool:
        before = self.db.get(table, key)
        if before is None:
            key_tuple = (
                key
                if isinstance(key, tuple)
                else self.schema.key_tuple(table, key)
            )
            raise EventConflict(
                _conflict(
                    kind="ROW_NOT_FOUND",
                    phase="STATEMENT",
                    reason=f"{table} row does not exist",
                    table=table,
                    pk=_key_payload(self.schema, table, key_tuple),
                )
            )
        key_tuple = self.schema.key_from_row(table, before)
        version = self.current_version(table, key_tuple) + 1
        self.kernel.versions.setdefault(table, {})[key_tuple] = version
        self.db.delete(table, key_tuple)
        self._record_change(
            table=table,
            operation="DELETE",
            before=before,
            after=None,
            origin=origin,
            before_key=key_tuple,
            after_key=None,
            version=version,
        )
        if self.suppress_immediate == 0:
            self.kernel.check_immediate(self)
        return True


class Kernel:
    def __init__(
        self,
        schema: Schema,
        cascades: CascadeCatalog,
        *,
        snapshot_policy: str = "key",
    ):
        if snapshot_policy not in {"key", "all", "none"}:
            raise ValueError("snapshot_policy must be key, all, or none")
        self.schema = schema
        self.cascades = cascades
        self.snapshot_policy = snapshot_policy
        self.db = Database(schema)
        self.versions: dict[str, dict[tuple[Any, ...], int]] = {
            table: {} for table in schema.table_names
        }
        self.events: list[dict[str, Any]] = []
        self.snapshots: list[dict[str, Any]] = []
        self.rejections: list[dict[str, Any]] = []
        self.rollbacks: list[dict[str, Any]] = []
        self.verification_records: list[dict[str, Any]] = []
        self.invariant_checks: list[dict[str, Any]] = []
        self.tx_guard: set[tuple[Any, ...]] = set()
        self._event_counter = 0

    def close(self) -> None:
        self.db.close()

    def _find_incoming_rows(
        self,
        fk: Any,
        parent_values: list[Any],
    ) -> list[dict[str, Any]]:
        where = {
            child_column: value
            for child_column, value in zip(fk.from_columns, parent_values)
        }
        return _sorted_rows(self.schema, fk.from_table, self.db.rows(fk.from_table, where))

    def find_fk_violations(
        self,
        *,
        timing: str | None = None,
    ) -> list[dict[str, Any]]:
        violations: list[dict[str, Any]] = []
        for fk in self.schema.foreign_keys:
            if timing is not None and fk.effective_timing != timing:
                continue
            child_rows = _sorted_rows(self.schema, fk.from_table, self.db.rows(fk.from_table))
            for child_row in child_rows:
                child_values = [child_row[column] for column in fk.from_columns]
                if any(value is None for value in child_values):
                    continue
                parent_key = {
                    column: child_row[child_column]
                    for child_column, column in zip(fk.from_columns, fk.to_columns)
                }
                parent = self.db.get(fk.to_table, parent_key)
                if parent is not None:
                    continue
                child_key = self.schema.key_from_row(fk.from_table, child_row)
                violations.append(
                    {
                        "fk_id": fk.id,
                        "from_table": fk.from_table,
                        "from_columns": list(fk.from_columns),
                        "from_pk": _key_payload(self.schema, fk.from_table, child_key),
                        "from_row": child_row,
                        "to_table": fk.to_table,
                        "to_columns": list(fk.to_columns),
                        "dangling_values": parent_key,
                        "timing": fk.effective_timing,
                        "actions": {
                            "on_delete": fk.on_delete,
                            "on_update": fk.on_update,
                        },
                    }
                )
        return violations

    def _fk_conflict(
        self,
        violations: list[dict[str, Any]],
        *,
        phase: str,
    ) -> EventConflict:
        first = violations[0]
        protected_records = [
            {
                "table": violation["from_table"],
                "pk": violation["from_pk"],
                "row": violation["from_row"],
                "role": "dangling_reference",
            }
            for violation in violations
        ]
        return EventConflict(
            _conflict(
                kind="FOREIGN_KEY",
                phase=phase,
                reason=(
                    f"{first['fk_id']}: {first['from_table']} row "
                    f"{canonical_json(first['from_pk'])} references missing "
                    f"{first['to_table']} row {canonical_json(first['dangling_values'])}"
                ),
                fk_id=first["fk_id"],
                from_table=first["from_table"],
                from_pk=first["from_pk"],
                from_columns=first["from_columns"],
                to_table=first["to_table"],
                to_columns=first["to_columns"],
                dangling_values=first["dangling_values"],
                actions=first["actions"],
                violation_count=len(violations),
                deferred_violations=violations,
                protected_records=protected_records,
                protected_count=len(protected_records),
                timing=first["timing"],
            )
        )

    def check_immediate(self, context: MutationContext) -> None:
        violations = self.find_fk_violations(timing="IMMEDIATE")
        if violations:
            raise self._fk_conflict(violations, phase="STATEMENT_CHECK")

    def _protected_conflict(
        self,
        *,
        fk: Any,
        operation: str,
        protected_rows: list[dict[str, Any]],
    ) -> EventConflict:
        action = fk.on_delete if operation == "DELETE" else fk.on_update
        records = [
            {
                "table": fk.from_table,
                "pk": _key_payload(
                    self.schema,
                    fk.from_table,
                    self.schema.key_from_row(fk.from_table, row),
                ),
                "row": row,
            }
            for row in protected_rows
        ]
        return EventConflict(
            _conflict(
                kind="PROTECTED_REFERENCE",
                phase="STATEMENT",
                reason=(
                    f"{fk.id}: {action} blocks {operation} on {fk.to_table}; "
                    f"{len(records)} protecting row(s) remain"
                ),
                fk_id=fk.id,
                action=action,
                timing=fk.timing_for("delete" if operation == "DELETE" else "update"),
                protected_records=records,
                protected_count=len(records),
            )
        )

    def _update_with_actions(
        self,
        table: str,
        key: tuple[Any, ...],
        values: dict[str, Any],
        *,
        context: MutationContext,
        origin: dict[str, Any],
        stack: set[tuple[Any, ...]],
    ) -> bool:
        before = self.db.get(table, key)
        if before is None:
            raise EventConflict(
                _conflict(
                    kind="ROW_NOT_FOUND",
                    phase="STATEMENT",
                    reason=f"{table} row does not exist",
                    table=table,
                    pk=_key_payload(self.schema, table, key),
                )
            )
        before_key = self.schema.key_from_row(table, before)
        after_preview = {**before, **values}
        after_key = self.schema.key_from_row(table, after_preview)

        incoming = sorted(
            self.schema.incoming_fks.get(table, []),
            key=lambda fk: (
                self.schema.graph.table_rank.get(fk.from_table, 0),
                fk.declaration_index,
            ),
        )
        for fk in incoming:
            old_parent_values = [before[column] for column in fk.to_columns]
            new_parent_values = [after_preview[column] for column in fk.to_columns]
            if old_parent_values == new_parent_values:
                continue
            action = fk.on_update
            if (
                action in {"RESTRICT", "NO ACTION"}
                and fk.is_immediate_for("update")
            ):
                child_rows = self._find_incoming_rows(fk, old_parent_values)
                if child_rows:
                    raise self._protected_conflict(
                        fk=fk,
                        operation="UPDATE",
                        protected_rows=child_rows,
                    )

        for fk in incoming:
            old_parent_values = [before[column] for column in fk.to_columns]
            new_parent_values = [after_preview[column] for column in fk.to_columns]
            if old_parent_values == new_parent_values:
                continue
            child_rows = self._find_incoming_rows(fk, old_parent_values)
            if not child_rows:
                continue
            action = fk.on_update
            if action == "CASCADE":
                for child_row in child_rows:
                    child_key = self.schema.key_from_row(fk.from_table, child_row)
                    guard_key = ("fk-update", fk.id, fk.from_table, child_key)
                    if guard_key in stack:
                        continue
                    stack.add(guard_key)
                    child_values = {
                        child_column: new_value
                        for child_column, new_value in zip(fk.from_columns, new_parent_values)
                    }
                    self._update_with_actions(
                        fk.from_table,
                        child_key,
                        child_values,
                        context=context,
                        origin={
                            "kind": "fk_cascade",
                            "fk_id": fk.id,
                            "action": "ON UPDATE CASCADE",
                            "source_table": table,
                            "source_pk": _key_payload(self.schema, table, before_key),
                        },
                        stack=stack,
                    )
            elif action == "SET NULL":
                for child_row in child_rows:
                    child_key = self.schema.key_from_row(fk.from_table, child_row)
                    child_values = {column: None for column in fk.from_columns}
                    context.update(
                        fk.from_table,
                        child_key,
                        child_values,
                        origin={
                            "kind": "fk_cascade",
                            "fk_id": fk.id,
                            "action": "ON UPDATE SET NULL",
                            "source_table": table,
                            "source_pk": _key_payload(self.schema, table, before_key),
                        },
                    )
            elif action in {"RESTRICT", "NO ACTION"}:
                continue

        return context.update(table, before_key, values, origin=origin)

    def _delete_with_actions(
        self,
        table: str,
        key: tuple[Any, ...],
        *,
        context: MutationContext,
        origin: dict[str, Any],
        stack: set[tuple[Any, ...]],
    ) -> bool:
        row = self.db.get(table, key)
        if row is None:
            raise EventConflict(
                _conflict(
                    kind="ROW_NOT_FOUND",
                    phase="STATEMENT",
                    reason=f"{table} row does not exist",
                    table=table,
                    pk=_key_payload(self.schema, table, key),
                )
            )
        key = self.schema.key_from_row(table, row)
        guard_key = ("delete", table, key)
        if guard_key in stack:
            context.deduplicated.append(
                {
                    "table": table,
                    "pk": _key_payload(self.schema, table, key),
                    "operation": "DELETE",
                    "reason": "cycle guard: row already handled in this cascade",
                }
            )
            return False
        stack.add(guard_key)

        incoming = sorted(
            self.schema.incoming_fks.get(table, []),
            key=lambda fk: (
                self.schema.graph.table_rank.get(fk.from_table, 0),
                fk.declaration_index,
            ),
        )
        # Preflight immediate protection before any cascade write. A RESTRICT or
        # immediate NO ACTION rejection must leave no earlier cascade as an
        # attempted change, even though rollback would restore it anyway.
        for fk in incoming:
            if (
                fk.on_delete not in {"RESTRICT", "NO ACTION"}
                or not fk.is_immediate_for("delete")
            ):
                continue
            parent_values = [row[column] for column in fk.to_columns]
            child_rows = self._find_incoming_rows(fk, parent_values)
            if child_rows:
                raise self._protected_conflict(
                    fk=fk,
                    operation="DELETE",
                    protected_rows=child_rows,
                )
        for fk in incoming:
            parent_values = [row[column] for column in fk.to_columns]
            child_rows = self._find_incoming_rows(fk, parent_values)
            if not child_rows:
                continue
            action = fk.on_delete
            if action == "CASCADE":
                for child_row in child_rows:
                    child_key = self.schema.key_from_row(fk.from_table, child_row)
                    self._delete_with_actions(
                        fk.from_table,
                        child_key,
                        context=context,
                        origin={
                            "kind": "fk_cascade",
                            "fk_id": fk.id,
                            "action": "ON DELETE CASCADE",
                            "source_table": table,
                            "source_pk": _key_payload(self.schema, table, key),
                        },
                        stack=stack,
                    )
            elif action == "SET NULL":
                for child_row in child_rows:
                    child_key = self.schema.key_from_row(fk.from_table, child_row)
                    context.update(
                        fk.from_table,
                        child_key,
                        {column: None for column in fk.from_columns},
                        origin={
                            "kind": "fk_cascade",
                            "fk_id": fk.id,
                            "action": "ON DELETE SET NULL",
                            "source_table": table,
                            "source_pk": _key_payload(self.schema, table, key),
                        },
                    )
            elif action in {"RESTRICT", "NO ACTION"}:
                continue
        return context.delete(table, key, origin=origin)

    def _apply_update_event(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        table = str(data.get("table", "")).strip()
        if table not in self.schema.tables:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"update event names unknown table {table!r}",
                )
            )
        key_payload = data.get("pk", data.get("key"))
        if not isinstance(key_payload, dict):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="update event requires a pk object",
                )
            )
        values = data.get("values", data.get("set"))
        if not isinstance(values, dict) or not values:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="update event requires non-empty values",
                )
            )
        key = self.schema.key_tuple(table, key_payload)
        context.suppress_immediate += 1
        try:
            self._update_with_actions(
                table,
                key,
                values,
                context=context,
                origin=_origin_event(event, event_id),
                stack=set(),
            )
        finally:
            context.suppress_immediate -= 1
        self.check_immediate(context)
        return {"read_tables": [table]}

    def _apply_delete_event(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        table = str(data.get("table", "")).strip()
        if table not in self.schema.tables:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"delete event names unknown table {table!r}",
                )
            )
        key_payload = data.get("pk", data.get("key"))
        if not isinstance(key_payload, dict):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="delete event requires a pk object",
                )
            )
        key = self.schema.key_tuple(table, key_payload)
        context.suppress_immediate += 1
        try:
            self._delete_with_actions(
                table,
                key,
                context=context,
                origin=_origin_event(event, event_id),
                stack=set(),
            )
        finally:
            context.suppress_immediate -= 1
        self.check_immediate(context)
        return {"read_tables": [table]}

    def _apply_insert_event(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        table = str(data.get("table", "")).strip()
        row = data.get("row")
        if table not in self.schema.tables or not isinstance(row, dict):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="insert event requires a known table and row object",
                )
            )
        context.insert(table, row, origin=_origin_event(event, event_id))
        return {"read_tables": []}

    def _require_event_data(self, event: dict[str, Any]) -> dict[str, Any]:
        data = event.get("data", {})
        if not isinstance(data, dict):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="event.data must be an object",
                )
            )
        return data

    def _apply_order_create(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        raw_order = data.get("order")
        if not isinstance(raw_order, dict):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="order_create requires data.order",
                )
            )
        tickets = data.get("tickets", [])
        if not isinstance(tickets, list):
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="order_create data.tickets must be an array",
                )
            )
        occurred_at = data.get("occurred_at", raw_order.get("created_at"))
        session_id = raw_order.get("session_id")
        if not session_id:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason="order.session_id is required",
                )
            )
        if self.db.get("session", {"id": session_id}) is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"session {session_id!r} does not exist",
                )
            )

        seen_tickets: set[str] = set()
        seen_seats: set[str] = set()
        prepared_tickets: list[dict[str, Any]] = []
        seat_rows: list[dict[str, Any]] = []
        total_cents = 0
        for index, raw_ticket in enumerate(tickets):
            if not isinstance(raw_ticket, dict):
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"ticket #{index + 1} must be an object",
                    )
                )
            ticket_id = raw_ticket.get("id")
            seat_id = raw_ticket.get("seat_id")
            if not ticket_id or not seat_id:
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"ticket #{index + 1} requires id and seat_id",
                    )
                )
            if ticket_id in seen_tickets or seat_id in seen_seats:
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason="order_create contains duplicate ticket or seat ids",
                    )
                )
            seen_tickets.add(ticket_id)
            seen_seats.add(seat_id)
            seat = self.db.get("seat", {"id": seat_id})
            if seat is None:
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"seat {seat_id!r} does not exist",
                    )
                )
            if seat["session_id"] != session_id:
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"seat {seat_id!r} belongs to another session",
                    )
                )
            if seat["status"] != "AVAILABLE":
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"seat {seat_id!r} is not AVAILABLE",
                        seat=seat,
                    )
                )
            price = int(raw_ticket.get("price_cents", 0))
            total_cents += price
            prepared_tickets.append(
                {
                    "id": ticket_id,
                    "order_id": raw_order["id"],
                    "session_id": session_id,
                    "seat_id": seat_id,
                    "status": "HELD",
                    "price_cents": price,
                    "updated_at": occurred_at,
                }
            )
            seat_rows.append(seat)

        order_row = {
            **raw_order,
            "status": raw_order.get("status", "CREATED"),
            "total_cents": int(raw_order.get("total_cents", total_cents)),
            "created_at": occurred_at,
        }
        context.insert("order", order_row, origin=_origin_event(event, event_id))
        for ticket_row in prepared_tickets:
            context.insert(
                "ticket",
                ticket_row,
                origin=_origin_event(event, event_id),
            )
        for seat in seat_rows:
            context.update(
                "seat",
                {"id": seat["id"]},
                {"status": "HELD", "released_at": None},
                origin=_origin_event(event, event_id),
            )
        return {"read_tables": ["session", "seat"]}

    def _apply_order_pay(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        order_id = data.get("order_id")
        occurred_at = data.get("occurred_at")
        order = self.db.get("order", {"id": order_id})
        if order is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} does not exist",
                )
            )
        if order["status"] != "CREATED":
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} cannot be paid from status {order['status']}",
                )
            )
        tickets = self.db.rows("ticket", {"order_id": order_id})
        if not tickets:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} has no tickets",
                )
            )
        context.update(
            "order",
            {"id": order_id},
            {"status": "PAID", "paid_at": occurred_at},
            origin=_origin_event(event, event_id),
        )
        for ticket in tickets:
            if ticket["status"] != "HELD":
                raise EventConflict(
                    _conflict(
                        kind="BUSINESS_PRECONDITION",
                        phase="STATEMENT",
                        reason=f"ticket {ticket['id']!r} is not HELD",
                    )
                )
            context.update(
                "ticket",
                {"id": ticket["id"]},
                {"status": "ACTIVE", "updated_at": occurred_at},
                origin=_origin_event(event, event_id),
            )
            if ticket["seat_id"] is not None:
                context.update(
                    "seat",
                    {"id": ticket["seat_id"]},
                    {"status": "SOLD"},
                    origin=_origin_event(event, event_id),
                )
        return {"read_tables": ["order", "ticket", "seat"]}

    def _apply_refund_request(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        refund_id = data.get("id") or data.get("refund_id")
        order_id = data.get("order_id")
        ticket_id = data.get("ticket_id")
        requested_at = data.get("requested_at") or data.get("occurred_at")
        order = self.db.get("order", {"id": order_id})
        ticket = self.db.get("ticket", {"id": ticket_id})
        if order is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} does not exist",
                )
            )
        if ticket is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"ticket {ticket_id!r} does not exist",
                )
            )
        if ticket["order_id"] != order_id:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"ticket {ticket_id!r} does not belong to order {order_id!r}",
                )
            )
        if order["status"] != "PAID":
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} is not PAID",
                )
            )
        if ticket["status"] != "ACTIVE":
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"ticket {ticket_id!r} is not ACTIVE",
                )
            )
        open_refunds = self.db.rows(
            "refund_application",
            {"order_id": order_id, "ticket_id": ticket_id, "status": "OPEN"},
        )
        if open_refunds:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"ticket {ticket_id!r} already has an OPEN refund request",
                )
            )
        refund_row = {
            "id": refund_id,
            "order_id": order_id,
            "ticket_id": ticket_id,
            "status": "OPEN",
            "reason": data.get("reason", "customer-request"),
            "requested_at": requested_at,
            "closed_at": None,
        }
        context.insert(
            "refund_application",
            refund_row,
            origin=_origin_event(event, event_id),
        )
        context.update(
            "ticket",
            {"id": ticket_id},
            {"status": "REFUND_PENDING", "updated_at": requested_at},
            origin=_origin_event(event, event_id),
        )
        if ticket["seat_id"] is not None:
            context.update(
                "seat",
                {"id": ticket["seat_id"]},
                {"status": "REFUND_PENDING"},
                origin=_origin_event(event, event_id),
            )
        return {"read_tables": ["order", "ticket", "refund_application", "seat"]}

    def _cascade_candidate_rows(
        self,
        step: Any,
        root_context: dict[str, Any],
    ) -> list[tuple[dict[str, Any], dict[str, Any] | None]]:
        candidates: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        if step.via is None:
            match = resolve_mapping(step.match, root_context)
            for row in self.db.rows(step.target_table, match):
                candidates.append((row, None))
            return candidates
        via_match = resolve_mapping(step.via.get("match", {}), root_context)
        via_table = step.via["table"]
        for via_row in self.db.rows(via_table, via_match):
            context = {**root_context, "via": via_row}
            target_match = resolve_mapping(step.via.get("target_match", {}), context)
            if not target_match:
                continue
            for row in self.db.rows(step.target_table, target_match):
                candidates.append((row, via_row))
        return candidates

    def _run_business_cascades(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        order: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        event_type = str(event.get("type", ""))
        rules = self.cascades.for_event(event_type)
        root_context = {"order": order, "event": data, "root": order}
        used_rules: list[dict[str, Any]] = []
        step_results: list[dict[str, Any]] = []
        for rule in rules:
            ordered_steps, notes = rule.ordered_steps()
            used_rules.append(
                {
                    "rule_id": rule.id,
                    "steps": [step.id for step in ordered_steps],
                    "plan_notes": notes,
                }
            )
            for step in ordered_steps:
                selected = self._cascade_candidate_rows(step, root_context)
                written = 0
                noop = 0
                duplicate = 0
                for target_row, via_row in selected:
                    row_key = self.schema.key_from_row(step.target_table, target_row)
                    guard_key = (
                        "business",
                        rule.id,
                        step.id,
                        step.target_table,
                        row_key,
                    )
                    if guard_key in self.tx_guard:
                        duplicate += 1
                        context.deduplicated.append(
                            {
                                "rule_id": rule.id,
                                "step_id": step.id,
                                "table": step.target_table,
                                "pk": _key_payload(self.schema, step.target_table, row_key),
                                "reason": "cascade set already applied in this transaction",
                            }
                        )
                        continue
                    self.tx_guard.add(guard_key)
                    resolution_context = {
                        **root_context,
                        "row": target_row,
                        "via": via_row,
                    }
                    values = resolve_mapping(step.set_values, resolution_context)
                    origin = {
                        "kind": "business_cascade",
                        "event_id": event_id,
                        "rule_id": rule.id,
                        "step": step.id,
                        "source_operation": {
                            "event": event_type,
                            "table": "order",
                            "pk": {"id": order["id"]},
                            "action": "UPDATE",
                        },
                        "via": (
                            {
                                "table": step.via["table"],
                                "pk": _key_payload(
                                    self.schema,
                                    step.via["table"],
                                    self.schema.key_from_row(step.via["table"], via_row),
                                ),
                            }
                            if via_row is not None
                            else None
                        ),
                    }
                    if step.operation == "update":
                        context.suppress_immediate += 1
                        try:
                            written_row = self._update_with_actions(
                                step.target_table,
                                row_key,
                                values,
                                context=context,
                                origin=origin,
                                stack=set(),
                            )
                        finally:
                            context.suppress_immediate -= 1
                        self.check_immediate(context)
                        if written_row:
                            written += 1
                        else:
                            noop += 1
                    else:
                        context.suppress_immediate += 1
                        try:
                            written_row = self._delete_with_actions(
                                step.target_table,
                                row_key,
                                context=context,
                                origin=origin,
                                stack=set(),
                            )
                        finally:
                            context.suppress_immediate -= 1
                        self.check_immediate(context)
                        if written_row:
                            written += 1
                        else:
                            noop += 1
                step_results.append(
                    {
                        "rule_id": rule.id,
                        "step_id": step.id,
                        "target_table": step.target_table,
                        "selected": len(selected),
                        "written": written,
                        "noop": noop,
                        "deduplicated": duplicate,
                    }
                )
        return {
            "rules_used": used_rules,
            "step_results": step_results,
        }

    def _apply_order_close(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        order_id = data.get("order_id")
        occurred_at = data.get("occurred_at")
        order = self.db.get("order", {"id": order_id})
        if order is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} does not exist",
                )
            )
        if order["status"] == "CLOSED":
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"order {order_id!r} is already CLOSED",
                )
            )
        context.update(
            "order",
            {"id": order_id},
            {"status": "CLOSED", "closed_at": occurred_at},
            origin=_origin_event(event, event_id),
        )
        updated_order = self.db.get("order", {"id": order_id})
        assert updated_order is not None
        cascade_report = self._run_business_cascades(
            event,
            event_id,
            data,
            updated_order,
            context,
        )
        return {
            "read_tables": ["order", "ticket", "refund_application", "seat"],
            "cascade_execution": cascade_report,
        }

    def _apply_entry_record(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
        context: MutationContext,
    ) -> dict[str, Any]:
        ticket_id = data.get("ticket_id")
        ticket = self.db.get("ticket", {"id": ticket_id})
        if ticket is None:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"ticket {ticket_id!r} does not exist",
                )
            )
        row = {
            "id": data.get("id"),
            "ticket_id": ticket_id,
            "session_id": data.get("session_id", ticket["session_id"]),
            "gate": data.get("gate", "G1"),
            "result": data.get("result", "ADMITTED"),
            "checked_at": data.get("checked_at") or data.get("occurred_at"),
        }
        context.insert("checkin", row, origin=_origin_event(event, event_id))
        return {"read_tables": ["ticket"]}

    def _apply_checkin_verify(
        self,
        event: dict[str, Any],
        event_id: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        ticket_id = data.get("ticket_id")
        checkin_id = data.get("checkin_id")
        before_rows = self.db.table_snapshot(
            "checkin",
            self.versions.get("checkin", {}),
        )["rows"]
        order_before_rows = self.db.table_snapshot(
            "order",
            self.versions.get("order", {}),
        )["rows"]
        checks: list[dict[str, Any]] = []

        def add_check(name: str, ok: bool, reason: str, **details: Any) -> None:
            checks.append({"name": name, "ok": ok, "reason": reason, **details})

        ticket = self.db.get("ticket", {"id": ticket_id})
        add_check(
            "ticket_exists",
            ticket is not None,
            "ticket exists" if ticket is not None else f"ticket {ticket_id!r} does not exist",
        )
        order = None
        if ticket is not None:
            order = self.db.get("order", {"id": ticket["order_id"]})
            add_check(
                "ticket_to_order_reference",
                order is not None,
                (
                    "ticket.order_id resolves to an order"
                    if order is not None
                    else f"ticket.order_id points to missing order {ticket['order_id']!r}"
                ),
                order_id=ticket["order_id"],
                fk_id="fk_ticket_order",
            )

        entry_row = None
        if checkin_id is not None:
            entry_row = self.db.get("checkin", {"id": checkin_id})
            valid_entry_reference = (
                entry_row is not None and entry_row["ticket_id"] == ticket_id
            )
            add_check(
                "ticket_to_checkin_reference",
                valid_entry_reference,
                (
                    "checkin.ticket_id references the verified ticket"
                    if valid_entry_reference
                    else "checkin record is missing or belongs to another ticket"
                ),
                checkin_id=checkin_id,
                fk_id="fk_checkin_ticket",
            )
        else:
            existing_entries = self.db.rows("checkin", {"ticket_id": ticket_id})
            valid_entry_reference = all(
                row["ticket_id"] == ticket_id for row in existing_entries
            )
            add_check(
                "ticket_to_checkin_reference",
                valid_entry_reference,
                (
                    "all existing entry records reference the ticket"
                    if existing_entries
                    else "no prior entry record; checkin-to-ticket reference is vacuously valid"
                ),
                existing_entry_count=len(existing_entries),
                fk_id="fk_checkin_ticket",
            )

        if ticket is not None:
            status_ok = ticket["status"] == "ACTIVE"
            add_check(
                "ticket_status",
                status_ok,
                (
                    "ticket is ACTIVE"
                    if status_ok
                    else f"ticket status is {ticket['status']}, expected ACTIVE"
                ),
                actual=ticket["status"],
            )
            if order is not None:
                order_ok = order["status"] == "PAID"
                add_check(
                    "order_status",
                    order_ok,
                    (
                        "order is PAID"
                        if order_ok
                        else f"order status is {order['status']}, expected PAID"
                    ),
                    actual=order["status"],
                )
                session_ok = order["session_id"] == ticket["session_id"]
                add_check(
                    "ticket_session_matches_order",
                    session_ok,
                    (
                        "ticket and order agree on session"
                        if session_ok
                        else "ticket session differs from order session"
                    ),
                    ticket_session_id=ticket["session_id"],
                    order_session_id=order["session_id"],
                )
            else:
                session_ok = False
            if ticket["seat_id"] is not None:
                seat = self.db.get("seat", {"id": ticket["seat_id"]})
                seat_ok = seat is not None and seat["status"] != "RELEASED"
                add_check(
                    "seat_not_released",
                    seat_ok,
                    (
                        "seat is not RELEASED"
                        if seat_ok
                        else f"seat {ticket['seat_id']!r} is missing or RELEASED"
                    ),
                    seat_id=ticket["seat_id"],
                    actual=(seat or {}).get("status"),
                )
            else:
                seat_ok = True
        else:
            status_ok = False
            order_ok = False
            session_ok = False
            seat_ok = False

        passed = all(check["ok"] for check in checks)
        after_rows = self.db.table_snapshot(
            "checkin",
            self.versions.get("checkin", {}),
        )["rows"]
        order_after_rows = self.db.table_snapshot(
            "order",
            self.versions.get("order", {}),
        )["rows"]
        unchanged = before_rows == after_rows
        if not unchanged:
            add_check(
                "checkin_table_unchanged",
                False,
                "entry table changed during a read-only verification",
            )
            passed = False
        else:
            add_check(
                "checkin_table_unchanged",
                True,
                "entry table is row-for-row unchanged",
                content_hash=hashlib.sha256(
                    canonical_json(after_rows).encode("utf-8")
                ).hexdigest(),
            )
        order_unchanged = order_before_rows == order_after_rows
        add_check(
            "order_table_unchanged",
            order_unchanged,
            (
                "order history table is row-for-row unchanged"
                if order_unchanged
                else "order table changed during a read-only verification"
            ),
            content_hash=hashlib.sha256(
                canonical_json(order_after_rows).encode("utf-8")
            ).hexdigest(),
        )
        if not order_unchanged:
            passed = False
        failed = [check for check in checks if not check["ok"]]
        reason = "all reference and business checks passed" if passed else failed[0]["reason"]
        return {
            "verification": {
                "ticket_id": ticket_id,
                "checkin_id": checkin_id,
                "order_id": (ticket or {}).get("order_id"),
                "session_id": (order or {}).get("session_id", (ticket or {}).get("session_id")),
                "verdict": "PASSED" if passed else "REJECTED",
                "reason": reason,
                "checks": checks,
                "checkin_rows_before": before_rows,
                "checkin_rows_after": after_rows,
                "checkin_table_unchanged": unchanged,
                "order_rows_before": order_before_rows,
                "order_rows_after": order_after_rows,
                "order_table_unchanged": order_unchanged,
            },
            "decision": "PASSED" if passed else "REJECTED",
            "read_tables": ["ticket", "order", "checkin", "seat"],
        }

    def _dispatch(
        self,
        event: dict[str, Any],
        event_id: str,
        context: MutationContext,
    ) -> dict[str, Any]:
        event_type = str(event.get("type", "")).strip()
        data = self._require_event_data(event)
        handlers = {
            "order_create": self._apply_order_create,
            "order_pay": self._apply_order_pay,
            "refund_request": self._apply_refund_request,
            "order_close": self._apply_order_close,
            "entry_record": self._apply_entry_record,
            "update": self._apply_update_event,
            "delete": self._apply_delete_event,
            "insert": self._apply_insert_event,
        }
        if event_type == "checkin":
            return self._apply_checkin_verify(event, event_id, data)
        if event_type not in handlers:
            raise EventConflict(
                _conflict(
                    kind="BUSINESS_PRECONDITION",
                    phase="STATEMENT",
                    reason=f"unsupported event type {event_type!r}",
                )
            )
        return handlers[event_type](event, event_id, data, context)

    def _invariant_violations(self) -> list[dict[str, Any]]:
        required_tables = {"seat", "ticket", "order", "refund_application"}
        if not required_tables.issubset(self.schema.tables):
            return []
        violations: list[dict[str, Any]] = []
        tickets = self.db.rows("ticket")
        tickets_by_order: dict[str, list[dict[str, Any]]] = defaultdict(list)
        tickets_by_seat: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for ticket in tickets:
            tickets_by_order[ticket["order_id"]].append(ticket)
            if ticket["seat_id"] is not None:
                tickets_by_seat[ticket["seat_id"]].append(ticket)

        for seat in self.db.rows("seat"):
            if seat["status"] != "RELEASED":
                continue
            active = [
                ticket
                for ticket in tickets_by_seat.get(seat["id"], [])
                if ticket["status"] in {"HELD", "ACTIVE", "REFUND_PENDING"}
            ]
            if active:
                violations.append(
                    {
                        "code": "RELEASED_SEAT_WITH_ACTIVE_TICKET",
                        "table": "seat",
                        "pk": {"id": seat["id"]},
                        "ticket_ids": [ticket["id"] for ticket in active],
                    }
                )

        for ticket in tickets:
            order = self.db.get("order", {"id": ticket["order_id"]})
            if ticket["status"] == "ACTIVE":
                if order is None or order["status"] != "PAID":
                    violations.append(
                        {
                            "code": "ACTIVE_TICKET_WITHOUT_PAID_ORDER",
                            "table": "ticket",
                            "pk": {"id": ticket["id"]},
                            "order_status": (order or {}).get("status"),
                        }
                    )
                if ticket["seat_id"] is not None:
                    seat = self.db.get("seat", {"id": ticket["seat_id"]})
                    if seat is None or seat["status"] != "SOLD":
                        violations.append(
                            {
                                "code": "ACTIVE_TICKET_SEAT_NOT_SOLD",
                                "table": "ticket",
                                "pk": {"id": ticket["id"]},
                                "seat_status": (seat or {}).get("status"),
                            }
                        )
            elif ticket["status"] == "HELD":
                if order is None or order["status"] != "CREATED":
                    violations.append(
                        {
                            "code": "HELD_TICKET_WITHOUT_CREATED_ORDER",
                            "table": "ticket",
                            "pk": {"id": ticket["id"]},
                        }
                    )
            elif ticket["status"] == "REFUND_PENDING":
                open_refunds = self.db.rows(
                    "refund_application",
                    {"ticket_id": ticket["id"], "status": "OPEN"},
                )
                if not open_refunds:
                    violations.append(
                        {
                            "code": "REFUND_PENDING_WITHOUT_OPEN_REQUEST",
                            "table": "ticket",
                            "pk": {"id": ticket["id"]},
                        }
                    )

        for refund in self.db.rows("refund_application"):
            if refund["status"] == "OPEN":
                ticket = self.db.get("ticket", {"id": refund["ticket_id"]})
                if ticket is None or ticket["status"] != "REFUND_PENDING":
                    violations.append(
                        {
                            "code": "OPEN_REFUND_WITHOUT_PENDING_TICKET",
                            "table": "refund_application",
                            "pk": {"id": refund["id"]},
                            "ticket_status": (ticket or {}).get("status"),
                        }
                    )
            elif refund["status"] == "CLOSED":
                ticket = self.db.get("ticket", {"id": refund["ticket_id"]})
                if ticket is not None and ticket["status"] != "VOID":
                    violations.append(
                        {
                            "code": "CLOSED_REFUND_WITH_NON_VOID_TICKET",
                            "table": "refund_application",
                            "pk": {"id": refund["id"]},
                            "ticket_status": ticket["status"],
                        }
                    )

        for order in self.db.rows("order"):
            if order["status"] != "CLOSED":
                continue
            order_tickets = tickets_by_order.get(order["id"], [])
            if any(ticket["status"] != "VOID" for ticket in order_tickets):
                violations.append(
                    {
                        "code": "CLOSED_ORDER_WITH_NON_VOID_TICKET",
                        "table": "order",
                        "pk": {"id": order["id"]},
                    }
                )
            open_refunds = self.db.rows(
                "refund_application",
                {"order_id": order["id"], "status": "OPEN"},
            )
            if open_refunds:
                violations.append(
                    {
                        "code": "CLOSED_ORDER_WITH_OPEN_REFUND",
                        "table": "order",
                        "pk": {"id": order["id"]},
                    }
                )
            for ticket in order_tickets:
                if ticket["seat_id"] is None:
                    continue
                seat = self.db.get("seat", {"id": ticket["seat_id"]})
                if seat is None or seat["status"] != "RELEASED":
                    violations.append(
                        {
                            "code": "CLOSED_ORDER_SEAT_NOT_RELEASED",
                            "table": "order",
                            "pk": {"id": order["id"]},
                            "seat_id": ticket["seat_id"],
                            "seat_status": (seat or {}).get("status"),
                        }
                    )
        return violations

    def _snapshot_needed(self, event: dict[str, Any]) -> bool:
        if self.snapshot_policy == "none":
            return False
        if self.snapshot_policy == "all":
            return True
        return bool(event.get("snapshot")) or str(event.get("type")) in KEY_SNAPSHOT_EVENTS

    def _capture_snapshot(
        self,
        *,
        event_id: str,
        event_type: str,
        status: str,
        state_changed: bool,
    ) -> dict[str, Any]:
        snapshot = self.db.snapshot(self.versions)
        payload = {
            "snapshot_id": f"SNAP-{event_id}",
            "after_event_id": event_id,
            "event_type": event_type,
            "transaction_status": status,
            "state_changed": state_changed,
            **snapshot,
        }
        self.snapshots.append(payload)
        return payload

    def _event_result(
        self,
        *,
        seq: int,
        event_id: str,
        event_type: str,
        status: str,
        context: MutationContext,
        state_before: str,
        state_after: str,
        dispatch: dict[str, Any],
        commit_checks: dict[str, Any],
        conflict: dict[str, Any] | None,
        rollback: dict[str, Any] | None,
    ) -> dict[str, Any]:
        committed = status == "COMMITTED"
        changes = context.changes if committed else []
        attempted_changes = [] if committed else context.changes
        cascade_changes = [
            change
            for change in changes
            if change["origin"]["kind"] in {"business_cascade", "fk_cascade"}
        ]
        attempted_cascade_changes = [
            change
            for change in attempted_changes
            if change["origin"]["kind"] in {"business_cascade", "fk_cascade"}
        ]
        committed_affected_rows = [
            {
                "table": change["table"],
                "pk": change["pk"],
                "operation": change["operation"],
                "row_version": change["row_version"],
                "applied": True,
            }
            for change in changes
        ]
        attempted_affected_rows = [
            {
                "table": change["table"],
                "pk": change["pk"],
                "operation": change["operation"],
                "staged_row_version": change["row_version"],
                "applied": False,
            }
            for change in attempted_changes
        ]
        affected_rows = committed_affected_rows + attempted_affected_rows
        committed_affected_tables = list(
            dict.fromkeys(change["table"] for change in changes)
        )
        attempted_affected_tables = list(
            dict.fromkeys(change["table"] for change in attempted_changes)
        )
        affected_tables = list(
            dict.fromkeys(committed_affected_tables + attempted_affected_tables)
        )
        outcome = "COMMITTED"
        if status == "ROLLED_BACK":
            outcome = "ROLLED_BACK"
        elif dispatch.get("decision") == "REJECTED":
            outcome = "REJECTED_READ_ONLY"
        return {
            "seq": seq,
            "event_id": event_id,
            "type": event_type,
            "outcome": outcome,
            "transaction_status": status,
            "decision": dispatch.get("decision"),
            "state_hash_before": state_before,
            "state_hash_after": state_after,
            "affected_tables": affected_tables,
            "committed_affected_tables": committed_affected_tables,
            "attempted_affected_tables": attempted_affected_tables,
            "affected_rows": affected_rows,
            "read_tables": dispatch.get("read_tables", []),
            "changes": changes,
            "attempted_changes": attempted_changes,
            "cascade_changes": cascade_changes,
            "attempted_cascade_changes": attempted_cascade_changes,
            "noops": context.noops,
            "deduplicated": context.deduplicated,
            "cascade_execution": dispatch.get("cascade_execution"),
            "verification": dispatch.get("verification"),
            "commit_check": commit_checks,
            "first_conflict": conflict,
            "rollback": rollback,
            "snapshot_id": None,
        }

    def _execute_event(
        self,
        seq: int,
        event: dict[str, Any],
    ) -> dict[str, Any]:
        event_id = str(event.get("id") or f"E{seq:04d}")
        event_type = str(event.get("type", "")).strip()
        context = MutationContext(self, event=event, event_id=event_id)
        versions_backup = copy.deepcopy(self.versions)
        state_before = self.db.state_hash(self.versions)
        dispatch: dict[str, Any] = {}
        conflict: dict[str, Any] | None = None
        rollback: dict[str, Any] | None = None
        commit_checks: dict[str, Any] = {
            "phase": "COMMIT_CHECK",
            "deferred_violations": [],
            "sqlite_foreign_key_check": [],
            "invariant_violations": [],
            "result": "PASS",
        }
        status = "COMMITTED"
        self.tx_guard = set()
        self.db.begin()
        try:
            dispatch = self._dispatch(event, event_id, context)
            deferred_violations = self.find_fk_violations(timing="DEFERRED")
            commit_checks["deferred_violations"] = deferred_violations
            if deferred_violations:
                commit_checks["result"] = "FAILED"
                raise self._fk_conflict(deferred_violations, phase="COMMIT_CHECK")
            invariant_violations = self._invariant_violations()
            commit_checks["invariant_violations"] = invariant_violations
            if invariant_violations:
                commit_checks["result"] = "FAILED"
                first = invariant_violations[0]
                raise EventConflict(
                    _conflict(
                        kind="INVARIANT",
                        phase="COMMIT_CHECK",
                        reason=f"consistency invariant failed: {first['code']}",
                        invariant=first,
                        invariant_violations=invariant_violations,
                    )
                )
            sqlite_checks = self.db.sqlite_foreign_key_check()
            commit_checks["sqlite_foreign_key_check"] = sqlite_checks
            if sqlite_checks:
                commit_checks["result"] = "FAILED"
                raise EventConflict(
                    _conflict(
                        kind="FOREIGN_KEY",
                        phase="COMMIT_CHECK",
                        reason="SQLite deferred foreign-key safety net reported a violation",
                        sqlite_foreign_key_check=sqlite_checks,
                    )
                )
            self.db.commit()
        except EventConflict as exc:
            self.db.rollback()
            self.versions = versions_backup
            status = "ROLLED_BACK"
            conflict = exc.payload
            commit_checks["result"] = "FAILED"
            rollback = {
                "phase": exc.payload.get("phase"),
                "first_conflict": exc.payload,
                "reason": exc.payload.get("reason"),
                "transaction_final_state": "ROLLED_BACK",
                "state_restored": True,
            }
        except sqlite3.IntegrityError as exc:
            self.db.rollback()
            self.versions = versions_backup
            status = "ROLLED_BACK"
            conflict = _conflict(
                kind="SQLITE_INTEGRITY",
                phase="COMMIT_CHECK",
                reason=str(exc),
            )
            commit_checks["result"] = "FAILED"
            rollback = {
                "phase": "COMMIT_CHECK",
                "first_conflict": conflict,
                "reason": str(exc),
                "transaction_final_state": "ROLLED_BACK",
                "state_restored": True,
            }
        except sqlite3.Error as exc:
            self.db.rollback()
            self.versions = versions_backup
            status = "ROLLED_BACK"
            conflict = _conflict(
                kind="SQLITE_ERROR",
                phase="STATEMENT",
                reason=str(exc),
            )
            commit_checks["result"] = "FAILED"
            rollback = {
                "phase": "STATEMENT",
                "first_conflict": conflict,
                "reason": str(exc),
                "transaction_final_state": "ROLLED_BACK",
                "state_restored": True,
            }
        except (SchemaError, CascadeError, KeyError, TypeError, ValueError) as exc:
            self.db.rollback()
            self.versions = versions_backup
            status = "ROLLED_BACK"
            conflict = _conflict(
                kind="EVENT_DATA",
                phase="STATEMENT",
                reason=f"{type(exc).__name__}: {exc}",
            )
            commit_checks["result"] = "FAILED"
            rollback = {
                "phase": "STATEMENT",
                "first_conflict": conflict,
                "reason": conflict["reason"],
                "transaction_final_state": "ROLLED_BACK",
                "state_restored": True,
            }

        state_after = self.db.state_hash(self.versions)
        result = self._event_result(
            seq=seq,
            event_id=event_id,
            event_type=event_type,
            status=status,
            context=context,
            state_before=state_before,
            state_after=state_after,
            dispatch=dispatch,
            commit_checks=commit_checks,
            conflict=conflict,
            rollback=rollback,
        )

        if rollback is not None:
            rejection = {
                "seq": seq,
                "event_id": event_id,
                "event_type": event_type,
                "kind": conflict.get("kind") if conflict else "ROLLBACK",
                "phase": rollback["phase"],
                "reason": rollback["reason"],
                "first_conflict": conflict,
                "transaction_status": "ROLLED_BACK",
            }
            self.rejections.append(rejection)
            self.rollbacks.append(
                {
                    "seq": seq,
                    "event_id": event_id,
                    "event_type": event_type,
                    **rollback,
                }
            )
        elif dispatch.get("decision") == "REJECTED":
            rejection = {
                "seq": seq,
                "event_id": event_id,
                "event_type": event_type,
                "kind": "VERIFICATION_REJECTED",
                "phase": "VERIFICATION",
                "reason": dispatch["verification"]["reason"],
                "first_conflict": None,
                "transaction_status": "COMMITTED_READ_ONLY",
            }
            self.rejections.append(rejection)

        if dispatch.get("verification") is not None:
            self.verification_records.append(
                {
                    "seq": seq,
                    "event_id": event_id,
                    **dispatch["verification"],
                }
            )
        if self._snapshot_needed(event):
            snapshot = self._capture_snapshot(
                event_id=event_id,
                event_type=event_type,
                status=status,
                state_changed=state_before != state_after,
            )
            result["snapshot_id"] = snapshot["snapshot_id"]
        return result

    def _summary_by_order(self) -> list[dict[str, Any]]:
        if not {"order", "ticket", "refund_application", "seat"}.issubset(
            self.schema.tables
        ):
            return []
        verification_counts: dict[str, Counter[str]] = defaultdict(Counter)
        for record in self.verification_records:
            order_id = record.get("order_id")
            if order_id:
                verification_counts[order_id][record["verdict"]] += 1
        result: list[dict[str, Any]] = []
        for order in self.db.rows("order"):
            tickets = self.db.rows("ticket", {"order_id": order["id"]})
            refunds = self.db.rows("refund_application", {"order_id": order["id"]})
            seat_ids = {
                ticket["seat_id"] for ticket in tickets if ticket["seat_id"] is not None
            }
            seats = [
                seat
                for seat_id in sorted(seat_ids)
                if (seat := self.db.get("seat", {"id": seat_id})) is not None
            ]
            result.append(
                {
                    "order_id": order["id"],
                    "session_id": order["session_id"],
                    "order_status": order["status"],
                    "tickets_total": len(tickets),
                    "tickets_held": sum(ticket["status"] == "HELD" for ticket in tickets),
                    "tickets_active": sum(ticket["status"] == "ACTIVE" for ticket in tickets),
                    "tickets_refund_pending": sum(
                        ticket["status"] == "REFUND_PENDING" for ticket in tickets
                    ),
                    "tickets_void": sum(ticket["status"] == "VOID" for ticket in tickets),
                    "refunds_requested": len(refunds),
                    "refunds_open": sum(refund["status"] == "OPEN" for refund in refunds),
                    "refunds_closed": sum(refund["status"] == "CLOSED" for refund in refunds),
                    "seats_linked": len(seats),
                    "seats_released": sum(seat["status"] == "RELEASED" for seat in seats),
                    "checkin_attempts": sum(verification_counts[order["id"]].values()),
                    "checkin_passed": verification_counts[order["id"]]["PASSED"],
                    "checkin_rejected": verification_counts[order["id"]]["REJECTED"],
                }
            )
        return result

    def _summary_by_session(self) -> list[dict[str, Any]]:
        if not {"session", "order", "ticket", "refund_application"}.issubset(
            self.schema.tables
        ):
            return []
        verification_counts: dict[str, Counter[str]] = defaultdict(Counter)
        for record in self.verification_records:
            session_id = record.get("session_id")
            if session_id:
                verification_counts[session_id][record["verdict"]] += 1
        result: list[dict[str, Any]] = []
        for session in self.db.rows("session"):
            orders = self.db.rows("order", {"session_id": session["id"]})
            order_ids = {order["id"] for order in orders}
            tickets = [
                ticket
                for order_id in sorted(order_ids)
                for ticket in self.db.rows("ticket", {"order_id": order_id})
            ]
            refunds = [
                refund
                for order_id in sorted(order_ids)
                for refund in self.db.rows("refund_application", {"order_id": order_id})
            ]
            result.append(
                {
                    "session_id": session["id"],
                    "venue_id": session["venue_id"],
                    "orders_total": len(orders),
                    "orders_closed": sum(order["status"] == "CLOSED" for order in orders),
                    "tickets_total": len(tickets),
                    "refunds_requested": len(refunds),
                    "refunds_closed": sum(refund["status"] == "CLOSED" for refund in refunds),
                    "checkin_attempts": sum(verification_counts[session["id"]].values()),
                    "checkin_passed": verification_counts[session["id"]]["PASSED"],
                    "checkin_rejected": verification_counts[session["id"]]["REJECTED"],
                }
            )
        return result

    def _event_totals(self) -> dict[str, Any]:
        status_counts = Counter(event["transaction_status"] for event in self.events)
        outcome_counts = Counter(event["outcome"] for event in self.events)
        cascade_changes = sum(len(event["cascade_changes"]) for event in self.events)
        attempted_cascade_changes = sum(
            len(event["attempted_cascade_changes"]) for event in self.events
        )
        return {
            "events_total": len(self.events),
            "transaction_status_counts": dict(sorted(status_counts.items())),
            "outcome_counts": dict(sorted(outcome_counts.items())),
            "committed_changes": sum(len(event["changes"]) for event in self.events),
            "attempted_changes_in_rollbacks": sum(
                len(event["attempted_changes"]) for event in self.events
            ),
            "committed_cascade_changes": cascade_changes,
            "attempted_cascade_changes_in_rollbacks": attempted_cascade_changes,
            "rollbacks": len(self.rollbacks),
            "rejections": len(self.rejections),
            "snapshots": len(self.snapshots),
            "checkin_verifications": len(self.verification_records),
            "checkin_passed": sum(
                record["verdict"] == "PASSED" for record in self.verification_records
            ),
            "checkin_rejected": sum(
                record["verdict"] == "REJECTED" for record in self.verification_records
            ),
        }

    def _recompute_checks(self, summaries: dict[str, Any]) -> dict[str, Any]:
        by_order = summaries["by_order"]
        by_session = summaries["by_session"]
        verification_total = len(self.verification_records)
        replayed: dict[str, dict[tuple[Any, ...], dict[str, Any]]] = {
            table: {} for table in self.schema.table_names
        }
        replay_errors: list[dict[str, Any]] = []
        for event in self.events:
            if event["transaction_status"] != "COMMITTED":
                continue
            for change in event["changes"]:
                table = change["table"]
                key = self.schema.key_tuple(table, change["pk"])
                operation = change["operation"]
                if operation == "INSERT":
                    if key in replayed[table]:
                        replay_errors.append(
                            {
                                "event_id": event["event_id"],
                                "table": table,
                                "pk": change["pk"],
                                "reason": "INSERT over an existing replayed row",
                            }
                        )
                    replayed[table][key] = change["after"]
                elif operation == "UPDATE":
                    if key not in replayed[table]:
                        replay_errors.append(
                            {
                                "event_id": event["event_id"],
                                "table": table,
                                "pk": change["pk"],
                                "reason": "UPDATE of a row absent from replayed state",
                            }
                        )
                        continue
                    after_key = key
                    if change.get("after_pk"):
                        after_key = self.schema.key_tuple(table, change["after_pk"])
                        if after_key != key:
                            replayed[table].pop(key, None)
                    replayed[table][after_key] = change["after"]
                elif operation == "DELETE":
                    if key not in replayed[table]:
                        replay_errors.append(
                            {
                                "event_id": event["event_id"],
                                "table": table,
                                "pk": change["pk"],
                                "reason": "DELETE of a row absent from replayed state",
                            }
                        )
                    replayed[table].pop(key, None)
                else:
                    replay_errors.append(
                        {
                            "event_id": event["event_id"],
                            "table": table,
                            "pk": change["pk"],
                            "reason": f"unknown replayed operation {operation!r}",
                        }
                    )

        replay_hashes: dict[str, Any] = {}
        actual_hashes: dict[str, Any] = {}
        replay_tables_ok = True
        for table in self.schema.table_names:
            replay_rows = _sorted_rows(self.schema, table, replayed[table].values())
            actual_rows = self.db.rows(table)
            replay_hashes[table] = _hash(replay_rows)
            actual_hashes[table] = _hash(actual_rows)
            if replay_rows != actual_rows:
                replay_tables_ok = False
                replay_errors.append(
                    {
                        "event_id": None,
                        "table": table,
                        "reason": "replayed rows differ from the committed database rows",
                    }
                )

        replayed_ticket_statuses = Counter(
            row["status"] for row in replayed.get("ticket", {}).values()
        )
        replayed_refund_statuses = Counter(
            row["status"] for row in replayed.get("refund_application", {}).values()
        )
        replayed_seat_statuses = Counter(
            row["status"] for row in replayed.get("seat", {}).values()
        )
        refund_row_count = (
            len(self.db.rows("refund_application"))
            if "refund_application" in self.schema.tables
            else 0
        )
        checks = [
            {
                "name": "sum_order_checkin_attempts",
                "expected": verification_total,
                "actual": sum(row["checkin_attempts"] for row in by_order),
            },
            {
                "name": "sum_session_checkin_attempts",
                "expected": verification_total,
                "actual": sum(row["checkin_attempts"] for row in by_session),
            },
            {
                "name": "checkin_pass_plus_reject",
                "expected": verification_total,
                "actual": sum(
                    record["verdict"] in {"PASSED", "REJECTED"}
                    for record in self.verification_records
                ),
            },
            {
                "name": "order_refund_rows",
                "expected": refund_row_count,
                "actual": sum(row["refunds_requested"] for row in by_order),
            },
            {
                "name": "committed_change_replay",
                "expected": actual_hashes,
                "actual": replay_hashes,
                "ok": replay_tables_ok and not replay_errors,
            },
            {
                "name": "summary_tickets_void_matches_replay",
                "expected": replayed_ticket_statuses["VOID"],
                "actual": sum(row["tickets_void"] for row in by_order),
            },
            {
                "name": "summary_refunds_closed_matches_replay",
                "expected": replayed_refund_statuses["CLOSED"],
                "actual": sum(row["refunds_closed"] for row in by_order),
            },
            {
                "name": "summary_seats_released_matches_replay",
                "expected": replayed_seat_statuses["RELEASED"],
                "actual": sum(row["seats_released"] for row in by_order),
            },
            {
                "name": "event_totals_committed_changes",
                "expected": sum(len(event["changes"]) for event in self.events),
                "actual": self._event_totals()["committed_changes"],
            },
        ]
        for check in checks:
            check.setdefault("ok", check["expected"] == check["actual"])
        return {
            "checks": checks,
            "ok": all(check["ok"] for check in checks),
            "replay_errors": replay_errors,
        }

    def run(self, events_document: dict[str, Any]) -> dict[str, Any]:
        raw_events = events_document.get("events")
        if not isinstance(raw_events, list):
            raise SchemaError("events document must contain an events array")
        for index, event in enumerate(raw_events, start=1):
            if not isinstance(event, dict):
                raise SchemaError(f"event #{index} must be an object")
            self.events.append(self._execute_event(index, event))

        final_invariants = self._invariant_violations()
        final_fk_violations = self.find_fk_violations()
        final_sqlite_checks = self.db.sqlite_foreign_key_check()
        summaries = {
            "by_order": self._summary_by_order(),
            "by_session": self._summary_by_session(),
        }
        totals = self._event_totals()
        recompute = self._recompute_checks(summaries)
        return {
            "schema": {
                **self.schema.to_dict(),
                "dependency_graph": self.schema.graph.to_dict(),
                "action_matrix": {
                    "actions_present": sorted(
                        {
                            action
                            for fk in self.schema.foreign_keys
                            for action in (fk.on_delete, fk.on_update)
                        }
                    ),
                    "timings_present": sorted(
                        {
                            fk.timing_for(operation)
                            for fk in self.schema.foreign_keys
                            for operation in ("delete", "update")
                        }
                    ),
                },
            },
            "cascade_plan": self.cascades.to_dict(self.schema),
            "events": self.events,
            "snapshots": self.snapshots,
            "rejections": self.rejections,
            "rollbacks": self.rollbacks,
            "verification_records": self.verification_records,
            "summaries": summaries,
            "event_totals": totals,
            "recompute": recompute,
            "final_state": {
                "state_hash": self.db.state_hash(self.versions),
                "tables": {
                    table: {
                        "rows": len(self.db.rows(table)),
                        "content_hash": self.db.table_snapshot(
                            table, self.versions.get(table, {})
                        )["content_hash"],
                    }
                    for table in self.schema.table_names
                },
                "foreign_key_violations": final_fk_violations,
                "sqlite_foreign_key_check": final_sqlite_checks,
                "invariant_violations": final_invariants,
                "consistent": (
                    not final_fk_violations
                    and not final_sqlite_checks
                    and not final_invariants
                ),
            },
        }
