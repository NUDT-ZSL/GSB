from __future__ import annotations

import argparse
import json

from vocal_workbench.generate import generate_sample


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate the fixed-seed vocal workbench sample"
    )
    parser.add_argument(
        "--output-dir", default="data/demo"
    )
    args = parser.parse_args()
    annotations = generate_sample(args.output_dir)
    print(
        json.dumps(
            {
                "ok": True,
                "output_dir": args.output_dir,
                "seed": annotations["seed"],
                "sample_rate": annotations["sample_rate"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
