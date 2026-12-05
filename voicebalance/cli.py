"""Command line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import ConfigError, dump_json, load_config
from .generator import generate_sample
from .incremental import Adjustment, load_baseline_for_adjust, run_incremental
from .pipeline import analyze_generated
from .verify import run_acceptance_checks


DEFAULT_CONFIG = "configs/demo_archive.json"
DEFAULT_OUTPUT = "out"


def _parse_bars(value: str) -> list[int] | str:
    value = value.strip()
    if value == "all":
        return "all"
    try:
        return [int(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("bars must be 'all' or e.g. 1,2") from exc


def _print_summary(command: str, summary: dict[str, Any]) -> None:
    print(f"[voicebalance] {command}")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))


def _demo_summary(result: dict[str, Any], incremental: dict[str, Any] | None) -> dict[str, Any]:
    summary = {
        "bars": result["effect_summary"]["bars"],
        "voices": result["effect_summary"]["voices"],
        "cells": result["effect_summary"]["cells"],
        "measurement_check": result["measurement_check"],
        "limited_cells": result["effect_summary"]["limited_cells"],
        "peak_limited_cells": result["effect_summary"]["peak_limited_cells"],
        "dynamic_range_exceeded_cells": result["effect_summary"][
            "dynamic_range_exceeded_cells"
        ],
        "jump_events": result["effect_summary"]["jump_events"],
        "weak_segments_covered": result["effect_summary"]["weak_segments_covered"],
        "weak_segments_total": result["effect_summary"]["weak_segments_total"],
        "snapshot_version": result["snapshot"].get("version"),
        "snapshot_diff": result["snapshot_diff"],
        "output_dir": str(result["output_dir"]),
    }
    if incremental is not None:
        summary["incremental"] = {
            "affected": incremental["affected"],
            "comparison": incremental["comparison"],
            "analysis_equivalence": incremental["analysis_equivalence"],
            "snapshot_version": incremental["snapshot"].get("version"),
            "snapshot_changes": incremental["snapshot_diff"],
        }
    return summary


def _run_demo(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    output_dir = Path(args.out)
    result = analyze_generated(config, output_dir)
    incremental = None
    if config.demo_adjustment is not None:
        incremental = run_incremental(
            result,
            Adjustment(
                voice_id=config.demo_adjustment.voice_id,
                bars=config.demo_adjustment.bars,
                target_db=config.demo_adjustment.target_db,
                gain_delta_db=config.demo_adjustment.gain_delta_db,
            ),
            output_dir,
        )
    summary = _demo_summary(result, incremental)
    report = run_acceptance_checks(config, output_dir)
    summary["acceptance"] = report["summary"]
    dump_json(output_dir / "demo_summary.json", summary)
    _print_summary("demo", summary)
    if incremental is not None:
        print(
            "局部重算对照:",
            incremental["comparison"]["conclusion"],
        )
    print(
        "验收:",
        f"{report['summary']['passed']}/{report['summary']['total']} 通过",
    )
    return 0 if report["passed"] and (
        incremental is None or incremental["comparison"]["all_identical"]
    ) else 1


def _run_generate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    result = generate_sample(config, args.out)
    _print_summary(
        "generate",
        {
            "output_dir": str(Path(args.out)),
            "seed": config.seed,
            "bars": len(config.bars),
            "voices": len(config.voices),
            "total_samples": config.total_samples,
            "voices_written": sorted(result["stems_int16"]),
            "mix_scale": result["mix_scale"],
        },
    )
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    result = analyze_generated(config, args.out)
    _print_summary(
        "analyze",
        {
            "output_dir": str(Path(args.out)),
            "measurement_check": result["measurement_check"],
            "effect_summary": result["effect_summary"],
            "snapshot_version": result["snapshot"].get("version"),
            "snapshot_diff": result["snapshot_diff"],
        },
    )
    return 0


def _run_adjust(args: argparse.Namespace) -> int:
    output_dir = Path(args.out)
    baseline = load_baseline_for_adjust(output_dir)
    adjustment = Adjustment(
        voice_id=args.voice,
        bars=args.bars,
        target_db=args.target_db,
        gain_delta_db=args.gain_delta_db,
    )
    result = run_incremental(baseline, adjustment, output_dir)
    _print_summary(
        "adjust",
        {
            "adjustment": adjustment.to_dict(),
            "affected": result["affected"],
            "comparison": result["comparison"],
            "analysis_equivalence": result["analysis_equivalence"],
            "snapshot_version": result["snapshot"].get("version"),
            "snapshot_changes": result["snapshot_diff"],
            "output_dir": str(output_dir),
        },
    )
    return 0 if result["comparison"]["all_identical"] else 1


def _run_verify(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    report = run_acceptance_checks(config, args.out)
    _print_summary("verify", report)
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="voicebalance",
        description=(
            "Deterministic multi-voice archival loudness balance, residual "
            "jump detection, and incremental sample-exact verification."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="generate fixed-seed PCM and truth")
    generate.add_argument("--config", default=DEFAULT_CONFIG)
    generate.add_argument("--out", default=DEFAULT_OUTPUT)
    generate.set_defaults(func=_run_generate)

    analyze = subparsers.add_parser("analyze", help="generate and run full analysis")
    analyze.add_argument("--config", default=DEFAULT_CONFIG)
    analyze.add_argument("--out", default=DEFAULT_OUTPUT)
    analyze.set_defaults(func=_run_analyze)

    demo = subparsers.add_parser("demo", help="full analysis plus demo incremental recompute")
    demo.add_argument("--config", default=DEFAULT_CONFIG)
    demo.add_argument("--out", default=DEFAULT_OUTPUT)
    demo.set_defaults(func=_run_demo)

    adjust = subparsers.add_parser("adjust", help="adjust one voice/bars and compare with full rerun")
    adjust.add_argument("--out", default=DEFAULT_OUTPUT)
    adjust.add_argument("--voice", type=int, required=True)
    adjust.add_argument("--bars", type=_parse_bars, default="all")
    adjust.add_argument("--target-db", type=float, default=None)
    adjust.add_argument("--gain-delta-db", type=float, default=0.0)
    adjust.set_defaults(func=_run_adjust)

    verify = subparsers.add_parser("verify", help="run acceptance checks")
    verify.add_argument("--config", default=DEFAULT_CONFIG)
    verify.add_argument("--out", default=DEFAULT_OUTPUT)
    verify.set_defaults(func=_run_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = parser.parse_args(["demo"])
    try:
        return int(args.func(args))
    except (ConfigError, FileNotFoundError, ValueError) as exc:
        print(f"voicebalance error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
