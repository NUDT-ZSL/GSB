"""Wall-clock and peak-RSS measurement helpers."""

from __future__ import annotations

import os
import resource
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .config import ResourceRecord


def _status_value_bytes(field: str) -> int:
    status = Path("/proc/self/status")
    if not status.exists():
        return 0
    for line in status.read_text(encoding="utf-8").splitlines():
        if line.startswith(field + ":"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
    return 0


def current_peak_rss_bytes() -> int:
    ru = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB.
    return int(ru) * 1024


def current_used_swap_bytes() -> int:
    return _status_value_bytes("VmSwap")


@contextmanager
def measure() -> Iterator[ResourceRecord]:
    started = time.perf_counter()
    record = ResourceRecord(elapsed_seconds=0.0, peak_rss_bytes=0)
    try:
        yield record
    finally:
        record.elapsed_seconds = time.perf_counter() - started
        record.peak_rss_bytes = current_peak_rss_bytes()
        record.used_swap_bytes = current_used_swap_bytes()


def set_single_thread_environment() -> None:
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("NUMEXPR_NUM_THREADS", "1")
