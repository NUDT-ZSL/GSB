from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .audit import audit_runs, inspect_segment
from .engine import TrainConfig, run_distributed, run_reference
from .synthetic import generate_records


def _add_common_training_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", required=True, help="detector record file")
    parser.add_argument("--output", required=True, help="run output directory")
    parser.add_argument("--accum-window", type=int, default=512)
    parser.add_argument("--micro-batch", type=int, default=8)
    parser.add_argument("--world-size", type=int, default=2)
    parser.add_argument("--epochs", type=int, default=16)
    parser.add_argument("--learning-rate", type=float, default=0.01)
    parser.add_argument("--seed", type=int, default=20261211)
    parser.add_argument("--hidden", type=int, default=256)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--order", choices=("id", "input"), default="id")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cosmic-ray",
        description="Deterministic cosmic-ray intensity training and accounting",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="write a deterministic record file")
    generate.add_argument("--output", required=True)
    generate.add_argument("--unique-segments", type=int, default=16384)
    generate.add_argument("--seed", type=int, default=20261211)

    for name in ("train", "reference", "distributed"):
        train = subparsers.add_parser(name, help=f"run {name} training")
        _add_common_training_arguments(train)
        if name == "reference":
            train.set_defaults(mode="reference")
        elif name == "distributed":
            train.set_defaults(mode="distributed")
        else:
            train.add_argument(
                "--mode", choices=("reference", "distributed"), required=True
            )

    audit = subparsers.add_parser("audit", help="compare reference and candidate runs")
    audit.add_argument("--reference", required=True)
    audit.add_argument("--candidate", required=True)
    audit.add_argument("--output")
    audit.add_argument("--tolerance", type=float, default=1e-5)

    inspect = subparsers.add_parser("inspect", help="look up one segment in a ledger")
    inspect.add_argument("--ledger", required=True)
    inspect.add_argument("--segment-id", required=True)

    acceptance = subparsers.add_parser(
        "acceptance", help="run the full parity, timing and memory matrix"
    )
    acceptance.add_argument("--input", required=True, help="original-scale file")
    acceptance.add_argument("--three-x", required=True, help="three-times-scale file")
    acceptance.add_argument("--output", required=True)
    acceptance.add_argument("--epochs", type=int, default=16)
    acceptance.add_argument("--hidden", type=int, default=256)
    acceptance.add_argument("--threads", type=int, default=1)
    acceptance.add_argument("--seed", type=int, default=20261211)
    acceptance.add_argument("--skip-repeat", action="store_true")
    acceptance.add_argument(
        "--keep-runs",
        action="store_true",
        help="retain per-run ledgers and checkpoints (can be several GiB)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        metadata = generate_records(
            args.output,
            unique_segments=args.unique_segments,
            seed=args.seed,
        )
        print(json.dumps(metadata, indent=2, sort_keys=True))
        return 0
    if args.command in {"train", "reference", "distributed"}:
        mode = args.mode
        config = TrainConfig(
            accum_window=args.accum_window,
            micro_batch=args.micro_batch,
            world_size=args.world_size if mode == "distributed" else 1,
            epochs=args.epochs,
            learning_rate=args.learning_rate,
            seed=args.seed,
            hidden=args.hidden,
            threads=args.threads,
            order=args.order,
            mode=mode,
        )
        if mode == "reference":
            run = run_reference(args.input, config, args.output)
        else:
            run = run_distributed(args.input, config, args.output)
        print(json.dumps(run.result, indent=2, sort_keys=True))
        return 0
    if args.command == "audit":
        result = audit_runs(
            args.reference,
            args.candidate,
            args.output,
            tolerance=args.tolerance,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["aligned"] else 1
    if args.command == "inspect":
        print(
            json.dumps(
                inspect_segment(args.ledger, args.segment_id),
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    if args.command == "acceptance":
        from .acceptance import run_acceptance

        report = run_acceptance(
            args.input,
            args.three_x,
            args.output,
            epochs=args.epochs,
            hidden=args.hidden,
            threads=args.threads,
            seed=args.seed,
            include_repeat=not args.skip_repeat,
            keep_run_artifacts=args.keep_runs,
        )
        print(json.dumps(report["summary"], indent=2, sort_keys=True))
        return 0 if report["all_pass"] else 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
