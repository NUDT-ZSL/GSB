"""Process signal handling and cooperative interruption points."""

from __future__ import annotations

import signal
import time

from . import GracefulInterrupt


class StopController:
    def __init__(self) -> None:
        self.stop_requested = False
        self.signal_number: int | None = None
        self._installed = False

    def install(self) -> None:
        if self._installed:
            return
        signal.signal(signal.SIGINT, self._handle_signal)
        signal.signal(signal.SIGTERM, self._handle_signal)
        self._installed = True

    def _handle_signal(self, signum: int, frame: object) -> None:
        self.stop_requested = True
        self.signal_number = signum

    def check(self) -> None:
        if self.stop_requested:
            assert self.signal_number is not None
            raise GracefulInterrupt(self.signal_number)

    def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            self.check()
            return
        deadline = time.monotonic() + seconds
        while True:
            self.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.01, remaining))
