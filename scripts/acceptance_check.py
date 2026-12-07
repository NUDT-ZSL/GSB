#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coldchain_link.cli import main  # noqa: E402


if __name__ == "__main__":
    sys.argv = [
        "coldchain-link",
        "verify",
        "--input",
        str(ROOT / "samples"),
        "--output",
        str(ROOT / "artifacts" / "acceptance"),
        "--db",
        str(ROOT / "artifacts" / "db" / "acceptance.db"),
        *sys.argv[1:],
    ]
    raise SystemExit(main())
