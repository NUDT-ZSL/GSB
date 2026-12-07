from __future__ import annotations

import heapq
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .model import CargoEvent


@dataclass
class QueuedEvent:
    event: CargoEvent
    deadline_at: Decimal
    enqueued_at: Decimal
    config_version: str

    def compact(self, now: Decimal | None = None) -> dict[str, Any]:
        expired = None if now is None else self.deadline_at <= now
        return {
            "event_id": self.event.event_id,
            "sequence_no": self.event.sequence_no,
            "cargo_key": self.event.cargo_key,
            "cabin_id": self.event.cabin_id,
            "priority": self.event.priority_label,
            "priority_rank": self.event.priority_rank,
            "collected_at": format(self.event.collected_at, "f"),
            "sent_at": format(self.event.sent_at, "f"),
            "enqueued_at": format(self.enqueued_at, "f"),
            "deadline_at": format(self.deadline_at, "f"),
            "expired": expired,
        }

    def order_label(self) -> str:
        return (
            f"#{self.event.sequence_no}:{self.event.event_id}:"
            f"{self.event.priority_label}@c{format(self.event.collected_at, 'f')}"
        )


class PriorityShapeQueue:
    """Heap ordered by priority, collection time, sequence and event id."""

    def __init__(self) -> None:
        self._heap: list[tuple[tuple[int, Decimal, int, str], str]] = []
        self._items: dict[str, QueuedEvent] = {}

    def __len__(self) -> int:
        return len(self._items)

    def push(self, item: QueuedEvent) -> None:
        if item.event.event_id in self._items:
            raise ValueError(f"duplicate queued event {item.event.event_id}")
        self._items[item.event.event_id] = item
        heapq.heappush(self._heap, (item.event.queue_key(), item.event.event_id))

    def head(self) -> QueuedEvent | None:
        self._clean_stale()
        if not self._heap:
            return None
        return self._items.get(self._heap[0][1])

    def pop_head(self) -> QueuedEvent:
        self._clean_stale()
        while self._heap:
            _key, event_id = heapq.heappop(self._heap)
            item = self._items.pop(event_id, None)
            if item is not None:
                return item
        raise IndexError("pop from empty shaping queue")

    def remove(self, event_id: str) -> QueuedEvent:
        item = self._items.pop(event_id)
        self._heap = [
            (queued.event.queue_key(), queued.event.event_id)
            for queued in self._items.values()
        ]
        heapq.heapify(self._heap)
        return item

    def _clean_stale(self) -> None:
        changed = False
        while self._heap and self._heap[0][1] not in self._items:
            heapq.heappop(self._heap)
            changed = True
        if changed:
            self._heap = [
                (item.event.queue_key(), item.event.event_id)
                for item in self._items.values()
            ]
            heapq.heapify(self._heap)

    def ordered_items(self) -> list[QueuedEvent]:
        return [self._items[event_id] for _key, event_id in sorted(self._heap)]

    def victim(self, now: Decimal) -> QueuedEvent:
        if not self._items:
            raise IndexError("cannot select victim from empty queue")

        def key(item: QueuedEvent) -> tuple[Any, ...]:
            expired = item.deadline_at <= now
            return (
                -item.event.priority_rank,
                0 if expired else 1,
                item.deadline_at if expired else item.event.collected_at,
                item.event.collected_at,
                item.event.sequence_no,
                item.event.event_id,
            )

        return min(self._items.values(), key=key)

    def snapshot(self, now: Decimal | None = None, *, full: bool = False) -> dict[str, Any]:
        ordered = self.ordered_items()
        head = ordered[0] if ordered else None
        snapshot: dict[str, Any] = {
            "length": len(ordered),
            "head_event_id": head.event.event_id if head else None,
            "head_sequence_no": head.event.sequence_no if head else None,
            "ordered_event_ids": [item.event.event_id for item in ordered],
            "order_summary": [item.order_label() for item in ordered],
        }
        if full:
            snapshot["items"] = [item.compact(now) for item in ordered]
        return snapshot

    def group_counts(self) -> dict[tuple[str, str], int]:
        counts: dict[tuple[str, str], int] = {}
        for item in self._items.values():
            key = (item.event.cabin_id, item.event.priority_label)
            counts[key] = counts.get(key, 0) + 1
        return counts
