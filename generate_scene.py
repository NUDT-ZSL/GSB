"""Fixed-seed scene generator entry point."""

from __future__ import annotations

import sys

from shadow_puppet.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
