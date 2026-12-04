#!/usr/bin/env python3
"""Direct entry point for the composite LOD training rendering kernel."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from composite_lod.paths import load_json
from composite_lod.pipeline import run_campaign


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Composite laminate LOD selection, morphing, damage highlight and snapshot kernel."
    )
    parser.add_argument("--config", default="config/kernel_config.json", help="kernel configuration JSON")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("run", help="generate sample if needed and run all threshold rounds")
    subparsers.add_parser("sample", help="regenerate the fixed-seed sample and analytical references")
    subparsers.add_parser("verify", help="run the end-to-end acceptance checks")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"

    if command == "sample":
        from generate_sample import main as generate_main

        return generate_main()
    if command == "verify":
        import run_acceptance

        return run_acceptance.main()
    if command == "run":
        config = load_json(args.config)
        result = run_campaign(config=config, config_path=args.config)
        print(f"Done. Diagnostic view: {result['diagnostic_path']}")
        return 0
    parser.error(f"unknown command: {command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
