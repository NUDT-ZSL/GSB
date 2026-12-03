"""Root-level convenience entry point for deterministic sample generation."""

import sys

from gsb.cli import main

if __name__ == "__main__":
    argv = sys.argv[1:]
    if not argv or argv[0] not in {"generate", "-h", "--help"}:
        argv = ["generate", *argv]
    raise SystemExit(main(argv))
