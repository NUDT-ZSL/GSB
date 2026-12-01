"""Command-line interface for generation, analysis, replay, and verification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Sequence

from .generator import (
    CONDITION_PROFILES,
    GeneratorConfig,
    generate_dataset,
    load_dataset,
    write_dataset,
)
from .pipeline import run_pipeline
from .storage import trace_task, verify_trace_consistency


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="triscale",
        description=(
            "Deterministic mixed-precision triangular-solve cost, "
            "anomaly, and loss-scaling analysis."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="generate inputs and run the full pipeline"
    )
    run_parser.add_argument("--seed", type=int, default=20261202)
    run_parser.add_argument("--tasks", type=int, default=24)
    run_parser.add_argument("--density", type=float, default=0.18)
    run_parser.add_argument("--anomaly-ratio", type=float, default=0.20)
    run_parser.add_argument(
        "--condition-tier",
        choices=sorted(CONDITION_PROFILES),
        default="medium",
    )
    run_parser.add_argument("--history-runs", type=int, default=6)
    run_parser.add_argument("--steps", type=int, default=10)
    run_parser.add_argument("--initial-scale", type=float, default=128.0)
    run_parser.add_argument("--block-size", type=int, default=8)
    run_parser.add_argument("--growth-interval", type=int, default=3)
    run_parser.add_argument("--output-dir", default="outputs")
    run_parser.add_argument(
        "--input",
        help="optional tasks.json to replay instead of generating new tasks",
    )
    run_parser.add_argument(
        "--quiet", action="store_true", help="only emit output paths"
    )

    trace_parser = subparsers.add_parser(
        "trace", help="replay one task's complete scaling trajectory"
    )
    trace_parser.add_argument("--task-id", required=True)
    trace_parser.add_argument(
        "--db", default="outputs/trajectories.sqlite3"
    )

    generate_parser = subparsers.add_parser(
        "generate", help="write a deterministic task/statistics sample"
    )
    generate_parser.add_argument("--seed", type=int, default=20261202)
    generate_parser.add_argument("--tasks", type=int, default=24)
    generate_parser.add_argument("--density", type=float, default=0.18)
    generate_parser.add_argument("--anomaly-ratio", type=float, default=0.20)
    generate_parser.add_argument(
        "--condition-tier",
        choices=sorted(CONDITION_PROFILES),
        default="medium",
    )
    generate_parser.add_argument("--history-runs", type=int, default=6)
    generate_parser.add_argument("--steps", type=int, default=10)
    generate_parser.add_argument("--output", default="outputs/tasks.json")

    verify_parser = subparsers.add_parser(
        "verify", help="verify persisted trajectories against results.json"
    )
    verify_parser.add_argument("--results", default="outputs/results.json")
    verify_parser.add_argument(
        "--db", default="outputs/trajectories.sqlite3"
    )

    return parser


def _command_run(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        seed=args.seed,
        n_tasks=args.tasks,
        dependency_density=args.density,
        anomaly_ratio=args.anomaly_ratio,
        condition_tier=args.condition_tier,
        history_runs=args.history_runs,
        steps_per_task=args.steps,
    )
    dataset = load_dataset(args.input) if args.input else None
    results = run_pipeline(
        config=config,
        dataset=dataset,
        output_dir=args.output_dir,
        initial_scale=args.initial_scale,
        block_size=args.block_size,
        growth_interval=args.growth_interval,
    )
    output = Path(args.output_dir)
    payload = {
        "output_dir": str(output),
        "tasks_json": str(output / "tasks.json"),
        "results_json": str(output / "results.json"),
        "trajectory_db": str(output / "trajectories.sqlite3"),
        "summary": results["summary"],
    }
    if args.quiet:
        print(payload["output_dir"])
    else:
        print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def _command_generate(args: argparse.Namespace) -> int:
    config = GeneratorConfig(
        seed=args.seed,
        n_tasks=args.tasks,
        dependency_density=args.density,
        anomaly_ratio=args.anomaly_ratio,
        condition_tier=args.condition_tier,
        history_runs=args.history_runs,
        steps_per_task=args.steps,
    )
    dataset = generate_dataset(config)
    output = write_dataset(dataset, args.output)
    payload = {
        "output": str(output),
        "tasks": len(dataset["tasks"]),
        "seed": config.seed,
        "condition_tier": config.condition_tier,
        "injected_anomalies": dataset["metadata"]["injected_anomaly_count"],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def _command_trace(args: argparse.Namespace) -> int:
    try:
        trajectory = trace_task(args.db, args.task_id)
    except KeyError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(trajectory, indent=2, ensure_ascii=False, sort_keys=True))
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    report = verify_trace_consistency(args.results, args.db)
    print(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True))
    return 0 if report["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return _command_run(args)
    if args.command == "generate":
        return _command_generate(args)
    if args.command == "trace":
        return _command_trace(args)
    if args.command == "verify":
        return _command_verify(args)
    parser.error("unknown command")
    return 2
