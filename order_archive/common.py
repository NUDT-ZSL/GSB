"""Shared deterministic layout, planning, hashing, and file helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import tempfile
from collections import defaultdict
from typing import Any, Iterable


FORMAT_VERSION = 1
PAGE_CAPACITY_ROWS = 10
PAGE_SIZE_BYTES = 4096
MAX_PLAN_PAGES_PER_BATCH = 4


class KernelError(RuntimeError):
    """A validation failure that must halt the current operation."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        batch_id: int | None = None,
        page_no: int | None = None,
        event_seq: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.batch_id = batch_id
        self.page_no = page_no
        self.event_seq = event_seq

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "batch_id": self.batch_id,
            "page_no": self.page_no,
            "event_seq": self.event_seq,
        }


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def canonical_bytes(value: Any) -> bytes:
    return canonical_json(value).encode("utf-8")


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def record_size(record: dict[str, Any]) -> int:
    # The fixed overhead represents the slot directory and row header.
    return len(canonical_bytes(record)) + 32


def record_key(record: dict[str, Any]) -> str:
    return f"{record['table_name']}:{record['record_id']}"


def record_content_hash(record: dict[str, Any]) -> str:
    return sha256_value(record)


def record_is_dead(record: dict[str, Any]) -> bool:
    table = record.get("table_name")
    status = str(record.get("status", "")).lower()
    if table == "order_items":
        return status in {"voided", "cancelled"}
    if table == "payments":
        return status in {"reversed", "failed"}
    if table == "order_headers":
        return status in {"cancelled", "abandoned"}
    return False


def atomic_write_json(path: str | os.PathLike[str], value: Any) -> None:
    directory = os.path.dirname(os.fspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory or None, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def atomic_write_jsonl(path: str | os.PathLike[str], rows: Iterable[dict[str, Any]]) -> None:
    directory = os.path.dirname(os.fspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory or None, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(canonical_json(row))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def load_json(path: str | os.PathLike[str]) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_jsonl(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise KernelError("invalid_jsonl", f"{path}:{line_no}: {exc}") from exc
            if not isinstance(value, dict):
                raise KernelError("invalid_jsonl", f"{path}:{line_no}: expected object")
            rows.append(value)
    return rows


def stable_seed(seed: int, *parts: str) -> int:
    material = ":".join((str(seed), *parts))
    return int(hashlib.sha256(material.encode("utf-8")).hexdigest()[:16], 16)


def _page_metrics(page_rows: list[dict[str, Any]]) -> dict[str, Any]:
    used_bytes = sum(row["row_bytes"] for row in page_rows)
    dead_bytes = sum(row["row_bytes"] for row in page_rows if row["is_dead"])
    free_bytes = PAGE_SIZE_BYTES - used_bytes
    return {
        "row_count": len(page_rows),
        "used_bytes": used_bytes,
        "live_bytes": used_bytes - dead_bytes,
        "dead_bytes": dead_bytes,
        "free_bytes": free_bytes,
        "occupancy_rate": round(used_bytes / PAGE_SIZE_BYTES, 6),
        "slot_occupancy_rate": round(len(page_rows) / PAGE_CAPACITY_ROWS, 6),
        "fragmentation_rate": round(dead_bytes / used_bytes, 6) if used_bytes else 0.0,
    }


def build_initial_pages(
    records: list[dict[str, Any]],
    *,
    seed: int,
    cutoff_batch: int,
) -> dict[str, Any]:
    """Pack records into deterministic pages and return page samples.

    Pages never mix business batches. Page numbers are deterministically
    permuted so historical reclaimable intervals are not one large block.
    """

    grouped: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[(int(record["batch"]), str(record["table_name"]))].append(record)

    logical_pages: list[list[dict[str, Any]]] = []
    for batch, table_name in sorted(grouped):
        bucket: list[dict[str, Any]] = []
        used = 0
        for record in sorted(grouped[(batch, table_name)], key=lambda item: item["record_id"]):
            size = record_size(record)
            if size + 32 > PAGE_SIZE_BYTES:
                raise KernelError(
                    "record_too_large",
                    f"record {record_key(record)} is {size} bytes and exceeds a page",
                )
            if bucket and (len(bucket) >= PAGE_CAPACITY_ROWS or used + size + 32 > PAGE_SIZE_BYTES):
                logical_pages.append(bucket)
                bucket = []
                used = 0
            bucket.append(record)
            used += size
        if bucket:
            logical_pages.append(bucket)

    rng = random.Random(stable_seed(seed, "page-number-permutation"))
    rng.shuffle(logical_pages)

    pages: list[dict[str, Any]] = []
    locations: dict[str, dict[str, Any]] = {}
    total_rows = 0
    for page_no, page_records in enumerate(logical_pages):
        rows: list[dict[str, Any]] = []
        batch_values = [int(record["batch"]) for record in page_records]
        for slot_no, record in enumerate(page_records):
            key = record_key(record)
            row = {
                "slot_no": slot_no,
                "row_key": key,
                "record_type": str(record["table_name"]),
                "record_id": str(record["record_id"]),
                "row_bytes": record_size(record),
                "is_dead": record_is_dead(record),
                "record_hash": record_content_hash(record),
            }
            rows.append(row)
            locations[key] = {
                "page_no": page_no,
                "slot_no": slot_no,
                "table_name": str(record["table_name"]),
                "batch": int(record["batch"]),
                "row_bytes": row["row_bytes"],
            }
            total_rows += 1
        metrics = _page_metrics(rows)
        reclaimable = max(batch_values) <= cutoff_batch
        page = {
            "page_no": page_no,
            "kind": "initial",
            "status": "active",
            "table_names": sorted({str(record["table_name"]) for record in page_records}),
            "batch_min": min(batch_values),
            "batch_max": max(batch_values),
            "capacity_rows": PAGE_CAPACITY_ROWS,
            "page_size_bytes": PAGE_SIZE_BYTES,
            "slots": rows,
            **metrics,
            "reclaimable": reclaimable,
            "reclaim_reason": "historical_batch_within_cutoff" if reclaimable else "active_batch",
        }
        pages.append(page)

    reclaimable_pages = sorted(page["page_no"] for page in pages if page["reclaimable"])
    intervals: list[dict[str, Any]] = []
    if reclaimable_pages:
        start = previous = reclaimable_pages[0]
        for page_no in reclaimable_pages[1:]:
            if page_no == previous + 1:
                previous = page_no
                continue
            intervals.append({"start_page": start, "end_page": previous, "page_count": previous - start + 1})
            start = previous = page_no
        intervals.append({"start_page": start, "end_page": previous, "page_count": previous - start + 1})

    used_bytes = sum(page["used_bytes"] for page in pages)
    dead_bytes = sum(page["dead_bytes"] for page in pages)
    total_slots = len(pages) * PAGE_CAPACITY_ROWS
    sample = {
        "format_version": FORMAT_VERSION,
        "seed": seed,
        "cutoff_batch": cutoff_batch,
        "page_capacity_rows": PAGE_CAPACITY_ROWS,
        "page_size_bytes": PAGE_SIZE_BYTES,
        "initial_page_count": len(pages),
        "max_initial_page_no": len(pages) - 1 if pages else -1,
        "total_rows": total_rows,
        "total_used_bytes": used_bytes,
        "total_dead_bytes": dead_bytes,
        "total_free_bytes": len(pages) * PAGE_SIZE_BYTES - used_bytes,
        "slot_occupancy_rate": round(total_rows / total_slots, 6) if total_slots else 0.0,
        "fragmentation_rate": round(dead_bytes / used_bytes, 6) if used_bytes else 0.0,
        "pages": pages,
        "reclaimable_intervals": intervals,
    }
    sample["sample_digest"] = sha256_value(
        {key: value for key, value in sample.items() if key != "sample_digest"}
    )
    return {"sample": sample, "locations": locations}


def validate_page_samples(
    sample: dict[str, Any],
    records: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any],], dict[str, dict[str, Any]]]:
    """Validate that the supplied sample is a complete, non-overlapping layout."""

    pages = sample.get("pages")
    if not isinstance(pages, list) or not pages:
        raise KernelError("invalid_page_sample", "page sample has no pages")
    expected_records = {record_key(record): record for record in records}
    page_by_no: dict[int, dict[str, Any]] = {}
    locations: dict[str, dict[str, Any]] = {}
    for page in pages:
        page_no = int(page["page_no"])
        if page_no in page_by_no:
            raise KernelError("duplicate_page", f"page {page_no} appears more than once", page_no=page_no)
        page_by_no[page_no] = page
        slots = page.get("slots")
        if not isinstance(slots, list):
            raise KernelError("invalid_page_sample", f"page {page_no} has no slots", page_no=page_no)
        slot_numbers: set[int] = set()
        for slot in slots:
            slot_no = int(slot["slot_no"])
            if slot_no < 0 or slot_no >= int(sample["page_capacity_rows"]):
                raise KernelError("slot_out_of_bounds", f"page {page_no} slot {slot_no}", page_no=page_no)
            if slot_no in slot_numbers:
                raise KernelError("duplicate_slot", f"page {page_no} slot {slot_no}", page_no=page_no)
            slot_numbers.add(slot_no)
            key = str(slot["row_key"])
            if key in locations:
                raise KernelError("duplicate_row", f"row {key} appears more than once")
            record = expected_records.get(key)
            if record is None:
                raise KernelError("unknown_row", f"page sample references unknown row {key}", page_no=page_no)
            if record_content_hash(record) != slot.get("record_hash"):
                raise KernelError(
                    "row_hash_mismatch",
                    f"row {key} content does not match page sample hash",
                    page_no=page_no,
                )
            locations[key] = {
                "page_no": page_no,
                "slot_no": slot_no,
                "table_name": str(record["table_name"]),
                "batch": int(record["batch"]),
                "row_bytes": record_size(record),
            }
    missing = sorted(set(expected_records) - set(locations))
    if missing:
        raise KernelError("unplaced_rows", f"{len(missing)} records are absent from page sample: {missing[:5]}")
    return page_by_no, locations


def validate_reclaimable_intervals(
    sample: dict[str, Any],
) -> tuple[list[int], list[dict[str, Any]]]:
    pages = sample["pages"]
    page_by_no = {int(page["page_no"]): page for page in pages}
    intervals = sample.get("reclaimable_intervals", [])
    if not isinstance(intervals, list):
        raise KernelError("invalid_intervals", "reclaimable_intervals must be a list")
    covered: set[int] = set()
    interval_records: list[dict[str, Any]] = []
    for item in intervals:
        start = int(item["start_page"])
        end = int(item["end_page"])
        if start > end:
            raise KernelError("invalid_interval", f"interval {start}..{end} is reversed")
        for page_no in range(start, end + 1):
            if page_no in covered:
                raise KernelError("overlapping_intervals", f"page {page_no} is in overlapping intervals")
            if page_no not in page_by_no:
                raise KernelError("unknown_interval_page", f"interval references missing page {page_no}", page_no=page_no)
            covered.add(page_no)
        interval_records.append(
            {
                "start_page": start,
                "end_page": end,
                "page_count": end - start + 1,
            }
        )
    flagged = {
        int(page["page_no"])
        for page in pages
        if bool(page.get("reclaimable")) and int(page["batch_max"]) <= int(sample["cutoff_batch"])
    }
    if covered != flagged:
        missing = sorted(flagged - covered)
        extra = sorted(covered - flagged)
        raise KernelError(
            "interval_set_mismatch",
            f"reclaimable interval union differs from flagged pages; missing={missing[:5]} extra={extra[:5]}",
        )
    return sorted(covered), interval_records


def build_archive_plan(
    sample: dict[str, Any],
    *,
    cutoff_batch: int,
) -> dict[str, Any]:
    reclaimable_pages, intervals = validate_reclaimable_intervals(sample)
    page_by_no = {int(page["page_no"]): page for page in sample["pages"]}
    if cutoff_batch != int(sample["cutoff_batch"]):
        raise KernelError(
            "cutoff_mismatch",
            f"requested cutoff {cutoff_batch} differs from sample cutoff {sample['cutoff_batch']}",
        )
    invalid = [
        page_no
        for page_no in reclaimable_pages
        if int(page_by_no[page_no]["batch_max"]) > cutoff_batch
    ]
    if invalid:
        raise KernelError("active_page_in_plan", f"active pages marked reclaimable: {invalid[:5]}")

    batches: list[dict[str, Any]] = []
    batch_id = 1
    for interval in sorted(intervals, key=lambda item: (item["start_page"], item["end_page"])):
        cursor = interval["start_page"]
        while cursor <= interval["end_page"]:
            end = min(interval["end_page"], cursor + MAX_PLAN_PAGES_PER_BATCH - 1)
            page_numbers = list(range(cursor, end + 1))
            row_keys: list[str] = []
            row_count = 0
            archive_bytes = 0
            reclaimable_bytes = 0
            for page_no in page_numbers:
                page = page_by_no[page_no]
                archive_bytes += int(page["used_bytes"])
                reclaimable_bytes += int(page["free_bytes"]) + int(page["dead_bytes"])
                for slot in page["slots"]:
                    row_keys.append(str(slot["row_key"]))
                    row_count += 1
            batches.append(
                {
                    "batch_id": batch_id,
                    "page_start": cursor,
                    "page_end": end,
                    "page_numbers": page_numbers,
                    "row_count": row_count,
                    "row_keys": row_keys,
                    "archive_set": sorted(row_keys),
                    "expected_reclaim_pages": len(page_numbers),
                    "expected_reclaim_bytes": len(page_numbers) * int(sample["page_size_bytes"]),
                    "expected_archive_bytes": archive_bytes,
                    "expected_reclaimable_space_bytes": reclaimable_bytes,
                }
            )
            batch_id += 1
            cursor = end + 1

    plan_page_set = [page_no for batch in batches for page_no in batch["page_numbers"]]
    if plan_page_set != reclaimable_pages:
        raise KernelError("plan_coverage", "plan does not enumerate reclaimable pages exactly once in ascending order")

    plan = {
        "format_version": FORMAT_VERSION,
        "cutoff_batch": cutoff_batch,
        "max_plan_pages_per_batch": MAX_PLAN_PAGES_PER_BATCH,
        "page_capacity_rows": int(sample["page_capacity_rows"]),
        "page_size_bytes": int(sample["page_size_bytes"]),
        "reclaimable_pages": reclaimable_pages,
        "reclaimable_intervals": intervals,
        "batch_count": len(batches),
        "planned_reclaim_pages": len(reclaimable_pages),
        "planned_reclaim_bytes": len(reclaimable_pages) * int(sample["page_size_bytes"]),
        "batches": batches,
    }
    plan["plan_digest"] = sha256_value(plan)
    return plan


def build_relocation_design(
    plan: dict[str, Any],
    sample: dict[str, Any],
) -> dict[str, Any]:
    """Allocate deterministic virtual staging/archive pages and row targets."""

    page_by_no = {int(page["page_no"]): page for page in sample["pages"]}
    source_pages = [
        page_no
        for batch in plan["batches"]
        for page_no in batch["page_numbers"]
    ]
    if len(source_pages) != len(set(source_pages)):
        raise KernelError("duplicate_move_page", "plan moves a page more than once")
    if source_pages != sorted(source_pages):
        raise KernelError("plan_order", "source pages are not in ascending order")

    source_row_keys: list[tuple[str, int, int]] = []
    for page_no in source_pages:
        page = page_by_no[page_no]
        for slot in sorted(page["slots"], key=lambda item: int(item["slot_no"])):
            source_row_keys.append((str(slot["row_key"]), page_no, int(slot["slot_no"])))

    capacity = int(sample["page_capacity_rows"])
    archive_page_count = math.ceil(len(source_row_keys) / capacity) if source_row_keys else 0
    initial_page_count = int(sample["initial_page_count"])
    archive_base = initial_page_count
    staging_base = archive_base + archive_page_count
    max_page_no = staging_base + len(source_pages) - 1
    if max_page_no < initial_page_count - 1:
        max_page_no = initial_page_count - 1

    archive_pages: dict[int, dict[str, Any]] = {
        archive_base + index: {
            "page_no": archive_base + index,
            "kind": "archive",
            "status": "archive",
            "slots": [],
            "source_pages": [],
            "batch_ids": [],
        }
        for index in range(archive_page_count)
    }
    row_locations: dict[str, dict[str, Any]] = {}
    staging_pages: dict[int, dict[str, Any]] = {}
    for index, page_no in enumerate(source_pages):
        staging_no = staging_base + index
        staging_pages[staging_no] = {
            "page_no": staging_no,
            "kind": "staging",
            "status": "transient",
            "source_page": page_no,
            "slots": [],
        }
        page = page_by_no[page_no]
        for slot in sorted(page["slots"], key=lambda item: int(item["slot_no"])):
            key = str(slot["row_key"])
            staging_slot = int(slot["slot_no"])
            staging_pages[staging_no]["slots"].append(
                {"slot_no": staging_slot, "row_key": key}
            )
            row_locations[key] = {
                "source_page": page_no,
                "source_slot": int(slot["slot_no"]),
                "staging_page": staging_no,
                "staging_slot": staging_slot,
            }

    for index, (key, page_no, slot_no) in enumerate(source_row_keys):
        archive_page = archive_base + index // capacity
        archive_slot = index % capacity
        location = row_locations[key]
        location["archive_page"] = archive_page
        location["archive_slot"] = archive_slot
        archive_page_info = archive_pages[archive_page]
        archive_page_info["slots"].append(
            {"slot_no": archive_slot, "row_key": key}
        )
        if page_no not in archive_page_info["source_pages"]:
            archive_page_info["source_pages"].append(page_no)
        plan_batch = next(
            batch["batch_id"]
            for batch in plan["batches"]
            if page_no in batch["page_numbers"]
        )
        if plan_batch not in archive_page_info["batch_ids"]:
            archive_page_info["batch_ids"].append(plan_batch)

    page_moves: list[dict[str, Any]] = []
    move_id = 1
    for index, page_no in enumerate(source_pages):
        staging_no = staging_base + index
        page_moves.append(
            {
                "move_id": move_id,
                "hop": 1,
                "source_page": page_no,
                "target_page": staging_no,
                "page_kind": "initial_to_staging",
            }
        )
        move_id += 1
        page_moves.append(
            {
                "move_id": move_id,
                "hop": 2,
                "source_page": staging_no,
                "target_page": None,
                "page_kind": "staging_to_archive",
            }
        )
        move_id += 1
    for key, location in row_locations.items():
        source_page = location["source_page"]
        for move in page_moves:
            if move["source_page"] == source_page and move["hop"] == 1:
                break
        staging_no = location["staging_page"]
        for move in page_moves:
            if move["source_page"] == staging_no and move["hop"] == 2:
                move["target_page"] = location["archive_page"]
                break

    # A staging page is packed into possibly several archive pages. Record all
    # targets so the move ledger remains explicit.
    for move in page_moves:
        if move["page_kind"] == "staging_to_archive":
            staging_no = move["source_page"]
            targets = sorted(
                {
                    int(loc["archive_page"])
                    for loc in row_locations.values()
                    if int(loc["staging_page"]) == staging_no
                }
            )
            move["target_pages"] = targets
            if targets:
                move["target_page"] = targets[0] if len(targets) == 1 else None

    design = {
        "archive_base": archive_base,
        "archive_page_count": archive_page_count,
        "staging_base": staging_base,
        "staging_page_count": len(source_pages),
        "max_page_no": max_page_no,
        "page_capacity_rows": capacity,
        "source_pages": source_pages,
        "row_locations": row_locations,
        "archive_pages": [archive_pages[page_no] for page_no in sorted(archive_pages)],
        "staging_pages": [staging_pages[page_no] for page_no in sorted(staging_pages)],
        "page_moves": page_moves,
    }
    design["design_digest"] = sha256_value(
        {key: value for key, value in design.items() if key != "design_digest"}
    )
    return design


def event_sort_key(event: dict[str, Any]) -> tuple[int, int, str, int]:
    return (
        int(event.get("after_batch", 0)),
        int(event.get("ordering_hint", 0)),
        str(event.get("event_id", "")),
        id(event),
    )


def layout_snapshot(rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Return a locator-oriented logical layout digest and stable row table."""

    entries = []
    for key, row in sorted(rows.items(), key=lambda item: (item[1]["page_no"], item[1]["slot_no"], item[0])):
        entries.append(
            {
                "row_key": key,
                "page_no": int(row["page_no"]),
                "slot_no": int(row["slot_no"]),
                "record_hash": row["record_hash"],
                "location_kind": row.get("location_kind", "active"),
            }
        )
    digest = sha256_value(entries)
    return {"entry_count": len(entries), "entries": entries, "layout_digest": digest}
