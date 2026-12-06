"""Command-line interface for generation, analysis and run comparison."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import PotteryError
from .generator import GeneratorConfig, generate_dataset
from .joint_matrix import JointMatrixConfig
from .nmf import NMFConfig
from .pipeline import PipelineConfig, compare_runs, run_pipeline


def _parse_rank_values(values: Sequence[str]) -> tuple[int, ...]:
    tokens: list[str] = []
    for value in values:
        tokens.extend(part for part in str(value).replace(";", ",").split(",") if part.strip())
    try:
        ranks = tuple(int(token.strip()) for token in tokens)
    except ValueError as exc:
        raise ValueError(f"invalid rank sequence: {values}") from exc
    if not ranks:
        raise ValueError("rank sequence must not be empty")
    if len(set(ranks)) != len(ranks):
        raise ValueError("rank sequence must not contain duplicates")
    if any(rank < 1 for rank in ranks):
        raise ValueError("rank values must be positive")
    return ranks


def _parse_cluster_range(value: str) -> tuple[int, int]:
    text = value.strip().replace("..", ":")
    separator = ":" if ":" in text else "-" if "-" in text else None
    if separator is None:
        raise ValueError("cluster range must look like '2:6' or '2-6'")
    left, right = text.split(separator, 1)
    k_min, k_max = int(left), int(right)
    if k_min < 1 or k_max < k_min:
        raise ValueError("invalid cluster range")
    return k_min, k_max


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pottery_nmf",
        description=(
            "Reproducible pottery morphology cleaning, NMF, clustering and "
            "cross-checking."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a fixed-seed dataset")
    generate.add_argument("--seed", type=int, default=20261207)
    generate.add_argument("--output-dir", "--outdir", dest="output_dir", default="data/generated")
    generate.add_argument(
        "--n-artifacts", "--artifacts", dest="n_artifacts", type=int, default=96
    )
    generate.add_argument("--n-types", type=int, default=4)
    generate.add_argument(
        "--layers",
        default="L1,L2,L3,L4",
        help="comma-separated layer names",
    )
    generate.add_argument("--missing-rate", type=float, default=0.08)
    generate.add_argument("--outlier-rate", type=float, default=0.025)
    generate.add_argument("--ambiguity-rate", type=float, default=0.08)
    generate.add_argument("--manual-error-rate", type=float, default=0.05)
    generate.add_argument("--layer-uncertain-rate", type=float, default=0.10)

    run = subparsers.add_parser("run", help="clean inputs, solve NMF and cluster")
    run.add_argument("--input-dir", default="data/generated")
    run.add_argument("--results-dir", default="results")
    run.add_argument(
        "--ranks",
        "--rank-sequence",
        dest="ranks",
        nargs="+",
        default=["2", "3", "4", "5", "6"],
        help="rank sequence, e.g. '--ranks 2 3 4 5 6' or '--ranks 2,3,4'",
    )
    run.add_argument("--selected-rank", type=int)
    run.add_argument("--cluster-range", default="2:6")
    run.add_argument("--k-min", type=int)
    run.add_argument("--k-max", type=int)
    run.add_argument("--selected-k", type=int)
    run.add_argument("--min-cluster-fraction", type=float, default=0.05)
    run.add_argument("--confidence-threshold", type=float, default=0.50)
    run.add_argument("--max-iter", type=int, default=500)
    run.add_argument("--tolerance", type=float, default=1.0e-8)
    run.add_argument("--denominator-floor", type=float, default=1.0e-12)
    run.add_argument("--random-state", type=int, default=20261207)
    run.add_argument("--morphology-weight", type=float, default=1.0)
    run.add_argument("--cooccurrence-weight", type=float, default=0.35)
    run.add_argument("--component-top-n", type=int, default=6)
    run.add_argument("--group-top-n", type=int, default=3)
    run.add_argument("--run-id")
    run.add_argument("--compare-to", help="baseline run identifier")
    run.add_argument(
        "--no-auto-compare",
        action="store_true",
        help="do not compare against results/latest_run.json",
    )

    compare = subparsers.add_parser("compare", help="compare two persisted runs")
    compare.add_argument("--results-dir", default="results")
    compare.add_argument("--run-a", required=True)
    compare.add_argument("--run-b", required=True)

    list_runs = subparsers.add_parser("list-runs", help="list persisted run identifiers")
    list_runs.add_argument("--results-dir", default="results")

    show = subparsers.add_parser("show", help="print a persisted run summary")
    show.add_argument("--results-dir", default="results")
    show.add_argument("--run-id", required=True)
    return parser


def _command_generate(args: argparse.Namespace) -> dict[str, object]:
    layers = tuple(
        part.strip() for part in str(args.layers).split(",") if part.strip()
    )
    config = GeneratorConfig(
        seed=args.seed,
        n_artifacts=args.n_artifacts,
        n_types=args.n_types,
        layers=layers,
        missing_rate=args.missing_rate,
        outlier_rate=args.outlier_rate,
        ambiguity_rate=args.ambiguity_rate,
        manual_error_rate=args.manual_error_rate,
        layer_uncertain_rate=args.layer_uncertain_rate,
    )
    return generate_dataset(args.output_dir, config)


def _command_run(args: argparse.Namespace) -> dict[str, object]:
    ranks = _parse_rank_values(args.ranks)
    if args.k_min is not None or args.k_max is not None:
        if args.k_min is None or args.k_max is None:
            raise ValueError("both --k-min and --k-max are required together")
        k_min, k_max = args.k_min, args.k_max
    else:
        k_min, k_max = _parse_cluster_range(args.cluster_range)
    nmf_config = NMFConfig(
        max_iter=args.max_iter,
        tolerance=args.tolerance,
        denominator_floor=args.denominator_floor,
        random_state=args.random_state,
    )
    config = PipelineConfig(
        rank_sequence=ranks,
        selected_rank=args.selected_rank,
        k_min=k_min,
        k_max=k_max,
        selected_k=args.selected_k,
        min_cluster_fraction=args.min_cluster_fraction,
        confidence_threshold=args.confidence_threshold,
        component_top_n=args.component_top_n,
        group_top_n=args.group_top_n,
        nmf=nmf_config,
        joint=JointMatrixConfig(
            morphology_weight=args.morphology_weight,
            cooccurrence_weight=args.cooccurrence_weight,
        ),
        run_id=args.run_id,
        compare_to=args.compare_to,
        auto_compare_previous=not args.no_auto_compare,
    )
    return run_pipeline(args.input_dir, args.results_dir, config)


def _command_list(args: argparse.Namespace) -> dict[str, object]:
    runs_dir = Path(args.results_dir) / "runs"
    entries: list[dict[str, object]] = []
    if runs_dir.exists():
        for path in sorted(runs_dir.iterdir(), key=lambda item: item.name):
            manifest_path = path / "run_manifest.json"
            if not path.is_dir() or not manifest_path.exists():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            entries.append(
                {
                    "run_id": manifest.get("run_id"),
                    "selected_rank": manifest.get("selected_rank"),
                    "selected_k": manifest.get("selected_k"),
                    "input_fingerprint": manifest.get("input_fingerprint"),
                }
            )
    return {"status": "ok", "runs": entries}


def _command_show(args: argparse.Namespace) -> dict[str, object]:
    summary_path = Path(args.results_dir) / "runs" / args.run_id / "reports" / "summary.json"
    if not summary_path.exists():
        raise PotteryError(
            f"run not found: {args.run_id}",
            code="RUN_NOT_FOUND",
            details={"run_id": args.run_id},
        )
    return json.loads(summary_path.read_text(encoding="utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            payload = _command_generate(args)
        elif args.command == "run":
            payload = _command_run(args)
        elif args.command == "compare":
            payload = compare_runs(args.results_dir, args.run_a, args.run_b)
        elif args.command == "list-runs":
            payload = _command_list(args)
        elif args.command == "show":
            payload = _command_show(args)
        else:
            parser.error(f"unknown command: {args.command}")
            return 2
    except PotteryError as exc:
        _print_json(exc.as_dict())
        return exc.exit_code
    except (ValueError, KeyError, OSError) as exc:
        _print_json(
            {
                "status": "error",
                "code": "INVALID_ARGUMENT",
                "message": str(exc),
            }
        )
        return 2
    _print_json(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
