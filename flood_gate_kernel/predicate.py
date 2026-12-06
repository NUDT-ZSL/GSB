"""Small deterministic predicate AST used by parsing, sharing and execution."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


class PredicateError(ValueError):
    """Raised when a predicate or timestamp value is invalid."""


def parse_datetime(value: Any) -> datetime:
    """Parse ISO-8601 timestamps and default naive values to +08:00."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise PredicateError("empty timestamp")
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise PredicateError(f"illegal timestamp format: {value!r}") from exc
    else:
        raise PredicateError(f"illegal timestamp value: {value!r}")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI_TZ)
    return parsed.astimezone(SHANGHAI_TZ)


def canonical_clause(clause: dict[str, Any]) -> str:
    return json.dumps(
        clause,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def clause_signature(clause: dict[str, Any]) -> str:
    return hashlib.sha1(canonical_clause(clause).encode("utf-8")).hexdigest()[:12]


def iter_clauses(node: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Yield all leaf conditions in a predicate tree."""
    if not isinstance(node, dict):
        raise PredicateError(f"predicate node must be an object: {node!r}")
    if "all" in node:
        for child in node["all"]:
            yield from iter_clauses(child)
        return
    if "any" in node:
        for child in node["any"]:
            yield from iter_clauses(child)
        return
    if "field" not in node or "op" not in node:
        raise PredicateError(f"invalid predicate clause: {node!r}")
    yield node


def clause_kind(clause: dict[str, Any], time_fields: set[str] | None = None) -> str:
    time_fields = time_fields or {"observed_at", "confirmed_at", "time", "timestamp"}
    field = clause.get("field", "")
    op = clause.get("op")
    if field in time_fields or (op == "between" and field.endswith("_at")):
        return "time_window"
    if field == "station_id":
        return "station_group"
    if field == "alarm_code":
        return "alarm_code"
    if field == "confirm_status":
        return "confirmation_status"
    return "other"


def _scalar_equal(actual: Any, expected: Any) -> bool:
    if isinstance(actual, str) and isinstance(expected, (int, float)):
        try:
            return float(actual) == float(expected)
        except ValueError:
            return False
    if isinstance(expected, str) and isinstance(actual, (int, float)):
        try:
            return float(expected) == float(actual)
        except ValueError:
            return False
    return actual == expected


def _compare_ordered(actual: Any, expected: Any) -> int:
    if isinstance(expected, str) and ("T" in expected or "-" in expected):
        if isinstance(actual, str):
            return (parse_datetime(actual) - parse_datetime(expected)).total_seconds()
        if isinstance(actual, datetime):
            return (actual.astimezone(SHANGHAI_TZ) - parse_datetime(expected)).total_seconds()
    if isinstance(actual, str) and isinstance(expected, (int, float)):
        actual = float(actual)
    if isinstance(expected, str) and isinstance(actual, (int, float)):
        expected = float(expected)
    if actual < expected:
        return -1
    if actual > expected:
        return 1
    return 0


def evaluate(node: dict[str, Any], row: dict[str, Any]) -> bool:
    """Evaluate a predicate tree against one normalized CSV row."""
    if "all" in node:
        return all(evaluate(child, row) for child in node["all"])
    if "any" in node:
        return any(evaluate(child, row) for child in node["any"])

    field = node["field"]
    op = node["op"]
    expected = node.get("value")
    actual = row.get(field)

    if op == "eq":
        return _scalar_equal(actual, expected)
    if op == "ne":
        return not _scalar_equal(actual, expected)
    if op == "in":
        if not isinstance(expected, (list, tuple, set)):
            raise PredicateError(f"'in' requires a list for {field}")
        return any(_scalar_equal(actual, item) for item in expected)
    if op == "not_in":
        if not isinstance(expected, (list, tuple, set)):
            raise PredicateError(f"'not_in' requires a list for {field}")
        return not any(_scalar_equal(actual, item) for item in expected)
    if op == "between":
        if not isinstance(expected, (list, tuple)) or len(expected) != 2:
            raise PredicateError(f"'between' requires [low, high] for {field}")
        low, high = expected
        return _compare_ordered(actual, low) >= 0 and _compare_ordered(actual, high) <= 0
    if op in {"gt", "ge", "lt", "le"}:
        order = _compare_ordered(actual, expected)
        return {
            "gt": order > 0,
            "ge": order >= 0,
            "lt": order < 0,
            "le": order <= 0,
        }[op]
    if op == "is_null":
        return actual is None or actual == ""
    if op == "not_null":
        return actual is not None and actual != ""
    raise PredicateError(f"unsupported operator {op!r}")


def merge_or(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the safe disjunctive shared-scan predicate."""
    if not nodes:
        return {"all": []}
    if len(nodes) == 1:
        return nodes[0]
    return {"any": nodes}


def intervals_overlap(left: tuple[datetime, datetime], right: tuple[datetime, datetime]) -> bool:
    return left[0] <= right[1] and left[1] >= right[0]


def clause_interval(clause: dict[str, Any]) -> tuple[datetime, datetime] | None:
    if clause.get("op") == "between":
        value = clause.get("value")
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                return parse_datetime(value[0]), parse_datetime(value[1])
            except PredicateError:
                return None
    return None


def clause_value_set(clause: dict[str, Any]) -> set[Any] | None:
    op = clause.get("op")
    value = clause.get("value")
    if op == "in" and isinstance(value, (list, tuple, set)):
        return set(value)
    if op == "eq":
        return {value}
    return None
