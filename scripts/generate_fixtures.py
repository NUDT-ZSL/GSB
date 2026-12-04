#!/usr/bin/env python3
"""生成固定种子题面数据的便捷包装：python scripts/generate_fixtures.py [out_dir]."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ritual_binaural.generator import generate_dataset  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
    manifest = generate_dataset(out)
    print(f"generated dataset at {out.resolve()} (seed={manifest['seed']})")
    for name, info in manifest["tracks"].items():
        print(f"  {name}: {info['duration_s']}s sha256={info['sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
