#!/usr/bin/env python3
"""Independent consistency check for an admission gate evidence file."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", help="evidence JSON file")
    args = parser.parse_args()
    try:
        evidence = json.loads(Path(args.evidence).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot read evidence: {exc}", file=sys.stderr)
        return 2

    errors: list[str] = []
    gate = evidence.get("gate", {})
    if gate.get("conclusion") == "passed" and gate.get("release_allowed") is not True:
        errors.append("passed conclusion must set release_allowed=true")
    if gate.get("conclusion") in {"blocked", "error"} and gate.get("release_allowed") is not False:
        errors.append("blocked/error conclusion must set release_allowed=false")
    if evidence.get("parse", {}).get("ok") is False and gate.get("conclusion") == "passed":
        errors.append("parse errors cannot produce a passed conclusion")

    items = evidence.get("affected_items", [])
    if not isinstance(items, list):
        errors.append("affected_items must be a list")
        items = []
    seen_ids: set[str] = set()
    expected_consumers: dict[str, set[str]] = {}
    blocks = 0
    for item in items:
        if not isinstance(item, dict):
            errors.append("affected item must be an object")
            continue
        for key in (
            "consumer",
            "operation",
            "location",
            "field_path",
            "compatibility_level",
            "decision",
            "reason_code",
        ):
            if key not in item:
                errors.append(f"affected item missing {key}: {item.get('id')}")
        item_id = str(item.get("id", ""))
        if item_id in seen_ids:
            errors.append(f"duplicate affected item id: {item_id}")
        seen_ids.add(item_id)
        if item.get("decision") == "block":
            blocks += 1
        if item.get("decision") == "exempt" and not item.get("reason_code"):
            errors.append(f"exempt item without reason_code: {item_id}")
        consumer = str(item.get("consumer", ""))
        expected_consumers.setdefault(consumer, set()).add(str(item.get("operation", "")))

    listed_consumers = evidence.get("affected_consumers", [])
    if not isinstance(listed_consumers, list):
        errors.append("affected_consumers must be a list")
        listed_consumers = []
    actual_consumers = {str(item.get("consumer", "")) for item in listed_consumers}
    if actual_consumers != set(expected_consumers):
        errors.append(
            "affected consumer set differs: "
            f"listed={sorted(actual_consumers)} derived={sorted(expected_consumers)}"
        )
    for summary in listed_consumers:
        consumer = str(summary.get("consumer", ""))
        expected_operations = sorted(expected_consumers.get(consumer, set()))
        if sorted(summary.get("operations", [])) != expected_operations:
            errors.append(f"operation set mismatch for consumer {consumer}")
        if int(summary.get("item_count", -1)) != len(
            [item for item in items if item.get("consumer") == consumer]
        ):
            errors.append(f"item_count mismatch for consumer {consumer}")
        if bool(summary.get("blocked")) != any(
            item.get("consumer") == consumer and item.get("decision") == "block"
            for item in items
        ):
            errors.append(f"blocked flag mismatch for consumer {consumer}")

    matrix_rows = evidence.get("compatibility_matrix", [])
    if not isinstance(matrix_rows, list):
        errors.append("compatibility_matrix must be a list")
        matrix_rows = []
    policy_levels = evidence.get("policy", {}).get("levels", {})
    item_keys = {
        (
            item.get("consumer"),
            item.get("operation"),
            item.get("location"),
            item.get("field_path"),
        )
        for item in items
    }
    for row in matrix_rows:
        if not isinstance(row, dict):
            continue
        severity = int(policy_levels.get(str(row.get("compatibility_level")), 0))
        if severity <= 0:
            continue
        key = (
            row.get("consumer"),
            row.get("operation"),
            row.get("location"),
            row.get("field_path"),
        )
        if key not in item_keys:
            errors.append(
                "incompatible matrix row missing from affected list: "
                + " | ".join(str(part) for part in key)
            )

    tests = evidence.get("contract_tests", {})
    for result in tests.get("results", []):
        if not result.get("passed"):
            for failure in result.get("failures", []):
                if "field_path" not in failure:
                    errors.append(
                        f"failed sample {result.get('sample_id')} lacks field_path"
                    )

    if blocks and gate.get("release_allowed") is not False:
        errors.append("blocking affected item exists but release_allowed is not false")

    if errors:
        print("FAIL")
        for error in errors:
            print(f"- {error}")
        return 1
    print(
        "OK: affected list is complete; "
        f"{len(items)} affected item(s), {len(actual_consumers)} consumer(s), "
        f"{tests.get('total', 0)} contract sample(s)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
