from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import (
    DEFAULT_BASE_SAMPLES,
    DEFAULT_PRODUCTION_SHARDS,
    DEFAULT_SCALE_FACTOR,
    DEFAULT_SEED,
    __version__,
)
from .utils import default_root, repo_root


def _add_root(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=str(default_root()), help="kernel workspace root")


def cmd_prepare(args: argparse.Namespace) -> int:
    from .data_generation import prepare_workspace

    summary = prepare_workspace(
        args.root,
        base_samples=args.base_samples,
        scale_factor=args.scale_factor,
        seed=args.seed,
    )
    print(f"[prepare] base={summary['base_samples']} scaled={summary['scaled_samples']} shards={summary['shard_counts']}")
    return 0


def cmd_reference(args: argparse.Namespace) -> int:
    from .inference import run_reference

    metrics = run_reference(
        args.root,
        args.batch,
        threads=args.threads,
        timing_repeats=args.timing_repeats,
    )
    print(f"[reference] metrics={metrics}")
    return 0


def cmd_matrix(args: argparse.Namespace) -> int:
    from .matrix import run_matrix

    summary = run_matrix(
        args.root,
        args.batch,
        args.matrix_id,
        production_shards=args.production_shards,
        performance_repeats=args.performance_repeats,
        start_method=args.start_method,
    )
    return 0 if summary["all_cases_pass"] else 2


def cmd_run_config(args: argparse.Namespace) -> int:
    from .inference import run_shard_config

    config = {
        "shard_count": args.shard_count,
        "delivery_strategy": args.delivery_strategy,
        "delivery_seed": args.delivery_seed,
        "intra_strategy": args.intra_strategy,
        "intra_seed": args.intra_seed,
        "worker_threads": args.worker_threads,
    }
    report = run_shard_config(
        args.root,
        args.batch,
        config,
        run_dir=args.run_dir,
        start_method=args.start_method,
    )
    print(report["run_dir"])
    return 0 if report["pass"] else 2


def cmd_evaluate(args: argparse.Namespace) -> int:
    from .evaluation import evaluate_matrix

    output_dir = Path(args.output_dir) if args.output_dir else Path(args.root) / "acceptance" / args.matrix_id
    verdict = evaluate_matrix(args.root, args.matrix_id, output_dir)
    print(f"[evaluate] decision={verdict['decision']} report={output_dir / 'ACCEPTANCE_REPORT.md'}")
    return 0 if verdict["go_live"] or not args.require_go_live else 3


def cmd_verify_run(args: argparse.Namespace) -> int:
    from .verification import verify_run_directory

    check = verify_run_directory(args.root, args.run_dir)
    print(check)
    return 0 if check["account_recomputation_pass"] else 2


def _run_phase(command: list[str]) -> None:
    env = os.environ.copy()
    root = str(repo_root())
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    print("[acceptance] $ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=root, env=env, check=True)


def cmd_acceptance(args: argparse.Namespace) -> int:
    matrix_id = args.matrix_id or datetime.now(timezone.utc).strftime("accept-%Y%m%dT%H%M%S")
    python = sys.executable
    root = str(Path(args.root).resolve())
    common = [python, "-m", "parcel_shard_kernel.cli"]

    _run_phase(
        common
        + [
            "prepare",
            "--root",
            root,
            "--base-samples",
            str(args.base_samples),
            "--scale-factor",
            str(args.scale_factor),
            "--seed",
            str(args.seed),
        ]
    )

    for batch in ("base", "scaled"):
        _run_phase(
            common
            + [
                "reference",
                "--root",
                root,
                "--batch",
                batch,
                "--threads",
                str(args.reference_threads),
                "--timing-repeats",
                str(args.reference_timing_repeats),
            ]
        )
        _run_phase(
            common
            + [
                "matrix",
                "--root",
                root,
                "--batch",
                batch,
                "--matrix-id",
                matrix_id,
                "--production-shards",
                str(args.production_shards),
                "--performance-repeats",
                str(args.performance_repeats),
                "--start-method",
                args.start_method,
            ]
        )

    output_dir = Path(root) / "acceptance" / matrix_id
    evaluate_command = common + [
        "evaluate",
        "--root",
        root,
        "--matrix-id",
        matrix_id,
        "--output-dir",
        str(output_dir),
    ]
    if args.require_go_live:
        evaluate_command.append("--require-go-live")
    _run_phase(evaluate_command)

    verdict_path = output_dir / "final_verdict.json"
    import json

    verdict = json.loads(verdict_path.read_text(encoding="utf-8"))
    print(f"[acceptance] matrix_id={matrix_id} decision={verdict['decision']}")
    print(f"[acceptance] report={output_dir / 'ACCEPTANCE_REPORT.md'}")
    return 0 if verdict["go_live"] else 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parcel_shard_kernel",
        description="Local reproducible parcel shard inference and acceptance kernel",
    )
    parser.add_argument("--version", action="version", version=f"parcel-shard-kernel {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    prepare_parser = subparsers.add_parser("prepare", help="generate batches and deterministic model/shards")
    _add_root(prepare_parser)
    prepare_parser.add_argument("--base-samples", type=int, default=DEFAULT_BASE_SAMPLES)
    prepare_parser.add_argument("--scale-factor", type=int, default=DEFAULT_SCALE_FACTOR)
    prepare_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    prepare_parser.set_defaults(func=cmd_prepare)

    reference_parser = subparsers.add_parser("reference", help="run single-process full-parameter reference")
    _add_root(reference_parser)
    reference_parser.add_argument("--batch", choices=("base", "scaled"), required=True)
    reference_parser.add_argument("--threads", type=int, default=1)
    reference_parser.add_argument("--timing-repeats", type=int, default=1)
    reference_parser.set_defaults(func=cmd_reference)

    matrix_parser = subparsers.add_parser("matrix", help="run required shard/order matrix")
    _add_root(matrix_parser)
    matrix_parser.add_argument("--batch", choices=("base", "scaled"), required=True)
    matrix_parser.add_argument("--matrix-id", required=True)
    matrix_parser.add_argument("--production-shards", type=int, default=DEFAULT_PRODUCTION_SHARDS)
    matrix_parser.add_argument("--performance-repeats", type=int, default=3)
    matrix_parser.add_argument("--start-method", choices=("fork", "spawn", "forkserver"), default="fork")
    matrix_parser.set_defaults(func=cmd_matrix)

    config_parser = subparsers.add_parser("run-config", help="run one explicit shard configuration")
    _add_root(config_parser)
    config_parser.add_argument("--batch", choices=("base", "scaled"), required=True)
    config_parser.add_argument("--shard-count", type=int, required=True)
    config_parser.add_argument("--delivery-strategy", choices=("manifest_delivery", "shuffle"), default="shuffle")
    config_parser.add_argument("--delivery-seed", type=int, default=20261209)
    config_parser.add_argument("--intra-strategy", choices=("delivery_forward", "reverse", "sample_id_asc", "barcode_asc", "hash"), default="reverse")
    config_parser.add_argument("--intra-seed", type=int, default=41027)
    config_parser.add_argument("--worker-threads", type=int, default=1)
    config_parser.add_argument("--run-dir")
    config_parser.add_argument("--start-method", choices=("fork", "spawn", "forkserver"), default="fork")
    config_parser.set_defaults(func=cmd_run_config)

    evaluate_parser = subparsers.add_parser("evaluate", help="aggregate matrix and write verdict/report")
    _add_root(evaluate_parser)
    evaluate_parser.add_argument("--matrix-id", required=True)
    evaluate_parser.add_argument("--output-dir")
    evaluate_parser.add_argument("--require-go-live", action="store_true")
    evaluate_parser.set_defaults(func=cmd_evaluate)

    verify_parser = subparsers.add_parser("verify-run", help="recompute one run account from inputs")
    _add_root(verify_parser)
    verify_parser.add_argument("--run-dir", required=True)
    verify_parser.set_defaults(func=cmd_verify_run)

    acceptance_parser = subparsers.add_parser("acceptance", help="run full local acceptance pipeline")
    _add_root(acceptance_parser)
    acceptance_parser.add_argument("--matrix-id")
    acceptance_parser.add_argument("--base-samples", type=int, default=DEFAULT_BASE_SAMPLES)
    acceptance_parser.add_argument("--scale-factor", type=int, default=DEFAULT_SCALE_FACTOR)
    acceptance_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    acceptance_parser.add_argument("--production-shards", type=int, default=DEFAULT_PRODUCTION_SHARDS)
    acceptance_parser.add_argument("--performance-repeats", type=int, default=5)
    acceptance_parser.add_argument("--reference-threads", type=int, default=1)
    acceptance_parser.add_argument("--reference-timing-repeats", type=int, default=5)
    acceptance_parser.add_argument("--start-method", choices=("fork", "spawn", "forkserver"), default="fork")
    acceptance_parser.add_argument("--require-go-live", action="store_true")
    acceptance_parser.set_defaults(func=cmd_acceptance)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
