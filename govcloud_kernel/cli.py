"""Command-line interface for the government inference placement kernel."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Any, Callable

from .errors import BusinessError
from .generator import write_inputs
from .graph import build_graph
from .loaders import extract_placement, load_devices, load_project, read_json
from .placement import (
    device_usage_snapshot,
    place_shards,
    placement_totals,
    rationale_summary,
)
from .reference import reference_verify
from .replan import incremental_replan
from .transfer import compute_transfers
from .util import dumps_json, find_project_root, write_json

SCHEMA_VERSION = "1.0"


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise BusinessError(
            code="CLI_ARGUMENT_INVALID",
            message=message,
            path=self.prog,
        )


def _root() -> Path:
    return find_project_root()


def _default_path(name: str) -> str:
    return str(_root() / "examples" / f"{name}.json")


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", help="also write the JSON result to this path")
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit compact JSON instead of indented JSON",
    )


def _add_input_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", default=_default_path("project"))
    parser.add_argument("--devices", default=_default_path("devices"))
    parser.add_argument(
        "--placement",
        help="optional placement JSON; if omitted, place the project first",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _ArgumentParser(
        prog="govcloud-kernel",
        description=(
            "Deterministic shard-graph placement, transfer accounting, incremental "
            "replanning, full comparison, and independent verification."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version="govcloud-kernel 1.0.0",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="generate deterministic inputs and example outputs"
    )
    generate.add_argument("--out-dir", default=str(_root() / "examples"))
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument(
        "--inputs-only",
        action="store_true",
        help="write project/devices/events but skip expected command outputs",
    )
    _add_output_options(generate)

    parse = subparsers.add_parser("parse", help="validate and print the shard graph")
    parse.add_argument("--project", default=_default_path("project"))
    _add_output_options(parse)

    place = subparsers.add_parser("place", help="place all shards on the device ledger")
    place.add_argument("--project", default=_default_path("project"))
    place.add_argument("--devices", default=_default_path("devices"))
    _add_output_options(place)

    transfer = subparsers.add_parser(
        "transfer", help="account dependency-edge transfer bytes and times"
    )
    _add_input_options(transfer)
    _add_output_options(transfer)

    replan = subparsers.add_parser(
        "replan",
        aliases=["incremental-replan", "incremental"],
        help="apply failure/expansion events and replan affected closures",
    )
    _add_input_options(replan)
    replan.add_argument("--events", default=_default_path("events"))
    replan.add_argument(
        "--no-compare",
        dest="include_comparison",
        action="store_false",
        help="skip the full-replan comparison",
    )
    replan.set_defaults(include_comparison=True)
    _add_output_options(replan)

    compare = subparsers.add_parser(
        "compare",
        aliases=["full-compare", "compare-full"],
        help="compare incremental replanning with a full replan shard by shard",
    )
    _add_input_options(compare)
    compare.add_argument("--events", default=_default_path("events"))
    _add_output_options(compare)

    verify = subparsers.add_parser(
        "verify",
        aliases=["independent-verify", "reference"],
        help="run the independent reverse-topological reference verifier",
    )
    _add_input_options(verify)
    _add_output_options(verify)

    run_all = subparsers.add_parser(
        "run-all", help="run the complete acceptance pipeline"
    )
    run_all.add_argument("--project", default=_default_path("project"))
    run_all.add_argument("--devices", default=_default_path("devices"))
    run_all.add_argument("--events", default=_default_path("events"))
    _add_output_options(run_all)
    return parser


def _load_graph(project_path: str):
    project = load_project(project_path)
    graph = build_graph(project)
    return graph


def _placement_payload(result, ledger) -> dict[str, Any]:
    payload = result.to_dict()
    payload["placement_totals"] = placement_totals(result)
    payload["rationale_summary"] = rationale_summary(result)
    payload["devices"] = {
        device.device_id: {
            "rack_id": device.rack_id,
            "device_type": device.device_type,
            "memory_bytes": device.memory_bytes,
            "compute_weight": device.compute_weight,
            "compute_capacity": device.compute_capacity,
            "bandwidth_bytes_per_second": device.bandwidth_bytes_per_second,
            "active": device.active,
        }
        for device in ledger.devices
    }
    return payload


def _parse_command(args: argparse.Namespace) -> dict[str, Any]:
    graph = _load_graph(args.project)
    return graph.to_parse_dict()


def _place_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    graph = _load_graph(args.project)
    ledger = load_devices(args.devices)
    result = place_shards(graph, ledger)
    return _placement_payload(result, ledger), 0


def _initial_placement_for(
    args: argparse.Namespace, graph, ledger
):
    if args.placement:
        raw = read_json(args.placement, "placement")
        placement = extract_placement(raw)
        # Feasibility is checked by the consuming command.
        return placement, None
    result = place_shards(graph, ledger)
    return result.placement, result


def _transfer_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    graph = _load_graph(args.project)
    ledger = load_devices(args.devices)
    placement, result = _initial_placement_for(args, graph, ledger)
    payload = compute_transfers(
        graph, ledger, placement, placement_result=result
    )
    return payload, 0


def _replan_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    graph = _load_graph(args.project)
    ledger = load_devices(args.devices)
    events_payload = read_json(args.events, "events")
    placement, initial_result = _initial_placement_for(args, graph, ledger)
    payload = incremental_replan(
        graph,
        ledger,
        events_payload,
        initial_placement=placement,
        initial_result=initial_result,
        include_full_comparison=args.include_comparison,
    )
    return payload, 0


def _compare_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    graph = _load_graph(args.project)
    ledger = load_devices(args.devices)
    events_payload = read_json(args.events, "events")
    placement, initial_result = _initial_placement_for(args, graph, ledger)
    replan = incremental_replan(
        graph,
        ledger,
        events_payload,
        initial_placement=placement,
        initial_result=initial_result,
        include_full_comparison=True,
    )
    comparison = replan["full_comparison"]
    payload = {
        "project_id": graph.project.project_id,
        "scenario_id": replan.get("scenario_id"),
        "identical": comparison["identical"],
        "placement_identical": comparison["placement_identical"],
        "request_costs_identical": comparison["request_costs_identical"],
        "first_mismatch": comparison["first_mismatch"],
        "differences": comparison["differences"],
        "full_comparison": comparison,
        "incremental_final_placement": replan["final_placement"],
        "incremental_transfer": replan["incremental_transfer"],
        "event_order": replan["event_order"],
        "rationale_summary": replan["rationale_summary"],
    }
    return payload, 0


def _verify_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    graph = _load_graph(args.project)
    ledger = load_devices(args.devices)
    placement, placement_result = _initial_placement_for(args, graph, ledger)
    main_transfer_error: dict[str, Any] | None = None
    reported_transfer: dict[str, Any] | None = None
    try:
        reported_transfer = compute_transfers(
            graph, ledger, placement, placement_result=placement_result
        )
    except BusinessError as exc:
        if exc.exit_code != 3:
            raise
        main_transfer_error = exc.to_dict()
    payload = reference_verify(
        graph,
        ledger,
        placement,
        reported_transfer=reported_transfer,
    )
    payload["reported_transfer"] = reported_transfer
    payload["main_transfer_error"] = main_transfer_error
    exit_code = 0 if payload["main_placement_valid"] else 3
    return payload, exit_code


def _determinism_digest(payload: Any) -> str:
    return hashlib.sha256(
        dumps_json(payload, compact=True).encode("utf-8")
    ).hexdigest()


def _run_all_from_paths(
    project_path: str, devices_path: str, events_path: str
) -> tuple[dict[str, Any], int]:
    graph = _load_graph(project_path)
    ledger = load_devices(devices_path)
    events_payload = read_json(events_path, "events")
    parse_data = graph.to_parse_dict()
    placement_result = place_shards(graph, ledger)
    placement_data = _placement_payload(placement_result, ledger)
    transfer_data = compute_transfers(
        graph,
        ledger,
        placement_result.placement,
        placement_result=placement_result,
    )
    replan_data = incremental_replan(
        graph,
        ledger,
        events_payload,
        initial_result=placement_result,
        include_full_comparison=True,
    )
    replan_replay = incremental_replan(
        graph,
        ledger,
        events_payload,
        initial_result=placement_result,
        include_full_comparison=True,
    )
    reference_data = reference_verify(
        graph,
        ledger,
        placement_result.placement,
        reported_transfer=transfer_data,
    )
    comparison = replan_data["full_comparison"]
    event_order = replan_data["event_order"]
    same_time_failure_before_expansion = True
    timestamps = {event["at_ms"] for event in event_order}
    for timestamp in timestamps:
        group = [event for event in event_order if event["at_ms"] == timestamp]
        types = [event["type"] for event in group]
        if "failure" in types and "expansion" in types:
            last_failure = max(
                index for index, kind in enumerate(types) if kind == "failure"
            )
            first_expansion = min(
                index for index, kind in enumerate(types) if kind == "expansion"
            )
            if last_failure > first_expansion:
                same_time_failure_before_expansion = False
    replay_identical = (
        _determinism_digest(replan_data) == _determinism_digest(replan_replay)
    )
    placement_memory_ok = all(
        item["memory_used_bytes"] <= item["memory_limit_bytes"]
        for item in placement_result.device_usage.values()
    )
    placement_compute_ok = all(
        item["compute_capacity"] is None
        or item["weighted_compute_load"] <= item["compute_capacity"] + 1e-9
        for item in placement_result.device_usage.values()
    )
    checks = {
        "graph_valid": parse_data["validation_summary"]["valid"],
        "placement_memory_within_limits": placement_memory_ok,
        "placement_compute_within_limits": placement_compute_ok,
        "reference_main_placement_valid": reference_data["main_placement_valid"],
        "reference_all_shards_checked": len(reference_data["shard_checks"])
        == len(graph.project.shards),
        "incremental_matches_full_placement": comparison["placement_identical"],
        "incremental_matches_full_request_costs": comparison[
            "request_costs_identical"
        ],
        "same_timestamp_failure_before_expansion": same_time_failure_before_expansion,
        "event_replay_deterministic": replay_identical,
    }
    all_passed = all(checks.values())
    payload = {
        "project_id": graph.project.project_id,
        "parse": parse_data,
        "placement": placement_data,
        "transfer": transfer_data,
        "incremental_replan": replan_data,
        "full_comparison": comparison,
        "independent_verify": reference_data,
        "acceptance": {
            "checks": checks,
            "all_checks_passed": all_passed,
            "event_count": len(event_order),
            "shard_count": len(graph.project.shards),
            "device_count": len(ledger.devices),
            "determinism_sha256": _determinism_digest(replan_data),
        },
        "rationale_summary": placement_data["rationale_summary"],
    }
    return payload, 0 if all_passed else 5


def _run_all_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    return _run_all_from_paths(args.project, args.devices, args.events)


def _expected_envelopes(
    project_path: str, devices_path: str, events_path: str
) -> dict[str, dict[str, Any]]:
    parse_data = _parse_command(argparse.Namespace(project=project_path))
    place_data, _ = _place_command(
        argparse.Namespace(project=project_path, devices=devices_path)
    )
    transfer_data, _ = _transfer_command(
        argparse.Namespace(
            project=project_path,
            devices=devices_path,
            placement=None,
        )
    )
    replan_data, _ = _replan_command(
        argparse.Namespace(
            project=project_path,
            devices=devices_path,
            events=events_path,
            placement=None,
            include_comparison=True,
        )
    )
    compare_data, _ = _compare_command(
        argparse.Namespace(
            project=project_path,
            devices=devices_path,
            events=events_path,
            placement=None,
        )
    )
    verify_data, _ = _verify_command(
        argparse.Namespace(
            project=project_path,
            devices=devices_path,
            placement=None,
        )
    )
    run_all_data, _ = _run_all_from_paths(
        project_path, devices_path, events_path
    )
    return {
        "parse": _envelope("parse", parse_data),
        "placement": _envelope("place", place_data),
        "transfer": _envelope("transfer", transfer_data),
        "incremental-replan": _envelope("replan", replan_data),
        "full-comparison": _envelope("compare", compare_data),
        "independent-verify": _envelope("verify", verify_data),
        "run-all": _envelope("run-all", run_all_data),
    }


def _generate_command(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    out_dir = Path(args.out_dir)
    manifest = write_inputs(out_dir, seed=args.seed)
    if not args.inputs_only:
        project_path = out_dir / "project.json"
        devices_path = out_dir / "devices.json"
        events_path = out_dir / "events.json"
        expected_dir = out_dir / "expected"
        expected = _expected_envelopes(
            str(project_path), str(devices_path), str(events_path)
        )
        expected_files: list[dict[str, Any]] = []
        for name, payload in expected.items():
            path = expected_dir / f"{name}.json"
            write_json(path, payload)
            expected_files.append(
                {
                    "name": name,
                    "path": str(path),
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "bytes": path.stat().st_size,
                }
            )
        manifest["expected_files"] = expected_files
    manifest["output_dir"] = str(out_dir)
    return manifest, 0


def _envelope(command: str, data: Any, *, exit_code: int = 0) -> dict[str, Any]:
    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "exit_code": exit_code,
        "data": data,
    }


def _error_envelope(command: str, error: BusinessError) -> dict[str, Any]:
    return {
        "ok": False,
        "schema_version": SCHEMA_VERSION,
        "command": command,
        "exit_code": error.exit_code,
        "business_code": error.code,
        "error": error.to_dict(),
    }


def _dispatch(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    if args.command == "generate":
        data, code = _generate_command(args)
    elif args.command == "parse":
        data, code = _parse_command(args), 0
    elif args.command == "place":
        data, code = _place_command(args)
    elif args.command == "transfer":
        data, code = _transfer_command(args)
    elif args.command in {"replan", "incremental-replan", "incremental"}:
        data, code = _replan_command(args)
    elif args.command in {"compare", "full-compare", "compare-full"}:
        data, code = _compare_command(args)
    elif args.command in {"verify", "independent-verify", "reference"}:
        data, code = _verify_command(args)
    elif args.command == "run-all":
        data, code = _run_all_command(args)
    else:
        raise BusinessError(
            code="CLI_COMMAND_UNKNOWN",
            message=f"unknown command: {args.command}",
            path="command",
        )
    return _envelope(args.command, data, exit_code=code), code


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    command = "unknown"
    argv = list(sys.argv[1:] if argv is None else argv)
    for token in argv:
        if not token.startswith("-"):
            command = token
            break
    try:
        args = parser.parse_args(argv)
        command = args.command
        payload, exit_code = _dispatch(args)
        text = dumps_json(payload, compact=getattr(args, "compact", False))
        if getattr(args, "out", None):
            write_json(args.out, payload, compact=getattr(args, "compact", False))
        print(text)
        return exit_code
    except BusinessError as exc:
        payload = _error_envelope(command, exc)
        compact = "--compact" in argv
        out_path = None
        if "--out" in argv:
            try:
                out_index = argv.index("--out")
                out_path = argv[out_index + 1]
            except (ValueError, IndexError):
                out_path = None
        if out_path:
            try:
                write_json(out_path, payload, compact=compact)
            except BusinessError:
                pass
        print(dumps_json(payload, compact=compact))
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        error = BusinessError(
            code="INTERNAL_ERROR",
            message=f"unexpected internal error: {type(exc).__name__}: {exc}",
            exit_code=1,
        )
        payload = _error_envelope(command, error)
        print(dumps_json(payload, compact="--compact" in argv))
        if os.environ.get("GOVCLOUD_DEBUG"):
            raise
        return 1
