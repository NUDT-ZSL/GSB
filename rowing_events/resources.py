from __future__ import annotations

import os
import time
from pathlib import Path


def peak_rss_mib() -> float:
    """优先读取 VmHWM，避免某些 WSL 环境下 ru_maxrss 的父进程继承偏差。"""
    try:
        status = Path("/proc/self/status").read_text(encoding="utf-8")
        for line in status.splitlines():
            if line.startswith("VmHWM:"):
                value = int(line.split()[1])
                return round(value / 1024.0, 3)
    except Exception:
        pass
    try:
        import resource

        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 3)
    except Exception:
        return 0.0


class Timer:
    def __init__(self) -> None:
        self.started = time.perf_counter()

    def elapsed(self) -> float:
        return round(time.perf_counter() - self.started, 6)
