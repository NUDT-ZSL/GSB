"""Command-line entry points for analysis, incremental replay, and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import analyze
from .errors import BusinessError
from .incremental import incremental_analyze
from .reference import verify_reference
from .serialization import canonical_json_text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="patrol-hint",
        description="Deterministic patrol sightline, alert, memory, and hint diagnostics.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze", help="run a full deterministic analysis")
    analyze_parser.add_argument(
        "config_dir",
        nargs="?",
        default="levels/seed_42",
        help="fixture directory or level JSON",
    )
    analyze_parser.add_argument("--out", type=Path, help="write JSON to this file")
    analyze_parser.add_argument("--compact", action="store_true", help="emit canonical compact JSON")
    analyze_parser.add_argument("--step", type=int, help="print only one step record")

    increment_parser = subparsers.add_parser(
        "increment",
        help="apply one local player edit and compare incremental vs full replay",
    )
    increment_parser.add_argument("config_dir", help="fixture directory or level JSON")
    increment_parser.add_argument("--step", type=int, required=True, help="zero-based edited step")
    increment_parser.add_argument(
        "--changes",
        required=True,
        help='JSON patch, e.g. \'{"position":[3,3],"event":{"type":"pause"}}\'',
    )
    increment_parser.add_argument("--out", type=Path, help="write JSON to this file")

    verify_parser = subparsers.add_parser(
        "verify-reference",
        help="compare a generated fixture against truth.json",
    )
    verify_parser.add_argument("config_dir", help="generated fixture directory")

    args = parser.parse_args(argv)
    try:
        if args.command == "analyze":
            result = analyze(args.config_dir)
            if args.step is not None:
                records = result["timeline"]
                if args.step < 0 or args.step >= len(records):
                    return _fail(
                        "STEP_NOT_FOUND",
                        f"step {args.step} is outside 0..{len(records) - 1}",
                    )
                result = {
                    "ok": True,
                    "step_count": len(records),
                    "summary": result["summary"],
                    "timeline": [records[args.step]],
                }
            return _emit(result, args.out, compact=args.compact)
        if args.command == "increment":
            try:
                changes = json.loads(args.changes)
            except json.JSONDecodeError as exc:
                raise BusinessError(
                    "INVALID_INPUT",
                    f"changes is not valid JSON: {exc}",
                    args.step,
                ) from exc
            result = incremental_analyze(args.config_dir, args.step, changes)
            return _emit(result, args.out, compact=True)
        if args.command == "verify-reference":
            result = verify_reference(args.config_dir)
            return _emit(result, None, compact=False, exit_code=0 if result["ok"] else 1)
    except BusinessError as exc:
        print(canonical_json_text(exc.to_dict()), file=sys.stderr)
        return 2
    return 1


def _emit(
    value: Any,
    output: Path | None,
    *,
    compact: bool,
    exit_code: int = 0,
) -> int:
    if compact:
        text = canonical_json_text(value)
    else:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.write("\n")
    else:
        print(text)
    return exit_code


def _fail(code: str, message: str) -> int:
    print(canonical_json_text({"ok": False, "code": code, "message": message}), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
