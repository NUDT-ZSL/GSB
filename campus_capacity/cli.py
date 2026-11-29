"""Command line interface for deterministic capacity evaluation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .generator import generate_samples
from .workflow import (
    compare_results,
    evaluate_data,
    full_recompute_change,
    incremental_evaluate,
    load_json,
    run_demo,
    save_json,
)


def _print_summary(result: dict[str, Any]) -> None:
    print(
        json.dumps(
            {
                "summary": result.get("summary"),
                "issues_by_code": result.get("input_validation", {}).get(
                    "by_code", {}
                ),
                "optimization_search": result.get("optimization", {}).get(
                    "search", {}
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def _load_inputs(input_dir: Path) -> tuple[Any, Any, Any, Any, Any]:
    ledger = load_json(input_dir / "ledger.json")
    history = load_json(input_dir / "history.json")
    plan = load_json(input_dir / "plan.json")
    costs = load_json(input_dir / "costs.json")
    change = load_json(input_dir / "change_request.json")
    return ledger, history, plan, costs, change


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_samples(args.output_dir, args.seed)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    ledger, history, plan, costs, _change = _load_inputs(Path(args.input_dir))
    result = evaluate_data(ledger, history, plan, costs, mode="baseline")
    save_json(args.output, result)
    print(f"wrote {args.output}")
    _print_summary(result)
    return 0


def _cmd_incremental(args: argparse.Namespace) -> int:
    ledger, history, plan, costs, _default_change = _load_inputs(
        Path(args.input_dir)
    )
    baseline = load_json(args.baseline)
    change = load_json(args.change)
    result = incremental_evaluate(
        baseline, ledger, history, plan, costs, change
    )
    save_json(args.output, result)
    print(f"wrote {args.output}")
    _print_summary(result)
    print(
        json.dumps(
            {
                "affected_scope": {
                    key: result["affected_scope"][key]
                    for key in (
                        "recomputed_bin_count",
                        "reused_bin_count",
                        "affected_bin_keys",
                    )
                }
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_full(args: argparse.Namespace) -> int:
    ledger, history, plan, costs, _default_change = _load_inputs(
        Path(args.input_dir)
    )
    change = load_json(args.change)
    result = full_recompute_change(
        ledger, history, plan, costs, change
    )
    save_json(args.output, result)
    print(f"wrote {args.output}")
    _print_summary(result)
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    incremental = load_json(args.incremental)
    full_result = load_json(args.full_recompute)
    comparison = compare_results(incremental, full_result)
    save_json(args.output, comparison)
    print(f"wrote {args.output}")
    print(
        json.dumps(
            {
                "identical": comparison["identical"],
                "difference_count": len(comparison["differences"]),
                "coverage": comparison["coverage"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if comparison["identical"] else 1


def _cmd_change(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    ledger, history, plan, costs, _default_change = _load_inputs(input_dir)
    baseline = load_json(args.baseline)
    change = load_json(args.change)
    incremental = incremental_evaluate(
        baseline, ledger, history, plan, costs, change
    )
    full_result = full_recompute_change(
        ledger, history, plan, costs, change
    )
    comparison = compare_results(incremental, full_result)
    save_json(output_dir / "incremental.json", incremental)
    save_json(output_dir / "full_recompute.json", full_result)
    save_json(output_dir / "comparison.json", comparison)
    print(
        json.dumps(
            {
                "incremental": str(output_dir / "incremental.json"),
                "full_recompute": str(output_dir / "full_recompute.json"),
                "comparison": str(output_dir / "comparison.json"),
                "identical": comparison["identical"],
                "difference_count": len(comparison["differences"]),
                "affected_scope": result_scope(incremental),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if comparison["identical"] else 1


def result_scope(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "recomputed_bin_count": result["affected_scope"][
            "recomputed_bin_count"
        ],
        "reused_bin_count": result["affected_scope"]["reused_bin_count"],
    }


def _cmd_demo(args: argparse.Namespace) -> int:
    summary = run_demo(args.output_dir, args.seed)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["comparison_identical"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="campus-capacity",
        description=(
            "Deterministic campus lab/compute/storage capacity evaluator "
            "(Python standard library only)"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser(
        "generate", help="generate the fixed-seed input data set"
    )
    generate.add_argument(
        "--output-dir", default="artifacts/demo/data", help="output directory"
    )
    generate.add_argument("--seed", type=int, default=20261130)
    generate.set_defaults(func=_cmd_generate)

    evaluate = subparsers.add_parser(
        "evaluate", help="evaluate the baseline plan"
    )
    evaluate.add_argument("--input-dir", default="artifacts/demo/data")
    evaluate.add_argument(
        "--output", default="artifacts/demo/baseline.json"
    )
    evaluate.set_defaults(func=_cmd_evaluate)

    incremental = subparsers.add_parser(
        "incremental", help="recompute only buckets affected by a change"
    )
    incremental.add_argument("--input-dir", default="artifacts/demo/data")
    incremental.add_argument(
        "--baseline", default="artifacts/demo/baseline.json"
    )
    incremental.add_argument(
        "--change", default="artifacts/demo/data/change_request.json"
    )
    incremental.add_argument(
        "--output", default="artifacts/demo/incremental.json"
    )
    incremental.set_defaults(func=_cmd_incremental)

    full = subparsers.add_parser(
        "full", help="independently recompute the complete changed plan"
    )
    full.add_argument("--input-dir", default="artifacts/demo/data")
    full.add_argument(
        "--change", default="artifacts/demo/data/change_request.json"
    )
    full.add_argument(
        "--output", default="artifacts/demo/full_recompute.json"
    )
    full.set_defaults(func=_cmd_full)

    compare = subparsers.add_parser(
        "compare", help="complete comparison of incremental and full results"
    )
    compare.add_argument(
        "--incremental", default="artifacts/demo/incremental.json"
    )
    compare.add_argument(
        "--full-recompute", default="artifacts/demo/full_recompute.json"
    )
    compare.add_argument(
        "--output", default="artifacts/demo/comparison.json"
    )
    compare.set_defaults(func=_cmd_compare)

    change = subparsers.add_parser(
        "change", help="run incremental, full and comparison in one command"
    )
    change.add_argument("--input-dir", default="artifacts/demo/data")
    change.add_argument(
        "--baseline", default="artifacts/demo/baseline.json"
    )
    change.add_argument(
        "--change", default="artifacts/demo/data/change_request.json"
    )
    change.add_argument("--output-dir", default="artifacts/demo/change")
    change.set_defaults(func=_cmd_change)

    demo = subparsers.add_parser(
        "demo", help="generate data and run the complete acceptance demo"
    )
    demo.add_argument("--output-dir", default="artifacts/demo")
    demo.add_argument("--seed", type=int, default=20261130)
    demo.set_defaults(func=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["demo", "--output-dir", "artifacts/demo"]
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    return int(args.func(args))
