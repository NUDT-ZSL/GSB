from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .models import IndexRecord


@dataclass
class Bucket:
    bucket_id: str
    local_depth: int
    prefix: int
    records: dict[str, IndexRecord] = field(default_factory=dict)
    created_event_id: str | None = None
    split_count: int = 0
    last_split_event_id: str | None = None

    def to_summary(self, capacity: int) -> dict[str, Any]:
        count = len(self.records)
        return {
            "bucket_id": self.bucket_id,
            "local_depth": self.local_depth,
            "prefix": self.prefix,
            "prefix_bits": format(self.prefix, f"0{self.local_depth}b") if self.local_depth else "",
            "record_count": count,
            "capacity": capacity,
            "utilization": round(count / capacity, 6) if capacity else 0.0,
            "split_count": self.split_count,
            "created_event_id": self.created_event_id,
            "last_split_event_id": self.last_split_event_id,
        }


@dataclass
class LookupOutcome:
    found: bool
    barcode: str
    barcode_key: int
    directory_depth: int
    slot_index: int
    bucket_id: str | None
    local_depth: int | None
    prefix: int | None
    container_location: str | None = None
    arrival_seq: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "found": self.found,
            "barcode": self.barcode,
            "barcode_key": self.barcode_key,
            "directory_depth": self.directory_depth,
            "slot_index": self.slot_index,
            "bucket_id": self.bucket_id,
            "local_depth": self.local_depth,
            "prefix": self.prefix,
            "container_location": self.container_location,
            "arrival_seq": self.arrival_seq,
        }


@dataclass
class IndexView:
    directory_depth: int
    directory: list[str]
    buckets: dict[str, Bucket]

    def lookup(self, barcode: str, barcode_key: int | None = None) -> LookupOutcome:
        key = barcode_key if barcode_key is not None else int("".join(ch for ch in barcode if ch.isdigit()))
        slot = key & ((1 << self.directory_depth) - 1)
        bucket_id = self.directory[slot]
        bucket = self.buckets.get(bucket_id)
        record = bucket.records.get(barcode) if bucket is not None else None
        return LookupOutcome(
            found=record is not None,
            barcode=barcode,
            barcode_key=key,
            directory_depth=self.directory_depth,
            slot_index=slot,
            bucket_id=bucket_id,
            local_depth=bucket.local_depth if bucket is not None else None,
            prefix=bucket.prefix if bucket is not None else None,
            container_location=record.container_location if record is not None else None,
            arrival_seq=record.arrival_seq if record is not None else None,
        )


class ExtensibleHashIndex:
    """Low-bit extensible hash index.

    Directory slot ``i`` uses the lowest ``directory_depth`` bits of the
    numeric barcode key.  Bucket prefixes are likewise low-order bit prefixes.
    """

    def __init__(self, capacity: int = 4, initial_directory_depth: int = 2):
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        if initial_directory_depth < 0:
            raise ValueError("initial directory depth must be non-negative")
        self.capacity = capacity
        self.directory_depth = initial_directory_depth
        self.directory: list[str] = []
        self.buckets: dict[str, Bucket] = {}
        self.next_bucket_number = 1
        self.split_events: list[dict[str, Any]] = []
        self.doubling_events: list[dict[str, Any]] = []
        self.event_timeline: list[dict[str, str]] = []
        self._split_sequence = 0
        self._double_sequence = 0

        for slot in range(1 << initial_directory_depth):
            bucket_id = f"B{self.next_bucket_number:04d}"
            self.next_bucket_number += 1
            self.buckets[bucket_id] = Bucket(
                bucket_id=bucket_id,
                local_depth=initial_directory_depth,
                prefix=slot,
                created_event_id="INITIAL",
            )
            self.directory.append(bucket_id)

    def slot_for(self, barcode_key: int, depth: int | None = None) -> int:
        depth = self.directory_depth if depth is None else depth
        return barcode_key & ((1 << depth) - 1)

    def lookup(self, barcode: str, barcode_key: int | None = None) -> LookupOutcome:
        return self.snapshot().lookup(barcode, barcode_key)

    def snapshot(self) -> IndexView:
        buckets: dict[str, Bucket] = {}
        for bucket_id, bucket in self.buckets.items():
            buckets[bucket_id] = Bucket(
                bucket_id=bucket.bucket_id,
                local_depth=bucket.local_depth,
                prefix=bucket.prefix,
                records=dict(bucket.records),
                created_event_id=bucket.created_event_id,
                split_count=bucket.split_count,
                last_split_event_id=bucket.last_split_event_id,
            )
        return IndexView(
            directory_depth=self.directory_depth,
            directory=list(self.directory),
            buckets=buckets,
        )

    def insert(self, record: IndexRecord) -> dict[str, Any] | None:
        slot = self.slot_for(record.barcode_key)
        bucket_id = self.directory[slot]
        bucket = self.buckets[bucket_id]
        if record.barcode in bucket.records:
            bucket.records[record.barcode] = record
            return None

        bucket.records[record.barcode] = record
        if len(bucket.records) > self.capacity:
            return self._split_bucket(bucket, record)
        return None

    def _double_directory(self, split_id: str, trigger: IndexRecord) -> dict[str, Any]:
        self._double_sequence += 1
        double_id = f"DOUBLE-{self._double_sequence:04d}"
        old_depth = self.directory_depth
        new_depth = old_depth + 1
        old_directory = list(self.directory)
        old_size = 1 << old_depth
        new_directory: list[str | None] = [None] * (1 << new_depth)

        # Low-bit ordering puts the added bit at position old_depth.  The
        # two copies of old slot i are therefore i and i + 2**old_depth.
        for slot, bucket_id in enumerate(old_directory):
            new_directory[slot] = bucket_id
            new_directory[slot + old_size] = bucket_id
        if any(bucket_id is None for bucket_id in new_directory):
            raise RuntimeError("directory doubling left empty slots")

        self.directory_depth = new_depth
        self.directory = [bucket_id for bucket_id in new_directory if bucket_id is not None]

        mappings: list[dict[str, Any]] = []
        for bucket in sorted(self.buckets.values(), key=lambda item: item.bucket_id):
            old_slots = [slot for slot, bucket_id in enumerate(old_directory) if bucket_id == bucket.bucket_id]
            new_slots = [slot for slot, bucket_id in enumerate(self.directory) if bucket_id == bucket.bucket_id]
            mappings.append(
                {
                    "bucket_id": bucket.bucket_id,
                    "local_depth": bucket.local_depth,
                    "prefix": bucket.prefix,
                    "old_directory_depth": old_depth,
                    "new_directory_depth": new_depth,
                    "old_slots": old_slots,
                    "new_slots": new_slots,
                }
            )

        event = {
            "directory_event_id": double_id,
            "event_type": "directory_double",
            "trigger_split_id": split_id,
            "trigger_barcode": trigger.barcode,
            "trigger_arrival_seq": trigger.arrival_seq,
            "batch_id": trigger.batch_id,
            "old_directory_depth": old_depth,
            "new_directory_depth": new_depth,
            "old_directory": old_directory,
            "new_directory": list(self.directory),
            "bucket_slot_mappings": mappings,
        }
        self.doubling_events.append(event)
        self.event_timeline.append({"order": str(len(self.event_timeline) + 1), "event_id": double_id, "kind": "directory_double"})
        return event

    def _split_bucket(self, source: Bucket, trigger: IndexRecord) -> dict[str, Any]:
        self._split_sequence += 1
        split_id = f"SPLIT-{self._split_sequence:04d}"
        before_view = self.snapshot()

        directory_event: dict[str, Any] | None = None
        if source.local_depth >= self.directory_depth:
            if source.local_depth > self.directory_depth:
                raise RuntimeError("bucket local depth exceeds directory depth")
            directory_event = self._double_directory(split_id, trigger)

        old_depth = source.local_depth
        split_bit = old_depth
        bit_mask = 1 << split_bit
        old_prefix = source.prefix

        ordered_records = sorted(
            source.records.values(),
            key=lambda record: (record.arrival_seq, record.barcode),
        )
        retained_records: list[IndexRecord] = []
        migrated_records: list[IndexRecord] = []
        for record in ordered_records:
            if record.barcode_key & bit_mask:
                migrated_records.append(record)
            else:
                retained_records.append(record)

        child_id = f"B{self.next_bucket_number:04d}"
        self.next_bucket_number += 1
        child_prefix = old_prefix | bit_mask
        child = Bucket(
            bucket_id=child_id,
            local_depth=old_depth + 1,
            prefix=child_prefix,
            records={record.barcode: record for record in migrated_records},
            created_event_id=split_id,
        )

        source.records = {record.barcode: record for record in retained_records}
        source.local_depth = old_depth + 1
        source.prefix = old_prefix
        source.split_count += 1
        source.last_split_event_id = split_id
        self.buckets[child_id] = child

        pointer_changes: list[dict[str, Any]] = []
        for slot, bucket_id in enumerate(self.directory):
            if bucket_id != source.bucket_id:
                continue
            target_id = child_id if slot & bit_mask else source.bucket_id
            self.directory[slot] = target_id
            pointer_changes.append(
                {
                    "slot_index": slot,
                    "old_bucket_id": source.bucket_id,
                    "new_bucket_id": target_id,
                    "split_bit_value": int(bool(slot & bit_mask)),
                }
            )

        after_view = self.snapshot()
        event = {
            "split_event_id": split_id,
            "event_type": "bucket_split",
            "occurrence_order": len(self.event_timeline) + 1,
            "directory_event_id": directory_event["directory_event_id"] if directory_event else None,
            "trigger_barcode": trigger.barcode,
            "trigger_barcode_key": trigger.barcode_key,
            "trigger_container_location": trigger.container_location,
            "trigger_arrival_seq": trigger.arrival_seq,
            "batch_id": trigger.batch_id,
            "event_hint": trigger.event_hint,
            "source_bucket_id": source.bucket_id,
            "retained_bucket_id": source.bucket_id,
            "migrated_bucket_id": child_id,
            "old_local_depth": old_depth,
            "new_local_depth": old_depth + 1,
            "split_bit_index": split_bit,
            "old_prefix": old_prefix,
            "retained_prefix": old_prefix,
            "migrated_prefix": child_prefix,
            "capacity": self.capacity,
            "pre_split_record_count": len(ordered_records),
            "retained_records": [self._record_dict(record) for record in retained_records],
            "migrated_records": [self._record_dict(record) for record in migrated_records],
            "pointer_changes": pointer_changes,
            "before_directory_depth": before_view.directory_depth,
            "after_directory_depth": self.directory_depth,
            "before_view": before_view,
            "after_view": after_view,
        }
        self.split_events.append(event)
        self.event_timeline.append({"order": str(event["occurrence_order"]), "event_id": split_id, "kind": "bucket_split"})
        return event

    @staticmethod
    def _record_dict(record: IndexRecord) -> dict[str, Any]:
        return {
            "barcode": record.barcode,
            "barcode_key": record.barcode_key,
            "container_location": record.container_location,
            "batch_id": record.batch_id,
            "arrival_seq": record.arrival_seq,
            "event_hint": record.event_hint,
        }

    def verify_invariants(self) -> list[str]:
        issues: list[str] = []
        if len(self.directory) != 1 << self.directory_depth:
            issues.append("directory length does not match depth")
        for slot, bucket_id in enumerate(self.directory):
            bucket = self.buckets.get(bucket_id)
            if bucket is None:
                issues.append(f"slot {slot} points to missing bucket {bucket_id}")
                continue
            if bucket.local_depth > self.directory_depth:
                issues.append(f"{bucket_id} local depth {bucket.local_depth} exceeds directory {self.directory_depth}")
            prefix_mask = (1 << bucket.local_depth) - 1
            if slot & prefix_mask != bucket.prefix:
                issues.append(
                    f"slot {slot} low prefix {slot & prefix_mask} does not match {bucket_id} prefix {bucket.prefix}"
                )
            for barcode, record in bucket.records.items():
                if record.barcode_key & prefix_mask != bucket.prefix:
                    issues.append(f"record {barcode} prefix does not match {bucket_id}")
                expected_slot = record.barcode_key & ((1 << self.directory_depth) - 1)
                if self.directory[expected_slot] != bucket.bucket_id:
                    issues.append(f"record {barcode} directory routing mismatch in {bucket_id}")
        total_records = sum(len(bucket.records) for bucket in self.buckets.values())
        unique_barcodes = len({barcode for bucket in self.buckets.values() for barcode in bucket.records})
        if total_records != unique_barcodes:
            issues.append("duplicate barcode exists across final buckets")
        for bucket in self.buckets.values():
            if len(bucket.records) > self.capacity:
                issues.append(f"{bucket.bucket_id} still over capacity: {len(bucket.records)}")
        return issues
