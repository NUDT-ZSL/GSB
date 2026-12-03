#!/usr/bin/env python3
"""External truth verifier for an existing run directory."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from facepipe.cli import _print_json
from facepipe.errors import FacePipeError
from facepipe.pipeline import verify_run


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    try:
        result = verify_run(Path(args.sample_dir), Path(args.output_dir))
    except FacePipeError as exc:
        print(exc.code, exc.message, file=sys.stderr)
        return exc.exit_status
    _print_json(result)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
