"""Command line interface for generation, animation and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .errors import FacePipeError
from .generator import DEFAULT_HOP_SECONDS, DEFAULT_SEED, generate_sample
from .pipeline import RunConfig, run_pipeline, verify_run


def _common_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sample-dir", required=True, help="sample input directory")
    parser.add_argument("--output-dir", required=True, help="output directory")
    parser.add_argument(
        "--frame-shift",
        type=float,
        default=None,
        help="frame shift in seconds (overrides sample default)",
    )
    parser.add_argument(
        "--frame-shift-ms",
        type=float,
        default=None,
        help="frame shift in milliseconds (overrides --frame-shift)",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=None,
        help="emotion-envelope relative tolerance",
    )
    parser.add_argument("--sample-vertices", type=int, default=64)
    parser.add_argument("--cell-size", type=float, default=None)
    parser.add_argument("--max-correction-iterations", type=int, default=24)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="facepipe",
        description="Offline facial animation, binding, collision and binary packaging pipeline.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="run the full animation pipeline")
    _common_run_arguments(run_parser)

    verify_parser = subparsers.add_parser(
        "verify", help="compare a completed run against external truth"
    )
    verify_parser.add_argument("--sample-dir", required=True)
    verify_parser.add_argument("--output-dir", required=True)

    generate_parser = subparsers.add_parser(
        "generate-sample", help="generate the deterministic fixed-seed sample"
    )
    generate_parser.add_argument("--output-dir", required=True)
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--frame-shift", type=float, default=DEFAULT_HOP_SECONDS)
    return parser


def _print_json(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate-sample":
            summary = generate_sample(
                Path(args.output_dir), args.seed, args.frame_shift
            )
        elif args.command == "run":
            frame_shift = args.frame_shift
            if args.frame_shift_ms is not None:
                if args.frame_shift_ms <= 0.0:
                    raise FacePipeError(
                        "E_INPUT", "frame shift in milliseconds must be positive", {}
                    )
                frame_shift = args.frame_shift_ms / 1000.0
            summary = run_pipeline(
                RunConfig(
                    sample_dir=Path(args.sample_dir),
                    output_dir=Path(args.output_dir),
                    frame_shift_seconds=frame_shift,
                    tolerance=args.tolerance,
                    sample_vertex_count=args.sample_vertices,
                    cell_size=args.cell_size,
                    max_correction_iterations=args.max_correction_iterations,
                )
            )
        elif args.command == "verify":
            summary = verify_run(Path(args.sample_dir), Path(args.output_dir))
        else:
            parser.error("unknown command")
            return 2
        _print_json(summary)
        return 0
    except FacePipeError as exc:
        print(
            json.dumps(exc.as_dict(), ensure_ascii=False, sort_keys=True),
            file=sys.stderr,
        )
        return exc.exit_status
    except (OSError, ValueError, KeyError, TypeError) as exc:
        error = FacePipeError(
            "E_RUN",
            f"unexpected runtime failure: {exc}",
            {"type": type(exc).__name__},
        )
        print(
            json.dumps(error.as_dict(), ensure_ascii=False, sort_keys=True),
            file=sys.stderr,
        )
        return error.exit_status
