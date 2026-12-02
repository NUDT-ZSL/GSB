#!/usr/bin/env python3
"""Standalone origin entry script (standard library only)."""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cachekernel.clock import WallClock  # noqa: E402
from cachekernel.http_servers import OriginHTTPHandler, build_server  # noqa: E402
from cachekernel.origin_state import OriginState  # noqa: E402


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8311)
    parser.add_argument(
        "--data-dir", default=os.path.join(base, "data")
    )
    args = parser.parse_args()

    clock = WallClock()
    origin = OriginState(
        clock=clock,
        data_dir=args.data_dir,
        sequence_path=os.path.join(args.data_dir, "sequence.json"),
    )
    step_lookup = {
        step["step"]: step for step in origin.sequence["steps"]
    }
    server = build_server(
        args.host,
        args.port,
        OriginHTTPHandler,
        clock,
        origin=origin,
        step_lookup=step_lookup,
    )
    print("origin listening on %s:%s" % (args.host, args.port))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
