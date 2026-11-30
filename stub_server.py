#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

from admission_gate.normalize import ContractParser, FieldMapper
from admission_gate.policy import CompatibilityPolicy
from admission_gate.stub import ProviderStub


def main() -> int:
    parser = argparse.ArgumentParser(description="Local provider OpenAPI stub")
    parser.add_argument("--provider", required=True, help="provider OpenAPI file")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    provider_path = Path(args.provider).resolve()
    policy = CompatibilityPolicy({})
    parser_engine = ContractParser(
        provider_path.parent,
        policy,
        provider_path=provider_path,
    )
    provider = parser_engine._parse_provider(provider_path, FieldMapper())
    if not provider.get("operations"):
        for error in parser_engine.errors.to_list():
            print(
                f"{error['file']}{error['pointer']}: {error['message']}",
                file=sys.stderr,
            )
        return 3
    stub = ProviderStub(provider)
    base_url = stub.start(args.host, args.port)
    print(json.dumps({"base_url": base_url}, sort_keys=True), flush=True)

    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    try:
        while not stopped:
            time.sleep(0.2)
    finally:
        stub.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
