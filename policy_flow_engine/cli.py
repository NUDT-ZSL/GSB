"""Local command-line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .errors import InputDataError
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Compile declarative segmented policies and verify topology reachability."
    )
    parser.add_argument(
        "--input-dir",
        default="inputs",
        help="directory containing policies.json, address_groups.json, topology.json and flow_snapshot.json",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="directory for reports and version snapshots",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="override the snapshot version label from config.json",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the terminal summary",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run_pipeline(args.input_dir, args.output_dir, args.version)
    except InputDataError as exc:
        print(
            f"输入错误 [{exc.code}] {exc.entry_id}: {exc.message}",
            file=sys.stderr,
        )
        return 2
    if not args.quiet:
        print(result["summary_text"])
        print(f"输出目录: {Path(args.output_dir).resolve()}")
    return 0 if all(result["invariants"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())

