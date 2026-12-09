#!/usr/bin/env python3
"""External high-frequency caller and call-order isolation checker.

This process loads libfacility_kernel.so through ctypes, so it exercises the
stable C ABI exactly like an independent language/runtime integration.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import math
import os
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reference  # noqa: E402


class FkOptions(ctypes.Structure):
    _fields_ = [
        ("abi_version", ctypes.c_uint32),
        ("status_filter", ctypes.c_char_p),
        ("reserved", ctypes.c_uint32),
    ]


class FkResult(ctypes.Structure):
    _fields_ = [
        ("abi_version", ctypes.c_uint32),
        ("struct_size", ctypes.c_uint32),
        ("bytes_processed", ctypes.c_uint64),
        ("physical_records", ctypes.c_uint64),
        ("valid_records", ctypes.c_uint64),
        ("unique_facilities", ctypes.c_uint64),
        ("duplicate_records", ctypes.c_uint64),
        ("invalid_records", ctypes.c_uint64),
        ("conflicting_duplicates", ctypes.c_uint64),
        ("candidate_facilities", ctypes.c_uint64),
        ("district_count", ctypes.c_uint64),
        ("status_filter_matched", ctypes.c_uint64),
        ("json", ctypes.c_char_p),
    ]


class KernelClient:
    def __init__(self, library_path: Path):
        self.library_path = library_path
        self.lib = ctypes.CDLL(str(library_path))
        self.lib.fk_options_init.argtypes = [ctypes.POINTER(FkOptions)]
        self.lib.fk_options_init.restype = None
        self.lib.fk_process_snapshot.argtypes = [
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.POINTER(FkOptions),
            ctypes.POINTER(ctypes.POINTER(FkResult)),
        ]
        self.lib.fk_process_snapshot.restype = ctypes.c_int
        self.lib.fk_result_free.argtypes = [ctypes.POINTER(FkResult)]
        self.lib.fk_result_free.restype = None
        self.lib.fk_version.argtypes = []
        self.lib.fk_version.restype = ctypes.c_char_p
        self.options = FkOptions()
        self.lib.fk_options_init(ctypes.byref(self.options))
        self.version = self.lib.fk_version().decode("utf-8")

    def call(self, data: bytes) -> tuple[dict, bytes, int]:
        buffer = ctypes.create_string_buffer(data)
        result_pointer = ctypes.POINTER(FkResult)()
        start = time.perf_counter_ns()
        status = self.lib.fk_process_snapshot(
            buffer,
            len(data),
            ctypes.byref(self.options),
            ctypes.byref(result_pointer),
        )
        stop = time.perf_counter_ns()
        if status != 0:
            raise RuntimeError(f"fk_process_snapshot failed with status {status}")
        if not result_pointer or not result_pointer.contents.json:
            raise RuntimeError("kernel returned empty result")
        raw_json = result_pointer.contents.json
        parsed = json.loads(raw_json.decode("utf-8"))
        self.lib.fk_result_free(result_pointer)
        return parsed, raw_json, stop - start


def percentile(sorted_samples: list[int], ratio: float) -> int:
    if not sorted_samples:
        return 0
    rank = math.ceil(ratio * len(sorted_samples))
    return sorted_samples[max(1, rank) - 1]


def window_stats(samples: list[int], window_count: int = 10) -> list[dict]:
    block = max(1, len(samples) // window_count)
    windows = []
    for index in range(window_count):
        start = index * block
        end = min(len(samples), start + block) if index < window_count - 1 else len(samples)
        part = sorted(samples[start:end])
        if not part:
            continue
        windows.append(
            {
                "window": index,
                "calls": len(part),
                "p95_ns": percentile(part, 0.95),
                "p99_ns": percentile(part, 0.99),
                "max_ns": part[-1],
            }
        )
    return windows


def trend_slope(values: list[int]) -> float:
    count = len(values)
    if count < 2:
        return 0.0
    xs = list(range(count))
    sum_x = sum(xs)
    sum_y = sum(values)
    sum_xy = sum(x * y for x, y in zip(xs, values))
    sum_xx = sum(x * x for x in xs)
    denominator = count * sum_xx - sum_x * sum_x
    if denominator == 0:
        return 0.0
    return (count * sum_xy - sum_x * sum_y) / denominator


def run_crosstalk(client: KernelClient, root: Path) -> dict:
    payloads = {
        "a": (root / "crosstalk" / "a.bin").read_bytes(),
        "b": (root / "crosstalk" / "b.bin").read_bytes(),
    }
    expected = {name: reference.parse_snapshot(data) for name, data in payloads.items()}
    standalone_hashes: dict[str, str] = {}
    standalone_checks = 0

    for name, data in payloads.items():
        for _ in range(3):
            parsed, raw, _ = client.call(data)
            if parsed != expected[name]:
                raise AssertionError(f"standalone {name} differs from reference")
            standalone_hashes[name] = hashlib.sha256(raw).hexdigest()
            standalone_checks += 1

    mismatches: list[dict] = []
    sequence_checks = 0
    rounds = 20
    for round_index in range(rounds):
        for order in (("a", "b"), ("b", "a")):
            observed: dict[str, tuple[dict, str]] = {}
            for name in order:
                parsed, raw, _ = client.call(payloads[name])
                observed[name] = (parsed, hashlib.sha256(raw).hexdigest())
                sequence_checks += 1
            for name in payloads:
                parsed, digest = observed[name]
                if parsed != expected[name]:
                    mismatches.append(
                        {"round": round_index, "order": list(order), "input": name,
                         "reason": "result differs from standalone reference"}
                    )
                if digest != standalone_hashes[name]:
                    mismatches.append(
                        {"round": round_index, "order": list(order), "input": name,
                         "reason": "output hash differs from standalone call"}
                    )

    return {
        "rounds": rounds,
        "standalone_checks": standalone_checks,
        "sequence_checks": sequence_checks,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:20],
        "standalone_hashes": standalone_hashes,
        "pass": not mismatches,
    }


def run_high_frequency(client: KernelClient, payload_path: Path, calls: int,
                       sample_csv: Path) -> dict:
    payload = payload_path.read_bytes()
    samples: list[int] = []
    hashes: set[str] = set()
    first_parsed = None

    for index in range(calls):
        parsed, raw, latency = client.call(payload)
        samples.append(latency)
        hashes.add(hashlib.sha256(raw).hexdigest())
        if index == 0:
            first_parsed = parsed

    sorted_samples = sorted(samples)
    windows = window_stats(samples)
    p95 = percentile(sorted_samples, 0.95)
    p99 = percentile(sorted_samples, 0.99)
    maximum = sorted_samples[-1]
    first_p95 = windows[0]["p95_ns"] if windows else p95
    last_p95 = windows[-1]["p95_ns"] if windows else p95
    slope = trend_slope([window["p95_ns"] for window in windows])
    tail_ratio = (last_p95 / first_p95) if first_p95 else 0.0
    tail_stable = last_p95 <= max(first_p95 * 3, 500_000)

    sample_csv.parent.mkdir(parents=True, exist_ok=True)
    with sample_csv.open("w", encoding="utf-8", newline="\n") as output:
        output.write("call_index,latency_ns\n")
        for index, latency in enumerate(samples):
            output.write(f"{index},{latency}\n")

    return {
        "call_kind": "fk_process_snapshot C ABI via ctypes",
        "payload": str(payload_path.relative_to(ROOT)),
        "payload_bytes": len(payload),
        "calls": calls,
        "unique_output_hashes": len(hashes),
        "candidate_facilities": first_parsed["counts"]["candidate_facilities"],
        "latency_ns": {
            "min": sorted_samples[0],
            "p50": percentile(sorted_samples, 0.50),
            "p95": p95,
            "p99": p99,
            "max": maximum,
            "mean": sum(samples) // len(samples),
        },
        "windows": windows,
        "tail": {
            "first_window_p95_ns": first_p95,
            "last_window_p95_ns": last_p95,
            "p95_window_slope_ns_per_window": round(slope, 3),
            "last_to_first_p95_ratio": round(tail_ratio, 3),
            "stable_rule": "last_p95 <= max(3*first_p95, 500000ns)",
            "stable": tail_stable,
        },
        "thresholds_ns": {"p95_max": 2_000_000, "max_max": 20_000_000,
                         "minimum_calls": 50_000},
        "pass": (
            calls >= 50_000
            and p95 <= 2_000_000
            and maximum <= 20_000_000
            and len(hashes) == 1
            and tail_stable
        ),
        "sample_csv": (
            str(sample_csv.relative_to(ROOT))
            if sample_csv.is_relative_to(ROOT)
            else str(sample_csv)
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "generated")
    parser.add_argument("--lib", type=Path, default=ROOT / "build" / "libfacility_kernel.so")
    parser.add_argument("--reports", type=Path, default=ROOT / "reports")
    parser.add_argument("--payload", type=Path, default=None)
    parser.add_argument("--calls", type=int, default=100_000)
    args = parser.parse_args()

    if not args.lib.exists():
        raise SystemExit(f"kernel library not found: {args.lib}")
    payload = args.payload or (args.root / "crosstalk" / "a.bin")
    args.reports.mkdir(parents=True, exist_ok=True)

    client = KernelClient(args.lib)
    crosstalk = run_crosstalk(client, args.root)
    high_frequency = run_high_frequency(
        client, payload, args.calls,
        args.reports / "external_latency_samples.csv",
    )

    report = {
        "schema": "fk-external-calls/1",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "pid": os.getpid(),
            "library": str(args.lib),
            "kernel_version": client.version,
            "ctypes": True,
        },
        "crosstalk": crosstalk,
        "high_frequency": high_frequency,
        "pass": crosstalk["pass"] and high_frequency["pass"],
    }
    out_path = args.reports / "external_calls.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(
        f"external calls: crosstalk_mismatches={crosstalk['mismatch_count']} "
        f"calls={high_frequency['calls']} p95_ns={high_frequency['latency_ns']['p95']} "
        f"max_ns={high_frequency['latency_ns']['max']} pass={report['pass']}"
    )
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
