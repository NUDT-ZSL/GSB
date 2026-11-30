from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


PAGE_TYPES = ("table", "index")
EVENT_KINDS = ("demand", "prefetch")


@dataclass(frozen=True)
class PageMeta:
    page_no: int
    table: str
    page_type: str
    hot_for_alarm: bool = False
    alias: str = ""
    segment: str = ""

    @property
    def partition_key(self) -> tuple[str, str]:
        return (self.table, self.page_type)

    @property
    def partition_id(self) -> str:
        return f"{self.table}|{self.page_type}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_no": self.page_no,
            "table": self.table,
            "page_type": self.page_type,
            "hot_for_alarm": self.hot_for_alarm,
            "alias": self.alias,
            "segment": self.segment,
        }


@dataclass
class TraceEvent:
    record_id: str
    raw_order: int
    access_seq: int
    timestamp_ms: float
    page_no: int
    page_type: str
    table: str
    workload: str
    phase: str
    query_id: str
    event_kind: str
    event_key: str
    duplicate_of: str | None = None
    is_duplicate: bool = False
    prefetch_batch: str = ""
    origin_page_no: int | None = None
    source_line: int = 0
    meta: PageMeta | None = None

    @property
    def partition_key(self) -> tuple[str, str]:
        return (self.table, self.page_type)

    @property
    def sort_key(self) -> tuple[int, int]:
        return (self.access_seq, self.raw_order)

    def to_mapping_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "raw_order": self.raw_order,
            "access_seq": self.access_seq,
            "timestamp_ms": self.timestamp_ms,
            "page_no": self.page_no,
            "page_type": self.page_type,
            "table": self.table,
            "workload": self.workload,
            "phase": self.phase,
            "query_id": self.query_id,
            "event_kind": self.event_kind,
            "event_key": self.event_key,
            "duplicate_of": self.duplicate_of,
            "is_duplicate": self.is_duplicate,
            "prefetch_batch": self.prefetch_batch,
            "origin_page_no": self.origin_page_no,
            "hot_for_alarm": bool(self.meta and self.meta.hot_for_alarm),
            "alias": self.meta.alias if self.meta else "",
        }

    def to_trace_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "access_seq": self.access_seq,
            "timestamp_ms": self.timestamp_ms,
            "page_no": self.page_no,
            "page_type": self.page_type,
            "table": self.table,
            "workload": self.workload,
            "phase": self.phase,
            "query_id": self.query_id,
            "event_kind": self.event_kind,
            "event_key": self.event_key,
            "duplicate_of": self.duplicate_of,
            "is_duplicate": self.is_duplicate,
            "prefetch_batch": self.prefetch_batch,
            "origin_page_no": self.origin_page_no,
        }


@dataclass(frozen=True)
class CacheDecision:
    outcome: str
    evicted_page_no: int | None = None


@dataclass
class TraceBundle:
    raw_events: list[TraceEvent]
    canonical_events: list[TraceEvent]
    duplicate_groups: list[dict[str, Any]]
    unused_prefetch_pages: set[int] = field(default_factory=set)
    useful_prefetch_pages: set[int] = field(default_factory=set)
    prefetch_audit_items: list[dict[str, Any]] = field(default_factory=list)
    source_sha256: str = ""
    source_path: str = ""

    @property
    def hot_set(self) -> set[int]:
        return {
            event.page_no
            for event in self.canonical_events
            if event.meta is not None and event.meta.hot_for_alarm
        }

    @property
    def unused_prefetch_page_slots(self) -> int:
        return len(self.unused_prefetch_pages)

