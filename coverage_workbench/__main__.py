"""Command-line entry point for the offline coverage workbench."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .analysis import analyze_batch
from .definitions import DefinitionError, load_definitions
from .evaluation import evaluate_batch
from .reporting import (
    build_comparison,
    build_evaluation_json,
    format_comparison,
    format_evaluation_summary,
    format_stored_summary,
    write_json,
)
from .samples import SampleError, load_samples
from .storage import fetch_batch, list_batches, write_evaluation
from .synth import SCENARIOS, generate_suite

COMMANDS = {"generate", "evaluate", "report", "list", "compare"}


def _add_evaluate_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-d",
        "--definitions",
        default="data/definitions.json",
        help="layer-definition JSON (default: data/definitions.json)",
    )
    parser.add_argument(
        "--reference",
        help="optional separate reference-distribution JSON",
    )
    parser.add_argument(
        "-s",
        "--samples",
        default="data/samples_mixed.jsonl",
        help="conformer manifest JSON/JSONL (default: data/samples_mixed.jsonl)",
    )
    parser.add_argument(
        "--db",
        default="results/coverage_results.sqlite3",
        help="SQLite output (default: results/coverage_results.sqlite3)",
    )
    parser.add_argument("--batch-id", help="override batch id from the manifest")
    parser.add_argument("--json-out", help="optional complete JSON report path")
    parser.add_argument("--max-gaps", type=int, default=20)
    parser.add_argument("--max-recommendations", type=int, default=10)
    parser.add_argument("--max-triggers", type=int, default=12)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m coverage_workbench",
        description="Offline scaffold/property coverage workbench.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="generate deterministic synthetic samples and truth data"
    )
    generate.add_argument(
        "--out-dir", default="data", help="output directory (default: data)"
    )
    generate.add_argument(
        "--seed", type=int, default=20261207, help="fixed synthetic seed"
    )
    generate.add_argument(
        "--scenario",
        choices=("all",) + SCENARIOS,
        default="all",
        help="scenario to generate (default: all)",
    )

    evaluate = subparsers.add_parser(
        "evaluate",
        help="assign conformers, score layers, attribute gaps, and persist results",
        description=(
            "Assign conformers to layers, score coverage, attribute gaps, "
            "and persist results."
        ),
    )
    _add_evaluate_arguments(evaluate)

    report = subparsers.add_parser(
        "report", help="read a persisted batch report from SQLite"
    )
    report.add_argument("--db", default="results/coverage_results.sqlite3")
    report.add_argument("--batch-id", required=True)
    report.add_argument("--json-out")
    report.add_argument("--max-gaps", type=int, default=20)
    report.add_argument("--max-recommendations", type=int, default=10)
    report.add_argument("--max-triggers", type=int, default=12)

    list_parser = subparsers.add_parser("list", help="list persisted batches")
    list_parser.add_argument("--db", default="results/coverage_results.sqlite3")

    compare = subparsers.add_parser(
        "compare", help="compare two persisted batches in the same SQLite database"
    )
    compare.add_argument("--db", default="results/coverage_results.sqlite3")
    compare.add_argument("--base-batch", required=True)
    compare.add_argument("--target-batch", required=True)
    compare.add_argument("--json-out")
    compare.add_argument("--max-layers", type=int, default=30)
    compare.add_argument("--max-gaps", type=int, default=20)
    return parser


def _run_generate(args: argparse.Namespace) -> int:
    manifest = generate_suite(args.out_dir, seed=args.seed, scenario=args.scenario)
    print(
        f"已生成定义: {(Path(args.out_dir) / manifest['definitions_path']).resolve()}\n"
        f"种子: {manifest['seed']}；场景: {len(manifest['scenarios'])}"
    )
    for scenario in manifest["scenarios"]:
        print(
            f"- {scenario['scenario']}: batch={scenario['batch_id']} "
            f"samples={scenario['sample_count']} "
            f"layerable={scenario['layerable_count']} "
            f"unlayerable={scenario['unlayerable_count']} "
            f"file={(Path(args.out_dir) / scenario['samples_path']).resolve()}"
        )
    return 0


def _run_evaluate(args: argparse.Namespace) -> int:
    definitions = load_definitions(args.definitions, reference_path=args.reference)
    batch_id, samples = load_samples(args.samples, batch_id=args.batch_id)
    result = evaluate_batch(definitions, batch_id, samples)
    analysis = analyze_batch(result)
    write_evaluation(
        args.db,
        result,
        analysis,
        args.definitions,
        args.samples,
    )
    print(
        format_evaluation_summary(
            result,
            analysis,
            db_path=args.db,
            max_gaps=args.max_gaps,
            max_recommendations=args.max_recommendations,
            max_triggers=args.max_triggers,
        )
    )
    if args.json_out:
        write_json(
            args.json_out,
            build_evaluation_json(
                result,
                analysis,
                definitions_path=args.definitions,
                samples_path=args.samples,
            ),
        )
        print(f"JSON: {Path(args.json_out).resolve()}")
    return 0


def _run_report(args: argparse.Namespace) -> int:
    report = fetch_batch(args.db, args.batch_id)
    if report is None:
        raise KeyError(f"batch not found: {args.batch_id}")
    print(
        format_stored_summary(
            report,
            db_path=args.db,
            max_gaps=args.max_gaps,
            max_recommendations=args.max_recommendations,
            max_triggers=args.max_triggers,
        )
    )
    if args.json_out:
        write_json(args.json_out, report)
        print(f"JSON: {Path(args.json_out).resolve()}")
    return 0


def _run_list(args: argparse.Namespace) -> int:
    batches = list_batches(args.db)
    if not batches:
        print("SQLite 中尚无批次记录。")
        return 0
    for batch in batches:
        print(
            f"{batch['batch_id']}\t{batch['created_at']}\t"
            f"N={batch['total_samples']}\tsparse={batch['sparse_layer_count']}\t"
            f"uncovered_backbones={batch['uncovered_backbone_count']}\t"
            f"coverage={batch['aggregate_coverage']:.3f}\t{batch['verdict']}"
        )
    return 0


def _run_compare(args: argparse.Namespace) -> int:
    base = fetch_batch(args.db, args.base_batch)
    if base is None:
        raise KeyError(f"batch not found: {args.base_batch}")
    target = fetch_batch(args.db, args.target_batch)
    if target is None:
        raise KeyError(f"batch not found: {args.target_batch}")
    comparison = build_comparison(base, target)
    print(
        format_comparison(
            comparison,
            max_layers=args.max_layers,
            max_gaps=args.max_gaps,
        )
    )
    if args.json_out:
        write_json(args.json_out, comparison)
        print(f"JSON: {Path(args.json_out).resolve()}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        arguments = ["evaluate"]
    if arguments and arguments[0] not in COMMANDS and arguments[0] not in {"-h", "--help"}:
        arguments.insert(0, "evaluate")
    parser = _build_parser()
    args = parser.parse_args(arguments)
    try:
        if args.command == "generate":
            return _run_generate(args)
        if args.command == "evaluate":
            return _run_evaluate(args)
        if args.command == "report":
            return _run_report(args)
        if args.command == "list":
            return _run_list(args)
        if args.command == "compare":
            return _run_compare(args)
        parser.error(f"unknown command: {args.command}")
        return 2
    except (DefinitionError, SampleError, KeyError, ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
