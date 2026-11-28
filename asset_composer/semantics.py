"""Shared deterministic attribute and constraint semantics."""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

from .models import Constraints


def round_number(value: float) -> float:
    rounded = round(float(value), 6)
    return 0.0 if rounded == -0.0 else rounded


def effect_rows(effects: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for attr in sorted(effects):
        effect = effects[attr]
        if isinstance(effect, (int, float)) and not isinstance(effect, bool):
            rows.append({"attribute": attr, "operation": "add", "value": float(effect)})
        else:
            operation, value = next(iter(effect.items()))
            rows.append(
                {
                    "attribute": attr,
                    "operation": operation,
                    "value": float(value),
                }
            )
    return rows


def constraint_rows(
    constraints: Mapping[str, Mapping[str, Any]], *, source: str
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for attr in sorted(constraints):
        for operator in ("min", "max", "eq", "in", "not_in"):
            if operator not in constraints[attr]:
                continue
            rows.append(
                {
                    "source": source,
                    "attribute": attr,
                    "operator": operator,
                    "value": constraints[attr][operator],
                }
            )
    return rows


def evaluate_constraints(
    values: Mapping[str, Any],
    constraints: Mapping[str, Mapping[str, Any]],
    *,
    source: str,
    missing_value: Any = None,
) -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    passed_all = True
    for attr in sorted(constraints):
        spec = constraints[attr]
        actual = values.get(attr)
        comparable = actual if actual is not None else missing_value
        for operator in ("min", "max", "eq", "in", "not_in"):
            if operator not in spec:
                continue
            expected = spec[operator]
            passed = False
            if comparable is not None:
                try:
                    if operator == "min":
                        passed = float(comparable) >= float(expected)
                    elif operator == "max":
                        passed = float(comparable) <= float(expected)
                    elif operator == "eq":
                        if isinstance(expected, str):
                            passed = str(comparable) == expected
                        else:
                            passed = math.isclose(
                                float(comparable),
                                float(expected),
                                rel_tol=1e-9,
                                abs_tol=1e-9,
                            )
                    elif operator == "in":
                        passed = comparable in expected
                    elif operator == "not_in":
                        passed = comparable not in expected
                except (TypeError, ValueError):
                    passed = False
            checks.append(
                {
                    "source": source,
                    "attribute": attr,
                    "operator": operator,
                    "expected": expected,
                    "actual": actual,
                    "passed": passed,
                }
            )
            passed_all = passed_all and passed
    return passed_all, checks


def apply_effect(current: dict[str, float], attr: str, effect: Any) -> None:
    if isinstance(effect, (int, float)) and not isinstance(effect, bool):
        current[attr] = current.get(attr, 0.0) + float(effect)
        return
    operation, operand = next(iter(effect.items()))
    operand = float(operand)
    if operation == "set":
        current[attr] = operand
    elif operation == "mul":
        current[attr] = current.get(attr, 0.0) * operand
    else:
        current[attr] = current.get(attr, 0.0) + operand


def apply_effects(
    current: Mapping[str, float], effects: Mapping[str, Any]
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    result = {key: round_number(value) for key, value in current.items()}
    ledger: list[dict[str, Any]] = []
    for row in effect_rows(effects):
        attr = row["attribute"]
        before = result.get(attr)
        apply_effect(result, attr, effects[attr])
        after = round_number(result[attr])
        result[attr] = after
        ledger.append(
            {
                **row,
                "before": before,
                "after": after,
            }
        )
    return result, ledger


def aggregate_sources(
    sources: Iterable[dict[str, Any]],
    aggregation: Mapping[str, str] | None = None,
) -> dict[str, float]:
    """Aggregate source attribute dictionaries by declared quantity weight.

    Each source has ``attributes``, ``quantity`` and ``duration``. Non-duration
    attributes default to a quantity-weighted mean. Duration defaults to a sum.
    """
    aggregation = aggregation or {}
    source_list = list(sources)
    attr_values: dict[str, list[tuple[float, float]]] = {}
    duration_values: list[tuple[float, float]] = []
    for source in source_list:
        quantity = float(source.get("quantity", 1))
        duration = float(source.get("duration", 0.0))
        duration_values.append((duration, quantity))
        for attr, value in source.get("attributes", {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                attr_values.setdefault(attr, []).append((float(value), quantity))

    result: dict[str, float] = {}
    for attr, weighted_values in sorted(attr_values.items()):
        method = aggregation.get(attr, "mean")
        values = [value for value, _weight in weighted_values]
        if method == "sum":
            value = sum(value * weight for value, weight in weighted_values)
        elif method == "max":
            value = max(values)
        elif method == "min":
            value = min(values)
        else:
            total_weight = sum(weight for _value, weight in weighted_values)
            value = (
                sum(value * weight for value, weight in weighted_values)
                / total_weight
                if total_weight
                else 0.0
            )
        result[attr] = round_number(value)

    duration_method = aggregation.get("duration", "sum")
    if duration_values:
        durations = [value for value, _weight in duration_values]
        if duration_method == "mean":
            total_weight = sum(weight for _value, weight in duration_values)
            duration = (
                sum(value * weight for value, weight in duration_values) / total_weight
                if total_weight
                else 0.0
            )
        elif duration_method == "max":
            duration = max(durations)
        elif duration_method == "min":
            duration = min(durations)
        else:
            duration = sum(value * weight for value, weight in duration_values)
        result["duration"] = round_number(duration)
    return result


def deficit_for_constraint(actual: Any, constraint: Mapping[str, Any]) -> float:
    if not isinstance(actual, (int, float)) or isinstance(actual, bool):
        actual_value = 0.0
    else:
        actual_value = float(actual)
    deficit = 0.0
    if "min" in constraint:
        deficit += max(0.0, float(constraint["min"]) - actual_value)
    if "max" in constraint:
        deficit += max(0.0, actual_value - float(constraint["max"]))
    if "eq" in constraint and not isinstance(constraint["eq"], str):
        deficit += abs(actual_value - float(constraint["eq"]))
    return round_number(deficit)
