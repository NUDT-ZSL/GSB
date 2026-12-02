"""Convenience entry: create the fixed-seed scene, solve it, inspect shadows."""

from __future__ import annotations

import sys
from pathlib import Path

from shadow_puppet.cli import main


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(main(sys.argv[1:]))
    if not Path("data/shadow_puppet.json").exists():
        generate_code = main(["generate"])
        if generate_code:
            raise SystemExit(generate_code)
    raise SystemExit(
        main(
            [
                "solve",
                "--scene",
                "data/shadow_puppet.json",
                "--out",
                "artifacts/solve_report.json",
            ]
        )
    )
