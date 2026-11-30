from __future__ import annotations

from collections.abc import Iterable

from .model import CacheDecision


class ReplacementCache:
    """Policy base class. Prefetch fills never alter a policy-specific victim key."""

    name = "base"

    def __init__(self, capacity: int, initial_pages: Iterable[int] = ()) -> None:
        if capacity < 1:
            raise ValueError("cache capacity must be >= 1")
        self.capacity = capacity
        initial = list(initial_pages)
        if len(initial) > capacity:
            raise ValueError(
                f"{self.name}: {len(initial)} initial pages do not fit capacity {capacity}"
            )
        if len(set(initial)) != len(initial):
            raise ValueError(f"{self.name}: duplicate initial pages")
        self._initial_pages = initial
        self._initialise(initial)

    def _initialise(self, initial_pages: list[int]) -> None:
        raise NotImplementedError

    def demand(self, page_no: int, access_seq: int) -> CacheDecision:
        raise NotImplementedError

    def prefetch(self, page_no: int, access_seq: int) -> CacheDecision:
        raise NotImplementedError

    def residents(self) -> frozenset[int]:
        raise NotImplementedError

    def snapshot(self) -> dict[str, object]:
        raise NotImplementedError

    def _fill(self, page_no: int, access_seq: int, is_prefetch: bool) -> CacheDecision:
        raise NotImplementedError


class ClockCache(ReplacementCache):
    """Classic Clock with one reference bit and a deterministic hand.

    Initial frames occupy the first slots and start with the reference bit clear.
    Every demand or prefetch fill sets the new frame's reference bit.
    """

    name = "clock"

    def __init__(
        self,
        capacity: int,
        initial_pages: Iterable[int] = (),
        hand_start: int = 0,
    ) -> None:
        self.hand_start = hand_start
        super().__init__(capacity, initial_pages)

    def _initialise(self, initial_pages: list[int]) -> None:
        self.frames: list[int | None] = [None] * self.capacity
        self.ref_bits: list[int] = [0] * self.capacity
        for slot, page_no in enumerate(initial_pages):
            self.frames[slot] = page_no
        self.hand = self.hand_start % self.capacity
        self._resident = set(initial_pages)
        self._slot_by_page = {
            page_no: slot for slot, page_no in enumerate(self.frames) if page_no is not None
        }

    def demand(self, page_no: int, access_seq: int) -> CacheDecision:
        if page_no in self._resident:
            self.ref_bits[self._slot_by_page[page_no]] = 1
            return CacheDecision("hit")
        return self._fill(page_no, access_seq, is_prefetch=False)

    def prefetch(self, page_no: int, access_seq: int) -> CacheDecision:
        if page_no in self._resident:
            return CacheDecision("prefetch_hit")
        return self._fill(page_no, access_seq, is_prefetch=True)

    def _find_free_slot(self) -> int | None:
        for offset in range(self.capacity):
            slot = (self.hand + offset) % self.capacity
            if self.frames[slot] is None:
                return slot
        return None

    def _victim_slot(self) -> int:
        scanned = 0
        while scanned < 2 * self.capacity:
            slot = self.hand
            if self.ref_bits[slot] == 0:
                return slot
            self.ref_bits[slot] = 0
            self.hand = (self.hand + 1) % self.capacity
            scanned += 1
        raise RuntimeError("Clock failed to find a victim; cache invariant broken")

    def _fill(self, page_no: int, access_seq: int, is_prefetch: bool) -> CacheDecision:
        free_slot = self._find_free_slot()
        evicted: int | None = None
        if free_slot is None:
            slot = self._victim_slot()
            evicted = self.frames[slot]
            if evicted is None:
                raise RuntimeError("Clock selected an empty frame as victim")
            self._resident.remove(evicted)
            del self._slot_by_page[evicted]
        else:
            slot = free_slot

        self.frames[slot] = page_no
        self.ref_bits[slot] = 1
        self.hand = (slot + 1) % self.capacity
        self._resident.add(page_no)
        self._slot_by_page[page_no] = slot
        return CacheDecision("prefetch_fill" if is_prefetch else "miss", evicted)

    def residents(self) -> frozenset[int]:
        return frozenset(self._resident)

    def snapshot(self) -> dict[str, object]:
        return {
            "policy": self.name,
            "capacity": self.capacity,
            "frames": [page for page in self.frames],
            "reference_bits": list(self.ref_bits),
            "hand": self.hand,
            "resident_count": len(self._resident),
        }


class LRUKCache(ReplacementCache):
    """LRU-K with deterministic page-number tie-breaks.

    Victim ordering: pages with fewer than K references first (fewest references,
    then oldest last access, then smallest page number), followed by pages with at
    least K references (oldest Kth-most-recent access, then oldest last access,
    then smallest page number). Prefetch hits do not update reference history.
    """

    name = "lru_k"

    def __init__(self, capacity: int, initial_pages: Iterable[int] = (), k: int = 2) -> None:
        if k < 1:
            raise ValueError("LRU-K K must be >= 1")
        self.k = k
        super().__init__(capacity, initial_pages)

    def _initialise(self, initial_pages: list[int]) -> None:
        self.history: dict[int, list[int]] = {page_no: [0] for page_no in initial_pages}
        self._resident = set(initial_pages)

    def _touch(self, page_no: int, access_seq: int) -> None:
        history = self.history.setdefault(page_no, [])
        history.append(access_seq)
        if len(history) > self.k:
            del history[: len(history) - self.k]

    def demand(self, page_no: int, access_seq: int) -> CacheDecision:
        if page_no in self._resident:
            self._touch(page_no, access_seq)
            return CacheDecision("hit")
        return self._fill(page_no, access_seq, is_prefetch=False)

    def prefetch(self, page_no: int, access_seq: int) -> CacheDecision:
        if page_no in self._resident:
            return CacheDecision("prefetch_hit")
        return self._fill(page_no, access_seq, is_prefetch=True)

    def _victim(self) -> int:
        if not self._resident:
            raise RuntimeError("LRU-K has no resident page to evict")

        def victim_key(page_no: int) -> tuple[int, int, int, int]:
            history = self.history.get(page_no, [])
            last = history[-1] if history else 0
            if len(history) < self.k:
                return (0, len(history), last, page_no)
            return (1, history[-self.k], last, page_no)

        return min(self._resident, key=victim_key)

    def _fill(self, page_no: int, access_seq: int, is_prefetch: bool) -> CacheDecision:
        evicted: int | None = None
        if len(self._resident) >= self.capacity:
            evicted = self._victim()
            self._resident.remove(evicted)
            self.history.pop(evicted, None)

        self._resident.add(page_no)
        self.history[page_no] = [access_seq]
        return CacheDecision("prefetch_fill" if is_prefetch else "miss", evicted)

    def residents(self) -> frozenset[int]:
        return frozenset(self._resident)

    def snapshot(self) -> dict[str, object]:
        return {
            "policy": self.name,
            "capacity": self.capacity,
            "k": self.k,
            "history": {str(page_no): values for page_no, values in sorted(self.history.items())},
            "resident_count": len(self._resident),
        }


def build_cache(
    strategy: str,
    capacity: int,
    initial_pages: Iterable[int],
    *,
    clock_hand_start: int = 0,
    lru_k: int = 2,
) -> ReplacementCache:
    if strategy == "clock":
        return ClockCache(capacity, initial_pages, hand_start=clock_hand_start)
    if strategy == "lru_k":
        return LRUKCache(capacity, initial_pages, k=lru_k)
    raise ValueError(f"unknown replacement strategy {strategy!r}")

