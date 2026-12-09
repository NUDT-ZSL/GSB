from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .acceptance import run_full_acceptance, run_resource_benchmark
from .config import DATA_ROOT, PROFILES, TrainConfig
from .corpus import generate_boundary_corpus, generate_profile_corpus
from .io_utils import write_json
from .parallel import run_parallel_training
from .reference import run_reference_training
from .stream import load_corpus, query_attribution
from .verify import compare_runs


def _config_from_args(args: argparse.Namespace) -> TrainConfig:
    return TrainConfig(
        microbatch_size=args.microbatch_size,
        window_microbatches=args.window_microbatches,
        worker_count=args.workers,
        learning_rate=args.learning_rate,
        seed=args.seed,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Spacecraft trial-step multiprocess release audit")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate-corpus", help="Generate a deterministic profile corpus")
    generate.add_argument("--profile", choices=sorted(PROFILES), default="stress_max")
    generate.add_argument("--root", default=None)
    generate.add_argument("--arrival-variant", choices=["causal_interleaved", "fully_shuffled_alt"], default="causal_interleaved")

    boundary = subparsers.add_parser("generate-boundary", help="Generate one or all boundary corpora")
    boundary.add_argument("--case", default="all")
    boundary.add_argument("--root", default=None)

    reference = subparsers.add_parser("reference", help="Run independent single-process sequential reference")
    reference.add_argument("--corpus", required=True)
    reference.add_argument("--out", required=True)
    reference.add_argument("--microbatch-size", type=int, default=8)
    reference.add_argument("--window-microbatches", type=int, default=2)
    reference.add_argument("--workers", type=int, default=2)
    reference.add_argument("--learning-rate", type=float, default=0.05)
    reference.add_argument("--seed", type=int, default=20261210)

    parallel = subparsers.add_parser("parallel", help="Run fork-based multiprocess data-parallel training")
    parallel.add_argument("--corpus", required=True)
    parallel.add_argument("--out", required=True)
    parallel.add_argument("--microbatch-size", type=int, default=8)
    parallel.add_argument("--window-microbatches", type=int, default=2)
    parallel.add_argument("--workers", type=int, default=2)
    parallel.add_argument("--learning-rate", type=float, default=0.05)
    parallel.add_argument("--seed", type=int, default=20261210)
    parallel.add_argument("--fault", choices=["none", "duplicate_shared_gradient", "missing_shared_gradient", "double_optimizer_commit", "missing_optimizer_commit"], default="none")
    parallel.add_argument("--fault-window", type=int, default=1)
    parallel.add_argument("--fault-rank", type=int, default=0)

    verify = subparsers.add_parser("verify-pair", help="Run reference and parallel in one process and compare")
    verify.add_argument("--corpus", required=True)
    verify.add_argument("--out", default=None)
    verify.add_argument("--microbatch-size", type=int, default=8)
    verify.add_argument("--window-microbatches", type=int, default=2)
    verify.add_argument("--workers", type=int, default=2)

    query = subparsers.add_parser("query-attribution", help="Cross-read attribution and quota credentials")
    query.add_argument("--corpus", required=True)
    query.add_argument("--step-id", default=None)
    query.add_argument("--experiment-id", default=None)
    query.add_argument("--quota-token", default=None)

    subparsers.add_parser("acceptance", help="Run the complete acceptance matrix and write reports")
    resource_benchmark = subparsers.add_parser("benchmark-resource", help="Run standalone time and RSS budget benchmark")

    args = parser.parse_args(argv)

    if args.command == "generate-corpus":
        root = args.root or DATA_ROOT / args.profile
        manifest = generate_profile_corpus(root, args.profile, arrival_variant=args.arrival_variant)
        print(json.dumps({"root": str(root), "counts": manifest["counts"]}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "generate-boundary":
        cases = [
            "single_parameter_fragment",
            "all_padding_positions",
            "steps_lt_microbatch",
            "equal_fragment_lengths",
            "single_step",
            "mixed_boundary_tail",
        ]
        selected = cases if args.case == "all" else [args.case]
        for case in selected:
            root = Path(args.root) / case if args.root else DATA_ROOT / "boundary" / case
            manifest = generate_boundary_corpus(root, case)
            print(json.dumps({"case": case, "root": str(root), "counts": manifest["counts"]}, ensure_ascii=False))
        return 0

    if args.command == "reference":
        result = run_reference_training(args.corpus, _config_from_args(args), args.out)
        print(json.dumps({"out": args.out, "steps": len(result["step_outputs"]), "commits": len(result["commit_ledger"])}, ensure_ascii=False))
        return 0

    if args.command == "parallel":
        from .config import FaultSpec

        fault = FaultSpec(name=args.fault, window_id=args.fault_window, rank=args.fault_rank)
        result = run_parallel_training(args.corpus, _config_from_args(args), args.out, fault=fault)
        print(json.dumps({"out": args.out, "steps": len(result["step_outputs"]), "commits": len(result["commit_ledger"]), "fault_events": result["fault"]["events"]}, ensure_ascii=False, indent=2))
        return 0

    if args.command == "verify-pair":
        config = _config_from_args(args)
        reference = run_reference_training(args.corpus, config)
        parallel_result = run_parallel_training(args.corpus, config)
        comparison = compare_runs(reference, parallel_result)
        if args.out:
            write_json(args.out, comparison)
        print(json.dumps({"passed": comparison["passed"], "first_failure": comparison["first_failure"], "summary": {
            "output_max": comparison["outputs"]["max_prediction_logit_abs_diff"],
            "gradient_max": comparison["gradients"]["max_abs_gradient_diff"],
            "weighted_rel": comparison["weighted_stats"]["max_relative_error"],
            "commit_drift": comparison["optimizer"]["first_drift"],
        }}, ensure_ascii=False, indent=2))
        return 0 if comparison["passed"] else 2

    if args.command == "query-attribution":
        resolved = load_corpus(args.corpus)
        result = query_attribution(
            resolved,
            step_id=args.step_id,
            experiment_id=args.experiment_id,
            quota_token=args.quota_token,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0

    if args.command == "acceptance":
        report = run_full_acceptance()
        print(json.dumps({"verdict": report["verdict"], "passed": report["passed"], "report": report["evidence_files"]["acceptance_markdown"]}, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 3

    if args.command == "benchmark-resource":
        report = run_resource_benchmark()
        print(json.dumps({
            "passed": report["passed"],
            "time_ratio": report["time_ratio"],
            "peak_tree_rss_mib": report["peak_tree_rss_mib"],
            "report": str(Path("reports/acceptance/resource_report.json")),
        }, ensure_ascii=False, indent=2))
        return 0 if report["passed"] else 4


if __name__ == "__main__":
    raise SystemExit(main())
