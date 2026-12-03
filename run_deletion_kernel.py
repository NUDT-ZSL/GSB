#!/usr/bin/env python3
"""Convenience entry point for the deletion-protection kernel."""

from legal_deletion.cli import main
import sys

if __name__ == "__main__":
    arguments = sys.argv[1:]
    if not arguments or arguments[0] not in {"run", "all"}:
        arguments = ["run", *arguments]
    raise SystemExit(main(arguments))

