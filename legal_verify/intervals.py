"""Half-open version intervals with NumPy vectorized matching."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

OPEN_END_ORDINAL = float(np.iinfo(np.int64).max)


def parse_day(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip())


def day_ordinal(value: Any) -> int | float | None:
    parsed = parse_day(value)
    return None if parsed is None else parsed.toordinal()


def ordinal_to_day(ordinal: int | float) -> str | None:
    if ordinal is None or np.isinf(float(ordinal)) or ordinal >= OPEN_END_ORDINAL:
        return None
    return date.fromordinal(int(ordinal)).isoformat()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_registry_fingerprint(records: list[dict[str, Any]]) -> str:
    normalized = []
    for record in records:
        provisions = [
            {"locator": str(clause.get("locator", "")), "text": str(clause.get("text", ""))}
            for clause in record.get("provisions", []) or []
        ]
        normalized.append(
            {
                "doc_id": str(record["doc_id"]),
                "doc_type": str(record.get("doc_type", "")),
                "version_no": str(record["version_no"]),
                "effective_from": str(record["effective_from"]),
                "effective_to": record.get("effective_to"),
                "provisions": sorted(provisions, key=lambda item: item["locator"]),
            }
        )
    normalized.sort(
        key=lambda item: (item["doc_id"], str(item["effective_from"]), item["version_no"])
    )
    payload = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class VersionIndex:
    """Vectorized half-open interval index for one document's versions."""

    def __init__(self, doc_id: str, versions: list[dict[str, Any]]):
        self.doc_id = doc_id
        self.versions = sorted(
            versions,
            key=lambda item: (
                day_ordinal(item["effective_from"]) or 0,
                str(item["version_no"]),
            ),
        )
        self.version_nos = [str(item["version_no"]) for item in self.versions]
        self.starts = np.asarray(
            [day_ordinal(item["effective_from"]) for item in self.versions],
            dtype=np.float64,
        )
        self.ends = np.asarray(
            [
                OPEN_END_ORDINAL
                if item.get("effective_to") in (None, "")
                else day_ordinal(item["effective_to"])
                for item in self.versions
            ],
            dtype=np.float64,
        )

    def containment_mask(self, time_ordinal: int | float) -> np.ndarray:
        t = np.float64(time_ordinal)
        return (self.starts <= t) & (t < self.ends)

    def match_index(self, time_value: Any) -> int | None:
        ordinal = day_ordinal(time_value)
        if ordinal is None:
            return None
        hits = np.flatnonzero(self.containment_mask(ordinal))
        if hits.size == 0:
            return None
        return int(hits[0])

    def match(self, time_value: Any) -> dict[str, Any] | None:
        index = self.match_index(time_value)
        return None if index is None else self.versions[index]

    def interval_of(self, version_no: str) -> tuple[float, float] | None:
        for index, number in enumerate(self.version_nos):
            if number == str(version_no):
                return float(self.starts[index]), float(self.ends[index])
        return None

    def overlap_mask(self, src_start: float, src_end: float) -> np.ndarray:
        overlap_start = np.maximum(self.starts, np.float64(src_start))
        overlap_end = np.minimum(self.ends, np.float64(src_end))
        return overlap_start < overlap_end

    def switch_pairs_at(self, time_value: Any) -> list[dict[str, str]]:
        ordinal = day_ordinal(time_value)
        if ordinal is None:
            return []
        t = np.float64(ordinal)
        ending = np.flatnonzero(self.ends == t)
        starting = np.flatnonzero(self.starts == t)
        pairs: list[dict[str, str]] = []
        for end_index in ending:
            for start_index in starting:
                if int(end_index) != int(start_index):
                    pairs.append(
                        {
                            "ending_version": self.version_nos[int(end_index)],
                            "starting_version": self.version_nos[int(start_index)],
                        }
                    )
        return pairs

    def nearest_gap(self, src_start: float, src_end: float) -> dict[str, Any] | None:
        best = None
        for index, version in enumerate(self.versions):
            dst_start = float(self.starts[index])
            dst_end = float(self.ends[index])
            if max(src_start, dst_start) < min(src_end, dst_end):
                continue
            if src_end <= dst_start:
                gap_start, gap_end = src_end, dst_start
                facing = {
                    "left_interval": [ordinal_to_day(src_start), ordinal_to_day(src_end)],
                    "right_interval": [ordinal_to_day(dst_start), ordinal_to_day(dst_end)],
                }
            else:
                gap_start, gap_end = dst_end, src_start
                facing = {
                    "left_interval": [ordinal_to_day(dst_start), ordinal_to_day(dst_end)],
                    "right_interval": [ordinal_to_day(src_start), ordinal_to_day(src_end)],
                }
            width = gap_end - gap_start
            candidate = {
                "cited_version": self.version_nos[index],
                "conflict_start": ordinal_to_day(gap_start),
                "conflict_end": ordinal_to_day(gap_end),
                "facing_intervals": facing,
                "gap_days": int(width),
            }
            if best is None or width < best["gap_days"]:
                best = candidate
        return best

    def containing_gap(self, time_value: Any) -> dict[str, str | None] | None:
        """Return the registration gap containing a time outside all intervals."""
        ordinal = day_ordinal(time_value)
        if ordinal is None or bool(self.containment_mask(ordinal).any()):
            return None
        t = np.float64(ordinal)
        ended = self.ends[self.ends <= t]
        starting = self.starts[self.starts > t]
        gap_start = float(ended.max()) if ended.size else None
        gap_end = float(starting.min()) if starting.size else None
        return {
            "gap_start": ordinal_to_day(gap_start) if gap_start is not None else None,
            "gap_end": ordinal_to_day(gap_end) if gap_end is not None else None,
        }


def build_indexes(records: list[dict[str, Any]]) -> dict[str, VersionIndex]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        grouped.setdefault(str(record["doc_id"]), []).append(record)
    return {doc_id: VersionIndex(doc_id, versions) for doc_id, versions in grouped.items()}
