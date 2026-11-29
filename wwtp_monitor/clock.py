"""Thread-safe logical clock used for deterministic TTL decisions."""

from __future__ import annotations

import threading
import time
from typing import Optional


class LogicalClock:
    def __init__(self, start_ms: Optional[int] = None) -> None:
        if start_ms is None:
            start_ms = int(time.time() * 1000)
        if isinstance(start_ms, bool) or not isinstance(start_ms, int):
            raise ValueError("start_ms must be an integer")
        self._now_ms = start_ms
        self._lock = threading.RLock()

    @property
    def now_ms(self) -> int:
        with self._lock:
            return self._now_ms

    def advance(self, delta_ms: int) -> int:
        if isinstance(delta_ms, bool) or not isinstance(delta_ms, int):
            raise ValueError("delta_ms must be an integer")
        if delta_ms < 0:
            raise ValueError("logical clock cannot move backwards")
        with self._lock:
            self._now_ms += delta_ms
            return self._now_ms

    def set(self, value_ms: int) -> int:
        if isinstance(value_ms, bool) or not isinstance(value_ms, int):
            raise ValueError("value_ms must be an integer")
        with self._lock:
            if value_ms < self._now_ms:
                raise ValueError("logical clock cannot move backwards")
            self._now_ms = value_ms
            return self._now_ms

