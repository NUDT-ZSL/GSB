"""Command-line interface for the observatory arbitration kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .arbiter import Arbiter
from .loader import InputError, load_bundle


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="observatory-arbiter",
        description=(
            "Deterministically arbitrate observatory namespace requests, "
            "cross-project loans and running workloads."
        ),
    )
    parser.add_argument(
        "positional",
        nargs="*",
        help=(
            "Optional positional form: NAMESPACES [REQUESTS] [EVENTS] "
            "[WORKLOADS] [OUTPUT]"
        ),
    )
    parser.add_argument(
        "-n",
        "--namespaces",
        "--config",
        "--declarations",
        dest="namespaces",
        help="YAML namespace declaration file",
    )
    parser.add_argument(
        "-r",
        "--requests",
        dest="requests",
        help="JSONL request arrival file (or a mixed event stream)",
    )
    parser.add_argument(
        "-e",
        "--events",
        "--borrows",
        "--loans",
        dest="events",
        help="JSONL borrow/return/workload-end event stream",
    )
    parser.add_argument(
        "-w",
        "--workloads",
        "--active-workloads",
        dest="workloads",
        help="JSONL in-use workload declaration list",
    )
    parser.add_argument(
        "-o",
        "--output",
        "--out",
        dest="output",
        help="Write the full JSON report to this path instead of stdout",
    )
    parser.add_argument(
        "--log",
        dest="log",
        help="Optional diagnostic log path (warnings and run summary)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Include a compact pass/fail audit in stdout/stderr",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero when the audit does not pass",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit compact JSON instead of indented JSON",
    )
    return parser


def _resolve_paths(args: argparse.Namespace) -> tuple[str, str | None, str | None, str | None, str | None]:
    positional = list(args.positional)
    namespaces = args.namespaces
    requests = args.requests
    events = args.events
    workloads = args.workloads
    output = args.output

    if positional:
        if namespaces is None:
            namespaces = positional.pop(0)
        if requests is None and positional:
            requests = positional.pop(0)
        if events is None and positional:
            events = positional.pop(0)
        if workloads is None and positional:
            workloads = positional.pop(0)
        if output is None and positional:
            output = positional.pop(0)
    if positional:
        raise InputError(f"unexpected extra positional arguments: {positional!r}")
    if namespaces is None:
        raise InputError(
            "a namespace declaration is required (--namespaces or first positional)"
        )
    if requests is None and events is None:
        raise InputError("supply --requests and/or --events")
    return namespaces, requests, events, workloads, output


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        namespaces, requests, events, workloads, output = _resolve_paths(args)
        bundle = load_bundle(namespaces, requests, events, workloads)
        result = Arbiter(bundle.platform).run(bundle=bundle)
        report = result.report
        audit = result.check()
        payload = json.dumps(
            report,
            ensure_ascii=False,
            indent=None if args.compact else 2,
        )
        if output:
            target = Path(output)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload + "\n", encoding="utf-8")
        else:
            sys.stdout.write(payload + "\n")

        if args.log:
            log_path = Path(args.log)
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("w", encoding="utf-8") as handle:
                for warning in report.get("warnings", ()):
                    handle.write(f"WARNING {warning}\n")
                handle.write(
                    "SUMMARY "
                    + json.dumps(audit, ensure_ascii=False, sort_keys=True)
                    + "\n"
                )

        if args.check and output:
            sys.stdout.write(
                json.dumps(audit, ensure_ascii=False, indent=None) + "\n"
            )
        if args.strict and not audit["ok"]:
            return 1
        return 0
    except (InputError, OSError, ValueError) as exc:
        sys.stderr.write(f"observatory-arbiter: {exc}\n")
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
