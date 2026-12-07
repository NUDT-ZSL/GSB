#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_pipeline.pipeline import run_generate  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate reproducible synthetic components")
    parser.add_argument("--config", default=str(ROOT / "config" / "pipeline.json"))
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args()
    manifest = run_generate(args.config, args.output_dir)
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
