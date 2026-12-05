"""Command-line entry points for the offline window replay toolkit."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .core import replay_events
from .diagnostics import diagnose_files
from .errors import BusinessError
from .events import load_events
from .generator import encode_event_stream, generate_events
from .io_utils import write_json, write_jsonl
from .pipeline import run_demo, write_replay_artifacts
from .reference import verify_events


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _command_generate(args)
        if args.command == "replay":
            return _command_replay(args)
        if args.command == "verify":
            return _command_verify(args)
        if args.command == "diagnose":
            return _command_diagnose(args)
        if args.command == "demo":
            return _command_demo(args)
        parser.print_help()
        return 0
    except BusinessError as exc:
        print(
            json.dumps(
                {"ok": False, "error": exc.to_dict()},
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m h2_window",
        description="Offline HTTP/2 two-level send-window replay and diagnostics",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="write a deterministic seeded JSONL event stream"
    )
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--events", type=int, default=72)
    generate.add_argument("--out", required=True)
    generate.add_argument(
        "--validate",
        action="store_true",
        help="load and validate the stream immediately after generation",
    )

    replay = subparsers.add_parser(
        "replay", help="replay an event stream and write ledger artifacts"
    )
    replay.add_argument("--events", required=True)
    replay.add_argument("--out-dir", required=True)

    verify = subparsers.add_parser(
        "verify", help="compare the main implementation with the reference replay"
    )
    verify.add_argument("--events", required=True)
    verify.add_argument("--out", required=True)

    diagnostic = subparsers.add_parser(
        "diagnose", help="query per-stream windows and blocking attribution"
    )
    diagnostic.add_argument("--ledger", required=True)
    diagnostic.add_argument("--blocking")
    diagnostic.add_argument("--stream-id", type=int, required=True)
    diagnostic.add_argument("--from-time", type=int, default=0)
    diagnostic.add_argument("--to-time", type=int)
    diagnostic.add_argument("--out")

    demo = subparsers.add_parser(
        "demo", help="generate, replay, verify and export diagnostics in one run"
    )
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--events", type=int, default=72)
    demo.add_argument("--out-dir", required=True)
    return parser


def _command_generate(args: argparse.Namespace) -> int:
    rows = generate_events(seed=args.seed, event_count=args.events)
    encoded = encode_event_stream(rows)
    if args.validate:
        from .events import load_events_from_text

        load_events_from_text(encoded)
    write_jsonl(args.out, rows)
    print(
        json.dumps(
            {
                "ok": True,
                "out": str(Path(args.out).resolve()),
                "seed": args.seed,
                "event_count": len(rows),
                "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _command_replay(args: argparse.Namespace) -> int:
    events = load_events(args.events)
    result = replay_events(events)
    paths = write_replay_artifacts(result, args.out_dir)
    print(
        json.dumps(
            {"ok": True, "summary": result.summary, "paths": paths},
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    events = load_events(args.events)
    report = verify_events(events)
    write_json(args.out, report)
    print(
        json.dumps(
            {
                "ok": report["ok"],
                "out": str(Path(args.out).resolve()),
                "mismatch_count": report["comparison"]["mismatch_count"],
                "authorization_ok": report["authorization"]["ok"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0 if report["ok"] else 1


def _command_diagnose(args: argparse.Namespace) -> int:
    if args.to_time is None:
        result = diagnose_files(
            args.ledger,
            stream_id=args.stream_id,
            start_time=args.from_time,
            blocking_path=args.blocking,
        )
    else:
        result = diagnose_files(
            args.ledger,
            stream_id=args.stream_id,
            start_time=args.from_time,
            end_time=args.to_time,
            blocking_path=args.blocking,
        )
    if args.out:
        write_json(args.out, result)
    print(
        json.dumps(
            {
                "ok": True,
                "out": str(Path(args.out).resolve()) if args.out else None,
                "summary": result["summary"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _command_demo(args: argparse.Namespace) -> int:
    report = run_demo(
        seed=args.seed,
        event_count=args.events,
        out_dir=args.out_dir,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
