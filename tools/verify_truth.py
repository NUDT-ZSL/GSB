#!/usr/bin/env python3
"""Validate a ledger against the generator's semantic truth sidecar."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def categories(notification: dict[str, Any]) -> set[str]:
    return {reason["category"] for reason in notification.get("reasons", [])}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger", type=Path)
    parser.add_argument("truth", type=Path)
    args = parser.parse_args()

    ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
    notifications = ledger["notifications"]
    truth = [
        json.loads(line)
        for line in args.truth.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if len(notifications) != len(truth):
        print(f"COUNT {len(notifications)} != {len(truth)}", file=sys.stderr)
        return 1

    failures: list[str] = []
    budget_total = 0
    budget_correct = 0
    cycle_total = 0
    cycle_correct = 0
    false_cycles = 0
    direct_total = 0
    direct_correct = 0
    cascade = 0
    actual_direct = 0

    for notification, expected in zip(notifications, truth, strict=True):
        sequence = expected["sequence"]
        if notification["sequence"] != sequence:
            failures.append(f"sequence {notification['sequence']} != {sequence}")
            continue
        if (
            notification["byte_start"] != expected["byte_start"]
            or notification["byte_end"] != expected["byte_end"]
        ):
            failures.append(f"byte range at sequence {sequence}")
        if notification["verdict"] != expected["expected_verdict"]:
            failures.append(
                f"verdict at sequence {sequence}: "
                f"{notification['verdict']} != {expected['expected_verdict']}"
            )
        actual_categories = categories(notification)
        reason = expected.get("expected_reason")
        if reason == "malformed":
            if not ({"malformed_json", "malformed_frame"} & actual_categories):
                failures.append(f"malformed reason at sequence {sequence}")
        elif reason is not None:
            if reason not in actual_categories:
                failures.append(
                    f"reason at sequence {sequence}: {reason} not in {actual_categories}"
                )

        if expected["kind"] in {"depth_budget", "member_budget", "volume_budget"}:
            budget_total += 1
            if expected["expected_reason"] in actual_categories:
                budget_correct += 1
        if expected["kind"] == "cycle_pair":
            cycle_total += 1
            if (
                notification["cycle"]["on_cycle"]
                and notification["cycle"]["path"] == expected["cycle_path"]
            ):
                cycle_correct += 1
        elif notification["cycle"]["on_cycle"]:
            false_cycles += 1

        if expected.get("expected_shape"):
            if notification["shape"] != expected["expected_shape"]:
                failures.append(
                    f"shape at sequence {sequence}: "
                    f"{notification['shape']} != {expected['expected_shape']}"
                )

        if expected["expected_verdict"] == "direct_ingest":
            direct_total += 1
            if notification["verdict"] == "direct_ingest":
                direct_correct += 1
            else:
                cascade += 1

    good_total = sum(item["expected_verdict"] == "direct_ingest" for item in truth)
    total = len(truth)
    actual_direct = sum(
        item["verdict"] == "direct_ingest" for item in notifications
    )
    metrics = {
        "records": total,
        "budget_total": budget_total,
        "budget_correct": budget_correct,
        "budget_ratio": budget_correct / budget_total if budget_total else 1.0,
        "cycle_total": cycle_total,
        "cycle_correct": cycle_correct,
        "cycle_ratio": cycle_correct / cycle_total if cycle_total else 1.0,
        "false_cycle_count": false_cycles,
        "false_cycle_ratio": false_cycles / total if total else 0.0,
        "good_total": good_total,
        "good_direct": direct_correct,
        "good_direct_ratio": direct_correct / good_total if good_total else 1.0,
        "cascade_count": cascade,
        "cascade_ratio": cascade / good_total if good_total else 0.0,
        "overall_direct_ratio": actual_direct / total if total else 0.0,
        "reason_counts": dict(
            sorted(Counter(reason for item in notifications for reason in categories(item)).items())
        ),
    }
    print(json.dumps(metrics, ensure_ascii=False, indent=2))

    limits_ok = (
        not failures
        and metrics["budget_ratio"] >= 0.99
        and metrics["cycle_ratio"] >= 0.995
        and metrics["false_cycle_ratio"] <= 0.005
        and metrics["good_direct_ratio"] >= 0.98
        and metrics["cascade_ratio"] <= 0.01
        and metrics["overall_direct_ratio"] >= 0.98
    )
    if failures:
        for failure in failures[:20]:
            print("FAIL", failure, file=sys.stderr)
    return 0 if limits_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
