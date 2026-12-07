#!/usr/bin/env python3
"""One-command deterministic demonstration and acceptance run."""

from __future__ import annotations

import json

from guitar_diagnostics.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["--root", ".", "demo", "--fresh"]))
