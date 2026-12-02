"""Deterministic virtual clock and HTTP date helpers.

The whole verification kernel (origin, proxy, simulator, client) shares one
VirtualClock driven by the fixed sequence file, so two runs produce identical
second-level boundaries, ages and freshness decisions.
"""

from email.utils import formatdate, parsedate_to_datetime


BASE_EPOCH = 1_700_000_000  # fixed synthetic epoch, keeps all outputs stable


class VirtualClock:
    """Monotonic, externally driven clock with HTTP-date rendering."""

    def __init__(self, start_epoch=BASE_EPOCH):
        self._now = int(start_epoch)

    def now(self):
        return self._now

    def advance(self, seconds):
        self._now += int(seconds)

    def http_date(self, epoch=None):
        return formatdate(
            self._now if epoch is None else int(epoch),
            usegmt=True,
        )

    def parse_http_date(self, value):
        if value is None:
            return None
        parsed = parsedate_to_datetime(value)
        return int(parsed.timestamp())


class WallClock:
    """Thin adapter for running the standalone entry scripts live."""

    import time as _time

    def now(self):
        return int(self._time.time())

    def advance(self, seconds):
        # Live runs read the real wall clock; advancing must never sleep the
        # request thread. The deterministic VirtualClock is what drives the
        # fixed offsets in the offline kernel and the full runner.
        return

    def http_date(self, epoch=None):
        return formatdate(
            self._time.time() if epoch is None else int(epoch),
            usegmt=True,
        )

    def parse_http_date(self, value):
        if value is None:
            return None
        return int(parsedate_to_datetime(value).timestamp())
