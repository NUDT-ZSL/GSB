"""Command line entry points for generation, reconciliation and inspection."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping

from .canonical import canonicalize_events
from .engine import EndpointKernel
from .generator import GeneratorConfig, generate_dataset, write_dataset
from .input import (
    Bundle,
    InputError,
    bundle_from_dict,
    load_bundle,
    load_companion_events,
    load_metadata,
)
from .storage import FileStore, StorageError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m endpoint_kernel",
        description="Endpoint visibility reconciliation kernel (stdlib only)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="generate deterministic events, subscriptions and truth"
    )
    generate.add_argument("--out", default="data", help="output directory")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--events", type=int, default=1200)
    generate.add_argument("--endpoints", type=int, default=24)
    generate.add_argument("--agents", type=int, default=6)
    generate.add_argument("--max-arrival-delay", type=int, default=18)
    generate.add_argument("--duplicate-rate", type=float, default=0.12)
    generate.add_argument("--subscription-changes", type=int, default=8)
    generate.add_argument("--offline-agents", type=int, default=2)
    generate.add_argument("--offline-duration", type=int, default=36)
    generate.add_argument("--lag-threshold", type=int, default=24)
    generate.add_argument("--delay-limit", type=int, default=25)
    generate.add_argument(
        "--scenario",
        choices=[
            "full",
            "out_of_order",
            "duplicates",
            "gap",
            "subscription",
            "offline",
        ],
        default="full",
    )

    run = subparsers.add_parser(
        "run", help="ingest a bundle (or separate files) and commit views atomically"
    )
    _add_common_input_arguments(run)
    _add_kernel_arguments(run)
    run.add_argument("--batch", help="additional JSON/JSONL event batch after the main input")
    run.add_argument("--report", help="write the complete JSON report to this path")
    run.add_argument("--json", action="store_true", help="print the complete report as JSON")

    sync = subparsers.add_parser(
        "sync", help="force a full snapshot rebuild for one known agent"
    )
    _add_common_input_arguments(sync)
    _add_kernel_arguments(sync)
    sync.add_argument("--agent", required=True)
    sync.add_argument("--reason", default="MANUAL")
    sync.add_argument("--report")
    sync.add_argument("--json", action="store_true")

    inspect = subparsers.add_parser(
        "inspect", help="restore committed views and print a report without ingesting"
    )
    _add_common_input_arguments(inspect)
    _add_kernel_arguments(inspect)
    inspect.add_argument("--report")
    inspect.add_argument("--json", action="store_true")

    canonical = subparsers.add_parser(
        "canonicalize", help="order/dedupe an event batch and show explicit holes"
    )
    canonical.add_argument("--input", help="bundle JSON or events JSONL")
    canonical.add_argument("--events", help="JSON/JSONL event stream")
    canonical.add_argument("--json", action="store_true")
    return parser


def _add_common_input_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", help="all-in-one bundle JSON")
    parser.add_argument("--events", help="event stream JSON or JSONL")
    parser.add_argument("--subscriptions", help="subscription/availability metadata JSON")
    parser.add_argument("--snapshots", help="snapshot metadata JSON")
    parser.add_argument("--agents", help="agent registry JSON")
    parser.add_argument("--truth", help="reference truth JSON (never drives state)")


def _add_kernel_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--state-dir", default="state", help="persistent state directory")
    parser.add_argument(
        "--lag-threshold",
        type=int,
        help="snapshot trigger threshold (default: bundle config)",
    )
    parser.add_argument(
        "--delay-limit",
        type=int,
        help="visibility delay alert limit (default: bundle config)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="start from empty state instead of restoring committed_state.json",
    )


def _load_input(args: argparse.Namespace) -> Bundle:
    if args.input:
        if args.events:
            raise InputError(
                "E_INVALID_INPUT", "use either --input or --events, not both"
            )
        return load_bundle(args.input)
    if not args.events:
        raise InputError(
            "E_INVALID_INPUT",
            "provide --input bundle.json or --events plus companion metadata",
        )

    events = load_companion_events(args.events)
    subscriptions_meta = load_metadata(getattr(args, "subscriptions", None))
    snapshots_meta = load_metadata(getattr(args, "snapshots", None))
    agents_meta = load_metadata(getattr(args, "agents", None))
    truth = load_metadata(getattr(args, "truth", None)) or None

    data: dict[str, Any] = {
        "events": [event.as_dict() for event in events],
        "agents": agents_meta.get("agents", subscriptions_meta.get("agents")),
        "subscriptions": subscriptions_meta.get("subscriptions", []),
        "offline_windows": subscriptions_meta.get("offline_windows", []),
        "initial_endpoints": subscriptions_meta.get("initial_endpoints", {}),
        "snapshots": snapshots_meta.get("snapshots", []),
        "truth": truth,
    }
    return bundle_from_dict(data, source=args.events)


def _make_kernel(args: argparse.Namespace, bundle: Bundle) -> EndpointKernel:
    # --reset only ignores the old image in memory.  A new successful commit
    # atomically replaces it; a rejected batch leaves it intact on disk.
    store = FileStore(args.state_dir)
    return EndpointKernel(
        bundle,
        store,
        lag_threshold=args.lag_threshold,
        delay_limit=args.delay_limit,
        resume=not args.reset,
    )


def _write_json(path: str | Path, value: Mapping[str, Any]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary = destination.with_name(f".{destination.name}.tmp.{os.getpid()}")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, destination)


def _print_summary(report: Mapping[str, Any], *, error: Mapping[str, Any] | None = None) -> None:
    if error:
        print(f"ERROR {error.get('code')}: {error.get('message')}")
        details = error.get("details") or {}
        for hole in details.get("holes", []):
            print(
                f"HOLE {hole.get('after_version')}..{hole.get('before_version')}"
                f" missing={hole.get('missing_count')}"
            )
    print(
        "status={status} commit_seq={seq} global_version={version} restored={restored}".format(
            status="error" if error else "ok",
            seq=report.get("commit_seq"),
            version=report.get("global_version"),
            restored=report.get("restored_from_store"),
        )
    )
    canonical = report.get("canonical") or {}
    if canonical:
        print(
            "canonical: ordered={ordered} duplicates={duplicates} holes={holes}".format(
                ordered=len(canonical.get("ordered_events", [])),
                duplicates=len(canonical.get("duplicates", [])),
                holes=len(canonical.get("holes", [])),
            )
        )
    for agent, view in sorted((report.get("views") or {}).items()):
        print(
            f"view {agent}: version={view['version']} endpoints="
            f"{len(view['endpoints'])} lag={view['lag']}"
        )
    visibility = report.get("visibility") or {}
    print(
        "visibility: over_limit={over} lagging={lag}".format(
            over=visibility.get("over_limit_agents", []),
            lag=visibility.get("lagging_agents", []),
        )
    )
    snapshots = report.get("snapshots") or {}
    print(
        "snapshots: sync_count={count} all_consistent={consistent}".format(
            count=snapshots.get("sync_count"),
            consistent=snapshots.get("all_consistent"),
        )
    )
    differences = report.get("difference_report") or {}
    print(
        "differences: count={count} alerts={alerts}".format(
            count=differences.get("difference_count"),
            alerts=[alert.get("severity") for alert in differences.get("alerts", [])],
        )
    )


def _handle_generate(args: argparse.Namespace) -> int:
    value = generate_dataset(
        GeneratorConfig(
            seed=args.seed,
            events=args.events,
            endpoints=args.endpoints,
            agents=args.agents,
            max_arrival_delay=args.max_arrival_delay,
            duplicate_rate=args.duplicate_rate,
            subscription_changes=args.subscription_changes,
            offline_agents=args.offline_agents,
            offline_duration=args.offline_duration,
            lag_threshold=args.lag_threshold,
            delay_limit=args.delay_limit,
            scenario=args.scenario,
        )
    )
    files = write_dataset(value, args.out)
    print(
        json.dumps(
            {
                "ok": True,
                "seed": args.seed,
                "scenario": args.scenario,
                "files": {name: str(path) for name, path in sorted(files.items())},
                "diagnostics": value["diagnostics"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _handle_run(args: argparse.Namespace) -> int:
    bundle = _load_input(args)
    kernel = _make_kernel(args, bundle)
    result = kernel.ingest_bundle()
    if not result.get("ok"):
        report = kernel.report()
        report["last_ingest"] = result
        if args.report:
            _write_json(args.report, report)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            _print_summary(report, error=result)
        return 2

    if args.batch:
        batch_events = load_companion_events(args.batch)
        batch_result = kernel.apply_batch(batch_events)
        if not batch_result.get("ok"):
            report = kernel.report()
            report["last_ingest"] = batch_result
            if args.report:
                _write_json(args.report, report)
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
            else:
                _print_summary(report, error=batch_result)
            return 2
        result = batch_result

    report = kernel.report()
    report["last_ingest"] = result
    if args.report:
        _write_json(args.report, report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_summary(report)
        if args.report:
            print(f"report={args.report}")
    return 0


def _handle_sync(args: argparse.Namespace) -> int:
    bundle = _load_input(args)
    kernel = _make_kernel(args, bundle)
    result = kernel.sync_agent(args.agent, reason=args.reason)
    report = kernel.report()
    report["last_sync"] = result
    if not result.get("ok"):
        if args.report:
            _write_json(args.report, report)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print(f"ERROR {result.get('code')}: {result.get('message')}")
        return 2
    if args.report:
        _write_json(args.report, report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        sync = result["sync"]
        print(
            "sync {agent}: {before} -> {after} via snapshot {snapshot} "
            "consistent={consistent}".format(
                agent=sync["agent_id"],
                before=sync["before_version"],
                after=sync["after_version"],
                snapshot=sync["snapshot_version"],
                consistent=sync["consistent_with_direct_replay"],
            )
        )
    return 0


def _handle_inspect(args: argparse.Namespace) -> int:
    bundle = _load_input(args)
    kernel = _make_kernel(args, bundle)
    report = kernel.report()
    if args.report:
        _write_json(args.report, report)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_summary(report)
        if args.report:
            print(f"report={args.report}")
    return 0


def _handle_canonicalize(args: argparse.Namespace) -> int:
    if args.input:
        bundle = load_bundle(args.input)
        events = bundle.events
    elif args.events:
        events = load_companion_events(args.events)
    else:
        raise InputError("E_INVALID_INPUT", "provide --input or --events")
    result = canonicalize_events(events)
    payload = result.as_dict()
    payload["ok"] = not result.has_gap
    payload["code"] = "E_GAP" if result.has_gap else None
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            f"ordered={len(result.ordered_events)} "
            f"duplicates={len(result.duplicates)} holes={len(result.holes)}"
        )
        for hole in result.holes:
            print(
                f"HOLE {hole.after_version}..{hole.before_version} "
                f"missing={hole.missing_count}"
            )
    return 2 if result.has_gap else 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _handle_generate(args)
        if args.command == "run":
            return _handle_run(args)
        if args.command == "sync":
            return _handle_sync(args)
        if args.command == "inspect":
            return _handle_inspect(args)
        if args.command == "canonicalize":
            return _handle_canonicalize(args)
        parser.error(f"unknown command {args.command}")
        return 1
    except InputError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    except StorageError as exc:
        print(f"ERROR E_STORAGE: {exc}", file=sys.stderr)
        return 1
