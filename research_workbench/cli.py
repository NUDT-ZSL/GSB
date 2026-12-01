from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import run_workbench


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cluster offline research project/achievement entries."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("examples/sample_input.json"),
        help="Local input JSON path.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("examples/sample_output.json"),
        help="Local result JSON path.",
    )
    args = parser.parse_args()
    run_workbench(args.input, args.output)
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
