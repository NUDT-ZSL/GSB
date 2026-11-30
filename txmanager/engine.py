"""Nested-savepoint transaction engine for the cold-chain handover case."""

from __future__ import annotations

import os
import re
import sqlite3
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .case import TransactionCase
from .cursors import CursorManager
from .errors import (
    CHECKPOINT_MISMATCH,
    CURSOR_NOT_FOUND,
    INJECTED_FAILURE,
    INTERNAL_ERROR,
    INVALID_SCRIPT,
    LOCK_NOT_HELD,
    SAVEPOINT_DUPLICATE,
    SAVEPOINT_NOT_FOUND,
    SAVEPOINT_RELEASED,
    SQLITE_ERROR,
    VALIDATION_FAILED,
    InjectedFailure,
    SavepointError,
    ScriptError,
    TxManagerError,
    ValidationError,
)
from .locks import LockError, LockManager
from .snapshots import (
    apply_changes,
    canonical_json,
    capture_snapshot,
    diff_snapshots,
    diff_sequences,
    enrich_diff_sources,
    pk_key,
    quote_identifier,
    snapshot_core,
    snapshot_digest,
    snapshot_summary,
    upsert_provenance,
)


@dataclass
class SavepointFrame:
    instance_id: str
    name: str
    parent_instance: str | None
    created_step: str
    created_sequence: int
    snapshot: dict[str, Any]
    lock_snapshot: dict[str, dict[str, Any]]
    cursor_snapshot: dict[str, dict[str, Any]]
    provenance: dict[tuple[str, str, str], dict[str, Any]]
    rollbacks: list[dict[str, Any]] = field(default_factory=list)

    def stack_item(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "name": self.name,
            "parent_instance": self.parent_instance,
            "created_step": self.created_step,
        }


_SAVEPOINT_RE = re.compile(r"^SAVEPOINT\s+(.+?)\s*;?$", re.IGNORECASE | re.DOTALL)
_RELEASE_RE = re.compile(
    r"^RELEASE(?:\s+SAVEPOINT)?\s+(.+?)\s*;?$", re.IGNORECASE | re.DOTALL
)
_ROLLBACK_TO_RE = re.compile(
    r"^ROLLBACK\s+TO(?:\s+SAVEPOINT)?\s+(.+?)\s*;?$",
    re.IGNORECASE | re.DOTALL,
)
_COMMIT_RE = re.compile(r"^COMMIT\s*;?$", re.IGNORECASE)
_ROLLBACK_RE = re.compile(r"^ROLLBACK\s*;?$", re.IGNORECASE)


def _unquote_identifier(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'", "`"}:
        quote = value[0]
        value = value[1:-1]
        if quote == '"':
            value = value.replace('""', '"')
        elif quote == "'":
            value = value.replace("''", "'")
        elif quote == "`":
            value = value.replace("``", "`")
    return value


def _where_clause(
    where: dict[str, Any] | None,
    *,
    table: str | None = None,
) -> tuple[str, list[Any]]:
    if not where:
        return "", []
    clauses: list[str] = []
    params: list[Any] = []
    for column, value in where.items():
        if not isinstance(column, str) or not column:
            raise ScriptError(INVALID_SCRIPT, "where column names must be strings")
        if value is None:
            clauses.append(f"{quote_identifier(column)} IS NULL")
        else:
            clauses.append(f"{quote_identifier(column)} = ?")
            params.append(value)
    return " WHERE " + " AND ".join(clauses), params


class TransactionManager:
    """Executes a deterministic transaction script on a local SQLite file.

    SQLite enforces the real data savepoints. The manager adds explicit
    checkpoints for logical locks and cursors, which SQLite does not expose.
    """

    def __init__(
        self,
        case: TransactionCase | dict[str, Any],
        database_path: str | Path,
        *,
        install_seed: bool = True,
    ) -> None:
        if isinstance(case, dict):
            from .case import case_from_embedded

            case = case_from_embedded(case)
        self.case = case
        self.database_path = str(Path(database_path).resolve())
        options = case.options or {}
        self.tx_owner = str(options.get("transaction_session", "TX"))
        self.retry_denied = bool(options.get("retry_denied_on_release", True))
        self.install_seed = install_seed

        db_dir = Path(self.database_path).parent
        db_dir.mkdir(parents=True, exist_ok=True)
        if Path(self.database_path).exists():
            Path(self.database_path).unlink()
        self.conn = sqlite3.connect(self.database_path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = DELETE")
        self.conn.execute("PRAGMA synchronous = FULL")
        if case.schema_sql:
            self.conn.executescript(case.schema_sql)
        if install_seed and case.seed_sql:
            self.conn.executescript(case.seed_sql)

        self.initial_snapshot = capture_snapshot(self.conn)
        self._current_snapshot = deepcopy(self.initial_snapshot)
        self.lock_manager = LockManager(
            self.tx_owner, retry_denied_on_release=self.retry_denied
        )
        self.cursor_manager = CursorManager(self.conn)
        self.provenance: dict[
            tuple[str, str, str], dict[str, Any]
        ] = {}

        self._stack: list[SavepointFrame] = []
        self._released_names: set[str] = set()
        self._all_names_ever_seen: set[str] = set()
        self._instance_sequence = 0
        self._savepoint_sequence = 0
        self._statement_sequence = 0
        self._journal_sequence = 0
        self._archive: dict[str, dict[str, Any]] = {}
        self._savepoint_events: list[dict[str, Any]] = []
        self._savepoint_instances: list[str] = []
        self._statement_log: list[dict[str, Any]] = []
        self._failures: list[dict[str, Any]] = []
        self._journal: list[dict[str, Any]] = []
        self._concurrent_results: list[dict[str, Any]] = []
        self._consumed_injections: set[str] = set()
        self._failure_sequence = 0
        self._pending_statement_diff: list[dict[str, Any]] = []
        self._pending_cursor_rows: list[dict[str, Any]] = []
        self._skipped_steps: list[str] = []
        self._terminal: dict[str, Any] | None = None
        self._started = False
        self._finished = False
        self._record: dict[str, Any] | None = None

    # ------------------------------------------------------------------
    # Public execution API

    def run(self) -> dict[str, Any]:
        if self._started:
            raise RuntimeError("transaction manager can only run once")
        self._started = True
        self.conn.execute("BEGIN IMMEDIATE")
        self._process_concurrent("start")

        for step in self.case.steps:
            step_id = str(step["id"])
            if self._terminal is not None:
                self._skipped_steps.append(step_id)
                self._statement_log.append(
                    {
                        "sequence": self._next_statement_sequence(),
                        "step_id": step_id,
                        "operation": step.get("op"),
                        "status": "SKIPPED",
                        "reason": self._terminal["reason"],
                    }
                )
                continue
            self._execute_step(step)

        if self._terminal is None:
            self._finish_commit(
                step_id="<implicit-commit>",
                reason="SCRIPT_COMPLETED",
            )

        self._process_concurrent("end")
        self._finish_record()
        return self._record or {}

    @property
    def record(self) -> dict[str, Any] | None:
        return self._record

    # ------------------------------------------------------------------
    # Statement dispatch and failure handling

    def _execute_step(self, step: dict[str, Any]) -> None:
        step_id = str(step["id"])
        operation = step.get("op")
        before_digest = self._current_snapshot["digest"]
        entry: dict[str, Any] = {
            "sequence": self._next_statement_sequence(),
            "step_id": step_id,
            "operation": operation,
            "source_savepoint": self._current_source_savepoint(),
            "before_digest": before_digest,
            "lock_event_index": len(self.lock_manager.events),
            "cursor_event_index": len(self.cursor_manager.events),
        }
        self._pending_statement_diff = []
        self._pending_cursor_rows = []
        before_injection = self._failure_for(step_id, "before")
        if before_injection is not None:
            error = InjectedFailure(
                str(before_injection["error_code"]),
                str(before_injection["message"]),
                step_id=step_id,
                details={"injection_id": before_injection["id"]},
                recoverable=bool(before_injection.get("recover", True)),
            )
            entry["status"] = "FAILED"
            entry["error"] = error.to_dict()
            self._handle_failure(error, step, entry, before_injection)
            self._attach_pending_step_data(entry)
            entry["after_digest"] = self._current_snapshot["digest"]
            self._capture_step_side_events(entry)
            self._statement_log.append(entry)
            if self._terminal is None:
                self._process_concurrent(step_id)
            return

        terminal = False
        try:
            terminal = self._dispatch(step)
            entry["status"] = "OK"
        except TxManagerError as exc:
            entry["status"] = "FAILED"
            entry["error"] = exc.to_dict()
            self._handle_failure(exc, step, entry, None)
        except sqlite3.Error as exc:
            wrapped = TxManagerError(
                SQLITE_ERROR,
                str(exc),
                step_id=step_id,
                details={
                    "sqlite_errorclass": type(exc).__name__,
                    "sqlite_errorname": getattr(exc, "sqlite_errorname", None),
                },
                recoverable=True,
            )
            entry["status"] = "FAILED"
            entry["error"] = wrapped.to_dict()
            self._handle_failure(wrapped, step, entry, None)
        except Exception as exc:  # pragma: no cover - defensive boundary
            wrapped = TxManagerError(
                INTERNAL_ERROR,
                f"{type(exc).__name__}: {exc}",
                step_id=step_id,
                recoverable=False,
            )
            entry["status"] = "FAILED"
            entry["error"] = wrapped.to_dict()
            self._handle_failure(wrapped, step, entry, None)

        if terminal and self._terminal is not None:
            entry["status"] = "TERMINAL"
            entry["decision"] = self._terminal["decision"]
        elif self._terminal is None and entry["status"] == "OK":
            after_injection = self._failure_for(step_id, "after")
            if after_injection is not None:
                error = InjectedFailure(
                    str(after_injection["error_code"]),
                    str(after_injection["message"]),
                    step_id=step_id,
                    details={"injection_id": after_injection["id"]},
                    recoverable=bool(after_injection.get("recover", True)),
                )
                entry["status"] = "FAILED_AFTER_EFFECT"
                entry["error"] = error.to_dict()
                self._handle_failure(error, step, entry, after_injection)

        self._attach_pending_step_data(entry)
        entry["after_digest"] = self._current_snapshot["digest"]
        self._capture_step_side_events(entry)
        self._statement_log.append(entry)
        if self._terminal is None:
            self._process_concurrent(step_id)

    def _capture_step_side_events(self, entry: dict[str, Any]) -> None:
        lock_start = int(entry.pop("lock_event_index", 0))
        cursor_start = int(entry.pop("cursor_event_index", 0))
        entry["lock_events"] = deepcopy(self.lock_manager.events[lock_start:])
        entry["cursor_events"] = deepcopy(self.cursor_manager.events[cursor_start:])
        if entry.get("data_diff"):
            entry["diff_count"] = len(entry["data_diff"])

    def _attach_pending_step_data(self, entry: dict[str, Any]) -> None:
        if self._pending_statement_diff:
            entry.setdefault("data_diff", []).extend(deepcopy(self._pending_statement_diff))
        if self._pending_cursor_rows:
            entry["fetched_rows"] = deepcopy(self._pending_cursor_rows)

    def _failure_for(self, step_id: str, timing: str) -> dict[str, Any] | None:
        for item in self.case.failure_injections:
            if item["step_id"] == step_id and item["timing"] == timing:
                if item["id"] in self._consumed_injections:
                    continue
                self._consumed_injections.add(item["id"])
                return item
        return None

    def _handle_failure(
        self,
        error: TxManagerError,
        step: dict[str, Any],
        entry: dict[str, Any],
        injection: dict[str, Any] | None,
    ) -> None:
        step_id = str(step["id"])
        failure: dict[str, Any] = {
            "failure_id": (
                injection["id"]
                if injection
                else f"ERROR-{self._next_failure_sequence()}"
            ),
            "step_id": step_id,
            "operation": step.get("op"),
            "error": error.to_dict(),
            "savepoint_stack_before": self._stack_names(),
            "recoverable": error.recoverable,
        }
        if not error.recoverable:
            failure["recovered_to"] = None
            failure["reason"] = "FATAL_ERROR"
            self._failures.append(failure)
            self._finish_rollback(
                step_id=step_id,
                reason="FATAL_ERROR",
                business_code=error.code,
                cause=error.to_dict(),
            )
            return
        if not self._stack:
            failure["recovered_to"] = None
            failure["reason"] = "NO_AVAILABLE_SAVEPOINT"
            self._failures.append(failure)
            self._finish_rollback(
                step_id=step_id,
                reason="NO_AVAILABLE_SAVEPOINT",
                business_code=error.code,
                cause=error.to_dict(),
            )
            return

        target = self._stack[-1]
        try:
            rollback_info = self._rollback_to(
                target.name,
                step_id=step_id,
                cause=error.to_dict(),
                automatic=True,
            )
        except TxManagerError as rollback_error:
            failure["recovered_to"] = None
            failure["reason"] = "ROLLBACK_FAILED"
            failure["rollback_error"] = rollback_error.to_dict()
            self._failures.append(failure)
            self._finish_rollback(
                step_id=step_id,
                reason="ROLLBACK_FAILED",
                business_code=rollback_error.code,
                cause=rollback_error.to_dict(),
            )
            return
        failure["recovered_to"] = target.name
        failure["reason"] = "PARTIAL_ROLLBACK"
        failure["rollback"] = {
            "checkpoint_instance": target.instance_id,
            "data_diff_count": len(rollback_info["data_diff"]),
            "locks_released": rollback_info["locks"]["released"],
            "cursors_changed": rollback_info["cursors"]["changes"],
        }
        self._failures.append(failure)
        entry["recovered_to"] = target.name
        entry["data_diff"] = rollback_info["data_diff"]

    # ------------------------------------------------------------------
    # Step operations

    def _dispatch(self, step: dict[str, Any]) -> bool:
        operation = step["op"]
        if operation == "savepoint":
            self._create_savepoint(str(step["name"]), str(step["id"]))
            return False
        if operation == "release":
            self._release_savepoint(str(step["name"]), str(step["id"]))
            return False
        if operation == "rollback_to":
            self._rollback_to(str(step["name"]), step_id=str(step["id"]))
            return False
        if operation == "insert":
            self._execute_insert(step)
            return False
        if operation == "update":
            self._execute_update(step)
            return False
        if operation == "delete":
            self._execute_delete(step)
            return False
        if operation == "sql":
            return self._execute_sql(step)
        if operation == "acquire_lock":
            self._execute_acquire_lock(step)
            return False
        if operation == "release_lock":
            self._execute_release_lock(step)
            return False
        if operation == "open_cursor":
            self._execute_open_cursor(step)
            return False
        if operation == "fetch":
            self._execute_fetch(step)
            return False
        if operation == "seek_cursor":
            self._execute_seek(step)
            return False
        if operation == "refresh_cursor":
            self._execute_refresh_cursor(step)
            return False
        if operation == "close_cursor":
            self.cursor_manager.close(
                str(step["cursor_id"]), step_id=str(step["id"])
            )
            return False
        if operation == "validate":
            self._execute_validate(step)
            return False
        if operation == "inject_failure":
            error = InjectedFailure(
                str(step.get("error_code", INJECTED_FAILURE)),
                str(step.get("message", "injected transaction failure")),
                step_id=str(step["id"]),
                recoverable=bool(step.get("recover", True)),
            )
            raise error
        if operation == "commit":
            self._finish_commit(
                step_id=str(step["id"]), reason="EXPLICIT_COMMIT"
            )
            return True
        if operation == "rollback":
            self._finish_rollback(
                step_id=str(step["id"]), reason="EXPLICIT_ROLLBACK"
            )
            return True
        raise ScriptError(
            INVALID_SCRIPT,
            f"unsupported operation: {operation}",
            step_id=str(step["id"]),
        )

    def _execute_insert(self, step: dict[str, Any]) -> None:
        step_id = str(step["id"])
        table = str(step["table"])
        values = step.get("values")
        if not isinstance(values, dict) or not values:
            raise ScriptError(
                INVALID_SCRIPT, "insert requires a non-empty values object", step_id=step_id
            )
        before = self._current_snapshot
        columns = list(values)
        placeholders = ", ".join("?" for _ in columns)
        verb = "INSERT"
        if step.get("or"):
            action = str(step["or"]).upper()
            if action not in {"ABORT", "FAIL", "IGNORE", "REPLACE", "ROLLBACK"}:
                raise ScriptError(
                    INVALID_SCRIPT, f"invalid insert conflict action: {action}"
                )
            verb = f"INSERT OR {action}"
        sql = (
            f"{verb} INTO {quote_identifier(table)} "
            f"({', '.join(quote_identifier(column) for column in columns)}) "
            f"VALUES ({placeholders})"
        )
        self.conn.execute(sql, [values[column] for column in columns])
        self._after_dml_step(step, before)

    def _execute_update(self, step: dict[str, Any]) -> None:
        step_id = str(step["id"])
        table = str(step["table"])
        assignments = step.get("set")
        increments = step.get("increment", {})
        if not isinstance(assignments, dict):
            assignments = {}
        if not isinstance(increments, dict):
            raise ScriptError(
                INVALID_SCRIPT, "increment must be an object", step_id=step_id
            )
        if not assignments and not increments:
            raise ScriptError(
                INVALID_SCRIPT, "update requires set and/or increment", step_id=step_id
            )
        set_parts: list[str] = []
        params: list[Any] = []
        for column, value in assignments.items():
            set_parts.append(f"{quote_identifier(column)} = ?")
            params.append(value)
        for column, delta in increments.items():
            if not isinstance(delta, (int, float)):
                raise ScriptError(
                    INVALID_SCRIPT, "increment values must be numeric", step_id=step_id
                )
            set_parts.append(f"{quote_identifier(column)} = {quote_identifier(column)} + ?")
            params.append(delta)
        where_sql, where_params = _where_clause(step.get("where"))
        if not where_sql and not step.get("allow_all", False):
            raise ScriptError(
                INVALID_SCRIPT,
                "update without where requires allow_all=true",
                step_id=step_id,
            )
        before = self._current_snapshot
        sql = (
            f"UPDATE {quote_identifier(table)} SET {', '.join(set_parts)}"
            f"{where_sql}"
        )
        self.conn.execute(sql, [*params, *where_params])
        self._after_dml_step(step, before)

    def _execute_delete(self, step: dict[str, Any]) -> None:
        step_id = str(step["id"])
        table = str(step["table"])
        where_sql, params = _where_clause(step.get("where"))
        if not where_sql and not step.get("allow_all", False):
            raise ScriptError(
                INVALID_SCRIPT,
                "delete without where requires allow_all=true",
                step_id=step_id,
            )
        before = self._current_snapshot
        self.conn.execute(
            f"DELETE FROM {quote_identifier(table)}{where_sql}", params
        )
        self._after_dml_step(step, before)

    def _execute_sql(self, step: dict[str, Any]) -> bool:
        step_id = str(step["id"])
        sql = str(step.get("sql", "")).strip()
        if not sql:
            raise ScriptError(INVALID_SCRIPT, "sql step requires sql text", step_id=step_id)
        if ";" in sql.rstrip(";").strip():
            # A single statement keeps SQLite's prepare/execute semantics and
            # avoids accidental partial parsing.
            raise ScriptError(
                INVALID_SCRIPT,
                "sql step must contain exactly one statement",
                step_id=step_id,
            )
        match = _SAVEPOINT_RE.match(sql)
        if match:
            self._create_savepoint(_unquote_identifier(match.group(1)), step_id)
            return False
        match = _RELEASE_RE.match(sql)
        if match:
            self._release_savepoint(_unquote_identifier(match.group(1)), step_id)
            return False
        match = _ROLLBACK_TO_RE.match(sql)
        if match:
            self._rollback_to(_unquote_identifier(match.group(1)), step_id=step_id)
            return False
        if _COMMIT_RE.match(sql):
            self._finish_commit(step_id=step_id, reason="EXPLICIT_SQL_COMMIT")
            return True
        if _ROLLBACK_RE.match(sql):
            self._finish_rollback(step_id=step_id, reason="EXPLICIT_SQL_ROLLBACK")
            return True
        if sql.lstrip().upper().startswith(("BEGIN", "END TRANSACTION")):
            raise ScriptError(
                INVALID_SCRIPT,
                "the manager owns BEGIN/END transaction boundaries",
                step_id=step_id,
            )
        before = self._current_snapshot
        params = step.get("params", [])
        if params is None:
            params = []
        if not isinstance(params, (list, tuple)):
            raise ScriptError(
                INVALID_SCRIPT, "sql params must be an array", step_id=step_id
            )
        self.conn.execute(sql, list(params))
        self._after_dml_step(step, before)
        return False

    def _after_dml_step(
        self, step: dict[str, Any], before: dict[str, Any]
    ) -> None:
        after = capture_snapshot(self.conn)
        changes = diff_snapshots(
            before,
            after,
            mode="apply",
            source_savepoint=self._current_source_savepoint(),
            source_step=str(step["id"]),
        )
        if changes or before.get("sequences") != after.get("sequences"):
            self._append_journal(
                kind="data_apply",
                step_id=str(step["id"]),
                source_savepoint=self._current_source_savepoint(),
                before=before,
                after=after,
                changes=changes,
            )
        upsert_provenance(
            self.provenance,
            changes,
            source_savepoint=self._current_source_savepoint(),
            source_step=str(step["id"]),
        )
        self._current_snapshot = after
        self._pending_statement_diff.extend(deepcopy(changes))

    def _execute_validate(self, step: dict[str, Any]) -> None:
        step_id = str(step["id"])
        sql = str(step.get("sql", "")).strip()
        if not sql:
            raise ScriptError(INVALID_SCRIPT, "validate requires sql", step_id=step_id)
        params = step.get("params", [])
        row = self.conn.execute(sql, params).fetchone()
        actual = None if row is None else (row[0] if len(row) == 1 else list(row))
        expected = step.get("expect", step.get("equals"))
        if actual != expected:
            raise ValidationError(
                str(step.get("error_code", VALIDATION_FAILED)),
                f"validation failed: expected {expected!r}, got {actual!r}",
                step_id=step_id,
                details={"sql": sql, "expected": expected, "actual": actual},
                recoverable=True,
            )

    def _execute_acquire_lock(self, step: dict[str, Any]) -> None:
        table = str(step["table"])
        scope = step.get("scope", "row" if step.get("key") is not None else "table")
        key = None if scope == "table" else step.get("key")
        self.lock_manager.try_acquire(
            self.tx_owner,
            table,
            key,
            str(step.get("mode", "X")),
            step_id=str(step["id"]),
            request_id=step.get("lock_id"),
            enforce=True,
        )

    def _execute_release_lock(self, step: dict[str, Any]) -> None:
        table = str(step["table"])
        scope = step.get("scope", "row" if step.get("key") is not None else "table")
        key = None if scope == "table" else step.get("key")
        try:
            self.lock_manager.release(
                self.tx_owner,
                table=table,
                key=key,
                step_id=str(step["id"]),
                reason="EXPLICIT",
            )
        except LockError as exc:
            raise exc

    def _execute_open_cursor(self, step: dict[str, Any]) -> None:
        cursor_id = str(step["cursor_id"])
        self.cursor_manager.open(
            cursor_id,
            table=str(step["table"]),
            columns=step.get("columns"),
            where=step.get("where"),
            order_by=step.get("order_by"),
            step_id=str(step["id"]),
            snapshot_digest=self._current_snapshot["digest"],
        )

    def _execute_fetch(self, step: dict[str, Any]) -> None:
        rows = self.cursor_manager.fetch(
            str(step["cursor_id"]),
            int(step.get("count", 1)),
            step_id=str(step["id"]),
        )
        self._pending_cursor_rows = rows

    def _execute_seek(self, step: dict[str, Any]) -> None:
        self.cursor_manager.seek(
            str(step["cursor_id"]),
            int(step["position"]),
            step_id=str(step["id"]),
        )

    def _execute_refresh_cursor(self, step: dict[str, Any]) -> None:
        self.cursor_manager.refresh(
            str(step["cursor_id"]),
            step_id=str(step["id"]),
            snapshot_digest=self._current_snapshot["digest"],
        )

    # ------------------------------------------------------------------
    # Savepoint stack operations

    def _create_savepoint(self, name: str, step_id: str) -> SavepointFrame:
        if not name:
            raise SavepointError(
                INVALID_SCRIPT, "savepoint name must not be empty", step_id=step_id
            )
        if any(frame.name == name for frame in self._stack):
            raise SavepointError(
                SAVEPOINT_DUPLICATE,
                f"savepoint is already active: {name}",
                step_id=step_id,
                details={"active_stack": self._stack_names()},
            )
        self._instance_sequence += 1
        self._savepoint_sequence += 1
        instance_id = f"sp{self._instance_sequence:03d}"
        parent = self._stack[-1].instance_id if self._stack else None
        self.conn.execute(f"SAVEPOINT {quote_identifier(name)}")
        snapshot = capture_snapshot(self.conn)
        self._current_snapshot = snapshot
        frame = SavepointFrame(
            instance_id=instance_id,
            name=name,
            parent_instance=parent,
            created_step=step_id,
            created_sequence=self._savepoint_sequence,
            snapshot=snapshot,
            lock_snapshot=self.lock_manager.snapshot_owner(self.tx_owner),
            cursor_snapshot=self.cursor_manager.snapshot(),
            provenance=deepcopy(self.provenance),
        )
        self._stack.append(frame)
        self._all_names_ever_seen.add(name)
        self._released_names.discard(name)
        archive = {
            "instance_id": instance_id,
            "name": name,
            "parent_instance": parent,
            "created_step": step_id,
            "created_sequence": self._savepoint_sequence,
            "status": "ACTIVE",
            "checkpoint_snapshot": snapshot,
            "checkpoint_summary": snapshot_summary(snapshot),
            "locks_at_create": self.lock_manager.owner_state(self.tx_owner),
            "all_locks_at_create": self.lock_manager.all_holders(),
            "cursors_at_create": self.cursor_manager.summary(),
            "rollbacks": [],
            "continuity_checks": [],
            "segment_diff": [],
            "released_step": None,
            "ended_snapshot": None,
        }
        self._archive[instance_id] = archive
        self._savepoint_instances.append(instance_id)
        self._savepoint_events.append(
            {
                "event": "CREATE",
                "instance_id": instance_id,
                "savepoint": name,
                "parent_instance": parent,
                "step_id": step_id,
                "stack": self._stack_names(instances=True),
                "snapshot": snapshot_summary(snapshot),
                "locks": self.lock_manager.owner_state(self.tx_owner),
                "external_locks": self.lock_manager.all_holders(),
                "cursors": self.cursor_manager.summary(),
            }
        )
        return frame

    def _release_savepoint(self, name: str, step_id: str) -> None:
        index = self._find_active_savepoint(name)
        if index is None:
            raise SavepointError(
                SAVEPOINT_NOT_FOUND,
                f"cannot release unknown savepoint: {name}",
                step_id=step_id,
                details={
                    "active_stack": self._stack_names(),
                    "released_before": name in self._released_names,
                },
            )
        target = self._stack[index]
        stack_before = self._stack_names(instances=True)
        current = capture_snapshot(self.conn)
        self._current_snapshot = current
        released_frames = self._stack[index:]
        for frame in released_frames:
            changes = diff_snapshots(
                frame.snapshot,
                current,
                mode="apply",
                source_savepoint=frame.name,
                source_step=step_id,
            )
            archive = self._archive[frame.instance_id]
            archive["status"] = "RELEASED"
            archive["released_step"] = step_id
            archive["released_with"] = target.instance_id
            archive["segment_diff"] = changes
            archive["ended_snapshot"] = snapshot_summary(current)
            self._released_names.add(frame.name)

        self.conn.execute(f"RELEASE SAVEPOINT {quote_identifier(name)}")
        self._stack = self._stack[:index]
        self._savepoint_events.append(
            {
                "event": "RELEASE",
                "savepoint": name,
                "target_instance": target.instance_id,
                "released_instances": [frame.instance_id for frame in released_frames],
                "released_names": [frame.name for frame in released_frames],
                "step_id": step_id,
                "stack_before": stack_before,
                "stack_after": self._stack_names(instances=True),
                "snapshot": snapshot_summary(current),
                "segment_diff": deepcopy(
                    self._archive[target.instance_id]["segment_diff"]
                ),
            }
        )

    def _rollback_to(
        self,
        name: str,
        *,
        step_id: str,
        cause: dict[str, Any] | None = None,
        automatic: bool = False,
    ) -> dict[str, Any]:
        index = self._find_active_savepoint(name)
        if index is None:
            code = (
                SAVEPOINT_RELEASED
                if name in self._released_names
                else SAVEPOINT_NOT_FOUND
            )
            raise SavepointError(
                code,
                f"cannot roll back to savepoint: {name}",
                step_id=step_id,
                details={
                    "active_stack": self._stack_names(),
                    "released_before": name in self._released_names,
                },
            )
        target = self._stack[index]
        removed_frames = self._stack[index + 1 :]
        stack_before = self._stack_names(instances=True)
        before_snapshot = capture_snapshot(self.conn)
        before_locks = self.lock_manager.owner_state(self.tx_owner)
        self.conn.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(name)}")
        after_snapshot = capture_snapshot(self.conn)
        if after_snapshot["digest"] != target.snapshot["digest"]:
            raise SavepointError(
                CHECKPOINT_MISMATCH,
                f"SQLite snapshot after rollback does not match savepoint {name}",
                step_id=step_id,
                details={
                    "expected_digest": target.snapshot["digest"],
                    "actual_digest": after_snapshot["digest"],
                },
            )
        changes = diff_snapshots(
            before_snapshot,
            after_snapshot,
            mode="undo",
            source_savepoint=target.name,
            source_step=step_id,
        )
        self._current_snapshot = after_snapshot
        lock_restore = self.lock_manager.restore_owner(
            self.tx_owner, target.lock_snapshot, step_id=step_id
        )
        cursor_restore = self.cursor_manager.restore(
            target.cursor_snapshot, step_id=step_id
        )
        self.provenance = deepcopy(target.provenance)
        self._stack = self._stack[: index + 1]
        for frame in removed_frames:
            archive = self._archive[frame.instance_id]
            archive["status"] = "ROLLED_BACK_BY_ANCESTOR"
            archive["released_step"] = step_id
            archive["released_with"] = target.instance_id
            archive["segment_diff"] = diff_snapshots(
                frame.snapshot,
                after_snapshot,
                mode="undo",
                source_savepoint=frame.name,
                source_step=step_id,
            )
            archive["ended_snapshot"] = snapshot_summary(after_snapshot)
            self._released_names.add(frame.name)
        if changes or before_snapshot.get("sequences") != after_snapshot.get("sequences"):
            self._append_journal(
                kind="savepoint_undo",
                step_id=step_id,
                source_savepoint=target.name,
                before=before_snapshot,
                after=after_snapshot,
                changes=changes,
                savepoint_instance=target.instance_id,
            )
        rollback_info = {
            "event": "ROLLBACK_TO",
            "savepoint": target.name,
            "instance_id": target.instance_id,
            "step_id": step_id,
            "automatic": automatic,
            "cause": deepcopy(cause),
            "stack_before": stack_before,
            "stack_after": self._stack_names(instances=True),
            "data_before": snapshot_summary(before_snapshot),
            "data_after": snapshot_summary(after_snapshot),
            "data_diff": deepcopy(changes),
            "locks_before": before_locks,
            "locks": deepcopy(lock_restore),
            "cursors": deepcopy(cursor_restore),
            "removed_savepoints": [frame.name for frame in removed_frames],
        }
        continuity = self._continuity_record(target.snapshot, after_snapshot)
        rollback_info["continuity"] = continuity
        archive = self._archive[target.instance_id]
        archive["rollbacks"].append(
            {
                "step_id": step_id,
                "automatic": automatic,
                "cause": deepcopy(cause),
                "data_before": snapshot_summary(before_snapshot),
                "data_after": snapshot_summary(after_snapshot),
                "data_diff": deepcopy(changes),
                "locks_released": deepcopy(lock_restore["released"]),
                "locks_restored": deepcopy(lock_restore["restored"]),
                "cursor_changes": deepcopy(cursor_restore["changes"]),
                "stack_after": self._stack_names(instances=True),
                "continuity": deepcopy(continuity),
            }
        )
        archive["continuity_checks"].append(
            {
                "savepoint": target.name,
                "instance_id": target.instance_id,
                "step_id": step_id,
                **deepcopy(continuity),
            }
        )
        self._savepoint_events.append(rollback_info)
        return rollback_info

    def _find_active_savepoint(self, name: str) -> int | None:
        # Active savepoint names are unique by manager policy.
        for index, frame in enumerate(self._stack):
            if frame.name == name:
                return index
        return None

    def _continuity_record(
        self,
        checkpoint: dict[str, Any],
        after: dict[str, Any],
    ) -> dict[str, Any]:
        table_checks: dict[str, Any] = {}
        preserved_versions: list[dict[str, Any]] = []
        checkpoint_tables = checkpoint.get("tables", {})
        after_tables = after.get("tables", {})
        for table in sorted(set(checkpoint_tables) | set(after_tables)):
            checkpoint_payload = checkpoint_tables.get(table, {})
            after_payload = after_tables.get(table, {})
            checkpoint_keys = sorted(checkpoint_payload.get("rows", {}))
            after_keys = sorted(after_payload.get("rows", {}))
            table_checks[table] = {
                "checkpoint_primary_keys": checkpoint_keys,
                "after_primary_keys": after_keys,
                "primary_key_sets_match": checkpoint_keys == after_keys,
            }
            primary_key_columns = after_payload.get(
                "primary_key", checkpoint_payload.get("primary_key", [])
            )
            for row_key in sorted(
                set(checkpoint_payload.get("rows", {}))
                & set(after_payload.get("rows", {}))
            ):
                checkpoint_row = checkpoint_payload["rows"][row_key]
                after_row = after_payload["rows"][row_key]
                if "row_version" not in checkpoint_row or "row_version" not in after_row:
                    continue
                pk = {
                    column: after_row[column] for column in primary_key_columns
                }
                preserved_versions.append(
                    {
                        "table": table,
                        "pk": pk,
                        "checkpoint_row_version": checkpoint_row["row_version"],
                        "after_row_version": after_row["row_version"],
                        "match": (
                            checkpoint_row["row_version"]
                            == after_row["row_version"]
                        ),
                    }
                )
        checkpoint_sequences = checkpoint.get("sequences", {})
        after_sequences = after.get("sequences", {})
        return {
            "checkpoint_digest": checkpoint["digest"],
            "after_digest": after["digest"],
            "snapshot_match": checkpoint["digest"] == after["digest"],
            "checkpoint_sequences": dict(sorted(checkpoint_sequences.items())),
            "after_sequences": dict(sorted(after_sequences.items())),
            "sequences_match": checkpoint_sequences == after_sequences,
            "tables": table_checks,
            "preserved_row_versions": preserved_versions,
        }

    def _current_source_savepoint(self) -> str:
        return self._stack[-1].name if self._stack else "<top-level>"

    def _stack_names(self, *, instances: bool = False) -> list[Any]:
        if instances:
            return [frame.stack_item() for frame in self._stack]
        return [frame.name for frame in self._stack]

    # ------------------------------------------------------------------
    # Transaction completion

    def _finish_commit(self, *, step_id: str, reason: str) -> None:
        if self._terminal is not None or self._finished:
            return
        current = capture_snapshot(self.conn)
        self._current_snapshot = current
        stack_before = self._stack_names(instances=True)
        for frame in self._stack:
            archive = self._archive[frame.instance_id]
            archive["status"] = "COMMITTED"
            archive["released_step"] = step_id
            archive["released_with"] = None
            archive["segment_diff"] = diff_snapshots(
                frame.snapshot,
                current,
                mode="apply",
                source_savepoint=frame.name,
                source_step=step_id,
            )
            archive["ended_snapshot"] = snapshot_summary(current)
        self.conn.execute("COMMIT")
        self._stack.clear()
        released_locks = self.lock_manager.release_owner(
            self.tx_owner, step_id=step_id, reason="COMMIT"
        )
        closed_cursors = self.cursor_manager.close_all(
            step_id=step_id, reason="COMMIT"
        )
        self._terminal = {
            "decision": "COMMIT",
            "reason": reason,
            "terminal_step": step_id,
            "released_transaction_locks": released_locks,
            "closed_cursors": closed_cursors,
        }
        self._finish_record_data()
        self._savepoint_events.append(
            {
                "event": "COMMIT",
                "step_id": step_id,
                "reason": reason,
                "stack_before": stack_before,
                "snapshot": snapshot_summary(current),
                "released_locks": released_locks,
            }
        )

    def _finish_rollback(
        self,
        *,
        step_id: str,
        reason: str,
        business_code: str | None = None,
        cause: dict[str, Any] | None = None,
    ) -> None:
        if self._terminal is not None or self._finished:
            return
        before_snapshot = capture_snapshot(self.conn)
        stack_before = self._stack_names(instances=True)
        self.conn.execute("ROLLBACK")
        after_snapshot = capture_snapshot(self.conn)
        changes = diff_snapshots(
            before_snapshot,
            after_snapshot,
            mode="undo",
            source_savepoint="<transaction>",
            source_step=step_id,
        )
        if changes or before_snapshot.get("sequences") != after_snapshot.get("sequences"):
            self._append_journal(
                kind="transaction_undo",
                step_id=step_id,
                source_savepoint="<transaction>",
                before=before_snapshot,
                after=after_snapshot,
                changes=changes,
            )
        self._current_snapshot = after_snapshot
        for frame in self._stack:
            archive = self._archive[frame.instance_id]
            archive["status"] = "TRANSACTION_ROLLED_BACK"
            archive["released_step"] = step_id
            archive["released_with"] = None
            archive["segment_diff"] = diff_snapshots(
                frame.snapshot,
                after_snapshot,
                mode="undo",
                source_savepoint=frame.name,
                source_step=step_id,
            )
            archive["ended_snapshot"] = snapshot_summary(after_snapshot)
        released_locks = self.lock_manager.release_owner(
            self.tx_owner, step_id=step_id, reason="ROLLBACK"
        )
        closed_cursors = self.cursor_manager.close_all(
            step_id=step_id, reason="ROLLBACK"
        )
        self._stack.clear()
        self._terminal = {
            "decision": "ROLLBACK",
            "reason": reason,
            "terminal_step": step_id,
            "business_code": business_code,
            "cause": deepcopy(cause),
            "released_transaction_locks": released_locks,
            "closed_cursors": closed_cursors,
        }
        self._finish_record_data()
        self._savepoint_events.append(
            {
                "event": "ROLLBACK",
                "step_id": step_id,
                "reason": reason,
                "business_code": business_code,
                "stack_before": stack_before,
                "data_before": snapshot_summary(before_snapshot),
                "data_after": snapshot_summary(after_snapshot),
                "data_diff": deepcopy(changes),
                "released_locks": released_locks,
            }
        )

    def _finish_record_data(self) -> None:
        # Called at commit/rollback while the connection is still usable. The
        # final public snapshot is refreshed in _finish_record after external
        # "end" actions have been arbitrated.
        self._current_snapshot = capture_snapshot(self.conn)

    # ------------------------------------------------------------------
    # Concurrency and persistence

    def _process_concurrent(self, marker: str) -> None:
        for item in self.case.concurrent_actions:
            if item["after_step"] != marker:
                continue
            session = str(item["session"])
            action = item.get("action", "acquire")
            if action == "acquire":
                scope = item.get("scope", "table")
                table = str(item["table"])
                key = None if scope == "table" else item.get("key")
                result = self.lock_manager.request_external(
                    owner=session,
                    table=table,
                    key=key,
                    mode=str(item.get("mode", "S")),
                    step_id=marker,
                    request_id=str(item["id"]),
                )
                self._concurrent_results.append(
                    {
                        "id": item["id"],
                        "after_step": marker,
                        "action": "acquire",
                        "session": session,
                        "resource": result["resource"],
                        "mode": result["mode"],
                        "granted": result["granted"],
                        "conflicts": result["conflicts"],
                    }
                )
            else:
                table = str(item["table"])
                scope = item.get("scope", "table")
                key = None if scope == "table" else item.get("key")
                try:
                    released = self.lock_manager.release(
                        session,
                        table=table,
                        key=key,
                        step_id=marker,
                        reason="EXTERNAL_RELEASE",
                    )
                    self._concurrent_results.append(
                        {
                            "id": item["id"],
                            "after_step": marker,
                            "action": "release",
                            "session": session,
                            "released": released,
                            "status": "RELEASED",
                        }
                    )
                except LockError as exc:
                    self._concurrent_results.append(
                        {
                            "id": item["id"],
                            "after_step": marker,
                            "action": "release",
                            "session": session,
                            "status": "REJECTED",
                            "error": exc.to_dict(),
                        }
                    )

    def _append_journal(
        self,
        *,
        kind: str,
        step_id: str,
        source_savepoint: str,
        before: dict[str, Any],
        after: dict[str, Any],
        changes: list[dict[str, Any]],
        savepoint_instance: str | None = None,
    ) -> None:
        self._journal_sequence += 1
        self._journal.append(
            {
                "sequence": self._journal_sequence,
                "kind": kind,
                "step_id": step_id,
                "source_savepoint": source_savepoint,
                "savepoint_instance": savepoint_instance,
                "diff": deepcopy(changes),
                "sequences_before": dict(sorted(before.get("sequences", {}).items())),
                "sequences_after": dict(sorted(after.get("sequences", {}).items())),
            }
        )

    def _next_statement_sequence(self) -> int:
        self._statement_sequence += 1
        return self._statement_sequence

    def _next_failure_sequence(self) -> int:
        self._failure_sequence += 1
        return self._failure_sequence

    def _savepoint_summaries(self) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        for instance_id in self._savepoint_instances:
            archive = self._archive[instance_id]
            summaries.append(
                {
                    key: deepcopy(value)
                    for key, value in archive.items()
                    if key != "checkpoint_snapshot"
                }
            )
        return summaries

    def _checkpoint_records(self) -> list[dict[str, Any]]:
        records = []
        for instance_id in self._savepoint_instances:
            archive = self._archive[instance_id]
            records.append(
                {
                    "instance_id": instance_id,
                    "name": archive["name"],
                    "parent_instance": archive["parent_instance"],
                    "created_step": archive["created_step"],
                    "snapshot": archive["checkpoint_snapshot"],
                    "snapshot_summary": archive["checkpoint_summary"],
                    "locks": archive["locks_at_create"],
                    "all_locks": archive["all_locks_at_create"],
                    "cursors": archive["cursors_at_create"],
                }
            )
        return records

    def _finish_record(self) -> None:
        if self._record is not None:
            return
        self._finished = True
        final_snapshot = capture_snapshot(self.conn)
        self._current_snapshot = final_snapshot
        final_changes = diff_snapshots(
            self.initial_snapshot,
            final_snapshot,
            mode="apply",
            source_savepoint="<final>",
            source_step="<final>",
        )
        final_changes = enrich_diff_sources(final_changes, self.provenance)
        terminal = self._terminal or {
            "decision": "ROLLBACK",
            "reason": "NOT_FINISHED",
            "terminal_step": None,
        }
        outcome = {
            "decision": terminal["decision"],
            "reason": terminal.get("reason"),
            "terminal_step": terminal.get("terminal_step"),
            "business_code": terminal.get("business_code"),
            "transaction_open": bool(self.conn.in_transaction),
            "savepoint_stack_final": self._stack_names(),
            "statement_count": len(self._statement_log),
            "failure_count": len(self._failures),
        }
        locks = self.lock_manager.final_state()
        cursors = {
            "events": deepcopy(self.cursor_manager.events),
            "final": self.cursor_manager.summary(),
        }
        record = {
            "format": "cold-chain-txmanager/record-v1",
            "engine_version": "1.0.0",
            "case": self.case.embedded(),
            "case_summary": self.case.public_summary(),
            "database_path": self.database_path,
            "initial_snapshot": self.initial_snapshot,
            "initial_summary": snapshot_summary(self.initial_snapshot),
            "final_snapshot": final_snapshot,
            "final_summary": snapshot_summary(final_snapshot),
            "outcome": outcome,
            "savepoint_events": deepcopy(self._savepoint_events),
            "savepoint_checkpoints": self._checkpoint_records(),
            "savepoints": self._savepoint_summaries(),
            "data_change_journal": deepcopy(self._journal),
            "data_snapshot_diff": final_changes,
            "sequence_diff": diff_sequences(
                self.initial_snapshot, final_snapshot
            ),
            "continuity_checks": [
                deepcopy(archive["continuity_checks"][index])
                for instance_id in self._savepoint_instances
                for archive in [self._archive[instance_id]]
                for index in range(len(archive["continuity_checks"]))
            ],
            "statement_log": deepcopy(self._statement_log),
            "failures": deepcopy(self._failures),
            "locks": locks,
            "lock_events": deepcopy(self.lock_manager.events),
            "concurrent_results": deepcopy(self._concurrent_results),
            "cursors": cursors,
            "skipped_steps": list(self._skipped_steps),
        }
        record["record_digest"] = snapshot_digest(
            {"tables": {}, "sequences": {}}
        )  # replaced below
        record["record_digest"] = _record_digest(record)
        self._record = record
        self.conn.close()


def _record_digest(record: dict[str, Any]) -> str:
    import hashlib

    payload = {
        key: value
        for key, value in record.items()
        if key not in {"record_digest", "database_path"}
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def reference_data_signature(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome": record["outcome"]["decision"],
        "reason": record["outcome"].get("reason"),
        "final_digest": record["final_summary"]["digest"],
        "row_counts": record["final_summary"]["row_counts"],
        "sequences": record["final_summary"]["sequences"],
    }


def reconstruct_snapshot_from_journal(record: dict[str, Any]) -> dict[str, Any]:
    state = snapshot_core(record["initial_snapshot"])
    for event in record.get("data_change_journal", []):
        state = apply_changes(state, event.get("diff", []))
        state["sequences"] = deepcopy(event.get("sequences_after", {}))
    state["digest"] = snapshot_digest(state)
    return state


def last_sequence_state(record: dict[str, Any]) -> dict[str, int]:
    return {
        str(table): int(sequence)
        for table, sequence in record["final_snapshot"].get("sequences", {}).items()
    }


def _pending_statement_diff(self: TransactionManager) -> Any:
    return getattr(self, "_pending_statement_diff", [])
