"""Compatibility entry point for the deterministic sample generator."""

import sys

from ice_exchange.cli import main as cli_main
from ice_exchange.samples import generate_samples, initialize_database

__all__ = ["generate_samples", "initialize_database"]


if __name__ == "__main__":
    raise SystemExit(cli_main(["generate", *sys.argv[1:]]))
