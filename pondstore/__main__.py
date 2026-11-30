"""Command-line entry point for the local archive service."""

from __future__ import annotations

import argparse
import sys

from .http_api import make_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the local multipart archive HTTP service."
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="bind address (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8080,
        help="TCP port, use 0 for an ephemeral port (default: 8080)",
    )
    parser.add_argument(
        "--data-dir",
        default="runtime",
        help="directory for SQLite state and payloads (default: ./runtime)",
    )
    parser.add_argument(
        "--access-log",
        action="store_true",
        help="print one line per HTTP request",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        server = make_server(
            args.host,
            args.port,
            args.data_dir,
            access_log=args.access_log,
        )
    except OSError as exc:
        print(f"failed to start server: {exc}", file=sys.stderr)
        return 1

    host, port = server.server_address[:2]
    print(
        f"pond multipart archive listening on http://{host}:{port} "
        f"(data dir: {server.store.data_dir})",
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        print("shutting down", file=sys.stderr)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

