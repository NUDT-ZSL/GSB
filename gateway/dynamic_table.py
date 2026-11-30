"""Deterministic QPACK dynamic-table model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional


class TableError(ValueError):
    pass


def entry_size(name: str, value: str) -> int:
    return len(name.encode("utf-8")) + len(value.encode("utf-8")) + 32


@dataclass
class Entry:
    absolute_index: int
    name: str
    value: str
    size: int
    inserted_at: int = 0
    event_id: Optional[int] = None
    reference_count: int = 0

    def copy_for_insert(self, absolute_index: int, now: int, event_id: int) -> "Entry":
        return Entry(
            absolute_index=absolute_index,
            name=self.name,
            value=self.value,
            size=self.size,
            inserted_at=now,
            event_id=event_id,
            reference_count=0,
        )

    def to_dict(self, relative_index: int) -> Dict[str, Any]:
        return {
            "relative_index": relative_index,
            "absolute_index": self.absolute_index,
            "insert_count": self.absolute_index + 1,
            "name": self.name,
            "value": self.value,
            "size_bytes": self.size,
            "reference_count": self.reference_count,
            "inserted_at": self.inserted_at,
            "insert_event_id": self.event_id,
        }


@dataclass
class Eviction:
    side: str
    event_id: Optional[int]
    absolute_index: int
    name: str
    value: str
    size_bytes: int
    logical_time: int
    reason: str
    capacity: int
    size_before: int
    size_after: int
    overflow_bytes: int = 0
    inserted_at: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "side": self.side,
            "event_id": self.event_id,
            "absolute_index": self.absolute_index,
            "insert_count": self.absolute_index + 1,
            "name": self.name,
            "value": self.value,
            "size_bytes": self.size_bytes,
            "logical_time": self.logical_time,
            "reason": self.reason,
            "capacity": self.capacity,
            "size_before": self.size_before,
            "size_after": self.size_after,
            "overflow_bytes": self.overflow_bytes,
            "inserted_at": self.inserted_at,
        }


@dataclass
class DynamicTable:
    side: str
    capacity: int
    insert_count: int = 0
    entries: List[Entry] = field(default_factory=list)
    size: int = 0
    evictions: List[Eviction] = field(default_factory=list)
    evicted_by_absolute: Dict[int, Eviction] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.capacity < 0:
            raise TableError("dynamic table capacity cannot be negative")
        if self.insert_count < 0:
            raise TableError("insert count cannot be negative")

    @property
    def eviction_count(self) -> int:
        return len(self.evictions)

    @property
    def eviction_bytes(self) -> int:
        return sum(eviction.size_bytes for eviction in self.evictions)

    def by_absolute(self, absolute_index: int) -> Optional[Entry]:
        for entry in self.entries:
            if entry.absolute_index == absolute_index:
                return entry
        return None

    def _evict_oldest(
        self,
        *,
        event_id: Optional[int],
        now: int,
        reason: str,
        size_before: int,
        overflow_bytes: int = 0,
    ) -> None:
        if not self.entries:
            return
        entry = self.entries.pop()
        self.size -= entry.size
        eviction = Eviction(
            side=self.side,
            event_id=event_id,
            absolute_index=entry.absolute_index,
            name=entry.name,
            value=entry.value,
            size_bytes=entry.size,
            logical_time=now,
            reason=reason,
            capacity=self.capacity,
            size_before=size_before,
            size_after=self.size,
            overflow_bytes=max(0, overflow_bytes),
            inserted_at=entry.inserted_at,
        )
        self.evictions.append(eviction)
        self.evicted_by_absolute[entry.absolute_index] = eviction

    def insert(
        self,
        name: str,
        value: str,
        *,
        now: int,
        event_id: Optional[int] = None,
        absolute_index: Optional[int] = None,
    ) -> Optional[Entry]:
        expected = self.insert_count
        if absolute_index is None:
            absolute_index = expected
        if absolute_index != expected:
            raise TableError(
                f"{self.side} insert count gap: expected {expected}, "
                f"got {absolute_index}"
            )
        size = entry_size(name, value)
        entry = Entry(
            absolute_index=absolute_index,
            name=name,
            value=value,
            size=size,
            inserted_at=now,
            event_id=event_id,
        )
        size_before = self.size
        overflow = max(0, size_before + size - self.capacity)
        while self.entries and self.size + size > self.capacity:
            self._evict_oldest(
                event_id=event_id,
                now=now,
                reason="capacity",
                size_before=size_before,
                overflow_bytes=overflow,
            )
        self.insert_count += 1
        if size > self.capacity:
            eviction = Eviction(
                side=self.side,
                event_id=event_id,
                absolute_index=absolute_index,
                name=name,
                value=value,
                size_bytes=size,
                logical_time=now,
                reason="entry_exceeds_capacity",
                capacity=self.capacity,
                size_before=size_before,
                size_after=self.size,
                overflow_bytes=size - self.capacity,
                inserted_at=now,
            )
            self.evictions.append(eviction)
            self.evicted_by_absolute[absolute_index] = eviction
            return None
        self.entries.insert(0, entry)
        self.size += size
        return entry

    def duplicate(
        self,
        source: Entry,
        *,
        now: int,
        event_id: Optional[int] = None,
    ) -> Optional[Entry]:
        return self.insert(
            source.name,
            source.value,
            now=now,
            event_id=event_id,
        )

    def set_capacity(
        self, capacity: int, *, now: int, event_id: Optional[int] = None
    ) -> None:
        if capacity < 0:
            raise TableError("dynamic table capacity cannot be negative")
        old_capacity = self.capacity
        self.capacity = capacity
        size_before = self.size
        overflow = max(0, self.size - capacity)
        while self.entries and self.size > capacity:
            self._evict_oldest(
                event_id=event_id,
                now=now,
                reason="capacity_shrink",
                size_before=size_before,
                overflow_bytes=overflow,
            )
        self.capacity = capacity
        if old_capacity != capacity and self.evictions:
            for eviction in self.evictions:
                if (
                    eviction.event_id == event_id
                    and eviction.logical_time == now
                    and eviction.reason == "capacity_shrink"
                ):
                    eviction.overflow_bytes = max(
                        eviction.overflow_bytes, size_before - capacity
                    )

    def mark_reference(self, absolute_index: int) -> Entry:
        entry = self.by_absolute(absolute_index)
        if entry is None:
            raise TableError(
                f"{self.side} entry {absolute_index} is no longer present"
            )
        entry.reference_count += 1
        return entry

    def load_initial(
        self, entries: Iterable[Dict[str, Any]], *, now: int = 0
    ) -> None:
        items = list(entries)
        maximum = self.insert_count
        for item in items:
            if "absolute_index" in item:
                absolute_index = int(item["absolute_index"])
            elif "insert_count" in item:
                absolute_index = int(item["insert_count"]) - 1
            else:
                absolute_index = maximum
            maximum = max(maximum, absolute_index + 1)
        self.seed(items, maximum, now=now)

    def seed(
        self,
        entries: Iterable[Dict[str, Any]],
        final_insert_count: int,
        *,
        now: int = 0,
    ) -> None:
        """Install a pre-existing retained-entry fixture.

        ``entries`` describes entries still present at the checkpoint.  Gaps
        in absolute indices are allowed because older entries may already
        have been evicted before the fixture starts.
        """

        if final_insert_count < 0:
            raise TableError("initial insert count cannot be negative")
        self.entries.clear()
        self.size = 0
        self.evictions.clear()
        self.evicted_by_absolute.clear()
        ordered = sorted(
            entries,
            key=lambda item: (
                int(item.get("absolute_index", int(item.get("insert_count", 1)) - 1)),
            ),
        )
        seen_absolute: set = set()
        for item in ordered:
            name = str(item.get("name", ""))
            value = str(item.get("value", ""))
            if "absolute_index" in item:
                absolute_index = int(item["absolute_index"])
            else:
                absolute_index = int(item.get("insert_count", 1)) - 1
            if absolute_index < 0 or absolute_index >= final_insert_count:
                raise TableError(
                    f"initial absolute index {absolute_index} outside "
                    f"0..{final_insert_count - 1}"
                )
            if absolute_index in seen_absolute:
                raise TableError(
                    f"duplicate initial absolute index {absolute_index}"
                )
            seen_absolute.add(absolute_index)
            size = entry_size(name, value)
            entry = Entry(
                absolute_index=absolute_index,
                name=name,
                value=value,
                size=size,
                inserted_at=int(item.get("inserted_at", now)),
                event_id=item.get("event_id"),
                reference_count=int(item.get("reference_count", 0)),
            )
            size_before = self.size
            while self.entries and self.size + size > self.capacity:
                self._evict_oldest(
                    event_id=entry.event_id,
                    now=int(item.get("inserted_at", now)),
                    reason="initial_capacity",
                    size_before=size_before,
                    overflow_bytes=max(0, size_before + size - self.capacity),
                )
            if size > self.capacity:
                eviction = Eviction(
                    side=self.side,
                    event_id=entry.event_id,
                    absolute_index=absolute_index,
                    name=name,
                    value=value,
                    size_bytes=size,
                    logical_time=int(item.get("inserted_at", now)),
                    reason="entry_exceeds_capacity",
                    capacity=self.capacity,
                    size_before=size_before,
                    size_after=self.size,
                    overflow_bytes=size - self.capacity,
                    inserted_at=entry.inserted_at,
                )
                self.evictions.append(eviction)
                self.evicted_by_absolute[absolute_index] = eviction
                continue
            self.entries.insert(0, entry)
            self.size += size
        self.insert_count = final_insert_count

    def snapshot(self) -> Dict[str, Any]:
        mapping = {
            str(index): entry.to_dict(index)
            for index, entry in enumerate(self.entries)
        }
        absolute_mapping = {
            str(entry.absolute_index): entry.to_dict(index)
            for index, entry in enumerate(self.entries)
        }
        return {
            "side": self.side,
            "capacity": self.capacity,
            "insert_count": self.insert_count,
            "occupied_bytes": self.size,
            "entry_count": len(self.entries),
            "relative_index_to_entry": mapping,
            "absolute_index_to_entry": absolute_mapping,
        }
