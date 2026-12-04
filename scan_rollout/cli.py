"""Command-line interface for generation, rollout runs, audit, and event replan."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .engine import compare_events, run_from_input, run_id_for_input
from .ledger import audit_ledger
from .model import InputError, canonical_json, pretty_json
from .sample import generate_sample, generate_sample_text


def _load_json(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pretty_json(value) + "\n", encoding="utf-8")


def _write_text(path: str | Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _remove_sqlite(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


def _print_json(value: Any) -> None:
    print(pretty_json(value))


def command_generate(args: argparse.Namespace) -> int:
    sample = generate_sample(args.seed, with_unassignable=args.with_unassignable)
    text = generate_sample_text(args.seed, with_unassignable=args.with_unassignable)
    if args.out:
        _write_text(args.out, text)
        _print_json(
            {
                "seed": args.seed,
                "output": str(Path(args.out).resolve()),
                "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                "replica_count": sum(
                    len(service["replicas"]) for service in sample["services"]
                ),
                "event_count": len(sample.get("events", [])),
            }
        )
    else:
        print(text, end="")
    return 0


def command_run(args: argparse.Namespace) -> int:
    if args.input and args.seed is not None:
        raise InputError("use either --input or --seed, not both")
    if args.input:
        input_document = _load_json(args.input)
    else:
        seed = 20261205 if args.seed is None else args.seed
        input_document = generate_sample(seed)
    result = run_from_input(
        input_document,
        db_path=args.db,
        apply_events_flag=args.apply_events,
        stop_after=args.stop_after,
        fresh=args.fresh,
    )
    if args.json_out:
        _write_json(args.json_out, result)
    _print_json(result)
    return 0


def command_audit(args: argparse.Namespace) -> int:
    run_id = args.run_id
    if run_id is None and args.input:
        input_document = _load_json(args.input)
        run_id, _ = run_id_for_input(
            input_document, apply_events_flag=args.apply_events
        )
    audit = audit_ledger(
        args.db,
        run_id=run_id,
        through_batch=args.batch,
    )
    if args.json_out:
        _write_json(args.json_out, audit)
    _print_json(audit)
    return 0 if audit["ok"] else 1


def command_compare_events(args: argparse.Namespace) -> int:
    input_document = _load_json(args.input)
    events = None
    if args.events:
        events_payload = _load_json(args.events)
        if isinstance(events_payload, dict):
            events = events_payload.get("events", events_payload.get("event_sequence"))
        else:
            events = events_payload
        if events is None:
            raise InputError("events file must contain a list or an events field")
    comparison = compare_events(
        input_document,
        db_path=args.db,
        events=events,
        after_batch=args.after_batch,
    )
    if args.json_out:
        _write_json(args.json_out, comparison)
    _print_json(comparison)
    return 0 if comparison["comparison"]["consistent"] else 1


def command_demo(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    sample = generate_sample(args.seed)
    sample_path = out_dir / "sample.json"
    events_path = out_dir / "events.json"
    _write_text(sample_path, generate_sample_text(args.seed))
    _write_json(events_path, sample.get("events", []))

    ledger_path = out_dir / "ledger.sqlite"
    resume_ledger_path = out_dir / "resume.sqlite"
    _remove_sqlite(ledger_path)
    _remove_sqlite(resume_ledger_path)

    result = run_from_input(sample, db_path=ledger_path)
    result_path = out_dir / "result.json"
    _write_json(result_path, result)

    audit = audit_ledger(ledger_path, run_id=result["run_id"])
    audit_path = out_dir / "audit.json"
    _write_json(audit_path, audit)

    last_batch = int(result["ledger"]["last_committed_batch"])
    pause_batch = None
    if result["final"] and result["final"].get("pause_summary"):
        pause_batch = int(result["final"]["pause_summary"]["batch_no"])
    if pause_batch is not None:
        stop_after = max(0, min(2, pause_batch - 1))
    else:
        stop_after = min(2, last_batch)

    interrupted = run_from_input(
        sample,
        db_path=resume_ledger_path,
        stop_after=stop_after,
        fresh=True,
    )
    resumed = run_from_input(sample, db_path=resume_ledger_path)
    resume_checks = {
        "stop_after": stop_after,
        "interrupted_status": interrupted["status"],
        "interrupted_committed_batches": interrupted["ledger"][
            "committed_batches"
        ],
        "resumed_status": resumed["status"],
        "batches_equal": canonical_json(result["batches"])
        == canonical_json(resumed["batches"]),
        "final_equal": canonical_json(result["final"])
        == canonical_json(resumed["final"]),
        "pauses_equal": canonical_json(result["pauses"])
        == canonical_json(resumed["pauses"]),
    }
    resume_checks["equal"] = all(
        resume_checks[key]
        for key in ("batches_equal", "final_equal", "pauses_equal")
    )
    resume_path = out_dir / "resume_check.json"
    _write_json(resume_path, resume_checks)

    event_after_batch = 1 if last_batch >= 1 else 0
    event_comparison = compare_events(
        sample,
        db_path=ledger_path,
        events=sample.get("events", []),
        after_batch=event_after_batch,
    )
    event_path = out_dir / "event_comparison.json"
    _write_json(event_path, event_comparison)

    manifest = {
        "seed": args.seed,
        "status": result["status"],
        "last_committed_batch": last_batch,
        "pause": result["final"]["pause_summary"],
        "audit_ok": audit["ok"],
        "resume_equal": resume_checks["equal"],
        "event_comparison_consistent": event_comparison["comparison"][
            "consistent"
        ],
        "event_after_batch": event_after_batch,
        "files": {
            "sample": str(sample_path.resolve()),
            "events": str(events_path.resolve()),
            "ledger": str(ledger_path.resolve()),
            "result": str(result_path.resolve()),
            "audit": str(audit_path.resolve()),
            "resume_ledger": str(resume_ledger_path.resolve()),
            "resume_check": str(resume_path.resolve()),
            "event_comparison": str(event_path.resolve()),
        },
    }
    _print_json(manifest)
    return 0 if audit["ok"] and resume_checks["equal"] and event_comparison[
        "comparison"
    ]["consistent"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rollout.py",
        description=(
            "Deterministic rack-topology rolling-update adjudication kernel "
            "with SQLite capacity ledger."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a fixed-seed sample")
    generate.add_argument("--seed", type=int, default=20261205)
    generate.add_argument("--out", help="write sample JSON here (default: stdout)")
    generate.add_argument(
        "--with-unassignable",
        action="store_true",
        help="append a replica with no rack/node mapping",
    )
    generate.set_defaults(handler=command_generate)

    run = subparsers.add_parser("run", help="run or resume a rollout")
    run.add_argument("--input", help="input JSON file, or - for stdin")
    run.add_argument("--seed", type=int, help="generate sample in memory from seed")
    run.add_argument("--db", default="ledger.sqlite", help="SQLite ledger path")
    run.add_argument("--fresh", action="store_true", help="discard this run id first")
    run.add_argument(
        "--stop-after",
        type=int,
        help="commit at most this many total batches, then stop as interrupted",
    )
    run.add_argument(
        "--apply-events",
        action="store_true",
        help="apply the input document's events before starting",
    )
    run.add_argument("--json-out", help="also write the full result JSON here")
    run.set_defaults(handler=command_run)

    resume = subparsers.add_parser(
        "resume", help="resume an interrupted rollout from the last committed batch"
    )
    resume.add_argument("--input", required=True)
    resume.add_argument("--db", default="ledger.sqlite")
    resume.add_argument("--apply-events", action="store_true")
    resume.add_argument("--json-out")
    resume.set_defaults(
        handler=command_run,
        seed=None,
        fresh=False,
        stop_after=None,
    )

    audit = subparsers.add_parser("audit", help="replay ledger and recompute deviations")
    audit.add_argument("--db", default="ledger.sqlite")
    audit.add_argument("--input", help="derive the run id from this input JSON")
    audit.add_argument("--run-id", help="explicit run id")
    audit.add_argument(
        "--apply-events",
        action="store_true",
        help="use run id for an event-applied baseline",
    )
    audit.add_argument("--batch", type=int, help="audit batches 1..N")
    audit.add_argument("--json-out")
    audit.set_defaults(handler=command_audit)

    compare = subparsers.add_parser(
        "compare-events",
        help="recompute only affected services and compare with full recomputation",
    )
    compare.add_argument("--input", required=True)
    compare.add_argument("--events", help="events JSON list or object with events")
    compare.add_argument("--db", default="ledger.sqlite")
    compare.add_argument("--after-batch", type=int, default=0)
    compare.add_argument("--json-out")
    compare.set_defaults(handler=command_compare_events)

    demo = subparsers.add_parser(
        "demo", help="run fixed-seed sample, ledger, audit, resume, and event checks"
    )
    demo.add_argument("--seed", type=int, default=20261205)
    demo.add_argument("--out-dir", default="demo-output")
    demo.add_argument("--fresh", action="store_true")
    demo.set_defaults(handler=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (InputError, FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
        print(
            pretty_json(
                {
                    "error": type(exc).__name__,
                    "message": str(exc),
                }
            ),
            file=sys.stderr,
        )
        return 2

