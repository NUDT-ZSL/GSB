from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import OrchestratorEngine
from .errors import BusinessError
from .generator import GeneratorConfig, generate_inputs


def _print(value: Any) -> None:
    print(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


def _add_common_paths(parser: argparse.ArgumentParser, default_data: str) -> None:
    parser.add_argument("--data-dir", default=default_data)
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite path; defaults to <data-dir>/orchestrator.db",
    )


def _db_path(args: argparse.Namespace) -> Path:
    return Path(args.db) if args.db else Path(args.data_dir) / "orchestrator.db"


def _generate(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        seed=args.seed,
        member_count=args.members,
        device_count=args.devices,
        failure_count=args.failures,
        join_count=args.joins,
        requested_sample_stream_size=args.stream_size,
        capacity_scale_percent=args.capacity_scale_percent,
    )
    result = generate_inputs(args.out, config)
    _print(result)
    return 0


def _init(args: argparse.Namespace) -> int:
    engine = OrchestratorEngine(args.data_dir, _db_path(args))
    try:
        _print(engine.assignments_view())
    finally:
        engine.close()
    return 0


def _advance(args: argparse.Namespace) -> int:
    engine = OrchestratorEngine(args.data_dir, _db_path(args))
    try:
        _print(
            engine.advance(
                event_id=args.event_id,
                expected_sequence=args.sequence,
            )
        )
    finally:
        engine.close()
    return 0


def _simulate(args: argparse.Namespace) -> int:
    engine = OrchestratorEngine(args.data_dir, _db_path(args))
    try:
        while int(engine.state["event_index"]) < len(engine.inputs.events):
            result = engine.advance()
            print(
                json.dumps(
                    {
                        "sequence": result["sequence"],
                        "event_id": result["event_id"],
                        "event_type": result["event_type"],
                        "removed_members": result["removed_members"],
                        "waiting_members": result["waiting_members"],
                        "training": result["training"],
                        "checkpoint": result["checkpoint"],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
        report = engine.report()
        _print(report)
        return 0 if report["continuation_valid"] else 2
    finally:
        engine.close()
    return 0


def _report(args: argparse.Namespace) -> int:
    engine = OrchestratorEngine(args.data_dir, _db_path(args))
    try:
        _print(engine.report())
    finally:
        engine.close()
    return 0


def _checkpoints(args: argparse.Namespace) -> int:
    engine = OrchestratorEngine(args.data_dir, _db_path(args))
    try:
        _print(engine.checkpoints_view())
    finally:
        engine.close()
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api import create_app

    if not args.host.startswith("127.0.0.1"):
        print(
            "warning: this local orchestrator defaults to a loopback address",
            file=sys.stderr,
        )
    uvicorn.run(
        create_app(args.data_dir, _db_path(args)),
        host=args.host,
        port=args.port,
        log_level=args.log_level,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="spectral-orchestrator",
        description="Local spectral training event orchestrator",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generator = subparsers.add_parser(
        "generate",
        help="generate deterministic members, devices, events and sample stream",
    )
    generator.add_argument("--seed", type=int, default=20261203)
    generator.add_argument("--out", default="data")
    generator.add_argument("--members", type=int, default=18)
    generator.add_argument("--devices", type=int, default=6)
    generator.add_argument("--failures", type=int, default=5)
    generator.add_argument("--joins", type=int, default=3)
    generator.add_argument(
        "--stream-size",
        type=int,
        default=0,
        help="minimum pseudo-sample count; 0 selects a safe deterministic size",
    )
    generator.add_argument("--capacity-scale-percent", type=int, default=100)
    generator.set_defaults(handler=_generate)

    init = subparsers.add_parser("init", help="initialize and print the baseline")
    _add_common_paths(init, "data")
    init.set_defaults(handler=_init)

    advance = subparsers.add_parser("advance", help="process exactly one event")
    _add_common_paths(advance, "data")
    advance.add_argument("--event-id", default=None)
    advance.add_argument("--sequence", type=int, default=None)
    advance.set_defaults(handler=_advance)

    simulate = subparsers.add_parser(
        "simulate",
        help="process every event and print the final validity report",
    )
    _add_common_paths(simulate, "data")
    simulate.set_defaults(handler=_simulate)

    report = subparsers.add_parser("report", help="print the validity report")
    _add_common_paths(report, "data")
    report.set_defaults(handler=_report)

    checkpoints = subparsers.add_parser(
        "checkpoints",
        help="list checkpoint integrity metadata and recovery audits",
    )
    _add_common_paths(checkpoints, "data")
    checkpoints.set_defaults(handler=_checkpoints)

    serve = subparsers.add_parser("serve", help="start the loopback FastAPI service")
    _add_common_paths(serve, "data")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--log-level", default="info")
    serve.set_defaults(handler=_serve)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except BusinessError as exc:
        print(
            json.dumps(
                exc.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

