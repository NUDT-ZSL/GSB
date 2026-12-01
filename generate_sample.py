#!/usr/bin/env python3
"""Convenience entry for deterministic sample generation."""
import sys

from route_migration.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
