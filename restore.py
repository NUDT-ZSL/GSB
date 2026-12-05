#!/usr/bin/env python3
"""Executable command-line entry point."""

from __future__ import annotations

import sys

from film_restorer.cli import main


if __name__ == "__main__":
    sys.exit(main())

