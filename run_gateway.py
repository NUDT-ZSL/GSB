#!/usr/bin/env python3
"""Start the local HMAC adjudication HTTP gateway."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from gateway.http_api import create_server


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the cross-hospital request adjudication gateway."
    )
    parser.add_argument(
        "--config",
        default="config/gateway.json",
        help="hot-reloadable JSON configuration path",
    )
    parser.add_argument(
        "--db",
        default="data/gateway.sqlite3",
        help="SQLite nonce and audit ledger path",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument(
        "--clock-offset",
        type=int,
        default=0,
        help="additional injected logical clock offset in seconds",
    )
    parser.add_argument(
        "--busy-timeout",
        type=float,
        default=0.5,
        help="per-SQLite-attempt busy timeout in seconds",
    )
    parser.add_argument(
        "--retry-seconds",
        type=float,
        default=2.0,
        help="total SQLite lock retry budget in seconds",
    )
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    config_path = Path(args.config)
    if not config_path.exists():
        print(
            f"error: configuration not found: {config_path}",
            file=sys.stderr,
        )
        return 2
    try:
        server = create_server(
            config_path=str(config_path),
            db_path=args.db,
            host=args.host,
            port=args.port,
            clock_offset=args.clock_offset,
            busy_timeout_seconds=args.busy_timeout,
            retry_seconds=args.retry_seconds,
            quiet=args.quiet,
        )
    except (OSError, ValueError) as exc:
        print(f"error: unable to start gateway: {exc}", file=sys.stderr)
        return 2

    host, port = server.server_address
    print(
        f"gateway listening on http://{host}:{port}",
        f"db={args.db}",
        f"config={config_path}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
