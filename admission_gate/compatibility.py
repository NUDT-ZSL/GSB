from __future__ import annotations

from collections import defaultdict
import re
from typing import Any, Iterable

from .policy import CompatibilityPolicy
from .util import canonical_json, sorted_values, type_set


def build_compatibility_matrix(
    provider: dict[str, Any],
    consumers: list[dict[str, Any]],
    policy: CompatibilityPolicy,
) -> list[dict[str, Any]]:
    provider_operations = {
        operation["key"]: operation for operation in provider.get("operations", [])
    }
    provider_by_shape: dict[str, dict[str, Any]] = {}
    for operation in provider.get("operations", []):
        provider_by_shape.setdefault(
            operation_shape_key(operation["method"], operation["path"]),
            operation,
        )
    rows: list[dict[str, Any]] = []
    for consumer in consumers:
        for consumer_operation in consumer.get("operations", []):
            provider_operation = provider_operations.get(consumer_operation["key"])
            if provider_operation is None:
                provider_operation = provider_by_shape.get(
                    operation_shape_key(
                        consumer_operation["method"],
                        consumer_operation["path"],
                    )
                )
            if provider_operation is None:
                rows.extend(
                    _missing_operation_rows(
                        consumer,
                        consumer_operation,
                        policy,
                    )
                )
                continue
            rows.extend(
                _compare_operation(
                    consumer,
                    consumer_operation,
                    provider_operation,
                    policy,
                )
            )
    rows.sort(
        key=lambda row: (
            row["consumer"],
            row["operation"],
            row["location"],
            row["field_path"],
            row["raw_consumer_path"],
            row["raw_provider_path"],
        )
    )
    return rows


def operation_path_shape(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", "{}", path)


def operation_shape_key(method: str, path: str) -> str:
    return f"{method.upper()} {operation_path_shape(path)}"


def _missing_operation_rows(
    consumer: dict[str, Any],
    operation: dict[str, Any],
    policy: CompatibilityPolicy,
) -> list[dict[str, Any]]:
    fields = operation.get("fields", [])
    if not fields:
        fields = [
            {
                "location": "operation",
                "logical_path": "",
                "raw_path": "",
                "source": operation.get("source", {}),
            }
        ]
    rows = []
    for field in fields:
        issue = _issue(
            "operation_missing",
            "operation_missing",
            policy,
            "operation",
            message=(
                "consumer expects an operation that is not present in the current "
                "provider OpenAPI document"
            ),
            expected=operation.get("key"),
            actual=None,
        )
        row = _aggregate_row(
            consumer,
            operation["key"],
            "operation",
            field.get("logical_path", ""),
            field.get("raw_path", ""),
            "",
            field.get("source", {}),
            None,
            [issue],
            policy,
            cause="consumer_expectation_mismatch",
        )
        rows.append(row)
    return rows


def _compare_operation(
    consumer: dict[str, Any],
    consumer_operation: dict[str, Any],
    provider_operation: dict[str, Any],
    policy: CompatibilityPolicy,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    consumer_index = _field_index(consumer_operation.get("fields", []))
    provider_index = _field_index(provider_operation.get("fields", []))

    consumer_statuses = set(consumer_operation.get("responses", {}))
    provider_statuses = set(provider_operation.get("responses", {}))
    for status in sorted(consumer_statuses - provider_statuses):
        if provider_statuses:
            issue = _issue(
                "response_missing",
                "response_missing",
                policy,
                f"response.{status}",
                message=(
                    f"consumer expects response status {status}, but the provider "
                    "does not declare it"
                ),
                expected=status,
                actual=sorted(provider_statuses),
            )
            row = _aggregate_row(
                consumer,
                consumer_operation["key"],
                f"response.{status}.body",
                "",
                "",
                "",
                consumer_operation.get("source", {}),
                None,
                [issue],
                policy,
                cause="provider_change_direct",
            )
            rows.append(row)

    all_keys = sorted(set(consumer_index) | set(provider_index))
    for location, logical_path in all_keys:
        consumer_fields = consumer_index.get((location, logical_path), [])
        provider_fields = provider_index.get((location, logical_path), [])
        if consumer_fields and provider_fields:
            consumer_field = _preferred_consumer_field(consumer_fields)
            provider_field = _preferred_provider_field(provider_fields, consumer_field)
            issues = _compare_field(
                consumer_field,
                provider_field,
                policy,
                {
                    str(field.get("raw_path", ""))
                    for field in provider_fields
                },
            )
            rows.append(
                _aggregate_row(
                    consumer,
                    consumer_operation["key"],
                    location,
                    logical_path,
                    consumer_field.get("raw_path", ""),
                    provider_field.get("raw_path", ""),
                    consumer_field.get("source", {}),
                    provider_field.get("source", {}),
                    issues,
                    policy,
                    cause="provider_change_direct" if issues else "none",
                )
            )
            continue

        if consumer_fields and not provider_fields:
            for consumer_field in consumer_fields:
                issue = _issue(
                    "field_missing",
                    "field_missing",
                    policy,
                    location,
                    message=(
                        "consumer expects a field that is not represented by the "
                        "current provider contract"
                    ),
                    expected={
                        "raw_path": consumer_field.get("raw_path"),
                        "schema": consumer_field.get("schema"),
                    },
                    actual=None,
                )
                rows.append(
                    _aggregate_row(
                        consumer,
                        consumer_operation["key"],
                        location,
                        logical_path,
                        consumer_field.get("raw_path", ""),
                        "",
                        consumer_field.get("source", {}),
                        None,
                        [issue],
                        policy,
                        cause=(
                            "provider_change_direct"
                            if consumer_field.get("source", {}).get("mapping_rule")
                            else "consumer_expectation_mismatch"
                        ),
                    )
                )
            continue

        for provider_field in provider_fields:
            issues = _provider_only_issues(provider_field, location, policy)
            rows.append(
                _aggregate_row(
                    consumer,
                    consumer_operation["key"],
                    location,
                    logical_path,
                    "",
                    provider_field.get("raw_path", ""),
                    None,
                    provider_field.get("source", {}),
                    issues,
                    policy,
                    cause=(
                        "provider_change_direct"
                        if any(policy.severity(issue["level"]) > 0 for issue in issues)
                        else "none"
                    ),
                )
            )
    return rows


def _provider_only_issues(
    provider_field: dict[str, Any],
    location: str,
    policy: CompatibilityPolicy,
) -> list[dict[str, Any]]:
    required = bool(provider_field.get("required", False))
    if required and location.startswith("request."):
        return [
            _issue(
                "required_added",
                "required_added",
                policy,
                location,
                message=(
                    "provider adds a required request field that the consumer "
                    "contract does not declare"
                ),
                expected=None,
                actual=provider_field.get("raw_path"),
            )
        ]
    return [
        _issue(
            "provider_field_added",
            "provider_field_added",
            policy,
            location,
            message="provider declares an additional field",
            expected=None,
            actual=provider_field.get("raw_path"),
        )
    ]


def _field_index(
    fields: Iterable[dict[str, Any]],
) -> dict[tuple[str, str], list[dict[str, Any]]]:
    index: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for field in fields:
        index[(field["location"], field["logical_path"])].append(field)
    for key in index:
        index[key].sort(
            key=lambda field: (
                field.get("source", {}).get("file", ""),
                field.get("source", {}).get("pointer", ""),
                field.get("raw_path", ""),
            )
        )
    return index


def _preferred_consumer_field(fields: list[dict[str, Any]]) -> dict[str, Any]:
    return fields[0]


def _preferred_provider_field(
    fields: list[dict[str, Any]],
    consumer_field: dict[str, Any],
) -> dict[str, Any]:
    consumer_raw = consumer_field.get("raw_path")
    for field in fields:
        if field.get("raw_path") == consumer_raw:
            return field
    for field in fields:
        if field.get("raw_name") == consumer_field.get("raw_name"):
            return field
    return fields[0]


def _compare_field(
    consumer_field: dict[str, Any],
    provider_field: dict[str, Any],
    policy: CompatibilityPolicy,
    provider_raw_paths: set[str],
) -> list[dict[str, Any]]:
    consumer_schema = consumer_field.get("schema", {})
    provider_schema = provider_field.get("schema", {})
    location = consumer_field.get("location", provider_field.get("location", ""))
    issues: list[dict[str, Any]] = []

    consumer_raw_path = str(consumer_field.get("raw_path", ""))
    provider_raw_path = str(provider_field.get("raw_path", ""))
    if (
        consumer_raw_path != provider_raw_path
        and not _has_raw_alias(
            consumer_raw_path,
            provider_raw_paths,
            location,
        )
    ):
        issues.append(
            _issue(
                "field_renamed",
                "field_renamed",
                policy,
                location,
                message=(
                    "the logical field is aligned by mapping, but the consumer's "
                    "raw field name is absent from the current provider contract"
                ),
                expected=consumer_raw_path,
                actual=provider_raw_path,
            )
        )

    consumer_types = type_set(consumer_schema)
    provider_types = type_set(provider_schema)
    consumer_nullable = "null" in consumer_types or bool(
        consumer_schema.get("nullable")
    )
    provider_nullable = "null" in provider_types or bool(
        provider_schema.get("nullable")
    )
    consumer_base = consumer_types - {"null"}
    provider_base = provider_types - {"null"}
    if consumer_base or provider_base:
        relation = _type_relation(consumer_base, provider_base)
        if relation == "widened":
            issues.append(
                _issue(
                    "type_widened",
                    "type_widened",
                    policy,
                    location,
                    message="provider type range is wider than the consumer expectation",
                    expected=sorted(consumer_base),
                    actual=sorted(provider_base),
                )
            )
        elif relation == "narrowed":
            issues.append(
                _issue(
                    "type_narrowed",
                    "type_narrowed",
                    policy,
                    location,
                    message="provider type range is narrower than the consumer expectation",
                    expected=sorted(consumer_base),
                    actual=sorted(provider_base),
                )
            )
        elif relation == "changed":
            issues.append(
                _issue(
                    "type_changed",
                    "type_changed",
                    policy,
                    location,
                    message="provider type is incompatible with the consumer expectation",
                    expected=sorted(consumer_base),
                    actual=sorted(provider_base),
                )
            )

    if consumer_nullable != provider_nullable:
        issue_type = "nullable_added" if provider_nullable else "nullable_removed"
        issues.append(
            _issue(
                issue_type,
                issue_type,
                policy,
                location,
                message=(
                    "provider allows null but the consumer expectation is non-null"
                    if provider_nullable
                    else "provider disallows null but the consumer expectation allows it"
                ),
                expected=consumer_nullable,
                actual=provider_nullable,
            )
        )

    consumer_enum = consumer_schema.get("enum")
    provider_enum = provider_schema.get("enum")
    if consumer_enum is not None and provider_enum is not None:
        consumer_values = {canonical_json(value): value for value in consumer_enum}
        provider_values = {canonical_json(value): value for value in provider_enum}
        removed = [
            consumer_values[key]
            for key in sorted(set(consumer_values) - set(provider_values))
        ]
        added = [
            provider_values[key]
            for key in sorted(set(provider_values) - set(consumer_values))
        ]
        if removed:
            issues.append(
                _issue(
                    "enum_removed",
                    "enum_removed",
                    policy,
                    location,
                    message="provider removed enum values expected by the consumer",
                    expected=sorted_values(consumer_enum),
                    actual=sorted_values(provider_enum),
                    values_removed=sorted_values(removed),
                )
            )
        if added:
            issues.append(
                _issue(
                    "enum_added",
                    "enum_added",
                    policy,
                    location,
                    message="provider added enum values not declared by the consumer",
                    expected=sorted_values(consumer_enum),
                    actual=sorted_values(provider_enum),
                    values_added=sorted_values(added),
                )
            )
    elif consumer_enum is not None and provider_enum is None:
        issues.append(
            _issue(
                "enum_restriction_removed",
                "enum_restriction_removed",
                policy,
                location,
                message="provider no longer constrains this field to the consumer enum",
                expected=sorted_values(consumer_enum),
                actual=None,
            )
        )
    elif consumer_enum is None and provider_enum is not None:
        issues.append(
            _issue(
                "enum_restriction_added",
                "enum_restriction_added",
                policy,
                location,
                message="provider adds an enum restriction not declared by the consumer",
                expected=None,
                actual=sorted_values(provider_enum),
            )
        )

    consumer_required = bool(consumer_field.get("required", False))
    provider_required = bool(provider_field.get("required", False))
    if consumer_required != provider_required:
        issue_type = "required_added" if provider_required else "required_removed"
        issues.append(
            _issue(
                issue_type,
                issue_type,
                policy,
                location,
                message=(
                    "provider requires the field while the consumer treats it as optional"
                    if provider_required
                    else "provider makes the field optional while the consumer requires it"
                ),
                expected=consumer_required,
                actual=provider_required,
            )
        )

    consumer_has_default = "default" in consumer_schema
    provider_has_default = "default" in provider_schema
    if consumer_has_default != provider_has_default or (
        consumer_has_default
        and canonical_json(consumer_schema.get("default"))
        != canonical_json(provider_schema.get("default"))
    ):
        issues.append(
            _issue(
                "default_changed",
                "default_changed",
                policy,
                location,
                message="provider default value differs from the consumer expectation",
                expected=consumer_schema.get("default"),
                actual=provider_schema.get("default"),
            )
        )
    return issues


def _type_relation(consumer_types: set[str], provider_types: set[str]) -> str:
    if not consumer_types and not provider_types:
        return "same"
    if not provider_types:
        return "widened"
    if not consumer_types:
        return "narrowed"
    consumer_subset = _is_subset(consumer_types, provider_types)
    provider_subset = _is_subset(provider_types, consumer_types)
    if consumer_subset and provider_subset:
        return "same"
    if consumer_subset:
        return "widened"
    if provider_subset:
        return "narrowed"
    return "changed"


def _is_subset(left: set[str], right: set[str]) -> bool:
    for item in left:
        if item in right:
            continue
        if item == "integer" and "number" in right:
            continue
        return False
    return True


def _has_raw_alias(
    consumer_raw_path: str,
    provider_raw_paths: set[str],
    location: str,
) -> bool:
    if location in {"request.header", "response.header"} or location.endswith(".header"):
        target = consumer_raw_path.lower()
        return any(path.lower() == target for path in provider_raw_paths)
    return consumer_raw_path in provider_raw_paths


def _issue(
    issue_type: str,
    level_key: str,
    policy: CompatibilityPolicy,
    location: str,
    *,
    message: str,
    expected: Any,
    actual: Any,
    **extra: Any,
) -> dict[str, Any]:
    level = policy.level_for_issue(level_key, location)
    issue = {
        "actual": actual,
        "expected": expected,
        "level": level,
        "message": message,
        "priority": policy.priority_for_issue(level_key),
        "type": issue_type,
    }
    issue.update(extra)
    return issue


def _aggregate_row(
    consumer: dict[str, Any],
    operation: str,
    location: str,
    logical_path: str,
    raw_consumer_path: str,
    raw_provider_path: str,
    consumer_source: dict[str, Any] | None,
    provider_source: dict[str, Any] | None,
    issues: list[dict[str, Any]],
    policy: CompatibilityPolicy,
    *,
    cause: str,
) -> dict[str, Any]:
    ordered = sorted(
        issues,
        key=lambda issue: (
            -int(issue.get("priority", 0)),
            -policy.severity(str(issue.get("level", "compatible"))),
            str(issue.get("type", "")),
        ),
    )
    blocking_candidates = [
        issue
        for issue in ordered
        if policy.severity(str(issue.get("level", "compatible"))) > 0
    ]
    selected = (
        blocking_candidates[0]
        if blocking_candidates
        else ordered[0]
        if ordered
        else None
    )
    level = selected["level"] if selected else "compatible"
    priority = int(selected.get("priority", 0)) if selected else 0
    decision = policy.decide(
        consumer.get("tier", "standard"),
        level,
        operation=operation,
        field_path=logical_path,
    )
    return {
        "cause": cause,
        "compatibility_level": level,
        "compatibility_priority": priority,
        "consumer": consumer["id"],
        "consumer_source": consumer_source or {},
        "consumer_tier": consumer.get("tier", "standard"),
        "decision": decision.to_dict(),
        "field_path": logical_path,
        "issues": ordered,
        "location": location,
        "merge_basis": "policy_priority",
        "operation": operation,
        "provider_source": provider_source or {},
        "raw_consumer_path": raw_consumer_path,
        "raw_provider_path": raw_provider_path,
        "selected_issue": selected.get("type") if selected else None,
        "selected_issue_level": selected.get("level") if selected else None,
    }
