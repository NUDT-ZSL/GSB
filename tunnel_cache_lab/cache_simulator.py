#!/usr/bin/env python3
"""Offline cache-rule simulator entry script."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.clock import VirtualClock  # noqa: E402
from cachekernel.evidence import write_simulator_evidence  # noqa: E402
from cachekernel.runner import load_sequence  # noqa: E402
from cachekernel.simulator import run_simulation  # noqa: E402


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", default=os.path.join(base, "data")
    )
    parser.add_argument(
        "--output-dir",
        default=os.path.join(base, "output", "standalone_simulator"),
    )
    args = parser.parse_args()
    os.makedirs(args.output_dir, exist_ok=True)

    sequence = load_sequence(args.data_dir)
    clock = VirtualClock(sequence["meta"]["base_epoch"])
    result = run_simulation(sequence, args.data_dir, clock)
    path = write_simulator_evidence(args.output_dir, result)
    print("simulator evidence written: %s" % path)
    print("statistics: %s" % result["statistics"])


if __name__ == "__main__":
    main()
