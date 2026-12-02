#!/usr/bin/env python3
"""Run the full offline verification kernel and all evidence checks."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.generator import generate  # noqa: E402
from cachekernel.runner import run_full  # noqa: E402


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", default=os.path.join(base, "data")
    )
    parser.add_argument(
        "--output-dir", default=os.path.join(base, "output")
    )
    parser.add_argument("--origin-port", type=int, default=8311)
    parser.add_argument("--proxy-port", type=int, default=8312)
    parser.add_argument(
        "--capacity",
        type=int,
        default=2300,
        help="cache capacity in accounting bytes",
    )
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="regenerate the fixed-seed sequence before running",
    )
    args = parser.parse_args()

    sequence_path = os.path.join(args.data_dir, "sequence.json")
    if args.regenerate or not os.path.exists(sequence_path):
        generate(args.data_dir, capacity_bytes=args.capacity)

    first, second, determinism = run_full(
        args.data_dir,
        args.output_dir,
        origin_port=args.origin_port,
        proxy_port=args.proxy_port,
    )

    summary = {
        "audit_ok": first["audit"]["ok"],
        "determinism_ok": determinism["identical"],
        "proxy_statistics": first["proxy"]["statistics"],
        "byte_diff_alerts": first["audit"]["byte_diff_alerts"],
        "decision_mismatches": first["audit"]["decision_mismatches"],
        "eviction_mismatches": first["audit"]["eviction_mismatches"],
    }
    print(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False))
    if not (summary["audit_ok"] and summary["determinism_ok"]):
        sys.exit(1)


if __name__ == "__main__":
    main()
