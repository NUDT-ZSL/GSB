"""Subprocess-isolated throughput and peak-RSS observations."""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .parser import StreamParser

PROJECT_ROOT = Path(__file__).resolve().parents[1]

BATCH_SPECS = (
    {
        "name": "small_1mb",
        "path": PROJECT_ROOT / "artifacts" / "bench" / "stream_small_1mb.bin",
        "expected_bytes": 1_116_999,
        "docs": 2_000,
    },
    {
        "name": "medium_10mb",
        "path": PROJECT_ROOT / "artifacts" / "bench" / "stream_medium_10mb.bin",
        "expected_bytes": 10_081_752,
        "docs": 18_000,
    },
    {
        "name": "large_100mb",
        "path": PROJECT_ROOT / "artifacts" / "bench" / "stream_large_100mb.bin",
        "expected_bytes": 100_496_386,
        "docs": 179_000,
    },
)


def peak_rss_mb() -> float:
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    vm_hwm_kb = 0
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                vm_hwm_kb = int(line.split()[1])
                break
    except OSError:
        pass
    return round(max(rss_kb, vm_hwm_kb) / 1024.0, 3)


def measure_worker(
    path: str | Path,
    mode: str,
    coalesce_bytes: int = 65_536,
    disk_block: int = 65_536,
) -> dict[str, Any]:
    path = Path(path)
    parser = StreamParser(coalesce_bytes=coalesce_bytes)
    started = time.perf_counter()

    if mode == "whole_blocks":
        with path.open("rb") as handle:
            while True:
                block = handle.read(coalesce_bytes)
                if not block:
                    break
                parser.feed(block)
    elif mode == "whole_once":
        parser.feed(path.read_bytes())
    elif mode == "byte_calls":
        feed_byte = parser.feed_byte
        with path.open("rb") as handle:
            while True:
                block = handle.read(disk_block)
                if not block:
                    break
                for value in block:
                    feed_byte(value)
    elif mode == "byte_iterable":
        with path.open("rb") as handle:
            while True:
                block = handle.read(disk_block)
                if not block:
                    break
                parser.feed_byte_iterable(block)
    elif mode == "byte_strict":
        strict_parser = StreamParser(coalesce_bytes=1)
        feed_byte = strict_parser.feed_byte
        with path.open("rb") as handle:
            while True:
                block = handle.read(disk_block)
                if not block:
                    break
                for value in block:
                    feed_byte(value)
        summary = strict_parser.close()
        elapsed = time.perf_counter() - started
        return _row(path, mode, 1, summary, elapsed, peak_rss_mb())
    else:
        raise ValueError(f"unknown benchmark mode: {mode}")

    summary = parser.close()
    elapsed = time.perf_counter() - started
    return _row(path, mode, coalesce_bytes, summary, elapsed, peak_rss_mb())


def _row(
    path: Path,
    mode: str,
    coalesce_bytes: int,
    summary: dict[str, Any],
    elapsed: float,
    rss_mb: float,
) -> dict[str, Any]:
    total_bytes = int(summary["total_bytes"])
    return {
        "path": str(path),
        "mode": mode,
        "coalesce_bytes": coalesce_bytes,
        "external_chunk": 1 if mode in {"byte_calls", "byte_iterable", "byte_strict"} else coalesce_bytes,
        "total_bytes": total_bytes,
        "docs": summary["doc_count"],
        "events": summary["event_count"],
        "verdict": summary["verdict"],
        "elapsed_s": round(elapsed, 4),
        "throughput_mbps": round(total_bytes / elapsed / 1_000_000, 4) if elapsed > 0 else 0.0,
        "peak_rss_mb": rss_mb,
    }


def run_worker_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one isolated benchmark configuration")
    parser.add_argument("--path", required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--coalesce-bytes", type=int, default=65_536)
    parser.add_argument("--disk-block", type=int, default=65_536)
    args = parser.parse_args(argv)
    row = measure_worker(args.path, args.mode, args.coalesce_bytes, args.disk_block)
    print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def run_once(
    path: str | Path,
    mode: str = "whole_blocks",
    coalesce_bytes: int = 65_536,
    external_chunk: int = 65_536,
) -> dict[str, Any]:
    """Convenience in-process entry point used by lightweight probes.

    The CLI benchmark uses :func:`run_isolated_row` so RSS is measured in a
    fresh subprocess.  This helper maps the historical ``byte_coalesced``
    naming to the equivalent ``byte_calls`` worker mode.
    """

    normalized = {
        "whole": "whole_blocks",
        "whole_once": "whole_once",
        "byte": "byte_calls",
        "byte_coalesced": "byte_calls",
        "byte_calls": "byte_calls",
        "byte_iterable": "byte_iterable",
        "byte_strict": "byte_strict",
    }.get(mode, mode)
    if normalized == "byte_strict":
        coalesce_bytes = 1
    return measure_worker(
        path,
        normalized,
        coalesce_bytes=coalesce_bytes,
        disk_block=max(1, external_chunk if external_chunk and external_chunk > 1 else 65_536),
    )


def run_isolated_row(spec: dict[str, Any]) -> dict[str, Any]:
    command = [
        sys.executable,
        "-m",
        "fabric_stream.benchmark",
        "worker",
        "--path",
        str(spec["path"]),
        "--mode",
        spec["mode"],
        "--coalesce-bytes",
        str(spec.get("coalesce_bytes", 65_536)),
        "--disk-block",
        str(spec.get("disk_block", 65_536)),
    ]
    completed = subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    line = completed.stdout.strip().splitlines()[-1]
    row = json.loads(line)
    row["batch"] = spec["batch"]
    row["label"] = spec.get("label", spec["mode"])
    return row


def default_matrix(include_strict: bool = True) -> list[dict[str, Any]]:
    matrix: list[dict[str, Any]] = []
    for batch in BATCH_SPECS:
        name = batch["name"]
        path = batch["path"]
        matrix.append(
            {
                "batch": name,
                "path": path,
                "mode": "whole_blocks",
                "coalesce_bytes": 65_536,
                "label": "whole_64k_blocks",
            }
        )
        if name == "large_100mb":
            matrix.append(
                {
                    "batch": name,
                    "path": path,
                    "mode": "whole_once",
                    "coalesce_bytes": 65_536,
                    "label": "whole_once",
                }
            )
        matrix.append(
            {
                "batch": name,
                "path": path,
                "mode": "byte_calls",
                "coalesce_bytes": 4_096,
                "label": "byte_calls_coalesced_4k",
            }
        )
        matrix.append(
            {
                "batch": name,
                "path": path,
                "mode": "byte_calls",
                "coalesce_bytes": 65_536,
                "label": "byte_calls_coalesced_64k",
            }
        )
        matrix.append(
            {
                "batch": name,
                "path": path,
                "mode": "byte_iterable",
                "coalesce_bytes": 65_536,
                "label": "byte_iterable_coalesced_64k",
            }
        )
        if include_strict and name == "small_1mb":
            matrix.append(
                {
                    "batch": name,
                    "path": path,
                    "mode": "byte_strict",
                    "coalesce_bytes": 1,
                    "label": "byte_strict_window_1",
                }
            )
    return matrix


def evaluate_performance(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_key = {(row["batch"], row["label"]): row for row in rows}
    large_whole = by_key.get(("large_100mb", "whole_64k_blocks"))
    large_whole_once = by_key.get(("large_100mb", "whole_once"))
    large_byte_calls = by_key.get(("large_100mb", "byte_calls_coalesced_64k"))
    large_byte_iterable = by_key.get(("large_100mb", "byte_iterable_coalesced_64k"))

    def ratio(numerator: dict[str, Any] | None, denominator: dict[str, Any] | None) -> float | None:
        if not numerator or not denominator or denominator["throughput_mbps"] <= 0:
            return None
        return round(numerator["throughput_mbps"] / denominator["throughput_mbps"], 4)

    acceptance_ratio = ratio(large_byte_calls, large_whole)
    optimized_ratio = ratio(large_byte_iterable, large_whole)
    whole_once_ratio = ratio(large_byte_calls, large_whole_once)
    byte_rows = [row for row in rows if row["batch"] == "large_100mb" and row["mode"].startswith("byte")]
    peak_rss_mb = max((float(row["peak_rss_mb"]) for row in byte_rows), default=0.0)
    bytes_ok = bool(large_whole and large_whole["total_bytes"] >= 100_000_000)
    docs_ok = bool(large_whole and large_whole["docs"] >= 5_000)
    throughput_ok = acceptance_ratio is not None and acceptance_ratio >= 0.70
    memory_ok = peak_rss_mb <= 128.0
    return {
        "large_batch_bytes": large_whole["total_bytes"] if large_whole else 0,
        "large_batch_docs": large_whole["docs"] if large_whole else 0,
        "large_whole_throughput_mbps": large_whole["throughput_mbps"] if large_whole else None,
        "large_whole_once_throughput_mbps": large_whole_once["throughput_mbps"] if large_whole_once else None,
        "large_byte_calls_throughput_mbps": large_byte_calls["throughput_mbps"] if large_byte_calls else None,
        "large_byte_iterable_throughput_mbps": large_byte_iterable["throughput_mbps"] if large_byte_iterable else None,
        "acceptance_byte_calls_ratio": acceptance_ratio,
        "acceptance_byte_calls_vs_whole_once_ratio": whole_once_ratio,
        "optimized_byte_iterable_ratio": optimized_ratio,
        "threshold_ratio": 0.70,
        "peak_byte_rss_mb": round(peak_rss_mb, 3),
        "memory_limit_mb": 128.0,
        "bytes_at_least_100mb": bytes_ok,
        "docs_at_least_5000": docs_ok,
        "throughput_pass": throughput_ok,
        "memory_pass": memory_ok,
        "all_pass": bytes_ok and docs_ok and throughput_ok and memory_ok,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    worker = sub.add_parser("worker")
    worker.add_argument("--path", required=True)
    worker.add_argument("--mode", required=True)
    worker.add_argument("--coalesce-bytes", type=int, default=65_536)
    worker.add_argument("--disk-block", type=int, default=65_536)
    args = parser.parse_args(argv)
    if args.command == "worker":
        return run_worker_cli(
            [
                "--path",
                args.path,
                "--mode",
                args.mode,
                "--coalesce-bytes",
                str(args.coalesce_bytes),
                "--disk-block",
                str(args.disk_block),
            ]
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
