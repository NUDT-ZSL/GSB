"""Root-level CLI shim: ``python3 cli.py <subcommand> ...`` == ``python3 run.py ...``."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import main


if __name__ == "__main__":
    raise SystemExit(main())
