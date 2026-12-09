from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Callable


def read_process_rss_kib(pid: int) -> int:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2:
                return int(parts[1])
    return 0


def read_process_ppid(pid: int) -> int:
    return _read_stat_fields(pid, ppid_only=True)


def _read_stat_fields(pid: int, *, ppid_only: bool = False) -> int:
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    close = text.rfind(")")
    if close < 0:
        return 0
    try:
        rest = text[close + 2 :].split()
        ppid = int(rest[1])
        if ppid_only:
            return ppid
        rss_pages = int(rest[21])
        page_size = os.sysconf("SC_PAGE_SIZE")
        return max(0, int(rss_pages * page_size / 1024))
    except (IndexError, ValueError, OSError):
        return 0


def process_tree_rss_kib(root_pid: int) -> int:
    children: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    for proc_path in Path("/proc").iterdir():
        if not proc_path.name.isdigit():
            continue
        pid = int(proc_path.name)
        ppid = read_process_ppid(pid)
        rss[pid] = _read_stat_fields(pid)
        children.setdefault(ppid, []).append(pid)
    total = 0
    stack = [root_pid]
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        total += rss.get(pid, read_process_rss_kib(pid))
        stack.extend(children.get(pid, []))
    return total


class TreeRSSSampler(threading.Thread):
    def __init__(self, root_pid: int | None = None, interval_seconds: float = 0.01) -> None:
        super().__init__(daemon=True)
        self.root_pid = root_pid or os.getpid()
        self.interval_seconds = interval_seconds
        self._stop = threading.Event()
        self.peak_rss_kib = 0
        self.samples: list[int] = []

    def run(self) -> None:
        while not self._stop.is_set():
            total = process_tree_rss_kib(self.root_pid)
            self.samples.append(total)
            self.peak_rss_kib = max(self.peak_rss_kib, total)
            self._stop.wait(self.interval_seconds)

    def stop(self) -> int:
        self._stop.set()
        self.join(timeout=2.0)
        return self.peak_rss_kib


def measure_call(
    func: Callable[[], Any],
    *,
    sample_memory: bool = False,
    interval_seconds: float = 0.01,
) -> dict[str, Any]:
    sampler = TreeRSSSampler(interval_seconds=interval_seconds) if sample_memory else None
    started = time.perf_counter()
    if sampler is not None:
        sampler.start()
    try:
        result = func()
    finally:
        elapsed = time.perf_counter() - started
        peak_kib = sampler.stop() if sampler is not None else 0
    return {"result": result, "wall_seconds": elapsed, "peak_tree_rss_kib": peak_kib}


def median(values: list[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("empty values")
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return 0.5 * (ordered[middle - 1] + ordered[middle])
