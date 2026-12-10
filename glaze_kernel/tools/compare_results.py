#!/usr/bin/env python3
"""Compare two glaze canonical JSON results and count affected batches."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def first_diffs(expected: Any, actual: Any, path: str = "$", limit: int = 40) -> list[str]:
    diffs: list[str] = []
    if len(diffs) >= limit:
        return diffs
    if type(expected) is not type(actual):
        if isinstance(expected, int) and isinstance(actual, int):
            pass
        else:
            diffs.append(f"{path}: type {type(expected).__name__} != {type(actual).__name__}")
            return diffs
    if isinstance(expected, dict):
        for key in expected.keys() | actual.keys():
            if key not in expected:
                diffs.append(f"{path}.{key}: unexpected actual key")
            elif key not in actual:
                diffs.append(f"{path}.{key}: missing actual key")
            else:
                diffs.extend(first_diffs(expected[key], actual[key], f"{path}.{key}", limit))
            if len(diffs) >= limit:
                break
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            diffs.append(f"{path}: list length {len(expected)} != {len(actual)}")
        for index, (left, right) in enumerate(zip(expected, actual)):
            diffs.extend(first_diffs(left, right, f"{path}[{index}]", limit))
            if len(diffs) >= limit:
                break
    elif expected != actual:
        expected_text = json.dumps(expected, ensure_ascii=False)
        actual_text = json.dumps(actual, ensure_ascii=False)
        if len(expected_text) > 160:
            expected_text = expected_text[:157] + "..."
        if len(actual_text) > 160:
            actual_text = actual_text[:157] + "..."
        diffs.append(f"{path}: expected {expected_text} actual {actual_text}")
    return diffs


def compare(expected: dict[str, Any], actual: dict[str, Any], semantic_only: bool) -> dict[str, Any]:
    report: dict[str, Any] = {
        "batch_difference_count": 0,
        "group_difference_count": 0,
        "conflict_difference_count": 0,
        "summary_matches": False,
        "differences": [],
    }

    expected_batches = {batch["batch_id"]: batch for batch in expected.get("batches", [])}
    actual_batches = {batch["batch_id"]: batch for batch in actual.get("batches", [])}
    affected_batches: set[int] = set()
    for batch_id, expected_batch in expected_batches.items():
        actual_batch = actual_batches.get(batch_id)
        if actual_batch is None or expected_batch != actual_batch:
            affected_batches.add(batch_id)
            if actual_batch is not None:
                report["differences"].extend(
                    first_diffs(expected_batch, actual_batch, f"$.batches[{batch_id}]")
                )
    for batch_id in actual_batches.keys() - expected_batches.keys():
        affected_batches.add(batch_id)
        report["differences"].append(f"$.batches[{batch_id}]: unexpected batch")
    report["batch_difference_count"] = len(affected_batches)

    expected_groups = {group["group_id"]: group for group in expected.get("groups", [])}
    actual_groups = {group["group_id"]: group for group in actual.get("groups", [])}
    affected_groups: set[str] = set()
    for group_id, expected_group in expected_groups.items():
        actual_group = actual_groups.get(group_id)
        if actual_group is None or expected_group != actual_group:
            affected_groups.add(group_id)
            if actual_group is not None:
                report["differences"].extend(
                    first_diffs(expected_group, actual_group, f"$.groups[{group_id}]")
                )
    for group_id in actual_groups.keys() - expected_groups.keys():
        affected_groups.add(group_id)
        report["differences"].append(f"$.groups[{group_id}]: unexpected group")
    report["group_difference_count"] = len(affected_groups)

    expected_conflicts = expected.get("batch_conflicts", [])
    actual_conflicts = actual.get("batch_conflicts", [])
    if expected_conflicts != actual_conflicts:
        report["conflict_difference_count"] = sum(
            1
            for index in range(max(len(expected_conflicts), len(actual_conflicts)))
            if index >= len(expected_conflicts)
            or index >= len(actual_conflicts)
            or expected_conflicts[index] != actual_conflicts[index]
        )
        report["differences"].extend(
            first_diffs(expected_conflicts, actual_conflicts, "$.batch_conflicts")
        )

    expected_summary = expected.get("summary", {})
    actual_summary = actual.get("summary", {})
    report["summary_matches"] = expected_summary == actual_summary
    if not report["summary_matches"]:
        report["differences"].extend(first_diffs(expected_summary, actual_summary, "$.summary"))

    if not semantic_only:
        for section in ("schema", "policy"):
            if expected.get(section) != actual.get(section):
                report["differences"].append(
                    f"$.{section}: {expected.get(section)!r} != {actual.get(section)!r}"
                )
        expected_corpus = dict(expected.get("corpus", {}))
        actual_corpus = dict(actual.get("corpus", {}))
        expected_corpus.pop("input_paths", None)
        actual_corpus.pop("input_paths", None)
        if expected_corpus != actual_corpus:
            report["differences"].extend(first_diffs(expected_corpus, actual_corpus, "$.corpus"))

    report["differences"] = report["differences"][:80]
    report["passed"] = (
        report["batch_difference_count"] == 0
        and report["group_difference_count"] == 0
        and report["conflict_difference_count"] == 0
        and report["summary_matches"]
        and not report["differences"]
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", type=Path)
    parser.add_argument("actual", type=Path)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--semantic-only", action="store_true")
    args = parser.parse_args()

    report = compare(load(args.expected), load(args.actual), args.semantic_only)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
