"""Deterministic event ordering, replay suppression and gap reporting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .input import EndpointEvent, normalize_event


DUPLICATE_VERSION = "DUPLICATE_VERSION"
E_GAP = "E_GAP"


@dataclass(frozen=True)
class DuplicateNotice:
    version: int
    retained_arrival_seq: int
    ignored_arrivals: tuple[int, ...]
    payload_conflict: bool
    reason: str = DUPLICATE_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.reason,
            "severity": "warning",
            "version": self.version,
            "retained_arrival_seq": self.retained_arrival_seq,
            "ignored_arrivals": list(self.ignored_arrivals),
            "payload_conflict": self.payload_conflict,
        }


@dataclass(frozen=True)
class Hole:
    after_version: int
    before_version: int
    missing_versions: tuple[int, ...]

    @property
    def missing_count(self) -> int:
        return self.before_version - self.after_version - 1

    def as_dict(self) -> dict[str, Any]:
        missing = list(self.missing_versions)
        limit = 100
        return {
            "code": E_GAP,
            "severity": "error",
            "marker": "HOLE",
            "after_version": self.after_version,
            "before_version": self.before_version,
            "missing_count": self.missing_count,
            "missing_versions": missing[:limit],
            "truncated": self.missing_count > limit,
            "message": (
                f"HOLE: event versions {self.after_version + 1}"
                f"..{self.before_version - 1} are missing"
            ),
        }


@dataclass(frozen=True)
class CanonicalResult:
    ordered_events: tuple[EndpointEvent, ...]
    duplicates: tuple[DuplicateNotice, ...]
    holes: tuple[Hole, ...]
    seen_versions: frozenset[int]
    max_version: int

    @property
    def has_gap(self) -> bool:
        return bool(self.holes)

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [item.as_dict() for item in self.duplicates]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ordered_events": [
                {
                    "sequence": index,
                    **event.as_dict(),
                }
                for index, event in enumerate(self.ordered_events)
            ],
            "duplicates": [item.as_dict() for item in self.duplicates],
            "holes": [item.as_dict() for item in self.holes],
            "has_gap": self.has_gap,
            "max_version": self.max_version,
            "unique_version_count": len(self.ordered_events),
        }


def _missing_ranges(
    covered_versions: set[int], max_version: int, start_version: int
) -> list[tuple[int, int]]:
    """Return half-open [after, before) ranges for missing versions."""

    if max_version < start_version:
        return []
    ordered = sorted(
        version
        for version in covered_versions
        if start_version <= version <= max_version
    )
    if not ordered:
        return [(start_version - 1, max_version + 1)]
    if ordered[0] == start_version and ordered[-1] == max_version:
        ranges: list[tuple[int, int]] = []
        previous = ordered[0]
        for version in ordered[1:]:
            if version > previous + 1:
                ranges.append((previous, version))
            previous = version
        return ranges
    ranges = []
    previous = start_version - 1
    for version in ordered:
        if version > previous + 1:
            ranges.append((previous, version))
        previous = version
    if previous < max_version:
        ranges.append((previous, max_version + 1))
    return ranges


def canonicalize_events(
    events: Iterable[EndpointEvent | Mapping[str, Any]],
    *,
    seen_versions: Iterable[int] = (),
    start_version: int = 1,
) -> CanonicalResult:
    """Sort events and collapse repeated versions.

    The first effective notification for a version is its earliest notification
    by ``arrival_seq`` (input order breaks ties).  Missing versions in
    ``[start_version, max_version]`` are reported as explicit holes.  Previously
    committed versions are treated as covered by the global sequence.
    """

    normalized: list[EndpointEvent] = []
    for index, item in enumerate(events):
        normalized.append(
            item if isinstance(item, EndpointEvent) else normalize_event(item, index)
        )

    normalized.sort(key=lambda event: (event.version, event.arrival_seq, event.raw_index))

    unique_events: list[EndpointEvent] = []
    duplicates: list[DuplicateNotice] = []
    by_version: dict[int, list[EndpointEvent]] = {}
    for event in normalized:
        by_version.setdefault(event.version, []).append(event)

    seen = set(int(version) for version in seen_versions)
    for version in sorted(by_version):
        group = by_version[version]
        retained = group[0]
        unique_events.append(retained)
        if len(group) == 1:
            continue
        payload_conflict = any(
            (item.endpoint, item.ready) != (retained.endpoint, retained.ready)
            for item in group[1:]
        )
        duplicates.append(
            DuplicateNotice(
                version=version,
                retained_arrival_seq=retained.arrival_seq,
                ignored_arrivals=tuple(item.arrival_seq for item in group[1:]),
                payload_conflict=payload_conflict,
            )
        )

    covered = seen | {event.version for event in unique_events}
    max_version = max((event.version for event in unique_events), default=0)
    max_version = max(max_version, max(seen, default=0))
    holes = [
        Hole(
            after_version=after,
            before_version=before,
            missing_versions=tuple(range(after + 1, min(before, after + 101))),
        )
        for after, before in _missing_ranges(covered, max_version, start_version)
    ]

    return CanonicalResult(
        ordered_events=tuple(unique_events),
        duplicates=tuple(duplicates),
        holes=tuple(holes),
        seen_versions=frozenset(covered),
        max_version=max_version,
    )
