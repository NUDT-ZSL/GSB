"""Analyze a generated scenario and persist all replayable reports."""

import sys

from railcodec.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["analyze", *sys.argv[1:]]))
