#!/usr/bin/env python3
"""Enforce throughput, latency and memory limits from inkernel bench output."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PATTERN = re.compile(
    r"notifications=(?P<notifications>\d+).*?"
    r"bytes=(?P<bytes>\d+).*?"
    r"throughput=(?P<throughput>[0-9.]+) MiB/s.*?"
    r"peak_rss=(?P<rss>\d+) KiB.*?"
    r"chunk_p99=(?P<p99>[0-9.]+) ms.*?"
    r"chunk_max=(?P<max>[0-9.]+) ms"
)


def parse(path: Path) -> dict[str, float]:
    match = PATTERN.search(path.read_text(encoding="utf-8"))
    if match is None:
        raise SystemExit(f"cannot parse benchmark output: {path}")
    return {
        "notifications": int(match.group("notifications")),
        "bytes": int(match.group("bytes")),
        "throughput": float(match.group("throughput")),
        "rss_kib": int(match.group("rss")),
        "p99_ms": float(match.group("p99")),
        "max_ms": float(match.group("max")),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base16", type=Path, required=True)
    parser.add_argument("--base64", type=Path, required=True)
    parser.add_argument("--triple16", type=Path, required=True)
    parser.add_argument("--triple64", type=Path, required=True)
    args = parser.parse_args()

    base16 = parse(args.base16)
    base64 = parse(args.base64)
    triple16 = parse(args.triple16)
    triple64 = parse(args.triple64)
    failures: list[str] = []

    for name, metric in (
        ("base16", base16),
        ("base64", base64),
        ("triple16", triple16),
        ("triple64", triple64),
    ):
        if metric["throughput"] < 11.0:
            failures.append(f"{name} throughput {metric['throughput']:.3f} < 11 MiB/s")
        if metric["max_ms"] > 45.0:
            failures.append(f"{name} max latency {metric['max_ms']:.3f} > 45 ms")
        if metric["rss_kib"] >= 64 * 1024:
            if metric["p99_ms"] > 12.0:
                failures.append(
                    f"{name} p99 {metric['p99_ms']:.3f} > 12 ms in 64-96 MiB band"
                )
        elif metric["p99_ms"] > 18.0:
            failures.append(f"{name} p99 {metric['p99_ms']:.3f} > 18 ms")

    if base16["throughput"] < 20.0:
        failures.append(
            f"baseline primary throughput {base16['throughput']:.3f} < 20 MiB/s"
        )
    if triple16["throughput"] < 0.70 * base16["throughput"]:
        failures.append(
            "triple throughput decline exceeds 30%: "
            f"{triple16['throughput']:.3f} vs {base16['throughput']:.3f} MiB/s"
        )
    if base16["rss_kib"] > 96 * 1024:
        failures.append(f"baseline peak RSS {base16['rss_kib']} KiB > 96 MiB")
    if triple16["rss_kib"] > 160 * 1024:
        failures.append(f"triple peak RSS {triple16['rss_kib']} KiB > 160 MiB")
    if triple16["rss_kib"] > 2.0 * base16["rss_kib"]:
        failures.append(
            "triple RSS growth exceeds 2.0x: "
            f"{triple16['rss_kib']} vs {base16['rss_kib']} KiB"
        )
    if triple16["notifications"] < 3.0 * base16["notifications"] * 0.99:
        failures.append("triple notification count is not approximately 3x baseline")

    report = {
        "base16": base16,
        "base64": base64,
        "triple16": triple16,
        "triple64": triple64,
        "rss_ratio": triple16["rss_kib"] / base16["rss_kib"],
        "throughput_ratio": triple16["throughput"] / base16["throughput"],
        "ok": not failures,
    }
    print(report)
    for failure in failures:
        print("FAIL", failure, file=sys.stderr)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
