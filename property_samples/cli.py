from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .core import PipelineError
from .engine import append_event, recompute_workspace
from .generator import DEFAULT_BATCH_SIZE, DEFAULT_SEED, generate_workspace
from .verification import verify_workspace


DEFAULT_ROOT = "artifacts/pipeline"


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _generate(args: argparse.Namespace) -> int:
    result = generate_workspace(
        args.root,
        seed=args.seed,
        batch_size=args.batch_size,
        force=args.force,
    )
    if args.json:
        _print_json(
            {
                key: value
                for key, value in result.items()
                if key != "sample_ids"
            }
        )
    else:
        print(
            f"generated: root={result['root']} revision=0 "
            f"samples={result['sample_count']} errors={result['error_count']} "
            f"events={result['event_count']} seed={result['seed']}"
        )
    return 0


def _recompute(args: argparse.Namespace) -> int:
    result = recompute_workspace(
        args.root,
        event_ids=args.event_id,
        resume=args.resume,
        stop_after_batches=args.stop_after_batches,
        batch_size=args.batch_size,
    )
    status = result.get("status")
    if args.json:
        _print_json(result)
    elif status == "interrupted":
        print(
            f"interrupted: session={result['session_id']} "
            f"committed={result['committed_batches_total']} "
            f"remaining={len(result['remaining_units'])}"
        )
        print(result["resume_command"])
    elif status == "noop":
        print("recompute: no pending events; sample order and hashes unchanged")
        print(f"revision={result.get('from_revision')}")
    else:
        counts = result.get("counts", {})
        closure = result.get("closure", {})
        resume = result.get("resume", {})
        print(
            f"recomputed: revision {result['from_revision']} -> "
            f"{result['to_revision']} samples={counts.get('samples_after')} "
            f"direct={counts.get('direct_hash_changes')} "
            f"order_induced={counts.get('order_induced_samples')} "
            f"regenerated={counts.get('regenerated_samples')} "
            f"removed={counts.get('removed_samples')}"
        )
        print(
            f"closure: facilities={len(closure.get('affected_facilities', []))} "
            f"buildings={len(closure.get('affected_buildings', []))} "
            f"skipped_checkpoint_batches="
            f"{resume.get('skipped_committed_batches_at_start', 0)}"
        )
        print(
            "output: "
            f"{Path(args.root).expanduser().resolve() / 'batches/latest.jsonl'}"
        )
    return 75 if status == "interrupted" else 0


def _verify(args: argparse.Namespace) -> int:
    result = verify_workspace(args.root)
    if args.json:
        _print_json(result)
    else:
        print(
            f"verification: {result['status'].upper()} "
            f"checks={result['summary']['passed_checks']}/"
            f"{result['summary']['total_checks']} "
            f"revision={result['revision']} samples={result['sample_count']}"
        )
        for check in result["checks"]:
            marker = "PASS" if check.get("passed") else "FAIL"
            print(f"  {marker} {check['name']}")
        print(
            "report: artifacts/pipeline/reports/verification.json"
            if str(args.root).endswith(DEFAULT_ROOT)
            else f"report: {Path(args.root).resolve() / 'reports/verification.json'}"
        )
    return 0 if result["status"] == "pass" else 1


def _append_event(args: argparse.Namespace) -> int:
    if args.event_json is not None:
        payload = args.event_json
    else:
        payload = Path(args.event_file).read_text(encoding="utf-8")
    event = json.loads(payload)
    result = append_event(args.root, event)
    if args.json:
        _print_json(result)
    else:
        print(
            f"appended: event={result['event_id']} kind={result['kind']} "
            f"events={result['event_count']} revision={result['revision']}"
        )
    return 0


def _demo(args: argparse.Namespace) -> int:
    generated = generate_workspace(
        args.root,
        seed=args.seed,
        batch_size=args.batch_size,
        force=True,
    )
    print(
        f"generated baseline: samples={generated['sample_count']} "
        f"errors={generated['error_count']} events={generated['event_count']}"
    )
    recomputed = recompute_workspace(args.root)
    print(
        f"incremental revision: {recomputed.get('from_revision')} -> "
        f"{recomputed.get('to_revision')} "
        f"direct={recomputed.get('counts', {}).get('direct_hash_changes')} "
        f"regenerated={recomputed.get('counts', {}).get('regenerated_samples')}"
    )
    verified = verify_workspace(args.root)
    print(
        f"verification: {verified['status'].upper()} "
        f"({verified['summary']['passed_checks']}/"
        f"{verified['summary']['total_checks']} checks)"
    )
    return 0 if verified["status"] == "pass" else 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="property-samples",
        description=(
            "Deterministic, traceable repair-ticket training sample pipeline"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version="property-samples 1.0.0",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="generate deterministic inputs and baseline samples"
    )
    generate.add_argument("--root", default=DEFAULT_ROOT)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    generate.add_argument("--force", action="store_true")
    generate.add_argument("--json", action="store_true")
    generate.set_defaults(handler=_generate)

    recompute = subparsers.add_parser(
        "recompute", help="apply pending events incrementally"
    )
    recompute.add_argument("--root", default=DEFAULT_ROOT)
    recompute.add_argument(
        "--event-id",
        action="append",
        help="apply only this event id; repeatable (default: all pending)",
    )
    recompute.add_argument("--resume", action="store_true")
    recompute.add_argument("--stop-after-batches", type=int)
    recompute.add_argument("--batch-size", type=int)
    recompute.add_argument("--json", action="store_true")
    recompute.set_defaults(handler=_recompute)

    verify = subparsers.add_parser(
        "verify", help="run independent reference and resume checks"
    )
    verify.add_argument("--root", default=DEFAULT_ROOT)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=_verify)

    append = subparsers.add_parser(
        "append-event",
        help="validate and append a custom backfill event before recompute",
    )
    append.add_argument("--root", default=DEFAULT_ROOT)
    source = append.add_mutually_exclusive_group(required=True)
    source.add_argument("--event-json")
    source.add_argument("--event-file")
    append.add_argument("--json", action="store_true")
    append.set_defaults(handler=_append_event)

    demo = subparsers.add_parser(
        "demo",
        help="regenerate, incrementally recompute, and verify in one command",
    )
    demo.add_argument("--root", default=DEFAULT_ROOT)
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    demo.set_defaults(handler=_demo)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (PipelineError, FileExistsError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
