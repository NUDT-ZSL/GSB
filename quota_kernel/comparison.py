from __future__ import annotations

from typing import Any

from .jsonio import canonical_json


def first_json_difference(
    expected: Any,
    actual: Any,
    path: str = "$",
) -> dict[str, Any] | None:
    expected_type = type(expected)
    actual_type = type(actual)
    if expected_type is not actual_type:
        return {
            "path": path,
            "expected": expected,
            "actual": actual,
            "reason": "type_mismatch",
        }
    if isinstance(expected, dict):
        expected_key_set = set(expected)
        actual_key_set = set(actual)
        if expected_key_set != actual_key_set:
            return {
                "path": path,
                "missing_keys": sorted(expected_key_set - actual_key_set),
                "unexpected_keys": sorted(actual_key_set - expected_key_set),
                "reason": "key_set_mismatch",
            }
        for key in sorted(expected):
            difference = first_json_difference(
                expected[key],
                actual[key],
                f"{path}.{key}",
            )
            if difference is not None:
                return difference
        return None
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return {
                "path": path,
                "expected_length": len(expected),
                "actual_length": len(actual),
                "reason": "list_length_mismatch",
            }
        for index, (expected_item, actual_item) in enumerate(
            zip(expected, actual)
        ):
            difference = first_json_difference(
                expected_item,
                actual_item,
                f"{path}[{index}]",
            )
            if difference is not None:
                return difference
        return None
    if expected != actual:
        return {
            "path": path,
            "expected": expected,
            "actual": actual,
            "reason": "value_mismatch",
        }
    return None


def first_record_difference(
    category: str,
    expected: list[dict[str, Any]],
    actual: list[dict[str, Any]],
) -> dict[str, Any] | None:
    limit = min(len(expected), len(actual))
    for index in range(limit):
        if canonical_json(expected[index]) == canonical_json(actual[index]):
            continue
        record = expected[index]
        difference = first_json_difference(
            expected[index],
            actual[index],
            f"$.{category}[{index}]",
        )
        return {
            "category": category,
            "record_index": index,
            "tenant_id": (
                record.get("tenant_id")
                or record.get("borrower_id")
                or record.get("lender_id")
            ),
            "event_seq": (
                record.get("event_seq")
                or record.get("grant_event_seq")
                or record.get("last_event_seq")
            ),
            "difference": difference,
        }
    if len(expected) != len(actual):
        longer = expected if len(expected) > limit else actual
        record = longer[limit]
        return {
            "category": category,
            "record_index": limit,
            "tenant_id": (
                record.get("tenant_id")
                or record.get("borrower_id")
                or record.get("lender_id")
            ),
            "event_seq": (
                record.get("event_seq")
                or record.get("grant_event_seq")
                or record.get("last_event_seq")
            ),
            "difference": {
                "path": f"$.{category}",
                "expected_length": len(expected),
                "actual_length": len(actual),
                "reason": "list_length_mismatch",
            },
        }
    return None
