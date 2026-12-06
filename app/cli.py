from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .config import load_config
from .event_generator import DEFAULT_SEED, write_event_stream
from .metrics import build_metrics_report
from .reference import compare_with_reference, run_reference
from .state_machine import run_kernel
from .validation import (
    load_and_validate,
    load_event_stream,
    validate_devices,
    validate_replicas,
)


def _load(args: argparse.Namespace):
    config = load_config(args.config)
    replicas, devices, errors = load_and_validate(
        args.replicas, args.devices
    )
    if errors:
        return config, replicas, devices, errors, None
    events = load_event_stream(args.events, replicas)
    return config, replicas, devices, [], events


def command_validate(args: argparse.Namespace) -> int:
    with open(args.replicas, "r", encoding="utf-8") as handle:
        replicas_raw = json.load(handle)
    with open(args.devices, "r", encoding="utf-8") as handle:
        devices_raw = json.load(handle)
    replicas_in = (
        replicas_raw if isinstance(replicas_raw, list)
        else replicas_raw.get("replicas", [])
    )
    devices_in = (
        devices_raw if isinstance(devices_raw, list)
        else devices_raw.get("devices", [])
    )
    replicas, replica_errors = validate_replicas(replicas_in)
    devices, device_errors = validate_devices(devices_in)
    errors = replica_errors + device_errors
    result = {
        "code": errors[0].code if errors else 0,
        "valid": not errors,
        "codes": [error.code for error in errors],
        "errors": [error.as_dict() for error in errors],
        "replicas": [
            {
                "replica_id": replica.replica_id,
                "scanner_group": replica.scanner_group,
                "memory_required_mb": replica.memory_required_mb,
                "estimated_slices": replica.estimated_slices,
                "retention_weight": replica.retention_weight,
                "lease_state": "IDLE",
            }
            for replica in replicas
        ],
        "devices": [device.__dict__ for device in devices],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


def command_run(args: argparse.Namespace) -> int:
    config, replicas, devices, errors, events = _load(args)
    if errors:
        print(
            json.dumps(
                {
                    "ok": False,
                    "codes": [error.code for error in errors],
                    "errors": [error.as_dict() for error in errors],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 2
    assert events is not None
    kernel_result = run_kernel(config, replicas, devices, events)
    reference_actions = run_reference(config, replicas, devices, events)
    comparison = compare_with_reference(kernel_result, reference_actions)
    metrics_report = build_metrics_report(
        kernel_result, config, devices[0], replicas
    )
    output = {
        "version": config.ledger_version,
        "events": [event.as_dict() for event in kernel_result.events],
        "leases": [lease.__dict__ for lease in kernel_result.leases],
        "summary": kernel_result.summary,
        "capacity_audit": kernel_result.capacity_audit,
        "reference_comparison": comparison,
        "metrics_report": {
            key: value
            for key, value in metrics_report.items()
            if key != "utilization"
        },
    }
    text = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        print(text)
    healthy = kernel_result.capacity_audit["ok"] and comparison["consistent"]
    return 0 if healthy else 1


def command_generate(args: argparse.Namespace) -> int:
    write_event_stream(args.output, args.seed)
    print(f"wrote {args.output} with seed {args.seed}")
    return 0


def command_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="microseg-lease-lab",
        description="Deterministic microscopy inference lease lab",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run kernel and reference oracle")
    run_parser.add_argument("--config", default="data/config.json")
    run_parser.add_argument("--replicas", default="data/replicas.json")
    run_parser.add_argument("--devices", default="data/devices.json")
    run_parser.add_argument("--events", default="data/events.json")
    run_parser.add_argument("--output")
    run_parser.set_defaults(func=command_run)

    validate_parser = sub.add_parser(
        "validate", help="validate declarations and print business codes"
    )
    validate_parser.add_argument("--replicas", default="data/replicas.json")
    validate_parser.add_argument("--devices", default="data/devices.json")
    validate_parser.set_defaults(func=command_validate)

    generate_parser = sub.add_parser(
        "generate-events", help="write fixed-seed event JSON"
    )
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--output", default="data/events.json")
    generate_parser.set_defaults(func=command_generate)

    serve_parser = sub.add_parser("serve", help="start FastAPI service")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8000)
    serve_parser.add_argument("--reload", action="store_true")
    serve_parser.set_defaults(func=command_serve)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

