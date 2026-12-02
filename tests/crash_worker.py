"""Subprocess helper used by the crash-recovery test."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from endpoint_kernel.engine import EndpointKernel
from endpoint_kernel.input import load_bundle, load_companion_events
from endpoint_kernel.storage import FileStore


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle")
    parser.add_argument("batch")
    parser.add_argument("state_dir")
    args = parser.parse_args()

    bundle = load_bundle(args.bundle)
    kernel = EndpointKernel(bundle, FileStore(args.state_dir))
    result = kernel.apply_batch(load_companion_events(args.batch))
    print(json.dumps(result, sort_keys=True))
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
