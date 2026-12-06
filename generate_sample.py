from __future__ import annotations

import argparse
import json

from composite_inspection.generator import generate_sample


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the fixed-seed composite inspection sample")
    parser.add_argument("--sample-dir", default=None)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()
    summary = generate_sample(args.sample_dir, args.seed)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
