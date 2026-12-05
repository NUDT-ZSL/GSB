"""Convenience entry point for the PaperFold Studio CLI.

Examples:
    python3 main.py check
    python3 main.py generate
    python3 main.py run --input data/sample_reachable.json
    python3 main.py tune
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from paperfold.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
