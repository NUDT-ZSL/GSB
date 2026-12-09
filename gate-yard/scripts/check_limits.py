#!/usr/bin/env python3
import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--metrics", required=True)
    parser.add_argument("--resource")
    parser.add_argument("--output")
    args = parser.parse_args()
    with open(args.metrics, "r", encoding="utf-8") as handle:
        metrics = json.load(handle)
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    latency = metrics.get("query_latency_ms") or {}
    p99 = latency.get("p99")
    maximum = latency.get("max")
    add("query_p99_le_200ms", p99 is not None and p99 <= 200.0, {"p99_ms": p99})
    add("query_max_le_800ms", maximum is not None and maximum <= 800.0, {"max_ms": maximum})
    counters = metrics.get("client_counters") or {}
    add("zero_reset", int(counters.get("reset_count") or 0) == 0, counters)
    add("zero_interrupt", int(counters.get("interrupt_count") or 0) == 0, counters)
    add("zero_mismatch", int(counters.get("mismatch_count") or 0) == 0, counters)
    add("zero_window_query_failures", int(metrics.get("query_failed_window") or 0) == 0,
        {"query_failed_window": metrics.get("query_failed_window")})

    resource = None
    if args.resource:
        with open(args.resource, "r", encoding="utf-8") as handle:
            resource = json.load(handle)
        add("threads_no_unbounded_growth", bool(resource.get("no_unbounded_growth")), {
            "first": resource.get("threads_first"), "last": resource.get("threads_last"),
            "max": resource.get("threads_max"), "growth": resource.get("threads_growth")})
        add("fds_no_unbounded_growth", bool(resource.get("no_unbounded_growth")), {
            "first": resource.get("fds_first"), "last": resource.get("fds_last"),
            "max": resource.get("fds_max"), "growth": resource.get("fds_growth")})

    result = {"pass": all(check["pass"] for check in checks), "checks": checks,
             "metrics": args.metrics, "resource": args.resource}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    print(text)
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
