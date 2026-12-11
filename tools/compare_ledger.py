#!/usr/bin/env python3
"""Compare two ledger files field-by-field, ignoring timing fields."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def first_difference(left: Any, right: Any, path: str = "$") -> str | None:
    if type(left) is not type(right):
        return f"{path}: type {type(left).__name__} != {type(right).__name__}"
    if isinstance(left, dict):
        if left.keys() != right.keys():
            missing = sorted(set(left) - set(right))
            extra = sorted(set(right) - set(left))
            return f"{path}: keys differ, missing={missing}, extra={extra}"
        for key in left:
            difference = first_difference(left[key], right[key], f"{path}.{key}")
            if difference is not None:
                return difference
        return None
    if isinstance(left, list):
        if len(left) != len(right):
            return f"{path}: length {len(left)} != {len(right)}"
        for index, (left_item, right_item) in enumerate(zip(left, right, strict=True)):
            difference = first_difference(
                left_item, right_item, f"{path}[{index}]"
            )
            if difference is not None:
                return difference
        return None
    if left != right:
        return f"{path}: {left!r} != {right!r}"
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()

    with args.reference.open(encoding="utf-8") as handle:
        reference = json.load(handle)
    with args.candidate.open(encoding="utf-8") as handle:
        candidate = json.load(handle)

    difference = first_difference(
        reference.get("notifications"), candidate.get("notifications"), "$.notifications"
    )
    if difference is None:
        difference = first_difference(
            reference.get("summary"), candidate.get("summary"), "$.summary"
        )
    if difference is not None:
        print(f"DIFF {difference}", file=sys.stderr)
        return 1

    print(
        "MATCH notifications="
        f"{len(reference.get('notifications', []))} "
        f"bytes={reference.get('summary', {}).get('stream_bytes', 0)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
