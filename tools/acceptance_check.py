#!/usr/bin/env python3
"""Independent acceptance checker for generated sample and pipeline artifacts.

This script deliberately does not import the kernel package. It recomputes the
routing bucket with its own SHA-256 expression and checks the persisted JSON/JSONL
artifacts against the embedded truth and shadow consistency report.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            rows.append(json.loads(line))
    return rows


def independent_bucket(terminal_id: str, config_digest: str) -> int:
    digest = hashlib.sha256(f"{terminal_id}{config_digest}".encode("utf-8")).hexdigest()
    return int(digest, 16) % 100


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="独立验收核对")
    parser.add_argument("--sample", default=str(repo_root / "samples" / "default"))
    parser.add_argument("--output", default=str(repo_root / "output" / "default"))
    args = parser.parse_args()

    sample_dir = Path(args.sample)
    output_dir = Path(args.output)
    expected = load_json(sample_dir / "expected.json")
    decisions = {
        row["message_id"]: row
        for row in load_jsonl(output_dir / "routing_decisions.jsonl")
        if row.get("status") == "routed"
    }
    batches_document = load_json(output_dir / "mirror_batches.json")
    actual_batches = {batch["batch_no"]: batch for batch in batches_document["batches"]}
    consistency = load_json(output_dir / "consistency_report.json")

    failures: list[str] = []
    checked_messages = 0
    for expected_message in expected["messages"]:
        message_id = expected_message["message_id"]
        checked_messages += 1
        bucket = independent_bucket(expected_message["terminal_id"], expected_message["config_digest"])
        if bucket != expected_message["routing_bucket"]:
            failures.append(f"{message_id}: independent bucket {bucket} != expected {expected_message['routing_bucket']}")
        actual = decisions.get(message_id)
        if actual is None:
            failures.append(f"{message_id}: missing routed decision")
            continue
        for field in ("routing_bucket", "rule_id", "target_service_id", "route_decision"):
            if actual.get(field) != expected_message.get(field):
                failures.append(
                    f"{message_id}: {field} actual={actual.get(field)!r} expected={expected_message.get(field)!r}"
                )

    checked_batches = 0
    for expected_batch in expected["batches"]:
        checked_batches += 1
        batch_no = expected_batch["batch_no"]
        actual_batch = actual_batches.get(batch_no)
        if actual_batch is None:
            failures.append(f"batch {batch_no}: missing actual batch")
            continue
        if actual_batch.get("message_ids") != expected_batch["message_ids"]:
            failures.append(f"batch {batch_no}: message id set/order mismatch")
        if actual_batch.get("message_count") != expected_batch["message_count"]:
            failures.append(f"batch {batch_no}: count mismatch")

    for report in consistency.get("batch_reports", []):
        if report.get("missing_count") != 0 or report.get("duplicate_message_count") != 0:
            failures.append(
                f"batch {report['batch_no']}: consistency not clean: "
                f"missing={report.get('missing_count')} duplicate={report.get('duplicate_message_count')} "
                f"first={report.get('first_inconsistent_message_id')}"
            )
    if not consistency.get("all_consistent"):
        failures.append("overall consistency report is not consistent")

    print(f"独立验收: checked_messages={checked_messages} checked_batches={checked_batches}")
    if failures:
        print("ACCEPTANCE FAIL")
        for failure in failures[:100]:
            print(f"- {failure}")
        return 1
    print("ACCEPTANCE PASS: 路由哈希/规则/落点、批次集合与影子回执均一致，无缺失无重复。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
