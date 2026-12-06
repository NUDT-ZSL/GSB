from __future__ import annotations

import argparse
import json
from pathlib import Path

from .generator import generate_sample
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local composite-ply inspection kernel")
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=("run", "sample", "verify"),
        help="run is the full checkpoint/analysis pipeline; sample regenerates data; verify runs acceptance checks",
    )
    parser.add_argument("--sample-dir", default="samples/composite")
    parser.add_argument("--out-dir", default="artifacts/run")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--no-render", action="store_true")
    parser.add_argument("--no-incremental", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "sample":
        print(json.dumps(generate_sample(args.sample_dir, args.seed), indent=2, ensure_ascii=False))
        return 0
    if args.command == "verify":
        from tools.verify_acceptance import main as verify_main

        return int(verify_main())
    if not Path(args.sample_dir).exists():
        print(json.dumps(generate_sample(args.sample_dir, args.seed), indent=2, ensure_ascii=False))
    summary = run_pipeline(
        args.sample_dir,
        args.out_dir,
        render=not args.no_render,
        incremental=not args.no_incremental,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0
