"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .config import Config
from .errors import E_INVALID_CONFIG, E_NO_DOCUMENTS, InputError
from .io_utils import discover_documents
from .pipeline import run_batch


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paper-extract",
        description="Detect tables/figures, recover merged table grids, merge continuations, and link citations.",
    )
    parser.add_argument("--input", "-i", required=True, help="Sample directory, manifest JSON, or image path")
    parser.add_argument("--output", "-o", required=True, help="Output directory")
    parser.add_argument("--config", "-c", help="JSON configuration file")
    parser.add_argument("--primary-quality", help="Quality tier used for canonical outputs (default: original)")
    parser.add_argument("--line-dark-threshold", type=int, help="Dark-pixel threshold for line detection")
    parser.add_argument("--table-min-area-ratio", type=float, help="Minimum table area ratio")
    parser.add_argument("--figure-min-area-ratio", type=float, help="Minimum figure area ratio")
    parser.add_argument("--caption-max-gap", type=int, help="Maximum caption/content blank gap")
    parser.add_argument("--header-similarity-threshold", type=float, help="Continuation header text threshold")
    parser.add_argument("--header-width-tolerance", type=float, help="Allowed normalized column-width error")
    parser.add_argument("--strict", action="store_true", help="Return nonzero if any sample had a business error")
    parser.add_argument("--quiet", action="store_true", help="Suppress the console summary")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = Config.load(Path(args.config) if args.config else None)
        overrides = {
            "primary_quality": args.primary_quality,
            "line_dark_threshold": args.line_dark_threshold,
            "table_min_area_ratio": args.table_min_area_ratio,
            "figure_min_area_ratio": args.figure_min_area_ratio,
            "caption_max_gap": args.caption_max_gap,
            "header_similarity_threshold": args.header_similarity_threshold,
            "header_width_tolerance": args.header_width_tolerance,
            "strict_exit": True if args.strict else None,
        }
        config = config.with_overrides(overrides)
        documents = discover_documents(Path(args.input))
        if not documents:
            raise InputError(E_NO_DOCUMENTS, "no input documents were discovered")
    except InputError as exc:
        _print_fatal(exc, args)
        return 2

    output_dir = Path(args.output).resolve()
    try:
        outputs = run_batch(documents, config, output_dir=output_dir)
    except InputError as exc:
        _print_fatal(exc, args)
        return 2
    except Exception as exc:
        _print_fatal(InputError(E_INVALID_CONFIG, f"batch failed: {type(exc).__name__}: {exc}"), args)
        return 2

    if not args.quiet:
        print(json.dumps(outputs.summary, ensure_ascii=False, indent=2))
        print(f"\nOutputs written to: {output_dir}")
    if args.strict and outputs.errors:
        return 1
    if config.strict_exit and outputs.errors:
        return 1
    return 0


def _print_fatal(error: InputError, args: argparse.Namespace) -> None:
    del args
    print(json.dumps(error.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())

