#!/usr/bin/env python3
"""Regenerate the deterministic sample inputs in config/experiment.json."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from isolation_replay.config import load_config
from isolation_replay.generator import generate_dataset


def main() -> int:
    config = load_config(ROOT / "config" / "experiment.json")
    paths = generate_dataset(config)
    for key, path in paths.items():
        print(f"{key}: {path}")
    print(f"seed: {config.seed}")
    print(f"team_count: {config.team_count}")
    print(f"team_size: {config.team_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
