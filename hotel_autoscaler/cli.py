"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .engine import (
    Engine,
    InputError,
    apply_event_update,
    build_incremental_consistency,
    load_project,
    validate_project,
)
from .report import render_json, write_json, write_report_bundle
from .sample import DEFAULT_SEED, generate_project


def _load_json(path: str) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputError(f"cannot read JSON file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON file {path}: {exc}") from exc


def _normalise_update(value: Any) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise InputError("update file must contain a JSON object")
    if "event" in value or "events" in value or "operation" in value:
        return value
    if "event_id" in value:
        return {"operation": "upsert", "event": value}
    raise InputError("update file must contain event or events")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Offline, deterministic hotel inference autoscaling kernel.",
    )
    parser.add_argument(
        "--input",
        help="input project JSON; when omitted a fixed-seed sample is generated in memory",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"seed used when --input is omitted (default: {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--update",
        help="promotion-calendar update JSON for the incremental consistency report",
    )
    parser.add_argument(
        "--output",
        help="write report JSON to this file, or write a numbered bundle to this directory",
    )
    parser.add_argument(
        "--generate-only",
        nargs="?",
        const="samples/sample_project.json",
        metavar="PATH",
        help="generate the fixed-seed sample project and exit",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="use compact JSON separators",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="do not print the report to stdout",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.generate_only:
            project = generate_project(args.seed)
            validate_project(project)
            write_json(args.generate_only, project, compact=args.compact)
            if not args.quiet:
                print(
                    render_json(
                        {
                            "generated": args.generate_only,
                            "seed": args.seed,
                            "request_count": len(project["requests"]),
                        },
                        compact=args.compact,
                    ),
                    end="",
                )
            return 0

        if args.input:
            project = load_project(args.input)
        else:
            project = generate_project(args.seed)
            validate_project(project)

        if args.update:
            update = _normalise_update(_load_json(args.update))
        else:
            update = project.get("incremental_update")
            if update is not None:
                update = _normalise_update(update)

        baseline_engine = Engine(project)
        report = baseline_engine.run()
        modified_project = apply_event_update(project, update)
        validate_project(modified_project)
        modified_report = Engine(modified_project).run()
        report["incremental_consistency"] = build_incremental_consistency(
            project,
            update,
            report,
            modified_report,
        )

        if args.output:
            write_report_bundle(args.output, report, compact=args.compact)
        if not args.quiet:
            sys.stdout.write(render_json(report, compact=args.compact))
        return 0
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
