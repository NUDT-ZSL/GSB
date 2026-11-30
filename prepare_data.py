#!/usr/bin/env python3
import sys

from pipeline_stats.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["prepare", *sys.argv[1:]]))
