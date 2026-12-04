#!/usr/bin/env python3
"""Entry point: run the GSB seed-hall spatial audio pipeline and acceptance.

Examples
--------
    python3 main.py                         # run on samples/seed_hall
    python3 main.py run --sample-dir DIR --output-dir outputs
    python3 main.py generate                 # regenerate the deterministic sample
    python3 main.py replay-snapshot --version v001
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from gsb_audio.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main())
