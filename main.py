#!/usr/bin/env python3
"""Run the complete default workflow: generate, adjudicate, reclaim, verify."""

from legal_deletion.cli import main
import sys

if __name__ == "__main__":
    arguments = sys.argv[1:]
    if arguments and arguments[0] in {
        "generate",
        "run",
        "all",
        "reclaim",
        "query",
        "verify",
    }:
        raise SystemExit(main(arguments))
    raise SystemExit(main(["all", *arguments]))

