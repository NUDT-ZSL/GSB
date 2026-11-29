"""Deterministic sample data and concurrent write-event generation."""

from __future__ import annotations

import os
import random
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from .common import (
    FORMAT_VERSION,
    PAGE_CAPACITY_ROWS,
    PAGE_SIZE_BYTES,
    KernelError,
    atomic_write_json,
    atomic_write_jsonl,
    build_archive_plan,
    build_initial_pages,
    build_relocation_design,
    canonical_json,
    record_content_hash,
    record_key,
    record_size,
    sha256_file,
    sha256_value,
    stable_seed,
)


STORES = [f"S{index:02d}" for index in range(1, 9)]
DISHES = [
    ("D001", "招牌牛肉饭", 3200),
    ("D002", "黑椒鸡腿饭", 2800),
    ("D003", "番茄肥牛面", 3600),
    ("D004", "酸辣土豆丝", 1800),
    ("D005", "蒜蓉西兰花", 2200),
    ("D006", "冰柠檬茶", 1200),
    ("D007", "手工水饺", 2400),
    ("D008", "香辣鸡翅", 2600),
]
PAYMENT_METHODS = ["wechat", "alipay", "unionpay", "cash"]


def _tick_to_time(tick: int) -> str:
    # Fixed epoch makes all generated rows independent of wall-clock time.
    day = 1 + (tick // 86400) % 28
    hour = (8 + (tick // 3600) % 14) % 24
    minute = (tick // 60) % 60
    second = tick % 60
    return f"2026-05-{day:02d}T{hour:02d}:{minute:02d}:{second:02d}+08:00"


def _make_store_records(
    seed: int,
    store_index: int,
    store_id: str,
    total_batches: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(stable_seed(seed, "store", store_id))
    headers: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    payments: list[dict[str, Any]] = []

    for batch in range(1, total_batches + 1):
        order_count = rng.randint(2, 3)
        for local_no in range(1, order_count + 1):
            opened_tick = (
                (batch * 86400)
                + (store_index * 3600)
                + (local_no * 420)
                + rng.randint(0, 180)
            )
            order_id = f"O{store_index:02d}-{batch:02d}-{local_no:03d}"
            line_count = rng.randint(2, 4)
            item_rows: list[dict[str, Any]] = []
            subtotal = 0
            for line_no in range(1, line_count + 1):
                dish_code, dish_name, unit_price = DISHES[
                    rng.randrange(len(DISHES))
                ]
                quantity = rng.randint(1, 3)
                amount = unit_price * quantity
                voided = rng.random() < 0.11
                item_id = f"I{store_index:02d}-{batch:02d}-{local_no:03d}-{line_no:02d}"
                item = {
                    "table_name": "order_items",
                    "record_id": item_id,
                    "item_id": item_id,
                    "order_id": order_id,
                    "store_id": store_id,
                    "batch": batch,
                    "line_no": line_no,
                    "dish_code": dish_code,
                    "dish_name": dish_name,
                    "quantity": quantity,
                    "unit_price_cents": unit_price,
                    "amount_cents": amount,
                    "status": "voided" if voided else "active",
                    "note": "退菜-已作废" if voided else "",
                    "version": 1 if voided else 0,
                    "kitchen_prints": 1 if batch > 6 else 2,
                    "updated_tick": opened_tick + 60 * line_no,
                }
                items.append(item)
                item_rows.append(item)
                if not voided:
                    subtotal += amount

            header = {
                "table_name": "order_headers",
                "record_id": order_id,
                "order_id": order_id,
                "store_id": store_id,
                "batch": batch,
                "status": "closed" if batch <= 6 else ("open" if batch == total_batches else "preparing"),
                "table_no": f"T{(local_no + store_index) % 12 + 1:02d}",
                "guest_count": rng.randint(1, 6),
                "item_count": line_count,
                "subtotal_cents": subtotal,
                "discount_cents": rng.choice([0, 0, 0, 200, 500]),
                "total_cents": max(0, subtotal - rng.choice([0, 200, 500])),
                "currency": "CNY",
                "opened_tick": opened_tick,
                "opened_at": _tick_to_time(opened_tick),
                "closed_at": _tick_to_time(opened_tick + 1800),
                "note": "",
                "version": 0,
            }
            headers.append(header)

            payment_count = 1 if rng.random() < 0.8 else 2
            amount_remaining = header["total_cents"]
            for payment_no in range(1, payment_count + 1):
                paid = amount_remaining if payment_no == payment_count else max(1, amount_remaining // 2)
                amount_remaining -= paid
                payment_id = f"P{store_index:02d}-{batch:02d}-{local_no:03d}-{payment_no:02d}"
                status = "captured"
                if rng.random() < 0.08:
                    status = "reversed"
                elif batch > 6 and payment_no == payment_count and rng.random() < 0.25:
                    status = "pending"
                payments.append(
                    {
                        "table_name": "payments",
                        "record_id": payment_id,
                        "payment_id": payment_id,
                        "order_id": order_id,
                        "store_id": store_id,
                        "batch": batch,
                        "method": PAYMENT_METHODS[
                            (store_index + local_no + payment_no) % len(PAYMENT_METHODS)
                        ],
                        "amount_cents": paid,
                        "status": status,
                        "paid_tick": opened_tick + 1500 + payment_no * 10,
                        "paid_at": _tick_to_time(opened_tick + 1500 + payment_no * 10),
                        "version": 0,
                    }
                )
    return headers, items, payments


def _concurrent_store_records(
    seed: int,
    total_batches: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    barrier = threading.Barrier(len(STORES))
    results: list[
        tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]] | None
    ] = [None] * len(STORES)
    errors: list[BaseException] = []

    def worker(index: int, store_id: str) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = _make_store_records(seed, index + 1, store_id, total_batches)
        except BaseException as exc:  # propagated after join
            errors.append(exc)
            try:
                barrier.abort()
            except Exception:
                pass

    threads = [
        threading.Thread(target=worker, args=(index, store_id), name=f"writer-{store_id}")
        for index, store_id in enumerate(STORES)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    if any(result is None for result in results):
        raise RuntimeError("concurrent record generation did not complete")
    ordered = [result for result in results if result is not None]
    headers = [row for result in ordered for row in result[0]]
    items = [row for result in ordered for row in result[1]]
    payments = [row for result in ordered for row in result[2]]
    return (
        sorted(headers, key=lambda row: (row["batch"], row["store_id"], row["record_id"])),
        sorted(items, key=lambda row: (row["batch"], row["store_id"], row["record_id"])),
        sorted(payments, key=lambda row: (row["batch"], row["store_id"], row["record_id"])),
    )


def _concurrently_build_events(
    tasks: list[tuple[Callable[[], dict[str, Any]], str]],
) -> list[dict[str, Any]]:
    if not tasks:
        return []
    barrier = threading.Barrier(len(tasks))
    results: list[dict[str, Any] | None] = [None] * len(tasks)
    errors: list[BaseException] = []

    def worker(index: int, callback: Callable[[], dict[str, Any]]) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = callback()
        except BaseException as exc:
            errors.append(exc)
            try:
                barrier.abort()
            except Exception:
                pass

    threads = [
        threading.Thread(target=worker, args=(index, callback), name=f"event-{name}")
        for index, (callback, name) in enumerate(tasks)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    completed = [row for row in results if row is not None]
    if len(completed) != len(tasks):
        raise RuntimeError("concurrent event generation did not complete")
    return completed


def _active_free_slots(sample: dict[str, Any]) -> list[tuple[int, int]]:
    slots: list[tuple[int, int]] = []
    for page in sorted(sample["pages"], key=lambda item: int(item["page_no"])):
        if bool(page.get("reclaimable")):
            continue
        used = {int(slot["slot_no"]) for slot in page["slots"]}
        for slot_no in range(int(sample["page_capacity_rows"])):
            if slot_no not in used:
                slots.append((int(page["page_no"]), slot_no))
    return slots


def _historical_free_slots(
    sample: dict[str, Any],
    plan: dict[str, Any],
) -> list[tuple[int, int, int]]:
    slots: list[tuple[int, int, int]] = []
    page_by_no = {int(page["page_no"]): page for page in sample["pages"]}
    batch_by_page = {
        int(page_no): int(batch["batch_id"])
        for batch in plan["batches"]
        for page_no in batch["page_numbers"]
    }
    for page_no in sorted(batch_by_page):
        page = page_by_no[page_no]
        used = {int(slot["slot_no"]) for slot in page["slots"]}
        for slot_no in range(int(sample["page_capacity_rows"])):
            if slot_no not in used:
                slots.append((page_no, slot_no, batch_by_page[page_no]))
    return slots


def _make_write_events(
    seed: int,
    total_batches: int,
    headers: list[dict[str, Any]],
    items: list[dict[str, Any]],
    sample: dict[str, Any],
    plan: dict[str, Any],
    design: dict[str, Any],
) -> list[dict[str, Any]]:
    page_by_no = {int(page["page_no"]): page for page in sample["pages"]}
    record_by_key = {
        record_key(record): record for record in [*headers, *items]
    }
    item_by_key = {record_key(record): record for record in items}
    page_to_batch = {
        page_no: int(batch["batch_id"])
        for batch in plan["batches"]
        for page_no in batch["page_numbers"]
    }
    free_slots = _active_free_slots(sample)
    if len(free_slots) < 6:
        raise KernelError("no_active_slots", "sample does not leave enough active-page slots")

    tasks: list[tuple[Callable[[], dict[str, Any]], str]] = []
    ordering_hint = 0

    def make_insert_order(
        slot: tuple[int, int],
        order_suffix: str,
        store_id: str,
    ) -> Callable[[], dict[str, Any]]:
        nonlocal ordering_hint
        ordering_hint += 1
        hint = ordering_hint
        page_no, slot_no = slot
        order_id = f"O{store_id[1:]}-{total_batches:02d}-L{order_suffix}"
        opened_tick = total_batches * 86400 + int(store_id[1:]) * 3600 + 700
        header = {
            "table_name": "order_headers",
            "record_id": order_id,
            "order_id": order_id,
            "store_id": store_id,
            "batch": total_batches,
            "status": "open",
            "table_no": f"T{int(store_id[1:]) % 12 + 1:02d}",
            "guest_count": 2,
            "item_count": 0,
            "subtotal_cents": 0,
            "discount_cents": 0,
            "total_cents": 0,
            "currency": "CNY",
            "opened_tick": opened_tick,
            "opened_at": _tick_to_time(opened_tick),
            "closed_at": "",
            "note": "并发下单样本",
            "version": 0,
            "write_origin": "concurrent_place_order",
        }
        direct = {"page_no": page_no, "slot_no": slot_no}

        def build() -> dict[str, Any]:
            return {
                "event_id": f"C{hint:03d}",
                "ordering_hint": hint,
                "after_batch": 0,
                "commit_status": "committed",
                "write_type": "place_order",
                "operation": "insert",
                "table_name": "order_headers",
                "row_key": record_key(header),
                "order_id": order_id,
                "store_id": store_id,
                "item_id": None,
                "source_locator": {**direct, "origin": "active_direct"},
                "direct_locator": dict(direct),
                "record_after": header,
                "record_hash": record_content_hash(header),
            }

        return build

    def make_insert_item(
        slot: tuple[int, int],
        order_header: dict[str, Any],
        line_no: int,
        quantity: int,
        *,
        source_locator: dict[str, Any] | None = None,
        after_batch: int = 0,
    ) -> Callable[[], dict[str, Any]]:
        nonlocal ordering_hint
        ordering_hint += 1
        hint = ordering_hint
        page_no, slot_no = slot
        item_id = (
            f"I{order_header['store_id'][1:]}-{total_batches:02d}-"
            f"L{order_header['order_id'][-1]}-{line_no:02d}"
        )
        item = {
            "table_name": "order_items",
            "record_id": item_id,
            "item_id": item_id,
            "order_id": order_header["order_id"],
            "store_id": order_header["store_id"],
            "batch": total_batches,
            "line_no": line_no,
            "dish_code": "D001",
            "dish_name": "招牌牛肉饭",
            "quantity": quantity,
            "unit_price_cents": 3200,
            "amount_cents": 3200 * quantity,
            "status": "active",
            "note": "并发加菜样本",
            "version": 0,
            "kitchen_prints": 0,
            "updated_tick": total_batches * 86400 + 900,
        }
        direct = {"page_no": page_no, "slot_no": slot_no}
        source = source_locator or {**direct, "origin": "active_direct"}

        def build() -> dict[str, Any]:
            return {
                "event_id": f"C{hint:03d}",
                "ordering_hint": hint,
                "after_batch": after_batch,
                "commit_status": "committed",
                "write_type": "add_item",
                "operation": "insert",
                "table_name": "order_items",
                "row_key": record_key(item),
                "order_id": item["order_id"],
                "store_id": item["store_id"],
                "item_id": item_id,
                "source_locator": dict(source),
                "direct_locator": dict(direct),
                "record_after": item,
                "record_hash": record_content_hash(item),
            }

        return build

    # Concurrent placement and add-item inserts are committed before the first
    # archive batch and land in active pages with free slots.
    place_slot = free_slots[0]
    place_header_fn = make_insert_order(place_slot, "1", STORES[0])
    place_header = place_header_fn()
    place_header_record = place_header["record_after"]
    tasks.append((place_header_fn, "place_order"))
    tasks.append(
        (
            make_insert_item(free_slots[1], place_header_record, 1, 2),
            "add_item",
        )
    )
    second_slot = free_slots[2]
    second_header_fn = make_insert_order(second_slot, "2", STORES[1])
    second_header_event = second_header_fn()
    second_header_record = second_header_event["record_after"]
    tasks.append((lambda event=second_header_event: dict(event), "place_order_2"))
    historical_free = _historical_free_slots(sample, plan)
    if historical_free and len(free_slots) >= 4:
        old_page, old_slot, old_batch = historical_free[0]
        tasks.append(
            (
                make_insert_item(
                    free_slots[3],
                    second_header_record,
                    1,
                    3,
                    source_locator={
                        "page_no": old_page,
                        "slot_no": old_slot,
                        "origin": "moved_page_free_slot",
                    },
                    after_batch=old_batch,
                ),
                "add_item_forwarded",
            )
        )

    # Updates exercise both old-page and intermediate-staging-page locators.
    update_candidates: list[dict[str, Any]] = []
    for batch in plan["batches"]:
        page_numbers = batch["page_numbers"]
        candidates = []
        for page_no in page_numbers:
            page = page_by_no[page_no]
            for slot in sorted(page["slots"], key=lambda item: int(item["slot_no"])):
                key = str(slot["row_key"])
                record = record_by_key.get(key)
                if record and record["table_name"] == "order_items":
                    candidates.append((key, record, int(slot["slot_no"])))
        for key, record, slot_no in candidates[:2]:
            location = design["row_locations"][key]
            if len(update_candidates) % 2 == 0:
                source = {
                    "page_no": location["source_page"],
                    "slot_no": location["source_slot"],
                    "origin": "original_page",
                }
            else:
                source = {
                    "page_no": location["staging_page"],
                    "slot_no": location["staging_slot"],
                    "origin": "intermediate_staging_page",
                }
            direct = {
                "page_no": location["archive_page"],
                "slot_no": location["archive_slot"],
            }
            update_candidates.append(
                {
                    "key": key,
                    "record": dict(record),
                    "source": source,
                    "direct": direct,
                    "after_batch": int(batch["batch_id"]),
                }
            )

    for index, candidate in enumerate(update_candidates):
        nonlocal_hint = ordering_hint
        ordering_hint += 1
        hint = ordering_hint
        if index % 2 == 0:
            write_type = "void_item"
            operation = "update"
            record_after = dict(candidate["record"])
            record_after["status"] = "voided"
            record_after["note"] = "并发退菜-已作废"
            record_after["version"] = int(record_after.get("version", 0)) + 1
            record_after["updated_tick"] = int(record_after.get("updated_tick", 0)) + 70
        else:
            write_type = "kitchen_print"
            operation = "update"
            record_after = dict(candidate["record"])
            record_after["kitchen_prints"] = int(record_after.get("kitchen_prints", 0)) + 1
            record_after["updated_tick"] = int(record_after.get("updated_tick", 0)) + 45
        # One failed commit proves that an aborted event cannot mutate a page.
        commit_status = "failed" if index == 1 else "committed"
        event = {
            "event_id": f"C{hint:03d}",
            "ordering_hint": hint,
            "after_batch": candidate["after_batch"],
            "commit_status": commit_status,
            "write_type": write_type,
            "operation": operation,
            "table_name": "order_items",
            "row_key": candidate["key"],
            "order_id": record_after["order_id"],
            "store_id": record_after["store_id"],
            "item_id": record_after["item_id"],
            "source_locator": candidate["source"],
            "direct_locator": candidate["direct"],
            "record_after": record_after,
            "record_hash": record_content_hash(record_after),
        }
        tasks.append((lambda event=event: dict(event), write_type))

    events = _concurrently_build_events(tasks)
    events.sort(
        key=lambda event: (
            int(event["after_batch"]),
            int(event["ordering_hint"]),
            str(event["event_id"]),
        )
    )
    for seq, event in enumerate(events, 1):
        event["seq"] = seq
        event["event_id"] = f"E{seq:04d}"
    return events


def _direct_event(event: dict[str, Any]) -> dict[str, Any]:
    direct = dict(event)
    direct["source_locator"] = {
        **event["direct_locator"],
        "origin": "direct_final_page",
    }
    direct["replay_mode"] = "direct"
    return direct


def generate_dataset(
    out_dir: str,
    *,
    seed: int = 20261130,
    total_batches: int = 12,
    cutoff_batch: int = 6,
    force: bool = False,
) -> dict[str, Any]:
    """Generate a complete, reproducible dataset and return its manifest."""

    if cutoff_batch < 1 or cutoff_batch >= total_batches:
        raise ValueError("cutoff_batch must be between 1 and total_batches-1")
    out_dir = os.path.abspath(out_dir)
    if os.path.exists(out_dir) and force:
        cwd = os.path.abspath(os.getcwd())
        if out_dir == cwd or cwd.startswith(out_dir + os.sep):
            raise ValueError(f"refusing to delete unsafe output path: {out_dir}")
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    headers, items, payments = _concurrent_store_records(seed, total_batches)
    records = [*headers, *items, *payments]
    if len({record_key(record) for record in records}) != len(records):
        raise KernelError("duplicate_generated_key", "generated records contain duplicate keys")

    layout = build_initial_pages(records, seed=seed, cutoff_batch=cutoff_batch)
    sample = layout["sample"]
    plan = build_archive_plan(sample, cutoff_batch=cutoff_batch)
    design = build_relocation_design(plan, sample)
    events = _make_write_events(
        seed,
        total_batches,
        headers,
        items,
        sample,
        plan,
        design,
    )
    direct_events = [_direct_event(event) for event in events]

    atomic_write_jsonl(os.path.join(out_dir, "order_headers.jsonl"), headers)
    atomic_write_jsonl(os.path.join(out_dir, "order_items.jsonl"), items)
    atomic_write_jsonl(os.path.join(out_dir, "payments.jsonl"), payments)
    atomic_write_json(os.path.join(out_dir, "page_samples.json"), sample)
    atomic_write_jsonl(os.path.join(out_dir, "write_events.jsonl"), events)
    atomic_write_jsonl(os.path.join(out_dir, "write_events_direct.jsonl"), direct_events)

    file_names = [
        "order_headers.jsonl",
        "order_items.jsonl",
        "payments.jsonl",
        "page_samples.json",
        "write_events.jsonl",
        "write_events_direct.jsonl",
    ]
    file_hashes = {
        name: sha256_file(os.path.join(out_dir, name)) for name in file_names
    }
    manifest = {
        "format_version": FORMAT_VERSION,
        "seed": seed,
        "stores": STORES,
        "total_batches": total_batches,
        "cutoff_batch": cutoff_batch,
        "page_capacity_rows": PAGE_CAPACITY_ROWS,
        "page_size_bytes": PAGE_SIZE_BYTES,
        "counts": {
            "order_headers": len(headers),
            "order_items": len(items),
            "payments": len(payments),
            "rows": len(records),
            "pages": int(sample["initial_page_count"]),
            "reclaimable_pages": len(plan["reclaimable_pages"]),
            "plan_batches": len(plan["batches"]),
            "write_events": len(events),
            "committed_write_events": sum(
                event["commit_status"] == "committed" for event in events
            ),
            "failed_write_events": sum(
                event["commit_status"] == "failed" for event in events
            ),
        },
        "files": {name: name for name in file_names},
        "file_hashes": file_hashes,
        "page_sample_digest": sample["sample_digest"],
        "plan_digest": plan["plan_digest"],
        "relocation_design_digest": design["design_digest"],
    }
    manifest["input_digest"] = sha256_value(manifest)
    atomic_write_json(os.path.join(out_dir, "manifest.json"), manifest)
    return manifest


def read_inputs(data_dir: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    manifest = load_json(os.path.join(data_dir, "manifest.json"))
    headers = load_jsonl(os.path.join(data_dir, "order_headers.jsonl"))
    items = load_jsonl(os.path.join(data_dir, "order_items.jsonl"))
    payments = load_jsonl(os.path.join(data_dir, "payments.jsonl"))
    sample = load_json(os.path.join(data_dir, "page_samples.json"))
    events = load_jsonl(os.path.join(data_dir, "write_events.jsonl"))
    # Cheap but complete input integrity check.
    for name, expected_hash in manifest.get("file_hashes", {}).items():
        path = os.path.join(data_dir, name)
        if not os.path.exists(path):
            raise KernelError("missing_input", f"missing input file: {path}")
        actual = sha256_file(path)
        if actual != expected_hash:
            raise KernelError(
                "input_hash_mismatch",
                f"input file {name} changed: expected {expected_hash}, got {actual}",
            )
    for event in events:
        if int(event.get("seq", 0)) <= 0:
            raise KernelError("invalid_event_seq", "write event has no positive seq")
        if event.get("commit_status") not in {"committed", "failed"}:
            raise KernelError(
                "invalid_commit_status",
                f"event {event.get('event_id')} has invalid commit status",
                event_seq=int(event["seq"]),
            )
    return manifest, [*headers, *items, *payments], sample, events


# Imported late to keep the public generator import surface small.
from .common import load_json, load_jsonl  # noqa: E402
