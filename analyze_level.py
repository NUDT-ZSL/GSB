"""Convenience entry point for a full analysis."""

from patrol_hint.cli import main
import sys


if __name__ == "__main__":
    raise SystemExit(main(["analyze", *sys.argv[1:]]))
