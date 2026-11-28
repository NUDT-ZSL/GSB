#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path

from wwtp_http.config import DEFAULT_DATA_DIR
from wwtp_http.server import run_server


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Serve deterministic wastewater monitoring exports over HTTP."
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    run_server(
        args.host,
        args.port,
        data_dir=args.data_dir,
        verbose=not args.quiet,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
