#!/usr/bin/env python3
"""Explicitly register a new reference plate without touching existing entries."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from make_fixtures import GALLERY, sha256_file


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference-id", required=True)
    parser.add_argument("--recipe-id", required=True)
    parser.add_argument("--glaze-name", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--default-for-recipe", action="store_true")
    args = parser.parse_args()

    index_path = GALLERY / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    path = GALLERY / args.file
    if not path.exists():
        raise SystemExit(f"missing reference file: {path}")
    entry = {
        "reference_id": args.reference_id,
        "recipe_id": args.recipe_id,
        "glaze_name": args.glaze_name,
        "file": args.file,
        "sha256": sha256_file(path),
        "default_for_recipe": args.default_for_recipe,
    }
    index["references"].append(entry)
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"registered {args.reference_id}")


if __name__ == "__main__":
    main()
