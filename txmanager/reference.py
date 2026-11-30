"""Independent native-SQLite reference execution.

The reference intentionally omits the logical lock and cursor layers. Its only
job is to establish the expected data snapshots and transaction outcome.
"""

from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from .case import TransactionCase
from .errors import INVALID_SCRIPT, ScriptError, VALIDATION_FAILED
from .snapshots import capture_snapshot, diff_snapshots, quote_identifier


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
        else:
            value = value.replace("``", "`")
    return value


def _where_sql(where: dict[str, Any] | None) -> tuple[str, list[Any]]:
    if not where:
        return "", []
    parts: list[str] = []
    params: list[Any] = []
    for column, value in where.items():
        if value is None:
            parts.append(f"{quote_identifier(column)} IS NULL")
        else:
            parts.append(f"{quote_identifier(column)} = ?")
            params.append(value)
    return " WHERE " + " AND ".join(parts), params


class ReferenceFailure(Exception):
    def __init__(self, code: str, message: str, *, fatal: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fatal = fatal


def _execute_dml(conn: sqlite3.Connection, step: dict[str, Any]) -> None:
    operation = step["op"]
    table = str(step["table"])
    if operation == "insert":
        values = step.get("values")
        if not isinstance(values, dict) or not values:
            raise ScriptError(INVALID_SCRIPT, "insert requires values")
        verb = "INSERT"
        if step.get("or"):
            action = str(step["or"]).upper()
            if action not in {"ABORT", "FAIL", "IGNORE", "REPLACE", "ROLLBACK"}:
                raise ScriptError(INVALID_SCRIPT, f"invalid conflict action: {action}")
            verb = f"INSERT OR {action}"
        columns = list(values)
        sql = (
            f"{verb} INTO {quote_identifier(table)} "
            f"({', '.join(quote_identifier(column) for column in columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})"
        )
        conn.execute(sql, [values[column] for column in columns])
        return
    if operation == "update":
        assignments = step.get("set", {})
        increments = step.get("increment", {})
        if not isinstance(assignments, dict) or not isinstance(increments, dict):
            raise ScriptError(INVALID_SCRIPT, "invalid update assignments")
        if not assignments and not increments:
            raise ScriptError(INVALID_SCRIPT, "update requires assignments")
        set_parts: list[str] = []
        params: list[Any] = []
        for column, value in assignments.items():
            set_parts.append(f"{quote_identifier(column)} = ?")
            params.append(value)
        for column, delta in increments.items():
            set_parts.append(
                f"{quote_identifier(column)} = {quote_identifier(column)} + ?"
            )
            params.append(delta)
        where, where_params = _where_sql(step.get("where"))
        if not where and not step.get("allow_all", False):
            raise ScriptError(INVALID_SCRIPT, "update requires where")
        conn.execute(
            f"UPDATE {quote_identifier(table)} SET {', '.join(set_parts)}{where}",
            [*params, *where_params],
        )
        return
    if operation == "delete":
        where, params = _where_sql(step.get("where"))
        if not where and not step.get("allow_all", False):
            raise ScriptError(INVALID_SCRIPT, "delete requires where")
        conn.execute(f"DELETE FROM {quote_identifier(table)}{where}", params)
        return
    raise ScriptError(INVALID_SCRIPT, f"not a DML operation: {operation}")


def execute_reference(
    case: TransactionCase,
    database_path: str | Path,
    *,
    force_final_rollback: bool = False,
) -> dict[str, Any]:
    path = Path(database_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = DELETE")
    if case.schema_sql:
        conn.executescript(case.schema_sql)
    if case.seed_sql:
        conn.executescript(case.seed_sql)
    initial = capture_snapshot(conn)
    conn.execute("BEGIN IMMEDIATE")

    active: list[str] = []
    released_names: set[str] = set()
    consumed: set[str] = set()
    events: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    decision = "COMMIT"
    reason = "SCRIPT_COMPLETED"
    business_code: str | None = None
    terminal_step: str | None = None
    aborted = False

    def failures_for(step_id: str, timing: str) -> dict[str, Any] | None:
        for item in case.failure_injections:
            if (
                item["step_id"] == step_id
                and item["timing"] == timing
                and item["id"] not in consumed
            ):
                consumed.add(item["id"])
                return item
        return None

    def recover(step_id: str, error: ReferenceFailure) -> bool:
        nonlocal aborted, decision, reason, terminal_step, business_code
        record = {
            "step_id": step_id,
            "code": error.code,
            "message": error.message,
            "stack_before": list(active),
        }
        if error.fatal or not active:
            conn.execute("ROLLBACK")
            decision = "ROLLBACK"
            reason = "FATAL_ERROR" if error.fatal else "NO_AVAILABLE_SAVEPOINT"
            business_code = error.code
            terminal_step = step_id
            aborted = True
            record["recovered_to"] = None
            failures.append(record)
            events.append(
                {
                    "event": "ROLLBACK",
                    "step_id": step_id,
                    "snapshot": capture_snapshot(conn)["digest"],
                }
            )
            return False
        target = active[-1]
        conn.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(target)}")
        active[:] = active[: active.index(target) + 1]
        snapshot = capture_snapshot(conn)
        record["recovered_to"] = target
        failures.append(record)
        events.append(
            {
                "event": "ROLLBACK_TO",
                "savepoint": target,
                "step_id": step_id,
                "snapshot": snapshot["digest"],
            }
        )
        return True

    for step in case.steps:
        if aborted:
            continue
        step_id = str(step["id"])
        operation = step["op"]
        if force_final_rollback and operation in {"commit", "rollback"}:
            continue
        injection = failures_for(step_id, "before")
        if injection is not None:
            recover(
                step_id,
                ReferenceFailure(
                    str(injection["error_code"]), str(injection["message"])
                ),
            )
            continue
        try:
            if operation == "savepoint":
                name = str(step["name"])
                if name in active:
                    raise ReferenceFailure(
                        "SAVEPOINT_DUPLICATE",
                        f"duplicate savepoint: {name}",
                        fatal=True,
                    )
                conn.execute(f"SAVEPOINT {quote_identifier(name)}")
                active.append(name)
                events.append(
                    {
                        "event": "CREATE",
                        "savepoint": name,
                        "step_id": step_id,
                        "snapshot": capture_snapshot(conn)["digest"],
                    }
                )
            elif operation == "release":
                name = str(step["name"])
                if name not in active:
                    raise ReferenceFailure(
                        "SAVEPOINT_NOT_FOUND",
                        f"unknown savepoint: {name}",
                        fatal=True,
                    )
                index = active.index(name)
                conn.execute(f"RELEASE SAVEPOINT {quote_identifier(name)}")
                released_names.update(active[index:])
                active[:] = active[:index]
                events.append(
                    {
                        "event": "RELEASE",
                        "savepoint": name,
                        "step_id": step_id,
                        "snapshot": capture_snapshot(conn)["digest"],
                    }
                )
            elif operation == "rollback_to":
                name = str(step["name"])
                if name not in active:
                    code = (
                        "SAVEPOINT_RELEASED"
                        if name in released_names
                        else "SAVEPOINT_NOT_FOUND"
                    )
                    raise ReferenceFailure(
                        code, f"unknown savepoint: {name}", fatal=True
                    )
                index = active.index(name)
                conn.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(name)}")
                released_names.update(active[index + 1 :])
                active[:] = active[: index + 1]
                events.append(
                    {
                        "event": "ROLLBACK_TO",
                        "savepoint": name,
                        "step_id": step_id,
                        "snapshot": capture_snapshot(conn)["digest"],
                    }
                )
            elif operation in {"insert", "update", "delete"}:
                _execute_dml(conn, step)
            elif operation == "sql":
                sql = str(step.get("sql", "")).strip()
                match = _SAVEPOINT_RE.match(sql)
                if match:
                    name = _unquote_identifier(match.group(1))
                    if name in active:
                        raise ReferenceFailure(
                            "SAVEPOINT_DUPLICATE",
                            f"duplicate savepoint: {name}",
                            fatal=True,
                        )
                    conn.execute(f"SAVEPOINT {quote_identifier(name)}")
                    active.append(name)
                    events.append(
                        {
                            "event": "CREATE",
                            "savepoint": name,
                            "step_id": step_id,
                            "snapshot": capture_snapshot(conn)["digest"],
                        }
                    )
                    continue
                match = _RELEASE_RE.match(sql)
                if match:
                    name = _unquote_identifier(match.group(1))
                    if name not in active:
                        raise ReferenceFailure(
                            "SAVEPOINT_NOT_FOUND",
                            f"unknown savepoint: {name}",
                            fatal=True,
                        )
                    index = active.index(name)
                    conn.execute(f"RELEASE SAVEPOINT {quote_identifier(name)}")
                    released_names.update(active[index:])
                    active[:] = active[:index]
                    events.append(
                        {
                            "event": "RELEASE",
                            "savepoint": name,
                            "step_id": step_id,
                            "snapshot": capture_snapshot(conn)["digest"],
                        }
                    )
                    continue
                match = _ROLLBACK_TO_RE.match(sql)
                if match:
                    name = _unquote_identifier(match.group(1))
                    if name not in active:
                        code = (
                            "SAVEPOINT_RELEASED"
                            if name in released_names
                            else "SAVEPOINT_NOT_FOUND"
                        )
                        raise ReferenceFailure(
                            code, f"unknown savepoint: {name}", fatal=True
                        )
                    index = active.index(name)
                    conn.execute(f"ROLLBACK TO SAVEPOINT {quote_identifier(name)}")
                    released_names.update(active[index + 1 :])
                    active[:] = active[: index + 1]
                    events.append(
                        {
                            "event": "ROLLBACK_TO",
                            "savepoint": name,
                            "step_id": step_id,
                            "snapshot": capture_snapshot(conn)["digest"],
                        }
                    )
                    continue
                if _COMMIT_RE.match(sql):
                    if force_final_rollback:
                        continue
                    conn.execute("COMMIT")
                    decision = "COMMIT"
                    reason = "EXPLICIT_SQL_COMMIT"
                    terminal_step = step_id
                    aborted = True
                    events.append(
                        {
                            "event": "COMMIT",
                            "step_id": step_id,
                            "snapshot": capture_snapshot(conn)["digest"],
                        }
                    )
                    continue
                if _ROLLBACK_RE.match(sql):
                    conn.execute("ROLLBACK")
                    decision = "ROLLBACK"
                    reason = "EXPLICIT_SQL_ROLLBACK"
                    terminal_step = step_id
                    aborted = True
                    events.append(
                        {
                            "event": "ROLLBACK",
                            "step_id": step_id,
                            "snapshot": capture_snapshot(conn)["digest"],
                        }
                    )
                    continue
                conn.execute(sql, step.get("params", []))
            elif operation == "validate":
                row = conn.execute(
                    str(step["sql"]), step.get("params", [])
                ).fetchone()
                actual = None if row is None else (row[0] if len(row) == 1 else list(row))
                expected = step.get("expect", step.get("equals"))
                if actual != expected:
                    raise ReferenceFailure(
                        str(step.get("error_code", VALIDATION_FAILED)),
                        f"validation failed: expected {expected!r}, got {actual!r}",
                    )
            elif operation == "inject_failure":
                raise ReferenceFailure(
                    str(step.get("error_code", "INJECTED_FAILURE")),
                    str(step.get("message", "injected transaction failure")),
                )
            elif operation == "commit":
                if force_final_rollback:
                    continue
                conn.execute("COMMIT")
                decision = "COMMIT"
                reason = "EXPLICIT_COMMIT"
                terminal_step = step_id
                aborted = True
                events.append(
                    {
                        "event": "COMMIT",
                        "step_id": step_id,
                        "snapshot": capture_snapshot(conn)["digest"],
                    }
                )
                continue
            elif operation == "rollback":
                conn.execute("ROLLBACK")
                decision = "ROLLBACK"
                reason = "EXPLICIT_ROLLBACK"
                terminal_step = step_id
                aborted = True
                events.append(
                    {
                        "event": "ROLLBACK",
                        "step_id": step_id,
                        "snapshot": capture_snapshot(conn)["digest"],
                    }
                )
                continue
            elif operation in {
                "acquire_lock",
                "release_lock",
                "open_cursor",
                "fetch",
                "seek_cursor",
                "refresh_cursor",
                "close_cursor",
            }:
                pass
            else:
                raise ScriptError(
                    INVALID_SCRIPT, f"unsupported reference operation: {operation}"
                )
        except ReferenceFailure as exc:
            if not recover(step_id, exc):
                break
            continue
        except sqlite3.Error as exc:
            if not recover(step_id, ReferenceFailure("SQLITE_ERROR", str(exc))):
                break
            continue
        except ScriptError as exc:
            if not recover(step_id, ReferenceFailure(exc.code, str(exc))):
                break
            continue
        injection = failures_for(step_id, "after")
        if injection is not None:
            if not recover(
                step_id,
                ReferenceFailure(
                    str(injection["error_code"]), str(injection["message"])
                ),
            ):
                break

    if not aborted:
        if force_final_rollback:
            before = capture_snapshot(conn)
            conn.execute("ROLLBACK")
            after = capture_snapshot(conn)
            events.append(
                {
                    "event": "ROLLBACK",
                    "step_id": "<forced-final-rollback>",
                    "snapshot": after["digest"],
                    "undo_diff_count": len(
                        diff_snapshots(before, after, mode="undo")
                    ),
                }
            )
            decision = "ROLLBACK"
            reason = "FORCED_FINAL_ROLLBACK"
            terminal_step = "<forced-final-rollback>"
        else:
            current = capture_snapshot(conn)
            conn.execute("COMMIT")
            decision = "COMMIT"
            reason = "SCRIPT_COMPLETED"
            terminal_step = "<implicit-commit>"
            events.append(
                {
                    "event": "COMMIT",
                    "step_id": terminal_step,
                    "snapshot": current["digest"],
                }
            )
    elif conn.in_transaction:
        conn.execute("ROLLBACK")
    final = capture_snapshot(conn)
    conn.close()
    return {
        "decision": decision,
        "reason": reason,
        "terminal_step": terminal_step,
        "business_code": business_code,
        "initial_snapshot": initial,
        "final_snapshot": final,
        "events": events,
        "failures": failures,
    }


def checkpoint_digest_sequence(record: dict[str, Any]) -> list[dict[str, Any]]:
    sequence: list[dict[str, Any]] = []
    for event in record.get("savepoint_events", []):
        kind = event.get("event")
        if kind == "CREATE":
            sequence.append(
                {
                    "event": "CREATE",
                    "savepoint": event["savepoint"],
                    "digest": event["snapshot"]["digest"],
                }
            )
        elif kind == "RELEASE":
            sequence.append(
                {
                    "event": "RELEASE",
                    "savepoint": event["savepoint"],
                    "digest": event["snapshot"]["digest"],
                }
            )
        elif kind == "ROLLBACK_TO":
            sequence.append(
                {
                    "event": "ROLLBACK_TO",
                    "savepoint": event["savepoint"],
                    "digest": event["data_after"]["digest"],
                }
            )
        elif kind == "COMMIT":
            sequence.append(
                {
                    "event": "COMMIT",
                    "savepoint": None,
                    "digest": event["snapshot"]["digest"],
                }
            )
        elif kind == "ROLLBACK":
            sequence.append(
                {
                    "event": "ROLLBACK",
                    "savepoint": None,
                    "digest": event["data_after"]["digest"],
                }
            )
    return sequence


def reference_checkpoint_sequence(reference: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "event": item["event"],
            "savepoint": item.get("savepoint"),
            "digest": item["snapshot"],
        }
        for item in reference["events"]
    ]
