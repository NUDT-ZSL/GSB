#!/usr/bin/env python3
"""Standalone caching-proxy entry script (standard library only)."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.clock import WallClock  # noqa: E402
from cachekernel.http_servers import ProxyHTTPHandler, build_server  # noqa: E402
from cachekernel.origin_state import OriginState  # noqa: E402
from cachekernel.proxy_core import ProxyEngine  # noqa: E402


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8312)
    parser.add_argument("--origin-host", default="127.0.0.1")
    parser.add_argument("--origin-port", type=int, default=8311)
    parser.add_argument(
        "--data-dir", default=os.path.join(base, "data")
    )
    parser.add_argument("--capacity", type=int, default=2300)
    args = parser.parse_args()

    clock = WallClock()
    origin = OriginState(
        clock=clock,
        data_dir=args.data_dir,
        sequence_path=os.path.join(args.data_dir, "sequence.json"),
    )
    engine = ProxyEngine(
        origin=origin,
        clock=clock,
        capacity_bytes=args.capacity,
    )
    step_lookup = {
        step["step"]: step for step in origin.sequence["steps"]
    }
    server = build_server(
        args.host,
        args.port,
        ProxyHTTPHandler,
        clock,
        engine=engine,
        step_lookup=step_lookup,
    )
    print("proxy listening on %s:%s" % (args.host, args.port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
