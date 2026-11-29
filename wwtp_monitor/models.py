"""Domain models shared by the cache, primary store and reports."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence


FIELD_SEPARATOR = "|"


def _validate_identifier(value: str, name: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a non-empty string")
    if FIELD_SEPARATOR in value:
        raise ValueError(f"{name} must not contain {FIELD_SEPARATOR!r}")
    return value


@dataclass(frozen=True, order=True)
class CompositeKey:
    """Uniquely identifies a sample from a plant/process/analyzer/time.

    ``sample_ts_ms`` is the instrument sampling timestamp in Unix epoch
    milliseconds.  It is intentionally part of the key: a later report value
    at a different timestamp is a different observation.
    """

    plant_id: str
    process_section: str
    item_code: str
    sample_ts_ms: int

    def __post_init__(self) -> None:
        _validate_identifier(self.plant_id, "plant_id")
        _validate_identifier(self.process_section, "process_section")
        _validate_identifier(self.item_code, "item_code")
        if isinstance(self.sample_ts_ms, bool) or not isinstance(self.sample_ts_ms, int):
            raise ValueError("sample_ts_ms must be an integer")

    @property
    def text(self) -> str:
        return FIELD_SEPARATOR.join(
            (
                self.plant_id,
                self.process_section,
                self.item_code,
                str(self.sample_ts_ms),
            )
        )

    @classmethod
    def parse(cls, text: str) -> "CompositeKey":
        parts = text.split(FIELD_SEPARATOR)
        if len(parts) != 4:
            raise ValueError(f"invalid composite key: {text!r}")
        try:
            ts_ms = int(parts[3])
        except ValueError as exc:
            raise ValueError(f"invalid timestamp in composite key: {text!r}") from exc
        return cls(parts[0], parts[1], parts[2], ts_ms)

    def as_dict(self) -> dict[str, Any]:
        return {
            "plant_id": self.plant_id,
            "process_section": self.process_section,
            "item_code": self.item_code,
            "sample_ts_ms": self.sample_ts_ms,
            "composite_key": self.text,
        }


@dataclass(frozen=True)
class Measurement:
    """An instrument sample before/without cache bookkeeping."""

    plant_id: str
    process_section: str
    item_code: str
    sample_ts_ms: int
    value: float
    status_code: int = 0

    def __post_init__(self) -> None:
        CompositeKey(
            self.plant_id, self.process_section, self.item_code, self.sample_ts_ms
        )
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise ValueError("value must be numeric")
        if not math.isfinite(float(self.value)):
            raise ValueError("value must be finite")
        if isinstance(self.status_code, bool) or not isinstance(self.status_code, int):
            raise ValueError("status_code must be an integer")

    @property
    def key(self) -> CompositeKey:
        return CompositeKey(
            self.plant_id, self.process_section, self.item_code, self.sample_ts_ms
        )


@dataclass(frozen=True)
class QuerySpec:
    """A closed-interval query over process sections and item codes.

    ``None`` for ``plant_ids`` means all plants.  Empty section/item sets are
    valid but deliberately match no records.
    """

    sections: frozenset[str] | set[str] | Sequence[str]
    item_codes: frozenset[str] | set[str] | Sequence[str]
    start_ts_ms: int
    end_ts_ms: int
    plant_ids: frozenset[str] | set[str] | Sequence[str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "sections", frozenset(self.sections))
        object.__setattr__(self, "item_codes", frozenset(self.item_codes))
        if self.plant_ids is not None:
            object.__setattr__(self, "plant_ids", frozenset(self.plant_ids))
        if isinstance(self.start_ts_ms, bool) or not isinstance(self.start_ts_ms, int):
            raise ValueError("start_ts_ms must be an integer")
        if isinstance(self.end_ts_ms, bool) or not isinstance(self.end_ts_ms, int):
            raise ValueError("end_ts_ms must be an integer")
        if self.start_ts_ms > self.end_ts_ms:
            raise ValueError("start_ts_ms must be <= end_ts_ms")

    def matches(self, record: Measurement) -> bool:
        if self.plant_ids is not None and record.plant_id not in self.plant_ids:
            return False
        if record.process_section not in self.sections:
            return False
        if record.item_code not in self.item_codes:
            return False
        return self.start_ts_ms <= record.sample_ts_ms <= self.end_ts_ms

    @property
    def canonical(self) -> tuple[Any, ...]:
        return (
            tuple(sorted(self.plant_ids)) if self.plant_ids is not None else None,
            tuple(sorted(self.sections)),
            tuple(sorted(self.item_codes)),
            self.start_ts_ms,
            self.end_ts_ms,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "plant_ids": sorted(self.plant_ids) if self.plant_ids is not None else None,
            "process_sections": sorted(self.sections),
            "item_codes": sorted(self.item_codes),
            "start_ts_ms": self.start_ts_ms,
            "end_ts_ms": self.end_ts_ms,
        }


@dataclass(frozen=True)
class QueryResult:
    """A query result with stable observation ordering."""

    records: tuple[Measurement, ...]
    write_sequences: tuple[int, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.write_sequences and len(self.write_sequences) != len(self.records):
            raise ValueError("write_sequences length must match records")
        for left, right in zip(self.records, self.records[1:]):
            if left.sample_ts_ms > right.sample_ts_ms:
                raise ValueError("records must be sorted by sample_ts_ms")

    def __len__(self) -> int:
        return len(self.records)

    def as_dict(self) -> dict[str, Any]:
        return {
            "count": len(self.records),
            "records": [
                {
                    **record.key.as_dict(),
                    "value": record.value,
                    "status_code": record.status_code,
                    **(
                        {"write_seq": self.write_sequences[index]}
                        if self.write_sequences
                        else {}
                    ),
                }
                for index, record in enumerate(self.records)
            ],
        }


def filter_measurement_stream(
    records: Iterable[Measurement],
    query: QuerySpec,
    *,
    latest_per_composite_key: bool = True,
) -> list[Measurement]:
    """Reference implementation for validating cache query semantics.

    When the same composite key occurs more than once, the last occurrence in
    iteration order is the current observation.  This mirrors cache upserts.
    Results use the same stable ``(sample_ts_ms, input order)`` ordering as the
    cache.  The input order tie-break is equivalent to write order for an
    append-only instrument stream.
    """

    current: dict[Any, tuple[int, Measurement]] = {}
    for index, record in enumerate(records):
        if not query.matches(record):
            continue
        identity: Any = record.key if latest_per_composite_key else ("stream", index)
        current[identity] = (index, record)
    ordered = sorted(current.values(), key=lambda item: (item[1].sample_ts_ms, item[0]))
    return [record for _, record in ordered]

