from __future__ import annotations

import os
import resource
import threading
import time
from pathlib import Path
from typing import Any

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")


def _parse_status_memory(pid: int) -> dict[str, int]:
    result = {"rss_bytes": 0, "hwm_bytes": 0}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                result["rss_bytes"] = int(line.split()[1]) * 1024
            elif line.startswith("VmHWM:"):
                result["hwm_bytes"] = int(line.split()[1]) * 1024
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        pass
    return result


def read_process_memory(pid: int) -> dict[str, int]:
    memory = _parse_status_memory(pid)
    try:
        stat_fields = Path(f"/proc/{pid}/statm").read_text().split()
        memory["rss_bytes"] = int(stat_fields[1]) * PAGE_SIZE
        rollup = Path(f"/proc/{pid}/smaps_rollup").read_text()
        for line in rollup.splitlines():
            if line.startswith("Pss:"):
                memory["pss_bytes"] = int(line.split()[1]) * 1024
            elif line.startswith("Private_Dirty:"):
                memory["private_dirty_bytes"] = int(line.split()[1]) * 1024
            elif line.startswith("Private_Clean:"):
                memory["private_clean_bytes"] = int(line.split()[1]) * 1024
    except (FileNotFoundError, ProcessLookupError, PermissionError):
        pass
    memory.setdefault("pss_bytes", memory["rss_bytes"])
    memory.setdefault("private_dirty_bytes", 0)
    memory.setdefault("private_clean_bytes", 0)
    return memory


def process_tree_pids(root_pid: int | None = None) -> list[int]:
    root_pid = root_pid or os.getpid()
    parents: dict[int, int] = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        try:
            data = Path(f"/proc/{pid}/stat").read_text()
            right = data.rfind(")")
            fields = data[right + 2 :].split()
            parents[pid] = int(fields[1])
        except (FileNotFoundError, ProcessLookupError, IndexError, PermissionError):
            continue

    children: dict[int, list[int]] = {}
    for pid, parent in parents.items():
        children.setdefault(parent, []).append(pid)

    ordered: list[int] = []
    pending = [root_pid]
    seen = {root_pid}
    while pending:
        pid = pending.pop(0)
        ordered.append(pid)
        for child in children.get(pid, []):
            if child not in seen:
                seen.add(child)
                pending.append(child)
    return ordered


def read_tree_memory(root_pid: int | None = None) -> dict[str, Any]:
    pids = process_tree_pids(root_pid)
    processes = []
    totals = {
        "pid_count": len(pids),
        "rss_bytes": 0,
        "pss_bytes": 0,
        "private_bytes": 0,
        "hwm_sum_bytes": 0,
        "max_hwm_bytes": 0,
    }
    for pid in pids:
        item = read_process_memory(pid)
        if item["rss_bytes"] == 0:
            continue
        item["pid"] = pid
        processes.append(item)
        totals["rss_bytes"] += item["rss_bytes"]
        totals["pss_bytes"] += item.get("pss_bytes", item["rss_bytes"])
        totals["private_bytes"] += (
            item.get("private_dirty_bytes", 0) + item.get("private_clean_bytes", 0)
        )
        totals["hwm_sum_bytes"] += item["hwm_bytes"]
        totals["max_hwm_bytes"] = max(totals["max_hwm_bytes"], item["hwm_bytes"])
    totals["processes"] = processes
    return totals


def current_process_peak_rss_bytes() -> int:
    return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024


class TreeMemoryMonitor(threading.Thread):
    """Sample process-tree resident memory while an inference run is active."""

    def __init__(self, interval_seconds: float = 0.01) -> None:
        super().__init__(daemon=True, name="parcel-memory-monitor")
        self.interval_seconds = interval_seconds
        self._stop_event = threading.Event()
        self.peak_rss_bytes = 0
        self.peak_pss_bytes = 0
        self.peak_private_bytes = 0
        self.samples = 0

    def sample_once(self) -> dict[str, int]:
        snapshot = read_tree_memory()
        self.peak_rss_bytes = max(self.peak_rss_bytes, snapshot["rss_bytes"])
        self.peak_pss_bytes = max(self.peak_pss_bytes, snapshot["pss_bytes"])
        self.peak_private_bytes = max(self.peak_private_bytes, snapshot["private_bytes"])
        self.samples += 1
        return snapshot

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.sample_once()
            except Exception:
                pass
            self._stop_event.wait(self.interval_seconds)

    def stop(self) -> dict[str, int]:
        self._stop_event.set()
        if self.is_alive():
            self.join(timeout=2.0)
        try:
            self.sample_once()
        except Exception:
            pass
        return {
            "tree_rss_peak_bytes": self.peak_rss_bytes,
            "tree_pss_peak_bytes": self.peak_pss_bytes,
            "tree_private_peak_bytes": self.peak_private_bytes,
            "samples": self.samples,
        }
