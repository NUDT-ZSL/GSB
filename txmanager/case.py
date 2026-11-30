"""Loading and validating deterministic transaction case files."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import INVALID_SCRIPT, ScriptError
from .snapshots import canonical_json


KNOWN_OPERATIONS = {
    "savepoint",
    "release",
    "rollback_to",
    "insert",
    "update",
    "delete",
    "sql",
    "acquire_lock",
    "release_lock",
    "open_cursor",
    "fetch",
    "seek_cursor",
    "refresh_cursor",
    "close_cursor",
    "validate",
    "inject_failure",
    "commit",
    "rollback",
}


def _read_sql(source: dict[str, Any], key: str, base: Path) -> str:
    inline_key = f"{key}_sql"
    file_key = f"{key}_file"
    if inline_key in source and file_key in source:
        raise ScriptError(
            INVALID_SCRIPT, f"specify only one of {inline_key} and {file_key}"
        )
    if inline_key in source:
        return str(source[inline_key])
    if file_key in source:
        path = (base / str(source[file_key])).resolve()
        if not path.is_file():
            raise ScriptError(INVALID_SCRIPT, f"{key} file not found: {path}")
        return path.read_text(encoding="utf-8")
    return ""


def _normalize_failure(item: dict[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ScriptError(INVALID_SCRIPT, "failure injection must be an object")
    normalized = dict(item)
    normalized.setdefault("id", f"FAIL-{index + 1}")
    if "step_id" not in normalized:
        raise ScriptError(INVALID_SCRIPT, "failure injection requires step_id")
    normalized.setdefault("timing", "before")
    if normalized["timing"] not in {"before", "after"}:
        raise ScriptError(
            INVALID_SCRIPT, "failure injection timing must be 'before' or 'after'"
        )
    normalized.setdefault("error_code", "INJECTED_FAILURE")
    normalized.setdefault("message", "injected transaction failure")
    normalized.setdefault("recover", True)
    return normalized


def _normalize_concurrent(item: dict[str, Any], index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ScriptError(INVALID_SCRIPT, "concurrent action must be an object")
    normalized = dict(item)
    normalized.setdefault("id", f"CONCURRENT-{index + 1}")
    normalized.setdefault("action", "acquire")
    normalized.setdefault("after_step", "start")
    normalized.setdefault("session", normalized.get("owner"))
    if not normalized.get("session"):
        raise ScriptError(INVALID_SCRIPT, "concurrent action requires session")
    if normalized["action"] not in {"acquire", "release"}:
        raise ScriptError(INVALID_SCRIPT, "concurrent action must be acquire or release")
    if not normalized.get("table"):
        raise ScriptError(
            INVALID_SCRIPT, "concurrent action requires table"
        )
    if normalized["action"] == "acquire":
        normalized.setdefault("mode", "S")
        if normalized["mode"] not in {"S", "X"}:
            raise ScriptError(INVALID_SCRIPT, "lock mode must be S or X")
    if "scope" not in normalized:
        normalized["scope"] = "row" if normalized.get("key") is not None else "table"
    if normalized["scope"] not in {"row", "table"}:
        raise ScriptError(INVALID_SCRIPT, "lock scope must be row or table")
    if normalized["scope"] == "table":
        normalized["key"] = None
    elif normalized.get("key") is None:
        raise ScriptError(INVALID_SCRIPT, "row lock requires key")
    return normalized


@dataclass
class TransactionCase:
    case_id: str
    transaction_id: str
    schema_sql: str
    seed_sql: str
    steps: list[dict[str, Any]]
    failure_injections: list[dict[str, Any]] = field(default_factory=list)
    concurrent_actions: list[dict[str, Any]] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    source_path: str | None = None

    def embedded(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "transaction_id": self.transaction_id,
            "schema_sql": self.schema_sql,
            "seed_sql": self.seed_sql,
            "steps": self.steps,
            "failure_injections": self.failure_injections,
            "concurrent_actions": self.concurrent_actions,
            "options": self.options,
        }

    def digest(self) -> str:
        return hashlib.sha256(
            canonical_json(self.embedded()).encode("utf-8")
        ).hexdigest()

    def public_summary(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "transaction_id": self.transaction_id,
            "digest": self.digest(),
            "step_count": len(self.steps),
            "failure_injection_count": len(self.failure_injections),
            "concurrent_action_count": len(self.concurrent_actions),
            "options": self.options,
        }


def load_case(path: str | Path) -> TransactionCase:
    source_path = Path(path).resolve()
    try:
        raw = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScriptError(INVALID_SCRIPT, f"cannot read case file: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScriptError(INVALID_SCRIPT, "case file must contain a JSON object")

    case_id = str(raw.get("case_id", source_path.stem))
    transaction_id = str(raw.get("transaction_id", case_id))
    steps = raw.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ScriptError(INVALID_SCRIPT, "steps must be a non-empty array")

    seen_steps: set[str] = set()
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            raise ScriptError(INVALID_SCRIPT, f"step {index + 1} must be an object")
        step_id = str(step.get("id", f"STEP-{index + 1:03d}"))
        if step_id in seen_steps:
            raise ScriptError(INVALID_SCRIPT, f"duplicate step id: {step_id}")
        seen_steps.add(step_id)
        step["id"] = step_id
        operation = step.get("op")
        if operation not in KNOWN_OPERATIONS:
            raise ScriptError(
                INVALID_SCRIPT,
                f"step {step_id} has unsupported operation: {operation}",
            )
        if operation in {"savepoint", "release", "rollback_to"}:
            name = step.get("name")
            if not isinstance(name, str) or not name:
                raise ScriptError(
                    INVALID_SCRIPT, f"step {step_id} requires a savepoint name"
                )
        if operation in {"insert", "update", "delete"} and not step.get("table"):
            raise ScriptError(INVALID_SCRIPT, f"step {step_id} requires a table")

    base = source_path.parent
    failures = raw.get("failure_injections", raw.get("failures", []))
    if not isinstance(failures, list):
        raise ScriptError(INVALID_SCRIPT, "failure_injections must be an array")
    normalized_failures = [
        _normalize_failure(item, index) for index, item in enumerate(failures)
    ]
    failure_ids = [item["id"] for item in normalized_failures]
    if len(failure_ids) != len(set(failure_ids)):
        raise ScriptError(INVALID_SCRIPT, "failure injection ids must be unique")
    for failure in normalized_failures:
        if failure["step_id"] not in seen_steps:
            raise ScriptError(
                INVALID_SCRIPT,
                f"failure injection references unknown step: {failure['step_id']}",
            )

    concurrent = raw.get(
        "concurrent_actions",
        raw.get("concurrent_lock_requests", raw.get("lock_requests", [])),
    )
    if not isinstance(concurrent, list):
        raise ScriptError(INVALID_SCRIPT, "concurrent_actions must be an array")
    normalized_concurrent = [
        _normalize_concurrent(item, index) for index, item in enumerate(concurrent)
    ]
    for action in normalized_concurrent:
        if action["after_step"] not in {"start", "end", *seen_steps}:
            raise ScriptError(
                INVALID_SCRIPT,
                f"concurrent action references unknown step: {action['after_step']}",
            )

    options = raw.get("options", {})
    if not isinstance(options, dict):
        raise ScriptError(INVALID_SCRIPT, "options must be an object")

    return TransactionCase(
        case_id=case_id,
        transaction_id=transaction_id,
        schema_sql=_read_sql(raw, "schema", base),
        seed_sql=_read_sql(raw, "seed", base),
        steps=steps,
        failure_injections=normalized_failures,
        concurrent_actions=normalized_concurrent,
        options=options,
        source_path=str(source_path),
    )


def case_from_embedded(payload: dict[str, Any]) -> TransactionCase:
    return TransactionCase(
        case_id=str(payload["case_id"]),
        transaction_id=str(payload.get("transaction_id", payload["case_id"])),
        schema_sql=str(payload.get("schema_sql", "")),
        seed_sql=str(payload.get("seed_sql", "")),
        steps=payload.get("steps", []),
        failure_injections=payload.get("failure_injections", []),
        concurrent_actions=payload.get("concurrent_actions", []),
        options=payload.get("options", {}),
        source_path=None,
    )
