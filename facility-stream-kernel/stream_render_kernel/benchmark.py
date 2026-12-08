"""Standard-library runtime benchmark for the incremental render kernel."""

from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path
from typing import Any

from .generator import DEFAULT_SEED, iter_benchmark_events
from .kernel import StreamingRenderKernel
from .records import ensure_directory, write_json

THROUGHPUT_MIN_FPS = 8_000.0
MAX_LATENCY_MS_LIMIT = 40.0
PEAK_RSS_MIB_LIMIT = 192.0


def _proc_vm_hwm_kib() -> int | None:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1])
    except OSError:
        return None
    return None


def run_benchmark(
    fragment_count: int = 220_000,
    seed: int = DEFAULT_SEED,
    call_count: int = 8,
    max_slots: int = 8,
) -> dict[str, Any]:
    if fragment_count < 200_000:
        raise ValueError("benchmark fragment_count must be at least 200000")

    kernel = StreamingRenderKernel(max_slots=max_slots, record_curve=False)
    stream = iter_benchmark_events(
        seed=seed,
        fragment_count=fragment_count,
        call_count=call_count,
    )

    processed = 0
    process_ns_total = 0
    max_process_ns = 0
    wall_start = time.perf_counter()
    for event in stream:
        started = time.perf_counter_ns()
        kernel.process_event(event)
        elapsed_ns = time.perf_counter_ns() - started
        process_ns_total += elapsed_ns
        if elapsed_ns > max_process_ns:
            max_process_ns = elapsed_ns
        processed += 1
    wall_elapsed = time.perf_counter() - wall_start

    kernel.close()
    rusage_peak_rss_kib = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    proc_peak_rss_kib = _proc_vm_hwm_kib()
    peak_rss_kib = (
        proc_peak_rss_kib if proc_peak_rss_kib is not None else rusage_peak_rss_kib
    )

    throughput = processed / wall_elapsed if wall_elapsed > 0 else 0.0
    kernel_seconds = process_ns_total / 1_000_000_000
    kernel_throughput = processed / kernel_seconds if kernel_seconds > 0 else 0.0
    max_latency_ms = max_process_ns / 1_000_000
    peak_rss_mib = peak_rss_kib / 1024.0

    result = {
        "seed": seed,
        "requested_fragments": fragment_count,
        "processed_fragment_events": processed,
        "call_count": call_count,
        "max_slots": max_slots,
        "measurement": "feed one generated fragment at a time; wall time includes deterministic generation and kernel accounting",
        "elapsed_seconds": round(wall_elapsed, 6),
        "throughput_fragments_per_second": round(throughput, 3),
        "kernel_process_seconds": round(kernel_seconds, 6),
        "kernel_throughput_fragments_per_second": round(kernel_throughput, 3),
        "max_single_fragment_process_ms": round(max_latency_ms, 6),
        "peak_rss_kib": peak_rss_kib,
        "peak_rss_mib": round(peak_rss_mib, 3),
        "rusage_maxrss_kib": rusage_peak_rss_kib,
        "proc_vmhwm_kib": proc_peak_rss_kib,
        "thresholds": {
            "throughput_min_fps": THROUGHPUT_MIN_FPS,
            "max_latency_ms_limit": MAX_LATENCY_MS_LIMIT,
            "peak_rss_mib_limit": PEAK_RSS_MIB_LIMIT,
        },
        "passes": {
            "fragment_count_at_least_200000": processed >= 200_000,
            "throughput": throughput >= THROUGHPUT_MIN_FPS,
            "max_latency": max_latency_ms <= MAX_LATENCY_MS_LIMIT,
            "peak_memory": peak_rss_mib <= PEAK_RSS_MIB_LIMIT,
        },
        "accounting_after_run": {
            "accounts": len(kernel.accounts),
            "render_steps": sum(len(account.render_steps) for account in kernel.accounts.values()),
            "releases": len(kernel.releases),
            "final_used_slots": kernel.used_slots(),
            "final_live_buffer_bytes": kernel.live_buffer_bytes,
        },
    }
    result["all_thresholds_passed"] = all(result["passes"].values())
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the streaming kernel performance benchmark")
    parser.add_argument("--fragments", type=int, default=220_000)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--calls", type=int, default=8)
    parser.add_argument("--slots", type=int, default=8)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("records/benchmark/benchmark.json"),
    )
    parser.add_argument("--strict", action="store_true", help="return nonzero if thresholds fail")
    args = parser.parse_args(argv)

    result = run_benchmark(
        fragment_count=args.fragments,
        seed=args.seed,
        call_count=args.calls,
        max_slots=args.slots,
    )
    ensure_directory(args.output.parent)
    write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    if args.strict and not result["all_thresholds_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
