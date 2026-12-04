"""Command-line entry points for local runs and queries."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .engine import Kernel, KernelError
from .generator import DEFAULT_SEED, write_bundle
from .loader import (
    ACKS_FILE,
    DEVICES_FILE,
    IMAGES_FILE,
    MESSAGES_FILE,
    InputError,
    load_bundle,
)
from .query import (
    QueryError,
    canonical_snapshot_payload,
    comparable_snapshot,
    query_device,
    query_unknown,
    run_metadata,
    snapshot,
    snapshot_digest,
)
from .storage import Storage, reset_database
from .validation import build_timeline


DEFAULT_DATA_DIR = "data"
DEFAULT_DB = "runtime/kernel.db"
DEFAULT_DEMO_DIR = "runtime/demo"


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _ensure_data(path: str, seed: int) -> None:
    target = Path(path)
    required = (DEVICES_FILE, IMAGES_FILE, MESSAGES_FILE, ACKS_FILE)
    if all((target / name).exists() for name in required):
        return
    write_bundle(target, seed)


def _load_inputs(data_dir: str) -> tuple[Any, Any]:
    _ensure_data(data_dir, DEFAULT_SEED)
    bundle = load_bundle(data_dir)
    return bundle, build_timeline(bundle)


def _summarize_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": result["ok"],
        "status": result["status"],
        "checkpoint": result["checkpoint"],
        "processing": result["processing"],
        "timeline": result["timeline"],
        "ledger_counts": result["ledger_counts"],
    }


def _human_run(result: dict[str, Any]) -> str:
    checkpoint = result["checkpoint"]
    processing = result["processing"]
    counts = ", ".join(
        f"{key}={value}" for key, value in sorted(result["ledger_counts"].items())
    )
    lines = [
        f"status: {result['status']}",
        (
            "checkpoint: "
            f"event={checkpoint['processed_event_seq']}/{checkpoint['total_events']} "
            f"message={checkpoint['processed_message_seq']}/{checkpoint['total_messages']} "
            f"logical_time={checkpoint['processed_logical_time']}"
        ),
        (
            f"this run: processed={processing['processed_this_run']} "
            f"resumed_after={processing['resumed_after_logical_time']} "
            f"next_time={processing['next_logical_time']}"
        ),
        (
            f"timeline: accepted_events={result['timeline']['accepted_events']} "
            f"accepted_messages={result['timeline']['accepted_messages']} "
            f"rejections={result['timeline']['rejections']}"
        ),
        f"timeline_digest: {result['timeline']['digest']}",
        f"ledger: {counts or '(empty)'}",
    ]
    return "\n".join(lines)


def command_generate(args: argparse.Namespace) -> int:
    manifest = write_bundle(args.out, args.seed)
    if args.json:
        _print_json({"ok": True, "out": args.out, **manifest})
    else:
        print(f"generated fixed-seed data in {args.out}: {manifest}")
    return 0


def command_run(args: argparse.Namespace) -> int:
    bundle, timeline = _load_inputs(args.data)
    db_path = Path(args.db)
    if args.reset:
        reset_database(db_path)

    storage = Storage(db_path)
    try:
        state = storage.row("SELECT * FROM run_state WHERE singleton = 1")
        if state is None:
            kernel = Kernel.create_fresh(storage, bundle, timeline)
            mode = "fresh"
        else:
            if state["input_fingerprint"] != bundle.fingerprint:
                raise KernelError("input fingerprint differs from persisted run")
            if state["status"] == "complete":
                payload = {
                    "ok": False,
                    "error": {
                        "code": "E_RUN_COMPLETE",
                        "message": "run is already complete; use --reset to replay from the beginning",
                    },
                    "run": run_metadata(storage),
                }
                _print_json(payload) if args.json else print(payload["error"]["message"])
                return 3
            kernel = Kernel.resume(storage, bundle, timeline)
            mode = "auto-resume"
        result = kernel.process(interrupt_after=args.interrupt_after)
        full = snapshot(storage)
        payload = {
            "ok": True,
            "command": "run",
            "mode": mode,
            "db": str(db_path),
            "result": _summarize_result(result),
            "snapshot": full,
        }
    finally:
        storage.close()

    if args.json:
        _print_json(payload)
    else:
        print(_human_run(payload["result"]))
        print(
            "state: "
            f"visible={len(full['visible_states'])} "
            f"suppressions={len(full['suppressions'])} "
            f"pending_resends={len(full['pending_resends'])} "
            f"archives={len(full['archives'])} "
            f"rejections={len(full['rejections'])}"
        )
    return 0


def command_resume(args: argparse.Namespace) -> int:
    bundle, timeline = _load_inputs(args.data)
    if not Path(args.db).exists():
        payload = {
            "ok": False,
            "error": {
                "code": "E_RUN_MISSING",
                "message": f"database does not exist: {args.db}",
            },
        }
        _print_json(payload) if args.json else print(payload["error"]["message"])
        return 4
    storage = Storage(args.db, create=False)
    try:
        state = storage.row("SELECT * FROM run_state WHERE singleton = 1")
        if state is None:
            raise KernelError("database has no run_state")
        if state["status"] == "complete":
            payload = {
                "ok": False,
                "error": {
                    "code": "E_RUN_COMPLETE",
                    "message": "run is already complete; nothing to resume",
                },
                "run": run_metadata(storage),
            }
            _print_json(payload) if args.json else print(payload["error"]["message"])
            return 3
        kernel = Kernel.resume(storage, bundle, timeline)
        result = kernel.process(interrupt_after=args.interrupt_after)
        payload = {
            "ok": True,
            "command": "resume",
            "db": str(args.db),
            "result": _summarize_result(result),
            "snapshot": snapshot(storage),
        }
    finally:
        storage.close()
    if args.json:
        _print_json(payload)
    else:
        print(_human_run(payload["result"]))
    return 0


def command_query(args: argparse.Namespace) -> int:
    storage = Storage(args.db, create=False)
    try:
        try:
            payload = query_device(storage, args.device)
        except QueryError as exc:
            if exc.code == "E_KEY_UNKNOWN":
                payload = query_unknown(args.device)
            else:
                payload = {
                    "ok": False,
                    "error": {"code": exc.code, "message": exc.message},
                }
    finally:
        storage.close()
    if args.json:
        _print_json(payload)
    elif payload["ok"]:
        visible = payload["visible_state"]
        print(
            f"device: {payload['device']['device_key']} "
            f"processed_through={payload['processed_through']}"
        )
        if visible:
            print(
                f"visible: version={visible['version']} message_seq={visible['message_seq']} "
                f"produced_at={visible['produced_at']} window_end={visible['window_end']} "
                f"window_active={visible['window_active']} "
                f"remaining={visible['remaining_window_seconds']}"
            )
        else:
            print("visible: (none)")
        print(f"suppressed: {len(payload['suppressed_records'])}")
        print(f"pending_resends: {len(payload['pending_resends'])}")
        print(f"archives: {payload['archive_summary']['archive_count']}")
        print(f"ledger_entries: {len(payload['ledger'])}")
    else:
        print(f"{payload['error']['code']}: {payload['error']['message']}")
    return 0 if payload["ok"] else 5


def _select_cutoff(timeline: Any) -> int:
    total = len(timeline.events)
    if total <= 1:
        return max(0, total - 1)
    target = max(1, total // 3)
    event = timeline.event_by_seq.get(target)
    following = timeline.event_by_seq.get(target + 1)
    if event and following and following.logical_time == event.logical_time:
        return target
    for event_seq in range(1, total):
        current = timeline.event_by_seq[event_seq]
        following = timeline.event_by_seq[event_seq + 1]
        if current.logical_time == following.logical_time and event_seq >= target - 4:
            return event_seq
    return target


def _snapshot_branch_evidence(full: dict[str, Any], resumed: dict[str, Any]) -> dict[str, Any]:
    suppression_reasons = sorted(
        {item["reason"] for item in full["suppressions"]}
    )
    return {
        "equal": comparable_snapshot_digests_equal(full, resumed),
        "visible_count": len(full["visible_states"]),
        "suppression_count": len(full["suppressions"]),
        "suppression_reasons": suppression_reasons,
        "pending_resend_count": len(full["pending_resends"]),
        "pending_resends": full["pending_resends"],
        "archive_count": len(full["archives"]),
        "archives": full["archives"],
        "rejection_count": len(full["rejections"]),
        "rejection_codes": sorted({item["code"] for item in full["rejections"]}),
    }


def comparable_snapshot_digests_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return canonical_snapshot_payload(left) == canonical_snapshot_payload(right)


def command_demo(args: argparse.Namespace) -> int:
    data_dir = args.data
    _ensure_data(data_dir, args.seed)
    bundle = load_bundle(data_dir)
    timeline = build_timeline(bundle)

    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    full_db = workdir / "full.db"
    resumed_db = workdir / "resumed.db"
    reset_database(full_db)
    reset_database(resumed_db)

    cutoff = _select_cutoff(timeline)
    try:
        full_storage = Storage(full_db)
        full_kernel = Kernel.create_fresh(full_storage, bundle, timeline)
        full_result = full_kernel.process()
        full_snapshot = snapshot(full_storage)
        full_digest = snapshot_digest(full_storage)
        full_storage.close()

        interrupted_storage = Storage(resumed_db)
        interrupted_kernel = Kernel.create_fresh(interrupted_storage, bundle, timeline)
        interrupted_result = interrupted_kernel.process(interrupt_after=cutoff)
        interrupted_storage.close()

        resumed_storage = Storage(resumed_db, create=False)
        resumed_kernel = Kernel.resume(resumed_storage, bundle, timeline)
        resumed_result = resumed_kernel.process()
        resumed_snapshot = snapshot(resumed_storage)
        resumed_digest = snapshot_digest(resumed_storage)
        resumed_storage.close()
    except Exception as exc:
        payload = {
            "ok": False,
            "error": {"code": "E_DEMO_FAILED", "message": str(exc)},
        }
        if args.json:
            _print_json(payload)
        else:
            print(f"E_DEMO_FAILED: {exc}")
        return 1

    equal = comparable_snapshot_digests_equal(full_snapshot, resumed_snapshot)
    evidence = _snapshot_branch_evidence(full_snapshot, resumed_snapshot)
    payload = {
        "ok": equal,
        "data_dir": data_dir,
        "database_dir": str(workdir),
        "timeline": {
            "digest": timeline.digest,
            "events": len(timeline.events),
            "messages": timeline.message_count,
            "rejections": len(timeline.rejections),
        },
        "cutoff": {
            "event_seq": cutoff,
            "interrupted_after_logical_time": interrupted_result["checkpoint"][
                "processed_logical_time"
            ],
            "resume_next_logical_time": interrupted_result["processing"][
                "next_logical_time"
            ],
        },
        "full": {
            "result": _summarize_result(full_result),
            "snapshot_digest": full_digest,
        },
        "interrupted": _summarize_result(interrupted_result),
        "resumed": {
            "result": _summarize_result(resumed_result),
            "snapshot_digest": resumed_digest,
        },
        "comparison": evidence,
        "full_snapshot": full_snapshot if args.include_snapshot else None,
    }
    if args.json:
        _print_json(payload)
    else:
        print(f"timeline_digest: {timeline.digest}")
        print(
            f"full run: events={len(timeline.events)} messages={timeline.message_count} "
            f"rejections={len(timeline.rejections)}"
        )
        print(
            f"interrupted after event_seq={cutoff} at logical_time="
            f"{interrupted_result['checkpoint']['processed_logical_time']}; "
            f"resumed at logical_time={interrupted_result['processing']['next_logical_time']}"
        )
        print(
            f"visible={evidence['visible_count']} "
            f"suppressions={evidence['suppression_count']} "
            f"pending_resends={evidence['pending_resend_count']} "
            f"archives={evidence['archive_count']} "
            f"rejections={evidence['rejection_count']}"
        )
        print(f"suppression reasons: {', '.join(evidence['suppression_reasons'])}")
        print(f"full snapshot: {full_digest}")
        print(f"resumed snapshot: {resumed_digest}")
        print(f"full-vs-resume equality: {'MATCH' if equal else 'MISMATCH'}")
        print("sample pending resends:")
        for item in evidence["pending_resends"][:5]:
            print(
                f"  {item['device_key']} v{item['version']} -> {item['target_terminal']} "
                f"earliest={item['earliest_send_at']} remaining={item['remaining_window_seconds']}"
            )
        print("sample archives:")
        for item in evidence["archives"][:5]:
            print(
                f"  {item['device_key']} versions={item['versions']} "
                f"archived_at={item['archived_at']} "
                f"resend_boundary={item['resendable_max_version']}"
            )
    return 0 if equal else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inspection-kernel",
        description="Deterministic inspection-status adjudication kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="write fixed-seed input files")
    generate.add_argument("--out", default=DEFAULT_DATA_DIR)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--json", action="store_true")
    generate.set_defaults(func=command_generate)

    run = subparsers.add_parser("run", help="process or automatically resume a local run")
    run.add_argument("--data", default=DEFAULT_DATA_DIR)
    run.add_argument("--db", default=DEFAULT_DB)
    run.add_argument("--reset", action="store_true", help="delete the database and replay from event 1")
    run.add_argument(
        "--interrupt-after",
        type=int,
        default=None,
        metavar="EVENT_SEQ",
        help="stop after this absolute accepted-event sequence number",
    )
    run.add_argument("--json", action="store_true")
    run.set_defaults(func=command_run)

    resume = subparsers.add_parser("resume", help="continue from the persisted checkpoint")
    resume.add_argument("--data", default=DEFAULT_DATA_DIR)
    resume.add_argument("--db", default=DEFAULT_DB)
    resume.add_argument("--interrupt-after", type=int, default=None, metavar="EVENT_SEQ")
    resume.add_argument("--json", action="store_true")
    resume.set_defaults(func=command_resume)

    query = subparsers.add_parser("query", help="query one device from persisted state only")
    query.add_argument("--db", default=DEFAULT_DB)
    query.add_argument("--device", required=True)
    query.add_argument("--json", action="store_true")
    query.set_defaults(func=command_query)

    demo = subparsers.add_parser(
        "demo",
        help="run full replay and interrupted resume, then compare snapshots",
    )
    demo.add_argument("--data", default=DEFAULT_DATA_DIR)
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--workdir", default=DEFAULT_DEMO_DIR)
    demo.add_argument("--json", action="store_true")
    demo.add_argument("--include-snapshot", action="store_true")
    demo.set_defaults(func=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["demo"]
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (KernelError, QueryError, InputError, FileNotFoundError, sqlite3.Error) as exc:
        payload = {
            "ok": False,
            "error": {"code": "E_KERNEL", "message": str(exc)},
        }
        if getattr(args, "json", False):
            _print_json(payload)
        else:
            print(f"E_KERNEL: {exc}", file=sys.stderr)
        return 2

