#!/usr/bin/env python3
"""Convenience entry point for deterministic sample generation."""

import sys

from gearbox_retrieval.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
