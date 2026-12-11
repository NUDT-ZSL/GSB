#!/usr/bin/env python3
"""Compare an inkernel ledger against the independent Python oracle."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


CORE_FIELDS = [
    "sequence",
    "print_id",
    "order_id",
    "byte_start",
    "byte_end",
    "declared_depth",
    "actual_depth",
    "member_count",
    "max_members_per_object",
    "expanded_value",
    "expanded_bytes",
    "marker",
    "ref",
    "shape",
    "budget_hits",
    "cycle",
    "duplicate_id",
    "truncated",
    "malformed",
    "verdict",
]


def categories(notification: dict[str, Any]) -> list[tuple[str, int]]:
    return [
        (reason["category"], reason.get("level", 0))
        for reason in notification.get("reasons", [])
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger", type=Path)
    parser.add_argument("oracle", type=Path)
    args = parser.parse_args()

    ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
    oracle = json.loads(args.oracle.read_text(encoding="utf-8"))
    actual = ledger["notifications"]
    expected = oracle["notifications"]
    if len(actual) != len(expected):
        print(f"COUNT {len(actual)} != {len(expected)}", file=sys.stderr)
        return 1

    for index, (left, right) in enumerate(zip(actual, expected, strict=True)):
        sequence = right["sequence"]
        if left["sequence"] != sequence:
            print(f"sequence[{index}] {left['sequence']} != {sequence}", file=sys.stderr)
            return 1
        if left["byte_start"] != right["byte_start"] or left["byte_end"] != right["byte_end"]:
            print(
                f"range seq={sequence}: "
                f"[{left['byte_start']},{left['byte_end']}) != "
                f"[{right['byte_start']},{right['byte_end']})",
                file=sys.stderr,
            )
            return 1
        if left["verdict"] != right["verdict"]:
            print(f"verdict seq={sequence}: {left['verdict']} != {right['verdict']}", file=sys.stderr)
            return 1
        if left["truncated"] != right["truncated"] or left["malformed"] != right["malformed"]:
            print(f"flags seq={sequence}", file=sys.stderr)
            return 1
        if categories(left) != categories(right):
            print(
                f"reasons seq={sequence}: {categories(left)} != {categories(right)}",
                file=sys.stderr,
            )
            return 1

        if right["malformed"] or right["truncated"]:
            if right["message_id"] and left["message_id"] != right["message_id"]:
                print(
                    f"message seq={sequence}: {left['message_id']!r} != {right['message_id']!r}",
                    file=sys.stderr,
                )
                return 1
            continue

        for field in CORE_FIELDS:
            if left.get(field) != right.get(field):
                print(
                    f"{field} seq={sequence}: {left.get(field)!r} != {right.get(field)!r}",
                    file=sys.stderr,
                )
                return 1
        if left.get("message_id") != right.get("message_id"):
            print(
                f"message_id seq={sequence}: {left.get('message_id')!r} != {right.get('message_id')!r}",
                file=sys.stderr,
            )
            return 1

    if ledger.get("summary") != oracle.get("summary"):
        print("SUMMARY differs", file=sys.stderr)
        print("ledger:", ledger.get("summary"), file=sys.stderr)
        print("oracle:", oracle.get("summary"), file=sys.stderr)
        return 1
    print(f"ORACLE_MATCH notifications={len(actual)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
