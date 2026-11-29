"""Command-line interface for the local ParkPhoto toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .batch import run_batch, verify_runs
from .diagnostics import serve_diagnostics
from .generator import generate_dataset
from .imageio import read_json
from .reports import build_inspection_report


def _scalar(value: str) -> Any:
    text = value.strip()
    lowered = text.lower()
    if lowered in {"true", "yes", "on"}:
        return True
    if lowered in {"false", "no", "off"}:
        return False
    if lowered == "none":
        return None
    try:
        return int(text)
    except ValueError:
        pass
    try:
        return float(text)
    except ValueError:
        return value


def _json_argument(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    candidate = Path(value)
    if value.startswith("@"):
        candidate = Path(value[1:])
        text = candidate.read_text(encoding="utf-8")
    elif candidate.exists() and candidate.is_file():
        text = candidate.read_text(encoding="utf-8")
    else:
        text = value
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("parameter payload must be a JSON object")
    return parsed


def _collect_overrides(args: argparse.Namespace) -> dict[str, Any]:
    overrides = _json_argument(getattr(args, "params", None))
    overrides.update(_json_argument(getattr(args, "overrides", None)))
    for item in getattr(args, "override", []) or []:
        if "=" not in item:
            raise ValueError(f"invalid override {item!r}; expected key=value")
        key, value = item.split("=", 1)
        overrides[key.strip()] = _scalar(value)
    return overrides


def _selected_groups(args: argparse.Namespace) -> list[str] | None:
    groups: list[str] = []
    groups.extend(getattr(args, "groups", []) or [])
    groups.extend(getattr(args, "group", []) or [])
    if not groups or any(group.lower() == "all" for group in groups):
        return None
    return list(dict.fromkeys(groups))


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def cmd_generate(args: argparse.Namespace) -> int:
    summary = generate_dataset(
        args.output,
        seed=args.seed,
        groups=_selected_groups(args),
        per_group=args.per_group,
        width=args.width,
        height=args.height,
        supersample=args.supersample,
    )
    _print_json(summary)
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    groups = _selected_groups(args)
    overrides = _collect_overrides(args)
    summary = run_batch(
        args.dataset,
        args.output,
        groups=groups,
        overrides=overrides,
        incremental=not args.full,
        verify_full=not args.no_verify,
    )
    _print_json(summary)
    verification = summary.get("verification") or {}
    if verification and not (
        verification.get("pixel_exact") and verification.get("byte_exact")
    ):
        return 1
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    full_dir = args.full
    incremental_dir = args.incremental
    if full_dir is None or incremental_dir is None:
        if not args.output:
            raise ValueError(
                "provide --output (to infer the last run) or both --full and --incremental"
            )
        output = Path(args.output)
        state = read_json(output / "state.json")
        run_id = state.get("last_run", {}).get("run_id")
        if not run_id:
            raise ValueError("state.json does not contain a last run")
        full_dir = full_dir or output / "verification" / "full"
        incremental_dir = incremental_dir or output / "incremental" / run_id
    result = verify_runs(full_dir, incremental_dir, args.images)
    _print_json(result)
    return 0 if result.get("pixel_exact") and result.get("byte_exact") else 1


def cmd_report(args: argparse.Namespace) -> int:
    output = Path(args.output)
    state = read_json(output / "state.json") if (output / "state.json").exists() else None
    report = build_inspection_report(output, state=state)
    _print_json(report)
    return 0


def cmd_diagnose(args: argparse.Namespace) -> int:
    serve_diagnostics(
        args.dataset,
        args.output,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.output)
    dataset = root / "dataset"
    output = root / "output"
    generated = generate_dataset(
        dataset,
        seed=args.seed,
        groups=["morning", "afternoon", "evening"],
        per_group=args.per_group,
        width=args.width,
        height=args.height,
        supersample=args.supersample,
    )
    print(f"generated: {generated['dataset_dir']}")
    full = run_batch(
        dataset / "data",
        output,
        incremental=False,
        verify_full=True,
    )
    print(
        "full run:",
        full["run_id"],
        "pixel_exact=",
        full["verification"].get("pixel_exact"),
    )
    incremental = run_batch(
        dataset / "data",
        output,
        groups=["morning"],
        overrides={"semi_threshold": 0.52},
        incremental=True,
        verify_full=True,
    )
    print(
        "incremental run:",
        incremental["run_id"],
        "affected=",
        incremental["affected_image_ids"],
        "pixel_exact=",
        incremental["verification"].get("pixel_exact"),
    )
    report = build_inspection_report(output)
    _print_json(
        {
            "demo_root": str(root),
            "dataset": str(dataset / "data"),
            "output": str(output),
            "full_run_id": full["run_id"],
            "incremental_run_id": incremental["run_id"],
            "affected_image_ids": incremental["affected_image_ids"],
            "pixel_exact": incremental["verification"].get("pixel_exact"),
            "passed_images": report["passed_images"],
            "checked_images": report["checked_images"],
        }
    )
    return 0


def cmd_acceptance(args: argparse.Namespace) -> int:
    root = Path(args.output)
    dataset = root / "dataset"
    output = root / "output"
    generate_dataset(
        dataset,
        seed=args.seed,
        groups=["morning", "afternoon", "evening"],
        per_group=2,
        width=512,
        height=384,
        supersample=2,
    )
    full = run_batch(dataset / "data", output, incremental=False, verify_full=True)
    incremental = run_batch(
        dataset / "data",
        output,
        groups=["morning"],
        overrides={"semi_threshold": 0.52},
        incremental=True,
        verify_full=True,
    )
    external = verify_runs(
        output / "verification" / "full",
        output / "incremental" / incremental["run_id"],
        incremental["affected_image_ids"],
    )
    _print_json(
        {
            "acceptance_output": str(output),
            "full_run": full["run_id"],
            "incremental_run": incremental["run_id"],
            "affected_image_ids": incremental["affected_image_ids"],
            "affected_intervals": incremental["affected_intervals"],
            "pixel_exact": external["pixel_exact"],
            "byte_exact": external["byte_exact"],
            "inspection": incremental.get("inspection", {}),
        }
    )
    return 0 if external["pixel_exact"] and external["byte_exact"] else 1


def _add_groups(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--group",
        action="append",
        default=[],
        help="image group to process (repeatable)",
    )
    parser.add_argument(
        "--groups",
        nargs="+",
        default=[],
        help="one or more image groups; use 'all' for all groups",
    )


def _add_overrides(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--override",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="parameter override; supports group:key=value and image@key=value",
    )
    parser.add_argument(
        "--params",
        help="JSON object or @path containing parameter values",
    )
    parser.add_argument(
        "--overrides",
        help="JSON object or @path containing global/group parameter overrides",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parkphoto",
        description=(
            "Deterministic synthetic park-capture generation, transparent-layer "
            "estimation, compositing, incremental batch runs and local diagnostics."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", aliases=["gen"], help="generate deterministic synthetic dataset"
    )
    generate.add_argument("--output", required=True, help="dataset root (data/ is created)")
    generate.add_argument("--seed", type=int, default=20261129)
    generate.add_argument("--per-group", type=int, default=2)
    generate.add_argument("--width", type=int, default=512)
    generate.add_argument("--height", type=int, default=384)
    generate.add_argument("--supersample", type=int, default=2)
    _add_groups(generate)
    generate.set_defaults(func=cmd_generate)

    run = subparsers.add_parser(
        "run", aliases=["batch", "process"], help="run full or incremental batch"
    )
    run.add_argument("--dataset", required=True)
    run.add_argument("--output", required=True)
    mode = run.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true", help="recompute all images")
    mode.add_argument(
        "--incremental",
        action="store_true",
        help="recompute only selected/changed image groups (default)",
    )
    run.add_argument(
        "--no-verify",
        action="store_true",
        help="skip full-reference pixel comparison",
    )
    _add_groups(run)
    _add_overrides(run)
    run.set_defaults(func=cmd_run)

    verify = subparsers.add_parser(
        "verify", help="compare incremental composites with a full rerun"
    )
    verify.add_argument("--full", help="full-reference output directory")
    verify.add_argument("--incremental", help="incremental run directory")
    verify.add_argument("--output", help="batch output dir; infers the latest run")
    verify.add_argument("--images", nargs="+", default=None)
    verify.set_defaults(func=cmd_verify)

    report = subparsers.add_parser(
        "report", aliases=["inspect"], help="build the inspection report"
    )
    report.add_argument("--output", required=True)
    report.set_defaults(func=cmd_report)

    diagnose = subparsers.add_parser(
        "diagnose", aliases=["view"], help="start the local interactive diagnostics server"
    )
    diagnose.add_argument("--dataset", required=True)
    diagnose.add_argument("--output", required=True)
    diagnose.add_argument("--host", default="127.0.0.1")
    diagnose.add_argument("--port", type=int, default=8765)
    diagnose.add_argument("--no-browser", action="store_true")
    diagnose.set_defaults(func=cmd_diagnose)

    demo = subparsers.add_parser(
        "demo", help="generate and run a complete local demonstration"
    )
    demo.add_argument("--output", default="artifacts/parkphoto_demo")
    demo.add_argument("--seed", type=int, default=20261129)
    demo.add_argument("--per-group", type=int, default=2)
    demo.add_argument("--width", type=int, default=512)
    demo.add_argument("--height", type=int, default=384)
    demo.add_argument("--supersample", type=int, default=2)
    demo.set_defaults(func=cmd_demo)

    acceptance = subparsers.add_parser(
        "acceptance", help="run the six-image acceptance workflow"
    )
    acceptance.add_argument("--output", default="artifacts/acceptance_run")
    acceptance.add_argument("--seed", type=int, default=20261129)
    acceptance.set_defaults(func=cmd_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ValueError, FileNotFoundError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


__all__ = ["build_parser", "main"]
