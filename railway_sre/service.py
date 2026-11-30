from __future__ import annotations

import argparse
import os
import signal
import sys
import threading

from .config import ConfigValidationError, load_config, validate_for_startup
from .service_runtime import ServiceHTTPServer, ServiceRuntime, make_handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行单个铁路调度压测服务节点")
    parser.add_argument("--service", required=True, help="topology.json 中的服务名")
    parser.add_argument("--root", default=None, help="工作区根目录")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.root)
        validate_for_startup(config)
    except ConfigValidationError as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 2
    if args.service not in config.services:
        print(f"未知服务 {args.service!r}", file=sys.stderr, flush=True)
        return 2

    runtime = ServiceRuntime(config, args.service)
    stop_event = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        runtime.shutting_down.set()
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    port = int(config.services[args.service]["port"])
    try:
        server = ServiceHTTPServer((config.host, port), make_handler(runtime))
    except OSError as exc:
        print(
            f"服务 {args.service} 无法监听 {config.host}:{port}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        return 3
    server.timeout = 0.3
    print(
        f"service={args.service} pid={os.getpid()} listening=http://{config.host}:{port} "
        f"downstream={','.join(config.downstream(args.service)) or '-'}",
        flush=True,
    )
    try:
        while not stop_event.is_set():
            server.handle_request()
    finally:
        runtime.shutting_down.set()
        server.server_close()
        runtime.state.checkpoint_all()
        config.ledger.sync()
        print(f"service={args.service} stopped cleanly", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
