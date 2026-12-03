#!/usr/bin/env python3
"""Convenience entry point for deterministic sample generation."""

from legal_deletion.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["generate", *(__import__("sys").argv[1:])]))

