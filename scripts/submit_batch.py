#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from plankton_compression.client import submit_batch


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Submit a night batch of microscopy PNG images to the local service"
    )
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--images", nargs="+", required=True)
    parser.add_argument("--chunk-size", type=int, default=8)
    parser.add_argument("--request-id")
    args = parser.parse_args()
    paths = [Path(path) for path in args.images]
    responses = submit_batch(
        args.url,
        paths,
        request_id=args.request_id,
        chunk_size=args.chunk_size,
    )
    print(
        json.dumps(
            {
                "chunks": len(responses),
                "image_count": sum(item["image_count"] for item in responses),
                "responses": responses,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
