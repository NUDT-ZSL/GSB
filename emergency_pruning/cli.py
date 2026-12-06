from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from typing import Any, Sequence

from .config import PruneConfig
from .errors import BusinessError
from .persistence import query_by_label, query_by_layer, query_by_sample
from .pipeline import run_pipeline


def build_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_pipeline.py",
        description="Fixed-seed emergency supply text-to-label channel pruning evaluation.",
    )
    parser.add_argument("--config", type=str, default=None, help="Optional JSON configuration file.")
    parser.add_argument("--seed", type=int, default=None, help="Sample generation seed.")
    parser.add_argument("--pruning-ratio", "--pruning_ratio", dest="pruning_ratio", type=float, default=None,
                        help="Fraction of channels to prune, in [0, 1).")
    parser.add_argument("--group-width", "--group_width", dest="group_width", type=int, default=None,
                        help="Adjacent channel group width; must divide each pruned channel count.")
    parser.add_argument("--degradation-tolerance", "--degradation_tolerance", dest="degradation_tolerance", type=float, default=None,
                        help="Maximum acceptable per-label accuracy drop, in [0, 1].")
    parser.add_argument("--n-standard-per-label", "--n_standard_per_label", dest="n_standard_per_label", type=int, default=None)
    parser.add_argument("--n-narrow-per-label", "--n_narrow_per_label", dest="n_narrow_per_label", type=int, default=None)
    parser.add_argument("--n-uniform-per-label", "--n_uniform_per_label", dest="n_uniform_per_label", type=int, default=None)
    parser.add_argument("--batch-size", "--batch_size", dest="batch_size", type=int, default=None)
    parser.add_argument("--benchmark-repeats", "--benchmark_repeats", dest="benchmark_repeats", type=int, default=None)
    parser.add_argument("--benchmark-warmup", "--benchmark_warmup", dest="benchmark_warmup", type=int, default=None)
    parser.add_argument("--benchmark-batch-size", "--benchmark_batch_size", dest="benchmark_batch_size", type=int, default=None)
    parser.add_argument("--min-speedup", "--min_speedup", dest="min_speedup", type=float, default=None)
    parser.add_argument("--min-uniform-retained-mass", "--min_uniform_retained_mass", dest="min_uniform_retained_mass", type=float, default=None)
    parser.add_argument("--db-path", "--db_path", dest="db_path", type=str, default=None)
    parser.add_argument("--weights-path", "--weights_path", dest="weights_path", type=str, default=None)
    parser.add_argument("--samples-path", "--samples_path", dest="samples_path", type=str, default=None)
    parser.add_argument("--report-path", "--report_path", dest="report_path", type=str, default=None)
    parser.add_argument("--run-report-dir", "--run_report_dir", dest="run_report_dir", type=str, default=None)
    parser.add_argument("--run-id", "--run_id", dest="run_id", type=str, default=None)
    return parser


def build_query_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="run_pipeline.py query", description="Query persisted pruning evidence.")
    parser.add_argument("--db-path", "--db_path", dest="db_path", type=str, default="data/emergency_pruning.sqlite3")
    parser.add_argument("--run-id", "--run_id", dest="run_id", type=str, default=None)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--label", type=str, help="Label id, e.g. tent or generator.")
    selector.add_argument("--layer", type=int, help="1-based prunable layer number.")
    selector.add_argument("--sample-id", type=str, help="Validation sample id.")
    return parser


def config_from_args(args: argparse.Namespace) -> PruneConfig:
    if args.config:
        config = PruneConfig.from_json_file(args.config)
    else:
        config = PruneConfig()
    overrides: dict[str, Any] = {}
    for field_name in PruneConfig.__dataclass_fields__:
        if field_name == "config":
            continue
        value = getattr(args, field_name, None)
        if value is not None:
            overrides[field_name] = value
    if overrides:
        config = replace(config, **overrides)
    config.validate()
    return config


def _print_json(payload: dict[str, Any], stream: Any = sys.stdout) -> None:
    json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
    stream.write("\n")


def _run_command(args: argparse.Namespace) -> int:
    config = config_from_args(args)
    report = run_pipeline(config)
    summary = {
        "ok": True,
        "run_id": report["run_id"],
        "created_at": report["created_at"],
        "verdict": report["verdict"]["decision"],
        "reason_code": report["verdict"]["reason_code"],
        "summary": report["verdict"]["summary"],
        "overall": report["evaluation"]["overall"],
        "weighted_channel_sparsity": report["verdict"]["weighted_channel_sparsity"],
        "speedup": report["efficiency"]["speedup"],
        "nonzero_parameter_reduction_ratio": report["efficiency"]["nonzero_parameter_reduction_ratio"],
        "acceptance_checks_passed": report["acceptance_checks"]["passed"],
        "first_degraded_label": report["evaluation"]["first_degraded_label"],
        "artifacts": report["artifacts"],
    }
    _print_json(summary)
    return 0


def _query_command(args: argparse.Namespace) -> int:
    if args.label is not None:
        payload = query_by_label(args.db_path, args.label, args.run_id)
    elif args.layer is not None:
        payload = query_by_layer(args.db_path, args.layer, args.run_id)
    else:
        payload = query_by_sample(args.db_path, args.sample_id or "", args.run_id)
    _print_json(payload)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if raw_argv and raw_argv[0] == "query":
            args = build_query_parser().parse_args(raw_argv[1:])
            return _query_command(args)
        args = build_run_parser().parse_args(raw_argv)
        return _run_command(args)
    except BusinessError as exc:
        _print_json(exc.to_dict(), stream=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
