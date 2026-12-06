"""Command-line interface for sample generation and quality-statistics runs."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from .config import PipelineConfig, load_config
from .errors import MilkQcError, fail
from .generator import generate_sample_batch
from .pipeline import OUTPUT_FILES, run_pipeline, write_json


def _resolve_override(path: str) -> Path:
    candidate = Path(path).expanduser()
    return candidate if candidate.is_absolute() else Path.cwd() / candidate


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Deterministic segmented reduction for milk detection curves.",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=("run", "generate"),
        default="run",
        help="'run' reduces an existing batch (default); 'generate' writes a seeded sample",
    )
    parser.add_argument(
        "--config",
        default="config/default.json",
        help="configuration JSON path (default: config/default.json)",
    )
    parser.add_argument("--input", help="override the configured input/generated sample path")
    parser.add_argument("--output-dir", help="override the configured output directory")
    parser.add_argument("--seed", type=int, help="override the configured generator seed")
    parser.add_argument(
        "--long-segment-length",
        type=int,
        help="override the configured long high-dynamic-range segment length",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress stdout summary")
    return parser.parse_args(argv)


def _apply_overrides(
    config: PipelineConfig,
    args: argparse.Namespace,
    *,
    generate: bool,
) -> PipelineConfig:
    updates: dict[str, object] = {}
    if args.input is not None:
        updates["input_path"] = _resolve_override(args.input)
    if args.output_dir is not None:
        updates["output_dir"] = _resolve_override(args.output_dir)
    if generate and args.seed is not None:
        updates["seed"] = args.seed
    if generate and args.long_segment_length is not None:
        updates["long_segment_length"] = args.long_segment_length
    return replace(config, **updates) if updates else config


def _remove_stale_outputs(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for name in (*OUTPUT_FILES, "error.json"):
        (output_dir / name).unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    config: PipelineConfig | None = None
    try:
        config = load_config(args.config)
        if args.long_segment_length is not None and args.long_segment_length <= 0:
            fail(
                "MILK-QA-3001",
                "long-segment-length must be a positive integer",
                field_name="long_segment_length",
            )
        config = _apply_overrides(config, args, generate=args.command == "generate")

        if args.command == "generate":
            summary = generate_sample_batch(
                config.seed,
                config.input_path,
                long_segment_length=config.long_segment_length,
            )
        else:
            _remove_stale_outputs(config.output_dir)
            summary = run_pipeline(config)

        if not args.quiet:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except MilkQcError as exc:
        if config is not None and args.command == "run":
            _remove_stale_outputs(config.output_dir)
            write_json(config.output_dir / "error.json", exc.to_report())
        print(json.dumps(exc.to_report(), ensure_ascii=False, indent=2), file=sys.stderr)
        return 3 if exc.code.startswith("MILK-QA-3") else 2


__all__ = ["main"]
