#!/usr/bin/env python3
"""Generate deterministic log data and the default query set."""

import argparse
import os

from qrw.data import DEFAULT_SEED, ensure_assets


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate deterministic meeting log fixtures.")
    parser.add_argument("-d", "--data-dir", default="data")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--regenerate", action="store_true")
    args = parser.parse_args(argv)
    data_dir = os.path.abspath(args.data_dir)
    db_path, query_path = ensure_assets(
        data_dir,
        seed=args.seed,
        regenerate=True if args.regenerate else False,
    )
    print("data_db=%s" % db_path)
    print("queries=%s" % query_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

