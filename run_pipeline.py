#!/usr/bin/env python3
"""Convenience entry for the complete reset-and-run migration pipeline."""
import sys

from route_migration.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["run", "--reset", *sys.argv[1:]]))
