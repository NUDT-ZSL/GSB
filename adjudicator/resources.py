"""Process resource measurement (wall time and peak resident memory on CPU)."""

from __future__ import annotations

import resource
from pathlib import Path


def peak_rss_mb() -> float:
    """Peak resident set size of this process in MiB (Linux ``ru_maxrss`` is KiB)."""
    ru_maxrss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return float(ru_maxrss_kb) / 1024.0


def vm_hwm_mb() -> float | None:
    """Read ``VmHWM`` (peak RSS) from /proc/self/status when available."""
    status = Path("/proc/self/status")
    if not status.exists():
        return None
    for line in status.read_text(encoding="utf-8").splitlines():
        if line.startswith("VmHWM:"):
            parts = line.split()
            # value is in kB
            return float(parts[1]) / 1024.0
    return None


def resource_snapshot() -> dict:
    return {
        "peak_rss_mb_ru_maxrss": round(peak_rss_mb(), 3),
        "peak_rss_mb_vmhwm": (round(vm_hwm_mb(), 3) if vm_hwm_mb() is not None else None),
        "memory_limit_mb": 1200.0,
        "device": "cpu",
    }
