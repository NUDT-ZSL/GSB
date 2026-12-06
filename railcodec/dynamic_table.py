"""FIFO dynamic table with QPACK-style relative indexing."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from .util import entry_size_bytes


@dataclass
class DynamicEntry:
    name: str
    value: str
    size: int
    absolute_index: int
    inserted_message_id: str
    inserted_message_index: int
    inserted_field_path: str
    hot_at_insert: bool = False

    @property
    def insert_count(self) -> int:
        return self.absolute_index + 1

    def as_dict(self, relative_index: int | None = None, list_index: int | None = None) -> dict[str, Any]:
        result: dict[str, Any] = {
            "absolute_index": self.absolute_index,
            "insert_count": self.insert_count,
            "name": self.name,
            "value": self.value,
            "size": self.size,
            "inserted_message_id": self.inserted_message_id,
            "inserted_message_index": self.inserted_message_index,
            "inserted_field_path": self.inserted_field_path,
            "hot_at_insert": self.hot_at_insert,
        }
        if relative_index is not None:
            result["relative_index"] = relative_index
        if list_index is not None:
            result["list_index"] = list_index
        return result


@dataclass(frozen=True)
class LookupResult:
    entry: DynamicEntry | None
    absolute_index: int | None
    reason: str | None
    history_event: dict[str, Any] | None = None

    @property
    def resolvable(self) -> bool:
        return self.entry is not None


@dataclass
class TableContext:
    side: Literal["encoder", "decoder"]
    station_code: str
    message_id: str
    message_index: int
    station_message_index: int
    field_path: str | None = None
    new_entry_name: str | None = None
    new_entry_value: str | None = None
    new_entry_size: int | None = None

    def as_partial_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "side": self.side,
            "station_code": self.station_code,
            "message_id": self.message_id,
            "message_index": self.message_index,
            "station_message_index": self.station_message_index,
        }
        if self.field_path is not None:
            result["field_path"] = self.field_path
        return result


class DynamicTable:
    """A deterministic FIFO table.

    ``insert_count`` is monotonic.  For the encoder it counts accepted
    insertions.  For the decoder it counts every processed insertion
    instruction, including an oversized instruction that cannot be stored;
    this preserves the instruction ordinal used to detect missing entries.

    Relative index 0 denotes the newest entry, matching QPACK.  Older entries
    gain one relative index whenever a new insertion increments
    ``insert_count``.
    """

    def __init__(
        self,
        *,
        side: Literal["encoder", "decoder"],
        capacity: int,
        max_capacity: int,
        hot_field_names: tuple[str, ...],
        entry_overhead_bytes: int = 0,
    ):
        if capacity < 0 or max_capacity < 0:
            raise ValueError("table capacities must not be negative")
        if capacity > max_capacity:
            raise ValueError("capacity must not exceed max_capacity")
        self.side = side
        self.capacity = capacity
        self.max_capacity = max_capacity
        self.hot_field_names = hot_field_names
        self.entry_overhead_bytes = entry_overhead_bytes
        self.entries: list[DynamicEntry] = []
        self.used_bytes = 0
        self.insert_count = 0
        self.accepted_insert_count = 0
        self.eviction_events: list[dict[str, Any]] = []
        self.rejection_events: list[dict[str, Any]] = []
        self.history: dict[int, dict[str, Any]] = {}
        self._eviction_sequence = 0
        self._rejection_sequence = 0

    def set_capacity(self, new_capacity: int, context: TableContext) -> list[dict[str, Any]]:
        if new_capacity < 0:
            raise ValueError("capacity must not be negative")
        if new_capacity > self.max_capacity:
            raise ValueError("capacity must not exceed max_capacity")
        self.capacity = new_capacity
        emitted: list[dict[str, Any]] = []
        while self.used_bytes > self.capacity and self.entries:
            emitted.append(self._evict_oldest(context, reason="capacity_reduced"))
        return emitted

    def lookup_exact(self, name: str, value: str) -> DynamicEntry | None:
        for entry in reversed(self.entries):
            if entry.name == name and entry.value == value:
                return entry
        return None

    def relative_index_for(self, entry: DynamicEntry) -> int:
        relative_index = self.insert_count - 1 - entry.absolute_index
        if relative_index < 0:
            raise ValueError("entry is newer than the current insert count")
        return relative_index

    def lookup_relative(self, relative_index: int) -> LookupResult:
        if isinstance(relative_index, bool) or not isinstance(relative_index, int):
            return LookupResult(None, None, "invalid_relative_index")
        if relative_index < 0:
            return LookupResult(None, None, "negative_relative_index")
        if relative_index >= self.insert_count:
            return LookupResult(None, None, "relative_index_out_of_range")
        absolute_index = self.insert_count - 1 - relative_index
        for entry in self.entries:
            if entry.absolute_index == absolute_index:
                return LookupResult(entry, absolute_index, None)
        history = self.history.get(absolute_index)
        if history is None:
            return LookupResult(None, absolute_index, "entry_not_present")
        if history["state"] == "evicted":
            return LookupResult(
                None,
                absolute_index,
                "entry_evicted_before_reference",
                history["event"],
            )
        if history["state"] == "rejected":
            return LookupResult(
                None,
                absolute_index,
                "entry_not_inserted_by_decoder",
                history["event"],
            )
        return LookupResult(None, absolute_index, history["state"])

    def insert(
        self,
        name: str,
        value: str,
        context: TableContext,
        *,
        absolute_index: int | None = None,
    ) -> tuple[DynamicEntry | None, str | None]:
        """Insert an entry.

        When ``absolute_index`` is supplied the caller is the decoder and the
        instruction ordinal is authoritative.  An entry larger than capacity is
        rejected without evicting anything.
        """

        size = entry_size_bytes(name, value, self.entry_overhead_bytes)
        ordinal = self.insert_count if absolute_index is None else absolute_index
        if ordinal < self.insert_count:
            raise ValueError("insert instruction ordinal must be monotonic")

        if size > self.capacity:
            self.insert_count = ordinal + 1
            rejection = self._record_rejection(name, value, size, ordinal, context)
            return None, "entry_exceeds_capacity"

        field_context = TableContext(
            side=context.side,
            station_code=context.station_code,
            message_id=context.message_id,
            message_index=context.message_index,
            station_message_index=context.station_message_index,
            field_path=context.field_path,
            new_entry_name=name,
            new_entry_value=value,
            new_entry_size=size,
        )
        self.insert_count = ordinal + 1
        while self.used_bytes + size > self.capacity and self.entries:
            self._evict_oldest(field_context, reason="make_room_for_insert")

        entry = DynamicEntry(
            name=name,
            value=value,
            size=size,
            absolute_index=ordinal,
            inserted_message_id=context.message_id,
            inserted_message_index=context.message_index,
            inserted_field_path=context.field_path or "",
            hot_at_insert=name in self.hot_field_names,
        )
        self.entries.append(entry)
        self.used_bytes += size
        self.accepted_insert_count += 1
        self.history[ordinal] = {"state": "present", "entry": entry}
        return entry, None

    def snapshot(self) -> dict[str, Any]:
        entry_records: list[dict[str, Any]] = []
        relative_index_map: dict[str, dict[str, Any]] = {}
        compact_index_map: dict[str, dict[str, Any]] = {}
        for list_index, entry in enumerate(self.entries):
            relative_index = self.relative_index_for(entry)
            record = entry.as_dict(relative_index=relative_index, list_index=list_index)
            record["relative_index_from_oldest"] = list_index
            entry_records.append(record)
            mapped = {
                "absolute_index": entry.absolute_index,
                "insert_count": entry.insert_count,
                "name": entry.name,
                "value": entry.value,
                "size": entry.size,
            }
            relative_index_map[str(relative_index)] = mapped
            compact_index_map[str(list_index)] = {
                **mapped,
                "relative_index": relative_index,
            }
        return {
            "capacity": self.capacity,
            "max_capacity": self.max_capacity,
            "used_bytes": self.used_bytes,
            "free_bytes": max(0, self.capacity - self.used_bytes),
            "insert_count": self.insert_count,
            "accepted_insert_count": self.accepted_insert_count,
            "entry_count": len(self.entries),
            "entries_oldest_to_newest": entry_records,
            "relative_index_map": relative_index_map,
            "compact_index_map_from_oldest": compact_index_map,
        }

    def _evict_oldest(self, context: TableContext, reason: str) -> dict[str, Any]:
        entry = self.entries.pop(0)
        before = self.used_bytes
        self.used_bytes -= entry.size
        self._eviction_sequence += 1
        attribution = self._classify_eviction(entry, context, reason)
        event: dict[str, Any] = {
            "event_id": f"{context.station_code}|{self.side}|evict|{self._eviction_sequence:04d}",
            **context.as_partial_dict(),
            "reason": reason,
            "capacity": self.capacity,
            "used_bytes_before": before,
            "used_bytes_after": self.used_bytes,
            "insert_count_at_eviction": self.insert_count,
            "entry": entry.as_dict(),
            "entry_name": entry.name,
            "entry_value": entry.value,
            "entry_size": entry.size,
            "entry_insert_count": entry.insert_count,
            "making_room_for": (
                {
                    "name": context.new_entry_name,
                    "value": context.new_entry_value,
                    "size": context.new_entry_size,
                }
                if reason == "make_room_for_insert"
                else None
            ),
            "attribution": attribution,
        }
        self.history[entry.absolute_index] = {"state": "evicted", "event": event}
        self.eviction_events.append(event)
        return event

    def _record_rejection(
        self,
        name: str,
        value: str,
        size: int,
        ordinal: int,
        context: TableContext,
    ) -> dict[str, Any]:
        self._rejection_sequence += 1
        event: dict[str, Any] = {
            "event_id": f"{context.station_code}|{self.side}|reject|{self._rejection_sequence:04d}",
            **context.as_partial_dict(),
            "reason": "entry_exceeds_capacity",
            "capacity": self.capacity,
            "used_bytes": self.used_bytes,
            "instruction_insert_count": ordinal + 1,
            "entry": {
                "absolute_index": ordinal,
                "insert_count": ordinal + 1,
                "name": name,
                "value": value,
                "size": size,
            },
            "attribution": {
                "category": "capacity_shortage",
                "detail": "entry_larger_than_capacity",
                "hot_entry": name in self.hot_field_names,
            },
        }
        self.history[ordinal] = {"state": "rejected", "event": event}
        self.rejection_events.append(event)
        return event

    def _classify_eviction(
        self,
        entry: DynamicEntry,
        context: TableContext,
        reason: str,
    ) -> dict[str, Any]:
        hot_entry = entry.name in self.hot_field_names or entry.hot_at_insert
        new_name = context.new_entry_name
        new_hot = bool(new_name and new_name in self.hot_field_names)
        if reason == "capacity_reduced":
            category = "capacity_shortage"
            detail = "table_capacity_reduced"
        elif hot_entry and new_name and new_name != entry.name and not new_hot:
            category = "insertion_pressure"
            detail = "hot_field_displaced_by_long_tail_insert"
        elif hot_entry and new_name and new_hot:
            category = "capacity_shortage"
            detail = "hot_set_exceeds_declared_capacity"
        elif hot_entry:
            category = "capacity_shortage"
            detail = "hot_entry_evicted_without_new_hot_insert"
        else:
            category = "fifo_churn"
            detail = "oldest_non_hot_entry_evicted"
        return {
            "category": category,
            "detail": detail,
            "hot_entry": hot_entry,
            "displacing_field": new_name,
            "displacing_field_hot": new_hot,
        }
