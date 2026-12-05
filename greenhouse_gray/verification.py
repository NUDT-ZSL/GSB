"""Compare kernel output with generator-embedded deterministic truth."""

from __future__ import annotations

from typing import Any

from .hashing import independent_routing_bucket


def compare_expected(result: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    mismatches: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    actual_by_id = {
        adjudication["message"]["message_id"]: adjudication
        for adjudication in result.get("adjudications", [])
    }
    expected_messages = expected.get("messages", [])

    for expected_message in expected_messages:
        message_id = expected_message["message_id"]
        actual = actual_by_id.get(message_id)
        if actual is None:
            mismatches.append(
                {"message_id": message_id, "code": "ACTUAL_MESSAGE_MISSING", "expected": expected_message}
            )
            checks.append({"message_id": message_id, "passed": False, "check": "message_present"})
            continue

        routing = actual["routing"]
        mirror = actual["mirror"]
        independent_bucket = independent_routing_bucket(
            expected_message["terminal_id"], expected_message["config_digest"]
        )
        field_checks = [
            ("routing_bucket", routing.get("routing_bucket"), expected_message.get("routing_bucket")),
            ("independent_hash_bucket", independent_bucket, expected_message.get("routing_bucket")),
            ("rule_id", routing.get("rule_id"), expected_message.get("rule_id")),
            ("target_service_id", routing.get("target_service_id"), expected_message.get("target_service_id")),
            ("route_decision", routing.get("route_decision"), expected_message.get("route_decision")),
            ("mirror_selected", mirror.get("mirror_selected"), expected_message.get("mirror_selected")),
            ("mirror_rule_id", mirror.get("mirror_rule_id"), expected_message.get("mirror_rule_id")),
            ("mirror_sample", mirror.get("mirror_sample"), expected_message.get("mirror_sample")),
            ("batch_no", result_batch_for_message(result, message_id), expected_message.get("batch_no")),
        ]
        message_passed = True
        for field, actual_value, expected_value in field_checks:
            passed = actual_value == expected_value
            checks.append({"message_id": message_id, "field": field, "passed": passed, "actual": actual_value, "expected": expected_value})
            if not passed:
                message_passed = False
                mismatches.append(
                    {
                        "message_id": message_id,
                        "code": "FIELD_MISMATCH",
                        "field": field,
                        "actual": actual_value,
                        "expected": expected_value,
                    }
                )
        if not message_passed:
            continue

    expected_batches = expected.get("batches", [])
    actual_batches = result.get("batches", [])
    if len(expected_batches) != len(actual_batches):
        mismatches.append(
            {
                "code": "BATCH_COUNT_MISMATCH",
                "actual": len(actual_batches),
                "expected": len(expected_batches),
            }
        )

    for expected_batch, actual_batch in zip(expected_batches, actual_batches):
        batch_no = expected_batch["batch_no"]
        batch_fields = [
            ("batch_no", actual_batch.get("batch_no"), expected_batch.get("batch_no")),
            ("message_ids", actual_batch.get("message_ids"), expected_batch.get("message_ids")),
            ("message_count", actual_batch.get("message_count"), expected_batch.get("message_count")),
            ("first_logical_time", actual_batch.get("first_logical_time"), expected_batch.get("first_logical_time")),
            ("last_logical_time", actual_batch.get("last_logical_time"), expected_batch.get("last_logical_time")),
        ]
        for field, actual_value, expected_value in batch_fields:
            passed = actual_value == expected_value
            checks.append({"batch_no": batch_no, "field": field, "passed": passed})
            if not passed:
                mismatches.append(
                    {
                        "batch_no": batch_no,
                        "code": "BATCH_FIELD_MISMATCH",
                        "field": field,
                        "actual": actual_value,
                        "expected": expected_value,
                    }
                )

    hash_check_failures = [
        check for check in checks if check.get("field") == "independent_hash_bucket" and not check["passed"]
    ]
    return {
        "passed": not mismatches,
        "checked_message_count": len(expected_messages),
        "checked_batch_count": len(expected_batches),
        "hash_check_failure_count": len(hash_check_failures),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:200],
        "check_count": len(checks),
    }


def result_batch_for_message(result: dict[str, Any], message_id: str) -> int | None:
    for batch in result.get("batches", []):
        if message_id in batch["message_ids"]:
            return batch["batch_no"]
    return None
