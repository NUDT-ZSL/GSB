"""Sample-generation entry point."""

from __future__ import annotations

import argparse
import json

from kernel.generator import VARIANTS, generate_sample


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic lab-platform samples")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--variant", choices=sorted(VARIANTS), default="clean")
    parser.add_argument("--out", default="artifacts/sample")
    args = parser.parse_args()
    manifest = generate_sample(args.seed, args.variant, args.out)
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
