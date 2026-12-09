"""单轮端到端耗时与进程峰值常驻内存测量。

峰值内存使用 resource.getrusage(RUSAGE_SELF).ru_maxrss：
Linux 下单位 KB，转换为字节。该值是进程生命周期内的高水位，
在独立子进程内测量每档配置可避免相互污染。
"""

from __future__ import annotations

import resource
import time
from contextlib import contextmanager
from dataclasses import dataclass


def peak_rss_bytes() -> int:
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return int(usage.ru_maxrss) * 1024


@dataclass
class ResourceRecord:
    elapsed_seconds: float
    peak_rss_bytes: int


@contextmanager
def measure():
    start_rss = peak_rss_bytes()
    start = time.perf_counter()
    record = ResourceRecord(elapsed_seconds=0.0, peak_rss_bytes=start_rss)
    try:
        yield record
    finally:
        record.elapsed_seconds = time.perf_counter() - start
        record.peak_rss_bytes = max(peak_rss_bytes(), start_rss)
