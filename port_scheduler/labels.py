from __future__ import annotations

from typing import Any


class LabelSelectorError(ValueError):
    def __init__(self, path: str, message: str, code: str) -> None:
        super().__init__(message)
        self.path = path
        self.code = code


def validate_label_selector(selector: Any, path: str) -> dict[str, Any]:
    if not isinstance(selector, dict):
        raise LabelSelectorError(path, "labelSelector must be an object", "invalid_type")

    normalized: dict[str, Any] = {}
    unknown = sorted(set(selector) - {"matchLabels", "matchExpressions"})
    if unknown:
        raise LabelSelectorError(
            path,
            f"unsupported labelSelector fields: {', '.join(unknown)}",
            "unknown_field",
        )

    match_labels = selector.get("matchLabels", {})
    if not isinstance(match_labels, dict):
        raise LabelSelectorError(
            f"{path}.matchLabels",
            "matchLabels must be an object mapping label keys to string values",
            "invalid_type",
        )
    clean_labels: dict[str, str] = {}
    for key, value in sorted(match_labels.items()):
        if not isinstance(key, str) or not key:
            raise LabelSelectorError(
                f"{path}.matchLabels",
                "matchLabels keys must be non-empty strings",
                "invalid_key",
            )
        if not isinstance(value, str):
            raise LabelSelectorError(
                f"{path}.matchLabels.{key}",
                "matchLabels values must be strings",
                "invalid_type",
            )
        clean_labels[key] = value
    normalized["matchLabels"] = clean_labels

    expressions = selector.get("matchExpressions", [])
    if not isinstance(expressions, list):
        raise LabelSelectorError(
            f"{path}.matchExpressions",
            "matchExpressions must be an array",
            "invalid_type",
        )
    clean_expressions: list[dict[str, Any]] = []
    for index, expression in enumerate(expressions):
        expression_path = f"{path}.matchExpressions[{index}]"
        if not isinstance(expression, dict):
            raise LabelSelectorError(
                expression_path, "matchExpression must be an object", "invalid_type"
            )
        key = expression.get("key")
        operator = expression.get("operator")
        values = expression.get("values", [])
        if not isinstance(key, str) or not key:
            raise LabelSelectorError(
                f"{expression_path}.key",
                "key must be a non-empty string",
                "invalid_key",
            )
        if operator not in {"In", "NotIn", "Exists", "DoesNotExist"}:
            raise LabelSelectorError(
                f"{expression_path}.operator",
                "operator must be one of In, NotIn, Exists, DoesNotExist",
                "invalid_enum",
            )
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            raise LabelSelectorError(
                f"{expression_path}.values",
                "values must be an array of strings",
                "invalid_type",
            )
        if operator in {"In", "NotIn"} and not values:
            raise LabelSelectorError(
                f"{expression_path}.values",
                f"{operator} requires at least one value",
                "empty_values",
            )
        if operator in {"Exists", "DoesNotExist"} and values:
            raise LabelSelectorError(
                f"{expression_path}.values",
                f"{operator} does not accept values",
                "unexpected_values",
            )
        clean_expressions.append(
            {"key": key, "operator": operator, "values": sorted(values)}
        )
    normalized["matchExpressions"] = clean_expressions
    return normalized


def selector_matches(selector: dict[str, Any], labels: dict[str, Any]) -> bool:
    for key, expected in selector.get("matchLabels", {}).items():
        if labels.get(key) != expected:
            return False
    for expression in selector.get("matchExpressions", []):
        key = expression["key"]
        operator = expression["operator"]
        values = expression.get("values", [])
        present = key in labels
        if operator == "In" and (not present or labels[key] not in values):
            return False
        if operator == "NotIn" and present and labels[key] in values:
            return False
        if operator == "Exists" and not present:
            return False
        if operator == "DoesNotExist" and present:
            return False
    return True


def selector_is_empty(selector: dict[str, Any]) -> bool:
    return not selector.get("matchLabels") and not selector.get("matchExpressions")
