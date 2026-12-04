#!/usr/bin/env python3
"""Generate (or regenerate) the deterministic seed-hall sample directory."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from gsb_audio.cli import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(main(["generate", *sys.argv[1:]]))
