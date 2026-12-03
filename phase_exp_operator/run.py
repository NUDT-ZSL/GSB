#!/usr/bin/env python3
"""Command-line entry point for the phase-exp chunked approximation operator.

Usage examples:
    python run.py generate
    python run.py run --bits 8 --chunk-size 64
    python run.py benchmark
    python run.py query-edge --edge E000007
"""
from phase_exp.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
