#!/usr/bin/env python3
"""Command-line entry point for the local session-recovery kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    from .http_server import serve
    from .kernel import (
        PersistentSessionKernel,
        SessionNotFoundError,
        delete_database_files,
    )
    from .reporting import (
        write_recovery_report,
        write_verification_report,
    )
    from .sample_generator import (
        DEFAULT_SEED,
        generate_stream,
        load_stream,
        write_stream,
    )
except ImportError:
    from http_server import serve
    from kernel import (
        PersistentSessionKernel,
        SessionNotFoundError,
        delete_database_files,
    )
    from reporting import (
        write_recovery_report,
        write_verification_report,
    )
    from sample_generator import (
        DEFAULT_SEED,
        generate_stream,
        load_stream,
        write_stream,
    )


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB = BASE_DIR / "runtime" / "session_kernel.sqlite3"
DEFAULT_STREAM = BASE_DIR / "data" / "sample_stream.json"
DEFAULT_REPORT = BASE_DIR / "reports" / "recovery_report.json"
DEFAULT_VERIFICATION = BASE_DIR / "reports" / "verification_report.json"


def _json_print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _ensure_stream(path: Path, seed: int, regenerate: bool = False) -> dict[str, Any]:
    if regenerate or not path.exists():
        stream = generate_stream(seed)
        write_stream(stream, path)
    return load_stream(path)


def _command_generate(args: argparse.Namespace) -> int:
    stream = generate_stream(args.seed)
    write_stream(stream, args.stream)
    _json_print(
        {
            "ok": True,
            "output": str(args.stream),
            "seed": args.seed,
            "events": len(stream["events"]),
            "operations": len(stream["operations"]),
        }
    )
    return 0


def _command_init(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    _json_print(
        {
            "ok": True,
            "database": str(kernel.db_path),
            "last_stream_index": kernel.last_stream_index(),
        }
    )
    return 0


def _command_reset(args: argparse.Namespace) -> int:
    delete_database_files(args.db)
    PersistentSessionKernel(args.db)
    _json_print({"ok": True, "reset_database": str(Path(args.db).resolve())})
    return 0


def _run_kernel(args: argparse.Namespace) -> tuple[PersistentSessionKernel, dict[str, Any], int]:
    if args.fresh:
        delete_database_files(args.db)
    kernel = PersistentSessionKernel(args.db)
    stream = _ensure_stream(args.stream, args.seed, regenerate=args.regenerate)
    last_index = len(stream["events"]) - 1
    until_index = (
        last_index
        if args.until_index is None
        else min(args.until_index, last_index)
    )

    def progress(result: dict[str, Any]) -> None:
        if args.quiet:
            return
        if (
            result["stream_index"] % args.progress_every == 0
            or result["stream_index"] == until_index
        ):
            operations = [
                op.get("operation_key", "")
                for op in result.get("operations", [])
            ]
            print(
                json.dumps(
                    {
                        "stream_index": result["stream_index"],
                        "ingest": result["ingest"]["status"],
                        "operations": operations,
                    },
                    ensure_ascii=False,
                ),
                file=sys.stderr,
                flush=True,
            )

    cursor = kernel.advance_stream(
        stream,
        until_index=until_index,
        crash_at_index=args.crash_at_index,
        delay_ms=args.delay_ms,
        progress=progress,
    )
    return kernel, stream, cursor


def _command_run(args: argparse.Namespace) -> int:
    kernel, stream, cursor = _run_kernel(args)
    report = write_recovery_report(kernel, args.report)
    verification = None
    if not args.no_verify:
        verification = write_verification_report(
            kernel,
            stream,
            args.verification_report,
            until_index=cursor,
        )
    _json_print(
        {
            "ok": verification is None or verification["ok"],
            "database": str(kernel.db_path),
            "last_stream_index": cursor,
            "event_count": len(stream["events"]),
            "report": str(args.report),
            "report_consistent": report["summary"]["all_consistent"],
            "verification_report": (
                None if verification is None else str(args.verification_report)
            ),
            "verification_ok": (
                None if verification is None else verification["ok"]
            ),
            "mismatch_count": (
                None
                if verification is None
                else verification["mismatch_count"]
            ),
        }
    )
    if verification is not None and not verification["ok"]:
        return 2
    return 0


def _command_report(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    report = write_recovery_report(kernel, args.report)
    _json_print(
        {
            "ok": True,
            "report": str(args.report),
            "summary": report["summary"],
        }
    )
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    stream = _ensure_stream(args.stream, args.seed, regenerate=False)
    until_index = (
        kernel.last_stream_index()
        if args.until_index is None
        else args.until_index
    )
    verification = write_verification_report(
        kernel,
        stream,
        args.verification_report,
        until_index=until_index,
    )
    _json_print(
        {
            "ok": verification["ok"],
            "verification_report": str(args.verification_report),
            "mismatch_count": verification["mismatch_count"],
            "mismatches": verification["mismatches"],
        }
    )
    return 0 if verification["ok"] else 2


def _command_inspect(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    if args.session:
        _json_print(kernel.get_session(args.session))
    else:
        _json_print({"sessions": kernel.list_sessions()})
    return 0


def _command_recover(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    result = (
        kernel.recover_sessions()
        if not args.plan_only
        else {
            "before": kernel.recovery_plan(),
            "reconnects": [],
            "after": kernel.recovery_plan(),
        }
    )
    _json_print(result)
    return 0


def _command_disconnect(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    result = kernel.disconnect(args.session, reason=args.reason)
    _json_print({"result": result, "session": kernel.get_session(args.session)})
    return 0


def _command_reconnect(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    result = kernel.reconnect(args.session)
    _json_print({"result": result, "session": kernel.get_session(args.session)})
    return 0


def _command_ack(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    result = kernel.acknowledge(args.session, args.event_seq)
    _json_print({"result": result, "session": kernel.get_session(args.session)})
    return 0


def _command_corrupt(args: argparse.Namespace) -> int:
    kernel = PersistentSessionKernel(args.db)
    result = kernel.inject_queue_corruption(
        args.session,
        duplicate_seq=args.duplicate_seq,
        reverse=args.reverse,
        force_resend=args.force_resend,
    )
    _json_print(result)
    return 0


def _command_serve(args: argparse.Namespace) -> int:
    serve(args.db, host=args.host, port=args.port)
    return 0


def _command_demo(args: argparse.Namespace) -> int:
    stream = _ensure_stream(args.stream, args.seed, regenerate=True)
    delete_database_files(args.db)
    kernel = PersistentSessionKernel(args.db)
    cursor = kernel.advance_stream(stream)
    report = write_recovery_report(kernel, args.report)
    verification = write_verification_report(
        kernel,
        stream,
        args.verification_report,
        until_index=cursor,
    )
    _json_print(
        {
            "ok": verification["ok"] and report["summary"]["all_consistent"],
            "seed": stream["seed"],
            "events": len(stream["events"]),
            "operations": len(stream["operations"]),
            "database": str(kernel.db_path),
            "report": str(args.report),
            "verification_report": str(args.verification_report),
            "report_summary": report["summary"],
            "verification_mismatch_count": verification["mismatch_count"],
            "sessions": [
                {
                    "session_id": session["session_id"],
                    "recovery_point": session["recovery_point"],
                    "replay_event_count": session["replay_event_count"],
                    "deduplicated_count": session["deduplicated_count"],
                    "order_check": session["order_check"],
                    "pending_event_count": session["pending_event_count"],
                }
                for session in report["sessions"]
            ],
        }
    )
    return 0 if verification["ok"] and report["summary"]["all_consistent"] else 2


def _add_common_db(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Durable SQLite session kernel for local fabrication-device "
            "control event replay."
        )
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--stream", type=Path, default=DEFAULT_STREAM)
    generate_parser.set_defaults(handler=_command_generate)

    init_parser = subparsers.add_parser("init")
    _add_common_db(init_parser)
    init_parser.set_defaults(handler=_command_init)

    reset_parser = subparsers.add_parser("reset")
    _add_common_db(reset_parser)
    reset_parser.set_defaults(handler=_command_reset)

    run_parser = subparsers.add_parser("run")
    _add_common_db(run_parser)
    run_parser.add_argument("--stream", type=Path, default=DEFAULT_STREAM)
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    run_parser.add_argument(
        "--verification-report", type=Path, default=DEFAULT_VERIFICATION
    )
    run_parser.add_argument("--fresh", action="store_true")
    run_parser.add_argument("--regenerate", action="store_true")
    run_parser.add_argument("--until-index", type=int)
    run_parser.add_argument("--crash-at-index", type=int)
    run_parser.add_argument("--delay-ms", type=int, default=0)
    run_parser.add_argument("--progress-every", type=int, default=10)
    run_parser.add_argument("--quiet", action="store_true")
    run_parser.add_argument("--no-verify", action="store_true")
    run_parser.set_defaults(handler=_command_run)

    report_parser = subparsers.add_parser("report")
    _add_common_db(report_parser)
    report_parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    report_parser.set_defaults(handler=_command_report)

    verify_parser = subparsers.add_parser("verify")
    _add_common_db(verify_parser)
    verify_parser.add_argument("--stream", type=Path, default=DEFAULT_STREAM)
    verify_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify_parser.add_argument(
        "--verification-report", type=Path, default=DEFAULT_VERIFICATION
    )
    verify_parser.add_argument("--until-index", type=int)
    verify_parser.set_defaults(handler=_command_verify)

    inspect_parser = subparsers.add_parser("inspect")
    _add_common_db(inspect_parser)
    inspect_parser.add_argument("--session")
    inspect_parser.set_defaults(handler=_command_inspect)

    recover_parser = subparsers.add_parser("recover")
    _add_common_db(recover_parser)
    recover_parser.add_argument(
        "--plan-only",
        action="store_true",
        help="only print the durable recovery plan",
    )
    recover_parser.set_defaults(handler=_command_recover)

    disconnect_parser = subparsers.add_parser("disconnect")
    _add_common_db(disconnect_parser)
    disconnect_parser.add_argument("--session", required=True)
    disconnect_parser.add_argument("--reason", default="cli_disconnect")
    disconnect_parser.set_defaults(handler=_command_disconnect)

    reconnect_parser = subparsers.add_parser("reconnect")
    _add_common_db(reconnect_parser)
    reconnect_parser.add_argument("--session", required=True)
    reconnect_parser.set_defaults(handler=_command_reconnect)

    ack_parser = subparsers.add_parser("ack")
    _add_common_db(ack_parser)
    ack_parser.add_argument("--session", required=True)
    ack_parser.add_argument("--event-seq", type=int, required=True)
    ack_parser.set_defaults(handler=_command_ack)

    corrupt_parser = subparsers.add_parser("corrupt")
    _add_common_db(corrupt_parser)
    corrupt_parser.add_argument("--session", required=True)
    corrupt_parser.add_argument("--duplicate-seq", type=int)
    corrupt_parser.add_argument("--reverse", action="store_true")
    corrupt_parser.add_argument("--force-resend", action="store_true")
    corrupt_parser.set_defaults(handler=_command_corrupt)

    serve_parser = subparsers.add_parser("serve")
    _add_common_db(serve_parser)
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)
    serve_parser.set_defaults(handler=_command_serve)

    demo_parser = subparsers.add_parser("demo")
    _add_common_db(demo_parser)
    demo_parser.add_argument("--stream", type=Path, default=DEFAULT_STREAM)
    demo_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo_parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    demo_parser.add_argument(
        "--verification-report", type=Path, default=DEFAULT_VERIFICATION
    )
    demo_parser.set_defaults(handler=_command_demo)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except SessionNotFoundError as exc:
        parser.error(f"session not found: {exc.args[0]}")
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
