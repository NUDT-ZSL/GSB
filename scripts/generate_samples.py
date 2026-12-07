#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coldchain_link.generator import DEFAULT_SEED, generate_samples  # noqa: E402


def main() -> int:
    output = ROOT / "samples"
    seed = DEFAULT_SEED
    if len(sys.argv) > 1:
        output = Path(sys.argv[1])
    if len(sys.argv) > 2:
        seed = int(sys.argv[2])
    paths = generate_samples(output, seed=seed)
    print(f"Generated fixed-seed samples in {output} (seed={seed})")
    for name, path in paths.items():
        print(f"- {name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
