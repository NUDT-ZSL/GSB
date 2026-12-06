"""Command-line entry points."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .attribution import build_attribution
from .compare import compare_configurations
from .engine import run_scenario
from .generator import (
    DEFAULT_MESSAGE_COUNT,
    DEFAULT_POLICY,
    DEFAULT_SEED,
    generate_scenario,
)
from .loader import ScenarioValidationError, load_scenario
from .model import INSERTION_POLICIES
from .reporting import write_reports
from .util import write_json


def _add_generate_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="fixed random seed")
    parser.add_argument(
        "--messages",
        type=int,
        default=DEFAULT_MESSAGE_COUNT,
        help="number of messages to generate",
    )
    parser.add_argument(
        "--out",
        default=f"data/scenario_seed_{DEFAULT_SEED}.json",
        help="scenario JSON output path",
    )
    parser.add_argument(
        "--encoder-capacity",
        type=int,
        default=None,
        help="encoder dynamic table capacity; omit to use exact first-message fill",
    )
    parser.add_argument(
        "--decoder-capacity",
        type=int,
        default=None,
        help="decoder dynamic table capacity; default is encoder capacity minus 24",
    )
    parser.add_argument(
        "--max-capacity",
        type=int,
        default=None,
        help="declared maximum table capacity",
    )
    parser.add_argument(
        "--policy",
        choices=INSERTION_POLICIES,
        default=DEFAULT_POLICY,
        help="header insertion policy",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="railcodec",
        description=(
            "Offline deterministic QPACK-style dynamic-table simulator for "
            "rail switchyard header blocks."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate a fixed-seed message sequence"
    )
    _add_generate_arguments(generate_parser)

    validate_parser = subparsers.add_parser(
        "validate", help="validate message fields, capacity declarations and field paths"
    )
    validate_parser.add_argument("--input", required=True, help="scenario JSON path")
    validate_parser.add_argument("--json", action="store_true", help="print JSON findings")
    validate_parser.add_argument("--out", help="optional findings JSON output path")

    analyze_parser = subparsers.add_parser(
        "analyze", help="run tables, adjudicate blockers, compare configs and persist reports"
    )
    analyze_parser.add_argument("--input", required=True, help="scenario JSON path")
    analyze_parser.add_argument(
        "--out",
        default="artifacts/analysis",
        help="output directory for queryable reports",
    )
    analyze_parser.add_argument(
        "--case-name",
        default="baseline",
        help="label used in the persisted manifest",
    )

    run_parser = subparsers.add_parser(
        "run", help="alias for analyze"
    )
    run_parser.add_argument("--input", required=True, help="scenario JSON path")
    run_parser.add_argument(
        "--out",
        default="artifacts/analysis",
        help="output directory for queryable reports",
    )
    run_parser.add_argument(
        "--case-name",
        default="baseline",
        help="label used in the persisted manifest",
    )

    demo_parser = subparsers.add_parser(
        "demo", help="generate and analyze the default fixed-seed scenario"
    )
    _add_generate_arguments(demo_parser)

    return parser


def _generate(args: argparse.Namespace) -> int:
    scenario = generate_scenario(
        seed=args.seed,
        message_count=args.messages,
        encoder_capacity=args.encoder_capacity,
        decoder_capacity=args.decoder_capacity,
        max_capacity=args.max_capacity,
        insertion_policy=args.policy,
    )
    out_path = Path(args.out)
    write_json(out_path, scenario)
    defaults = scenario["defaults"]
    print(
        f"generated {len(scenario['messages'])} messages seed={args.seed} "
        f"encoder={defaults['encoder_dynamic_table_capacity']} "
        f"decoder={defaults['decoder_dynamic_table_capacity']} "
        f"max={defaults['max_table_capacity']} policy={defaults['insertion_policy']}"
    )
    print(f"scenario: {out_path}")
    return 0


def _validate_payload(data: argparse.Namespace) -> int:
    try:
        scenario = load_scenario(data.input, allow_errors=True)
    except ScenarioValidationError as exc:
        findings = [item.as_dict() for item in exc.findings]
        if data.json:
            print(json.dumps(findings, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            for finding in findings:
                print(f"{finding['severity']}: {finding['path']}: {finding['message']}")
        if data.out:
            write_json(Path(data.out), findings)
        return 2

    findings = [item.as_dict() for item in scenario.findings]
    if data.out:
        write_json(Path(data.out), findings)
    if data.json:
        print(
            json.dumps(
                {
                    "valid": not scenario.errors,
                    "errors": len(scenario.errors),
                    "warnings": len(scenario.warnings),
                    "fingerprint": scenario.fingerprint,
                    "findings": findings,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(
            f"valid={str(not scenario.errors).lower()} "
            f"errors={len(scenario.errors)} warnings={len(scenario.warnings)} "
            f"messages={len(scenario.messages)} stations={len(scenario.station_codes)}"
        )
        for finding in findings:
            print(
                f"{finding['severity']}: {finding['path']}: {finding['message']}"
            )
    return 0 if not scenario.errors else 2


def _print_analysis_summary(bundle, comparison) -> None:
    print(
        f"messages={len(bundle.timeline)} stations={len(bundle.station_summaries)} "
        f"blocked_messages={bundle.global_stats['blocked_message_count']} "
        f"blocked_fields={bundle.global_stats['blocked_field_count']}"
    )
    print("station  messages  blocked  late  enc_evict  dec_evict")
    for summary in bundle.station_summaries:
        print(
            f"{summary['station_code']:<9} {summary['message_count']:>8} "
            f"{summary['blocked_message_count']:>8} {summary['late_message_count']:>5} "
            f"{summary['encoder_eviction_count']:>10} "
            f"{summary['decoder_eviction_count']:>10}"
        )
    print("recommendation  enc_cap  dec_cap  policy  blocked_before->after")
    for recommendation in comparison["recommendations"]:
        baseline = recommendation.get("baseline", {})
        recommended = recommendation.get("recommended", {})
        print(
            f"{recommendation['station_code']:<13} "
            f"{recommendation.get('encoder_dynamic_table_capacity', ''):>7} "
            f"{recommendation.get('decoder_dynamic_table_capacity', ''):>8} "
            f"{recommendation.get('insertion_policy', ''):<14} "
            f"{baseline.get('blocked_message_count', '')}->"
            f"{recommended.get('blocked_message_count', '')}"
        )


def _analyze(input_path: str, output_dir: str, case_name: str, *, quiet: bool = False) -> int:
    try:
        scenario = load_scenario(input_path)
    except ScenarioValidationError as exc:
        findings = [item.as_dict() for item in exc.findings]
        error_path = Path(output_dir) / "load_errors.json"
        write_json(error_path, findings)
        print("scenario validation failed", file=sys.stderr)
        for finding in findings:
            print(
                f"{finding['path']}: {finding['message']}",
                file=sys.stderr,
            )
        print(f"errors written to {error_path}", file=sys.stderr)
        return 2

    bundle = run_scenario(scenario, case_name=case_name)
    attribution = build_attribution(bundle)
    comparison = compare_configurations(scenario, bundle)
    manifest = write_reports(
        scenario=scenario,
        bundle=bundle,
        attribution=attribution,
        comparison=comparison,
        output_dir=output_dir,
    )
    if not quiet:
        _print_analysis_summary(bundle, comparison)
    print(
        f"scenario_fingerprint={manifest['scenario_fingerprint']} "
        f"outputs={output_dir}"
    )
    return 0


def _demo(args: argparse.Namespace) -> int:
    out_path = Path(args.out).resolve()
    scenario = generate_scenario(
        seed=args.seed,
        message_count=args.messages,
        encoder_capacity=args.encoder_capacity,
        decoder_capacity=args.decoder_capacity,
        max_capacity=args.max_capacity,
        insertion_policy=args.policy,
    )
    write_json(out_path / "scenario.json", scenario)
    print(
        f"generated {len(scenario['messages'])} messages seed={args.seed} at {out_path}"
    )
    return _analyze(str(out_path / "scenario.json"), str(out_path), "demo")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return _generate(args)
    if args.command == "validate":
        return _validate_payload(args)
    if args.command in ("analyze", "run"):
        return _analyze(args.input, args.out, args.case_name)
    if args.command == "demo":
        return _demo(args)
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
