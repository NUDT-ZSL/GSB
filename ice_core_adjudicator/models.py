from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Sample:
    barcode: str
    barcode_key: int
    batch_id: str
    drill_site: str
    core_depth_m: float
    sample_type: str


@dataclass(frozen=True)
class ContainerLocation:
    barcode: str
    container_id: str
    rack: str
    shelf: str
    box: str
    slot: str
    container_location: str


@dataclass(frozen=True)
class SequenceOperation:
    arrival_seq: int
    batch_id: str
    op: str
    barcode: str | None = None
    container_location: str | None = None
    query_id: str | None = None
    phase: str | None = None
    event_hint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IndexRecord:
    barcode: str
    barcode_key: int
    container_location: str
    batch_id: str
    arrival_seq: int
    event_hint: str | None = None


def parse_barcode_key(barcode: str) -> int:
    """Extract the numeric barcode key used by low-bit directory indexing."""
    digits = "".join(ch for ch in barcode if ch.isdigit())
    if not digits:
        raise ValueError(f"barcode has no numeric key: {barcode!r}")
    return int(digits)


def normalize_location(location: str | None) -> str:
    if location is None:
        return ""
    return "".join(location.strip().upper().split())
