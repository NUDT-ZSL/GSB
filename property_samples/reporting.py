from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable


def assign_batches(
    samples: Iterable[dict[str, Any]], batch_size: int
) -> list[dict[str, Any]]:
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    ordered = sorted(samples, key=lambda sample: sample["ordinal"])
    batches: list[dict[str, Any]] = []
    for start in range(0, len(ordered), batch_size):
        chunk = ordered[start : start + batch_size]
        batches.append(
            {
                "batch_id": f"B-{len(batches) + 1:04d}",
                "samples": chunk,
            }
        )
    return batches


def batch_id_for_ordinal(ordinal: int, batch_size: int) -> str:
    return f"B-{((ordinal - 1) // batch_size) + 1:04d}"


def build_batch_stats(
    samples: Iterable[dict[str, Any]],
    batch_size: int,
    total_facility_count: int,
) -> list[dict[str, Any]]:
    stats: list[dict[str, Any]] = []
    for batch in assign_batches(samples, batch_size):
        rows = batch["samples"]
        if rows:
            times = [row["reported_at"] for row in rows]
            time_span = {"start": min(times), "end": max(times)}
            window_span = {
                "start": min(row["window_start"] for row in rows),
                "end": max(row["window_end"] for row in rows),
            }
        else:
            time_span = {"start": None, "end": None}
            window_span = {"start": None, "end": None}

        windows_by_facility: dict[str, set[tuple[str, str]]] = defaultdict(set)
        sample_count_by_facility: Counter[str] = Counter()
        for row in rows:
            windows_by_facility[row["facility_id"]].add(
                (row["window_start"], row["window_end"])
            )
            sample_count_by_facility[row["facility_id"]] += 1
        multi_window_facilities = {
            facility
            for facility, windows in windows_by_facility.items()
            if len(windows) > 1
        }
        cross_window_sample_count = sum(
            sample_count_by_facility[facility]
            for facility in multi_window_facilities
        )
        covered = len(windows_by_facility)
        coverage = covered / total_facility_count if total_facility_count else 0.0
        stats.append(
            {
                "batch_id": batch["batch_id"],
                "first_ordinal": rows[0]["ordinal"] if rows else None,
                "last_ordinal": rows[-1]["ordinal"] if rows else None,
                "sample_count": len(rows),
                "time_span": time_span,
                "window_span": window_span,
                "covered_facility_count": covered,
                "total_facility_count": total_facility_count,
                "facility_coverage": round(coverage, 6),
                "cross_window_sample_count": cross_window_sample_count,
                "multi_window_facility_count": len(multi_window_facilities),
                "cross_window_definition": (
                    "samples whose facility has more than one distinct window "
                    "inside this batch"
                ),
            }
        )
    return stats


def traceability_rows(
    samples: Iterable[dict[str, Any]],
    batch_size: int,
    *,
    revision: int | None = None,
    applied_event_ids: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    lineage = list(applied_event_ids or [])
    for sample in sorted(samples, key=lambda item: item["ordinal"]):
        rows.append(
            {
                "state_revision": revision,
                "applied_event_ids": lineage,
                "ordinal": sample["ordinal"],
                "batch_id": batch_id_for_ordinal(sample["ordinal"], batch_size),
                "sample_id": sample["sample_id"],
                "source_file": "inputs/tickets.jsonl",
                "source_ticket_no": sample["source_ticket_no"],
                "source_report_seq": sample["source_report_seq"],
                "source_line": sample.get("source_line"),
                "facility_id": sample["facility_id"],
                "facility_version": sample["facility_version"],
                "building_id": sample["building_id"],
                "room_no": sample["room_no"],
                "window_start": sample["window_start"],
                "window_end": sample["window_end"],
                "reported_at": sample["reported_at"],
                "content_hash": sample["content_hash"],
                "sort_key": [
                    sample["reported_at"],
                    sample["facility_id"],
                    sample["window_start"],
                    sample["window_end"],
                    sample["sample_id"],
                ],
                "trace": sample.get("trace", {}),
            }
        )
    return rows


def hash_map(samples: Iterable[dict[str, Any]]) -> dict[str, str]:
    return {sample["sample_id"]: sample["content_hash"] for sample in samples}


def ordinal_map(samples: Iterable[dict[str, Any]]) -> dict[str, int]:
    return {sample["sample_id"]: sample["ordinal"] for sample in samples}
