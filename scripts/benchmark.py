#!/usr/bin/env python3
"""Generate an in-memory batch and report end-to-end arbitration cost."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from observatory_arbiter import Amount, Arbiter, Request, load_namespace_config


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=int, default=5000)
    parser.add_argument("--namespaces", type=int, default=10)
    parser.add_argument("--times", type=int, default=1000)
    parser.add_argument("--arrivals-per-tick", type=int, default=10)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    count = max(0, args.requests)
    ns_count = max(1, args.namespaces)
    times = max(1, args.times)
    capacity = max(20, ns_count * 2)
    raw = {
        "platform": {"cpu": capacity, "memory": capacity * 2},
        "namespaces": {
            f"survey_{index}": {
                "base": {"cpu": 1, "memory": 2},
                "limit": {"cpu": 2, "memory": 4},
            }
            for index in range(ns_count)
        },
    }
    platform = load_namespace_config(raw)
    requests = [
        Request(
            request_id=f"bench-{index:08d}",
            namespace=f"survey_{index % ns_count}",
            amount=Amount(1, 2),
            submit_time=(index // max(1, args.arrivals_per_tick)) % times,
            duration=1,
            peak=index < count // 4,
        )
        for index in range(count)
    ]

    result = Arbiter(platform).run(requests)
    summary = {
        "requests": count,
        "namespaces": ns_count,
        "logical_times": len(result.timeline),
        "metrics": result.metrics,
        "performance": result.report["performance"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.strict and not result.check()["ok"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
