#!/usr/bin/env python3
"""Convenience wrapper for the default fixed-seed orchestration run."""

from prefetch_orchestrator.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["run"]))
